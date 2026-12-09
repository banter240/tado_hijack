"""Helpers for building Tado API overlay payloads."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..const import (
    DEFAULT_OVERLAY_DURATION_S,
    OFF_MAGIC_TEMP,
    OVERLAY_NEXT_BLOCK,
    OVERLAY_PRESENCE,
    OVERLAY_TIMER,
    POWER_ON,
    TEMP_MAX_AC,
    TEMP_MAX_HEATING,
    TEMP_MAX_HEATING_X,
    TEMP_MAX_HOT_WATER,
    TERMINATION_MANUAL,
    TERMINATION_NEXT_TIME_BLOCK,
    TERMINATION_TADO_MODE,
    TERMINATION_TIMER,
    ZONE_TYPE_HEATING,
    ZONE_TYPE_HOT_WATER,
)
from .logging_utils import get_redacted_logger
from .overlay_validator import validate_overlay_payload

if TYPE_CHECKING:
    from tadoasync.models import Zone

_LOGGER = get_redacted_logger(__name__)


def get_capped_temperature(
    zone_id: int, temperature: float, zones_meta: dict[int, Zone]
) -> float:
    """Get safety-capped temperature based on zone type."""
    from .zone_utils import get_zone_type

    zone = zones_meta.get(zone_id)
    ztype = get_zone_type(zone)

    limit = TEMP_MAX_HEATING if ztype == ZONE_TYPE_HEATING else TEMP_MAX_AC
    if ztype == ZONE_TYPE_HOT_WATER:
        limit = TEMP_MAX_HOT_WATER
    elif ztype == ZONE_TYPE_HEATING:
        # 25 is the classic TRV hardware limit, not a Tado X one.
        limit = (
            TEMP_MAX_HEATING_X
            if getattr(zone, "room_id", None) is not None
            else TEMP_MAX_HEATING
        )

    return min(temperature, limit)


def termination_from_default_overlay(payload: Any) -> dict[str, Any] | None:
    """Copy defaultOverlay.terminationCondition.type into typeSkillBasedApp.

    The room setting uses that type when a thermostat changes the setpoint.
    TADO_MODE is until the next block. MANUAL is until resume. TIMER keeps
    its durationInSeconds. None when the payload has no known type.
    """
    if not isinstance(payload, dict):
        return None
    condition = payload.get("terminationCondition")
    if not isinstance(condition, dict):
        return None
    kind = condition.get("type")
    if kind not in {
        TERMINATION_MANUAL,
        TERMINATION_TADO_MODE,
        TERMINATION_TIMER,
        TERMINATION_NEXT_TIME_BLOCK,
    }:
        return None
    termination: dict[str, Any] = {"typeSkillBasedApp": kind}
    if kind == TERMINATION_TIMER:
        seconds = condition.get("durationInSeconds")
        if not isinstance(seconds, int) or isinstance(seconds, bool) or seconds <= 0:
            seconds = DEFAULT_OVERLAY_DURATION_S
        termination["durationInSeconds"] = seconds
    return termination


def until_next_block_termination() -> dict[str, Any]:
    """Used when the room default could not be read."""
    return {"typeSkillBasedApp": TERMINATION_TADO_MODE}


def build_overlay_data(  # noqa: PLR0913
    zone_id: int,
    zones_meta: dict[int, Zone],
    power: str = POWER_ON,
    temperature: float | None = None,
    duration: int | None = None,
    overlay_type: str | None = None,
    overlay_mode: str | None = None,
    ac_mode: str | None = None,
    supports_temp: bool = True,
    additional_setting_fields: dict[str, Any] | None = None,
    *,
    termination: dict[str, Any] | None = None,
    is_boost: bool = False,
) -> dict[str, Any]:
    """Build the overlay data dictionary for Tado API.

    Args:
        zone_id: Zone ID
        zones_meta: Zone metadata dict
        power: Power state (ON/OFF)
        temperature: Target temperature (optional)
        duration: Duration in minutes (optional)
        overlay_type: Zone type override (optional)
        overlay_mode: Overlay mode (manual/next_block/presence)
        ac_mode: AC mode for AIR_CONDITIONING zones (optional)
        supports_temp: Whether zone supports temperature (for HOT_WATER OpenTherm detection)
        additional_setting_fields: Extra fields to merge into setting dict (for AC-specific properties)
        is_boost: Request a native boost overlay. Only honoured for Tado X
            rooms; classic (v3) overlay bodies never carry the isBoost key.

    """
    from .zone_utils import get_zone_type

    if not overlay_type:
        zone = zones_meta.get(zone_id)
        overlay_type = get_zone_type(zone)
        # Fallback should never be None when using default ZONE_TYPE_HEATING
        assert overlay_type is not None, f"Zone {zone_id} has no type"

    if termination is not None:
        chosen = dict(termination)
    elif overlay_mode == OVERLAY_NEXT_BLOCK:
        chosen = {"typeSkillBasedApp": TERMINATION_NEXT_TIME_BLOCK}
    elif overlay_mode == OVERLAY_PRESENCE:
        chosen = {"type": TERMINATION_TADO_MODE}
    elif overlay_mode == OVERLAY_TIMER or duration:
        seconds = duration * 60 if duration else DEFAULT_OVERLAY_DURATION_S
        chosen = {
            "typeSkillBasedApp": TERMINATION_TIMER,
            "durationInSeconds": seconds,
        }
    else:
        chosen = {"typeSkillBasedApp": TERMINATION_MANUAL}

    setting: dict[str, Any] = {"type": overlay_type, "power": power}
    if ac_mode:
        setting["mode"] = ac_mode
    if is_boost and getattr(zones_meta.get(zone_id), "room_id", None) is not None:
        # Enforced X-only: the room_id discriminator matches the one
        # get_capped_temperature uses; classic (v3) overlays never get the key.
        setting["isBoost"] = True

    # Add temperature if supported and provided
    # Hot Water without OpenTherm does NOT support temperature in overlays
    # FAN mode in AC does NOT support temperature
    # Magic number: temperature=OFF_MAGIC_TEMP means OFF mode (will be mapped in executor)
    if (
        temperature is not None
        and power == POWER_ON
        and (overlay_type != ZONE_TYPE_HOT_WATER or supports_temp)
        and ac_mode != "FAN"
    ):
        # Don't cap magic number (used for OFF mode signaling)
        if temperature == OFF_MAGIC_TEMP:
            capped_temp = OFF_MAGIC_TEMP
        else:
            capped_temp = get_capped_temperature(zone_id, temperature, zones_meta)
        setting["temperature"] = {"celsius": capped_temp}

    # Merge additional AC-specific fields (fanSpeed, swing, etc.)
    if additional_setting_fields:
        setting |= additional_setting_fields

    payload = {"setting": setting, "termination": chosen}

    # Validate payload before returning (saves API quota on invalid requests)
    is_valid, error = validate_overlay_payload(payload, overlay_type, supports_temp)
    if not is_valid:
        _LOGGER.error(
            "Overlay validation failed for zone %d (type=%s): %s",
            zone_id,
            overlay_type,
            error,
        )
        raise ValueError(f"Invalid overlay payload: {error}")

    return payload
