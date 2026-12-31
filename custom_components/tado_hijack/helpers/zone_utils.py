"""Zone utility functions for Tado Hijack."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from ..const import (
    GEN_CLASSIC,
    GEN_X,
    POWER_OFF,
    TEMP_TOLERANCE,
    ZONE_SAMPLE_MAX_AGE_S,
    ZONE_STATES_STALE_FLOOR_S,
    ZONE_TYPE_AIR_CONDITIONING,
    ZONE_TYPE_HEATING,
    ZONE_TYPE_HOT_WATER,
)
from .parsers import zone_setting_power_temp

if TYPE_CHECKING:
    from ..coordinator import TadoDataUpdateCoordinator

# Cloud climates for these zones always offer auto. Hot water is a water heater.
# The cached week is not part of this: resume paints it when it is already loaded.
_CLOUD_CLIMATE_TYPES = frozenset({ZONE_TYPE_HEATING, ZONE_TYPE_AIR_CONDITIONING})

# Prefix of the queue key for a zone's overlay or resume command.
ZONE_QUEUE_PREFIX = "zone_"


def zone_queue_key(zone_id: int | str) -> str:
    """Debounce/queue key for a zone overlay or resume command."""
    return f"{ZONE_QUEUE_PREFIX}{zone_id}"


@dataclass(frozen=True)
class TadoUnifiedZone:
    """Unified zone representation across all generations."""

    id: int
    name: str
    type: str
    raw_zone: Any


def get_zone_type(
    zone: Any | None, default: str | None = ZONE_TYPE_HEATING
) -> str | None:
    """Safely extract zone type with consistent fallback."""
    return default if zone is None else getattr(zone, "type", default)


def same_setpoint(
    power: str,
    temperature: float | None,
    other_power: str,
    other_temperature: float | None,
) -> bool:
    """True when both sides are off, or both are the same heat target."""
    if POWER_OFF in (power, other_power):
        return power == other_power
    if temperature is None or other_temperature is None:
        return False
    return abs(float(temperature) - float(other_temperature)) < TEMP_TOLERANCE


def local_heating_zone(coordinator: TadoDataUpdateCoordinator, zone_id: int) -> bool:
    """Heating zone with a metadata row. Hot water has no local actuator."""
    if coordinator._is_tadox_hot_water_zone(zone_id):
        return False
    zone = coordinator.zones_meta.get(zone_id)
    if zone is None or get_zone_type(zone, None) == ZONE_TYPE_HOT_WATER:
        return False
    return get_zone_type(zone) == ZONE_TYPE_HEATING


def known_zone_power_temp(
    coordinator: TadoDataUpdateCoordinator, zone_id: int
) -> tuple[str, float | None] | None:
    """Power and target already stored for a manual zone. Optimistic power wins."""
    power = coordinator.optimistic.get_zone_power(zone_id)
    temperature = coordinator.optimistic.get_zone_temperature(zone_id)
    if power is None and coordinator.data is not None:
        return zone_setting_power_temp(coordinator.data.zone_states.get(str(zone_id)))
    if not isinstance(power, str):
        return None
    if temperature is not None and not isinstance(temperature, int | float):
        temperature = None
    return power, float(temperature) if temperature is not None else None


def cloud_climate_can_follow_schedule(
    coordinator: TadoDataUpdateCoordinator, zone_id: int
) -> bool:
    """True when this zone's cloud climate can resume onto its plan.

    Heating and air conditioning can. The cached week is not required.
    """
    zone = coordinator.zones_meta.get(zone_id)
    return False if zone is None else get_zone_type(zone) in _CLOUD_CLIMATE_TYPES


def cloud_zone_data_is_live(
    coordinator: TadoDataUpdateCoordinator, zone_id: int
) -> bool:
    """True when the cloud reading may speak for this room right now.

    Single gate for everything cloud-derived about a zone's mode:
    the last zone fetch must be fresh AND succeeded, the room must be
    connected (generation-aware: Classic reports link.state, Tado X
    reports connection_state), and in linked setups the cloud target
    must match the local climate — a local change that is still
    uploading must not get confirmed by an older cloud read.
    """
    interval = coordinator.update_interval
    if not coordinator.last_update_success or not zone_states_are_live(
        coordinator.zone_states_age(zone_id),
        interval.total_seconds() if interval else None,
    ):
        return False
    state = zone_state(coordinator, zone_id)
    if state is None:
        return False
    if coordinator.generation == GEN_CLASSIC:
        link = getattr(state, "link", None)
        status = getattr(link, "state", None)
        connected = str(getattr(status, "value", status)).upper() in {
            "ONLINE",
            "CONNECTED",
        }
    elif coordinator.generation == GEN_X:
        status = getattr(state, "connection_state", None)
        connected = str(getattr(status, "value", status)).upper() == "CONNECTED"
    else:
        return False
    return connected and _cloud_matches_linked_climates(coordinator, zone_id, state)


def _cloud_matches_linked_climates(
    coordinator: TadoDataUpdateCoordinator, zone_id: int, state: Any
) -> bool:
    """Confirm a cloud target only while the local climates agree with it.

    HomeKit and Matter never say whether the same target was set
    manually or by the schedule; a matching setpoint is the best proof
    available that nothing local is mid-upload. Unmapped zones have no
    local voice, so the cloud reading stands.
    """
    if getattr(coordinator, "full_cloud_mode", False):
        return True
    tracker = getattr(coordinator, "availability_tracker", None)
    hass = getattr(coordinator, "hass", None)
    if (
        tracker is None
        or not tracker.initial_scan_complete
        or hass is None
        or zone_id not in coordinator.zones_meta
    ):
        return False
    # Imported here to avoid a module cycle: local_climate uses zone helpers.
    from .local_climate import climate_power_temp, linked_climate_ids

    cloud_setting = zone_setting_power_temp(state)
    for entity_id in linked_climate_ids(coordinator, zone_id):
        local_setting = climate_power_temp(hass.states.get(entity_id))
        if (
            local_setting is None
            or cloud_setting is None
            or not same_setpoint(*cloud_setting, *local_setting)
        ):
            return False
    return True


def zone_follows_cloud_schedule(
    coordinator: TadoDataUpdateCoordinator, zone_id: int
) -> bool:
    """True when no manual overlay is set. Optimistic state wins.

    A missing cloud state counts as following the plan.
    """
    overlay = coordinator.optimistic.get_zone_overlay(zone_id)
    if overlay is not None:
        return not overlay
    state = zone_state(coordinator, zone_id)
    return not bool(state and getattr(state, "overlay_active", False))


def zone_state(coordinator: TadoDataUpdateCoordinator, zone_id: int) -> Any:
    """Zone state for one zone; zone_states is string-keyed."""
    data = coordinator.data
    states = getattr(data, "zone_states", None) if data is not None else None
    return states.get(str(zone_id)) if isinstance(states, dict) else None


def open_window_timeout_seconds(
    coordinator: TadoDataUpdateCoordinator, zone_id: int
) -> int:
    """Resolve the open window timeout (optimistic > zone metadata)."""
    opt = coordinator.optimistic.get_open_window(zone_id)
    if opt is not None:
        return int(opt)
    zone = coordinator.zones_meta.get(zone_id)
    owd = getattr(zone, "open_window_detection", None)
    return int(owd.timeout_in_seconds) if owd and owd.enabled else 0


def cloud_reading_is_live(sample: Any, *, now: datetime | None = None) -> bool:
    """True when this cloud sample can still stand in for the room.

    Age is the sample's own timestamp. A slow poll does not age a fresh
    stamp. No stamp means the age is unknown, so the sample stays.
    """
    stamp = getattr(sample, "timestamp", None) if sample is not None else None
    if not stamp:
        return True
    parsed = (
        stamp if isinstance(stamp, datetime) else dt_util.parse_datetime(str(stamp))
    )
    if parsed is None:
        return True
    moment = now or dt_util.utcnow()
    parsed_utc = dt_util.as_utc(parsed)
    age_s = float((moment - parsed_utc).total_seconds())
    return age_s <= ZONE_SAMPLE_MAX_AGE_S


def zone_states_max_age_s(interval_s: float | None) -> float:
    """How old zone states may be before they count as stale.

    The single source for the staleness limit; the predicate below and
    the zone_mode sensor attribute both derive from it. Two zone polls,
    never below five minutes, never above four hours.
    """
    limit = float(ZONE_SAMPLE_MAX_AGE_S)
    if interval_s:
        limit = min(limit, max(2 * interval_s, ZONE_STATES_STALE_FLOOR_S))
    return limit


def zone_states_are_live(age_s: float | None, interval_s: float | None) -> bool:
    """True when the last room states can still stand in for the room.

    They go stale after two zone polls, never before five minutes and never
    after four hours. No fetch yet is not live.
    """
    return False if age_s is None else age_s <= zone_states_max_age_s(interval_s)


def trv_serials(zones_meta: Mapping[int, Any], zone_id: int | None = None) -> list[str]:
    """TRV serials for one zone, or for every zone when zone_id is omitted."""
    zones = (
        [zones_meta.get(zone_id)] if zone_id is not None else list(zones_meta.values())
    )
    serials: list[str] = []
    for zone in zones:
        if zone is None or not getattr(zone, "devices", None):
            continue
        for dev in zone.devices:
            serial = getattr(dev, "serial_no", None)
            if serial and (text := str(serial)) not in serials:
                serials.append(text)
    return serials


def zone_id_for_serial(zones_meta: Mapping[int, Any], serial: str) -> int | None:
    """Zone that owns this TRV serial, or None."""
    return next(
        (
            int(zone_id)
            for zone_id in zones_meta
            if serial in trv_serials(zones_meta, int(zone_id))
        ),
        None,
    )


def unify_zone(zone: Any) -> TadoUnifiedZone:
    """Convert a generation-specific zone object into a unified representation."""
    # Tado X (HopsRoomSnapshot)
    if hasattr(zone, "room_id"):
        return TadoUnifiedZone(
            id=int(zone.room_id),
            name=str(zone.room_name),
            type=ZONE_TYPE_HEATING,  # Tado X rooms are currently treated as HEATING zones
            raw_zone=zone,
        )

    # v3 Classic (Zone)
    return TadoUnifiedZone(
        id=int(zone.id),
        name=str(zone.name),
        type=str(getattr(zone, "type", ZONE_TYPE_HEATING)),
        raw_zone=zone,
    )
