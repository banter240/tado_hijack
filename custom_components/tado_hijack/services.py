"""Services for Tado Hijack."""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError

from .const import (
    DOMAIN,
    GEN_X,
    OVERLAY_AUTO,
    OVERLAY_MANUAL,
    OVERLAY_NEXT_BLOCK,
    OVERLAY_PRESENCE,
    OVERLAY_TIMER,
    POWER_OFF,
    POWER_ON,
    SERVICE_ADD_METER_READING,
    SERVICE_BOOST_ALL_ZONES,
    SERVICE_GET_DEVICE_OVERRIDE_DEFAULT,
    SERVICE_MANUAL_POLL,
    SERVICE_RESUME_ALL_SCHEDULES,
    SERVICE_SET_DEFAULT_MANUAL_DURATION,
    SERVICE_SET_DEVICE_OVERRIDE_DEFAULT,
    SERVICE_SET_MODE,
    SERVICE_SET_MODE_ALL,
    SERVICE_SET_SCHEDULE,
    SERVICE_SET_WATER_HEATER_MODE,
    SERVICE_TURN_OFF_ALL_ZONES,
    TADOX_VIRTUAL_HOT_WATER_ZONE_ID,
    TEMP_MAX_HEATING_X,
    TERMINATION_MANUAL,
    TERMINATION_NEXT_TIME_BLOCK,
    TERMINATION_TADO_MODE,
    TERMINATION_TIMER,
    ZONE_TYPE_HEATING,
    ZONE_TYPE_HOT_WATER,
)
from .helpers.logging_utils import get_redacted_logger, redact
from .helpers.schedule import as_day_list

if TYPE_CHECKING:
    from .coordinator import TadoDataUpdateCoordinator

_LOGGER = get_redacted_logger(__name__)


def _parse_and_get_overlay_mode(
    call: ServiceCall, duration_minutes: int | None
) -> str | None:
    """Parse and return the overlay mode from a service call."""
    overlay = call.data.get("overlay")
    if duration_minutes:
        return OVERLAY_TIMER
    if overlay in [
        "next_time_block",
        OVERLAY_AUTO,
        "next_schedule",
        OVERLAY_NEXT_BLOCK,
    ]:
        return OVERLAY_NEXT_BLOCK
    if overlay == OVERLAY_PRESENCE:
        return OVERLAY_PRESENCE
    return OVERLAY_MANUAL if overlay == OVERLAY_MANUAL else None


def _parse_service_call_data(call: ServiceCall) -> dict[str, Any]:
    """Parse common parameters from service call data."""
    duration = call.data.get("duration")
    duration_minutes = int(duration) if duration else None
    overlay_mode = _parse_and_get_overlay_mode(call, duration_minutes)

    operation_mode = call.data.get("hvac_mode") or call.data.get("operation_mode")
    if operation_mode:
        operation_mode = operation_mode.lower()

    return {
        "duration": duration_minutes,
        "overlay": overlay_mode,
        "operation_mode": operation_mode,
        "temperature": call.data.get("temperature"),
        "refresh_after": call.data.get("refresh_after", False),
        "boost": bool(call.data.get("boost", False)),
    }


def _validate_service_params(
    operation_mode: str | None,
    temperature: float | None,
    duration: int | None,
    overlay_mode: str | None,
    is_water_heater: bool = False,
) -> None:
    """Validate service parameters against the allowed matrix (DRY)."""
    # 1. 'auto' (Resume Schedule) validation
    if operation_mode == "auto":
        # Block temperature for auto, but ignore duration/overlay (redundant in UI)
        if temperature is not None:
            raise ServiceValidationError(
                f"When setting {'water heater' if is_water_heater else 'mode'} to 'auto' (Resume Schedule), "
                "you cannot provide a target temperature. The smart schedule will take full control."
            )
        return

    # 2. 'off' validation
    if operation_mode == "off":
        # Block temperature for off, but ignore duration/overlay
        if temperature is not None:
            raise ServiceValidationError(
                f"When setting {'water heater' if is_water_heater else 'mode'} to 'off', "
                "you cannot provide a target temperature."
            )
        return

    # 3. 'heat' validation
    # No mandatory temperature check here because the coordinator handles fallbacks.
    return


def _parse_meter_reading_date(value: Any) -> datetime | None:
    """Parse an optional Energy IQ reading date from a service call."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, str):
        try:
            return datetime.strptime(value, "%Y-%m-%d")
        except ValueError as err:
            raise ServiceValidationError(
                f"Invalid meter reading date '{value}'. Use YYYY-MM-DD."
            ) from err
    raise ServiceValidationError(
        f"Invalid meter reading date '{value}'. Use YYYY-MM-DD."
    )


def _coord_zones_for_entities(
    hass: HomeAssistant, entity_ids: Any, service_name: str
) -> dict[TadoDataUpdateCoordinator, list[int]]:
    """Map entity ids to coordinators and zone ids."""
    if isinstance(entity_ids, str):
        entity_ids = [entity_ids]
    coord_map: dict[TadoDataUpdateCoordinator, list[int]] = {}
    for entity_id in entity_ids or []:
        resolved = False
        for coord in _get_all_coordinators(hass):
            if (zone_id := coord.get_zone_id_from_entity(str(entity_id))) is not None:
                coord_map.setdefault(coord, []).append(zone_id)
                resolved = True
                break
        if not resolved:
            _LOGGER.warning(
                "Could not resolve Tado zone for entity %s (service: %s)",
                entity_id,
                service_name,
            )
    return coord_map


def _classic_default_zones(
    hass: HomeAssistant, entity_ids: Any, service_name: str
) -> dict[TadoDataUpdateCoordinator, list[int]]:
    """Resolve every requested room before a Classic default operation."""
    if not entity_ids or not isinstance(entity_ids, str | list):
        raise ServiceValidationError("At least one zone entity is required")
    requested = [entity_ids] if isinstance(entity_ids, str) else entity_ids
    coord_map = _coord_zones_for_entities(hass, requested, service_name)
    if sum(len(zone_ids) for zone_ids in coord_map.values()) != len(requested):
        raise ServiceValidationError("Some Tado zones could not be resolved")
    if any(coord.generation == GEN_X for coord in coord_map):
        raise ServiceValidationError(
            "Default overlay is only supported for Tado Classic"
        )
    return {
        coord: list(dict.fromkeys(zone_ids)) for coord, zone_ids in coord_map.items()
    }


def _get_all_coordinators(hass: HomeAssistant) -> list[TadoDataUpdateCoordinator]:
    """Return all active TadoDataUpdateCoordinators."""
    return [
        entry.runtime_data
        for entry in hass.config_entries.async_entries(DOMAIN)
        if hasattr(entry, "runtime_data") and entry.runtime_data is not None
    ]


def _get_coordinators_for_call(
    hass: HomeAssistant, call: ServiceCall
) -> list[TadoDataUpdateCoordinator]:
    """Get targeted coordinators from service call."""
    if not (config_entry_id := call.data.get("config_entry")):
        return _get_all_coordinators(hass)
    if isinstance(config_entry_id, list):
        coords = []
        for entry_id in config_entry_id:
            entry = hass.config_entries.async_get_entry(entry_id)
            if entry and hasattr(entry, "runtime_data") and entry.runtime_data:
                coords.append(entry.runtime_data)
        return coords
    else:
        entry = hass.config_entries.async_get_entry(config_entry_id)
        if entry and hasattr(entry, "runtime_data") and entry.runtime_data:
            return [entry.runtime_data]
    return []


async def async_setup_services(hass: HomeAssistant) -> None:  # noqa: C901
    """Set up the services for Tado Hijack."""
    if hass.data.get(f"{DOMAIN}_services_registered"):
        return
    hass.data[f"{DOMAIN}_services_registered"] = True

    async def handle_manual_poll(call: ServiceCall) -> None:
        """Service to force refresh."""
        refresh_type = call.data.get("refresh_type", "all")
        entity_id = call.data.get("entity_id")

        if entity_id:
            for coord in _get_all_coordinators(hass):
                if coord.get_zone_id_from_entity(entity_id) is not None:
                    _LOGGER.debug(
                        "Service call: manual_poll (type: %s, entity: %s)",
                        refresh_type,
                        entity_id,
                    )
                    await coord.async_targeted_fetch(refresh_type, entity_id)
                    return
            _LOGGER.warning(
                "Could not resolve Tado zone for entity %s (service: manual_poll)",
                entity_id,
            )
        else:
            _LOGGER.debug("Service call: manual_poll (type: %s)", refresh_type)
            for coord in _get_coordinators_for_call(hass, call):
                await coord.async_manual_poll(refresh_type)

    async def handle_resume_schedules(call: ServiceCall) -> None:
        """Service to resume all schedules."""
        _LOGGER.debug("Service call: resume_all_schedules")
        for coord in _get_coordinators_for_call(hass, call):
            await coord.async_resume_all_schedules()

    async def handle_turn_off_all(call: ServiceCall) -> None:
        """Service to turn off all zones."""
        _LOGGER.debug("Service call: turn_off_all_zones")
        for coord in _get_coordinators_for_call(hass, call):
            await coord.async_turn_off_all_zones()

    async def handle_boost_all(call: ServiceCall) -> None:
        """Service to boost all zones."""
        _LOGGER.debug("Service call: boost_all_zones")
        for coord in _get_coordinators_for_call(hass, call):
            await coord.async_boost_all_zones()

    async def handle_set_mode(call: ServiceCall) -> None:
        """Service to set a manual mode (batched)."""
        _LOGGER.debug("Service call: set_mode")
        entity_ids = call.data.get("entity_id")
        if not entity_ids:
            return

        params = _parse_service_call_data(call)
        coord_map = _coord_zones_for_entities(hass, entity_ids, "set_mode")

        for coord, zone_ids in coord_map.items():
            if zone_ids:
                await _execute_set_mode(coord, zone_ids, params)

    async def handle_set_default_manual_duration(call: ServiceCall) -> None:
        """Keep compatibility with the earlier manual-only action."""
        await _set_device_override_defaults(call, {"type": TERMINATION_MANUAL})

    async def _set_device_override_defaults(
        call: ServiceCall, condition: dict[str, Any]
    ) -> None:
        coord_map = _classic_default_zones(
            hass, call.data.get("entity_id"), SERVICE_SET_DEVICE_OVERRIDE_DEFAULT
        )
        for coord, zone_ids in coord_map.items():
            for zone_id in zone_ids:
                await coord.async_set_device_override_default(zone_id, condition)

    async def handle_set_device_override_default(call: ServiceCall) -> None:
        """Set default device override mode for selected Classic rooms."""
        mode = call.data.get("mode")
        modes = {
            "manual": TERMINATION_MANUAL,
            "next_block": TERMINATION_TADO_MODE,
            "timer": TERMINATION_TIMER,
        }
        if not isinstance(mode, str) or mode not in modes:
            raise ServiceValidationError("Mode must be manual, next_block, or timer")
        duration = call.data.get("duration_seconds")
        if mode == "timer":
            if (
                not isinstance(duration, int)
                or isinstance(duration, bool)
                or duration <= 0
            ):
                raise ServiceValidationError("Timer needs positive duration_seconds")
        elif duration is not None:
            raise ServiceValidationError("duration_seconds is only valid for timer")
        condition: dict[str, Any] = {"type": modes[mode]}
        if mode == "timer":
            condition["durationInSeconds"] = duration
        await _set_device_override_defaults(call, condition)

    async def handle_get_device_override_default(call: ServiceCall) -> dict[str, Any]:
        """Return cached or explicitly refreshed Classic room defaults."""
        coord_map = _classic_default_zones(
            hass, call.data.get("entity_id"), SERVICE_GET_DEVICE_OVERRIDE_DEFAULT
        )
        refresh = call.data.get("refresh", False)
        if not isinstance(refresh, bool):
            raise ServiceValidationError("refresh must be true or false")
        modes = {
            TERMINATION_MANUAL: "manual",
            TERMINATION_NEXT_TIME_BLOCK: "next_block",
            TERMINATION_TADO_MODE: "next_block",
            TERMINATION_TIMER: "timer",
        }
        rows: list[dict[str, Any]] = []
        for coord, zone_ids in coord_map.items():
            for zone_id in zone_ids:
                value, source = await coord.async_get_device_override_default(
                    zone_id, refresh=refresh
                )
                termination_type = value.get("typeSkillBasedApp")
                mode = (
                    modes.get(termination_type)
                    if isinstance(termination_type, str)
                    else None
                )
                if mode is None:
                    raise ServiceValidationError(f"Unknown default for zone {zone_id}")
                row: dict[str, Any] = {
                    "config_entry_id": coord.config_entry.entry_id,
                    "zone_id": zone_id,
                    "mode": mode,
                    "source": source,
                }
                if mode == "timer":
                    seconds = value.get("durationInSeconds")
                    if (
                        not isinstance(seconds, int)
                        or isinstance(seconds, bool)
                        or seconds <= 0
                    ):
                        raise ServiceValidationError(
                            f"Invalid cached timer for zone {zone_id}"
                        )
                    row["duration_seconds"] = seconds
                rows.append(row)
        return {"zones": rows}

    async def handle_set_mode_all(call: ServiceCall) -> None:
        """Service to set a manual overlay for all heating/AC zones (batched)."""
        _LOGGER.debug("Service call: set_mode_all_zones")
        params = _parse_service_call_data(call)
        for coord in _get_coordinators_for_call(hass, call):
            zone_ids = coord.get_active_zones(
                include_heating=call.data.get("include_heating", True),
                include_ac=call.data.get("include_ac", False),
            )
            if not zone_ids:
                _LOGGER.warning(
                    "No zones found for set_mode_all_zones in home %s",
                    getattr(coord.config_entry, "title", "?"),
                )
                continue
            await _execute_set_mode(coord, zone_ids, params)

    async def handle_set_water_heater_mode(call: ServiceCall) -> None:
        """Service to set a mode for water heater entities."""
        _LOGGER.debug("Service call: set_water_heater_mode")
        entity_ids = call.data.get("entity_id")
        if not entity_ids:
            return

        params = _parse_service_call_data(call)
        operation_mode = params["operation_mode"]
        temperature = params["temperature"]
        duration = params["duration"]
        overlay_mode = params["overlay"]
        refresh_after = params["refresh_after"]

        _validate_service_params(
            operation_mode, temperature, duration, overlay_mode, is_water_heater=True
        )

        coord_map = _coord_zones_for_entities(hass, entity_ids, "set_water_heater_mode")

        for coord, zone_ids in coord_map.items():
            for zone_id in zone_ids:
                # Tado X hot water uses dedicated Hops paths (no zone overlay)
                if (
                    coord.generation == GEN_X
                    and zone_id == TADOX_VIRTUAL_HOT_WATER_ZONE_ID
                ):
                    if operation_mode == "auto":
                        await coord.async_set_hot_water_auto(
                            zone_id,
                            refresh_after=refresh_after,
                            ignore_global_config=True,
                        )
                    elif operation_mode == "off":
                        await coord.async_set_hot_water_off(
                            zone_id,
                            refresh_after=refresh_after,
                            duration=duration,
                            overlay_mode=overlay_mode,
                        )
                    elif operation_mode == "heat":
                        await coord.async_set_hot_water_heat(
                            zone_id,
                            duration=duration,
                            overlay_mode=overlay_mode,
                        )
                    else:
                        _LOGGER.warning(
                            "Unsupported water heater mode '%s' for Tado X",
                            operation_mode,
                        )
                    continue

                if operation_mode == "auto":
                    await coord.async_set_hot_water_auto(
                        zone_id, refresh_after=refresh_after, ignore_global_config=True
                    )
                    continue

                if operation_mode == "off":
                    await coord.async_set_zone_overlay(
                        zone_id=zone_id,
                        power=POWER_OFF,
                        duration=duration,
                        overlay_type=ZONE_TYPE_HOT_WATER,
                        overlay_mode=overlay_mode,
                        refresh_after=refresh_after,
                    )
                    continue

                if operation_mode == "heat":
                    final_temp = (
                        round(float(temperature)) if temperature is not None else None
                    )
                    await coord.async_set_zone_overlay(
                        zone_id=zone_id,
                        power=POWER_ON,
                        temperature=final_temp,
                        duration=duration,
                        overlay_type=ZONE_TYPE_HOT_WATER,
                        overlay_mode=overlay_mode,
                        refresh_after=refresh_after,
                    )

    async def handle_add_meter_reading(call: ServiceCall) -> None:
        """Service to add a meter reading."""
        reading = call.data.get("reading")
        if reading is None:
            return

        coordinators = _get_coordinators_for_call(hass, call)
        if not coordinators:
            _LOGGER.warning("No Tado config entry specified for add_meter_reading")
            return

        reading_date = _parse_meter_reading_date(call.data.get("date"))
        _LOGGER.debug(
            "Service call: add_meter_reading (%s, date=%s)", reading, reading_date
        )
        for coord in coordinators:
            await coord.async_add_meter_reading(reading, reading_date)

    async def handle_set_schedule(call: ServiceCall) -> None:
        """Write Tado timetable blocks for targeted climate/water-heater zones."""
        entity_ids = call.data.get("entity_id")
        if not entity_ids:
            raise ServiceValidationError("entity_id is required.")

        coord_map = _coord_zones_for_entities(hass, entity_ids, "set_schedule")
        if not coord_map:
            raise ServiceValidationError("Could not resolve a Tado zone for entity_id.")

        kwargs = {
            "all_days": bool(call.data.get("all_days", False)),
            "days": as_day_list(call.data.get("days")),
            "timetable": call.data.get("timetable"),
            "activate": bool(call.data.get("activate", False)),
            "blocks": call.data.get("blocks"),
            "schedule_entity": call.data.get("schedule_entity"),
            "geolocation_override": bool(call.data.get("geolocation_override", False)),
        }
        _LOGGER.debug("Service call: set_schedule %s", kwargs)
        try:
            for coord, zone_ids in coord_map.items():
                for zone_id in zone_ids:
                    await coord.async_set_schedule(
                        zone_id,
                        all_days=bool(call.data.get("all_days", False)),
                        days=as_day_list(call.data.get("days")),
                        timetable=call.data.get("timetable"),
                        activate=bool(call.data.get("activate", False)),
                        blocks=call.data.get("blocks"),
                        schedule_entity=call.data.get("schedule_entity"),
                        geolocation_override=bool(
                            call.data.get("geolocation_override", False)
                        ),
                    )
        except ValueError as err:
            raise ServiceValidationError(redact(str(err))) from None

    hass.services.async_register(DOMAIN, SERVICE_MANUAL_POLL, handle_manual_poll)
    hass.services.async_register(
        DOMAIN, SERVICE_RESUME_ALL_SCHEDULES, handle_resume_schedules
    )
    hass.services.async_register(
        DOMAIN, SERVICE_TURN_OFF_ALL_ZONES, handle_turn_off_all
    )
    hass.services.async_register(DOMAIN, SERVICE_BOOST_ALL_ZONES, handle_boost_all)
    hass.services.async_register(DOMAIN, SERVICE_SET_MODE, handle_set_mode)
    hass.services.async_register(
        DOMAIN, SERVICE_SET_DEFAULT_MANUAL_DURATION, handle_set_default_manual_duration
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SET_DEVICE_OVERRIDE_DEFAULT, handle_set_device_override_default
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_DEVICE_OVERRIDE_DEFAULT,
        handle_get_device_override_default,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(DOMAIN, SERVICE_SET_MODE_ALL, handle_set_mode_all)
    hass.services.async_register(
        DOMAIN, SERVICE_SET_WATER_HEATER_MODE, handle_set_water_heater_mode
    )
    hass.services.async_register(
        DOMAIN, SERVICE_ADD_METER_READING, handle_add_meter_reading
    )
    hass.services.async_register(DOMAIN, SERVICE_SET_SCHEDULE, handle_set_schedule)


async def _execute_set_mode(
    coordinator: TadoDataUpdateCoordinator,
    zone_ids: list[int],
    params: dict[str, Any],
    overlay_type: str | None = None,
) -> None:
    """Execute set_mode logic via coordinator's overlay function."""
    operation_mode = params["operation_mode"]
    refresh_after = params.get("refresh_after", False)
    temperature = params["temperature"]
    duration = params["duration"]
    overlay_mode = params["overlay"]
    boost = bool(params.get("boost", False))

    _validate_service_params(operation_mode, temperature, duration, overlay_mode)

    if operation_mode == "auto":
        for zone_id in zone_ids:
            await coordinator.async_set_zone_auto(
                zone_id, refresh_after=refresh_after, ignore_global_config=True
            )
        return

    power = POWER_OFF if operation_mode == "off" else POWER_ON
    ac_mode = operation_mode.upper() if operation_mode not in ("off", "auto") else None

    if not overlay_mode and not duration:
        overlay_mode = OVERLAY_MANUAL

    # boost only applies to Tado X heating rooms; silently plain elsewhere
    if boost:
        from .helpers.zone_utils import get_zone_type

        if (
            coordinator.generation != GEN_X
            or power != POWER_ON
            or any(
                get_zone_type(coordinator.zones_meta.get(zone_id)) != ZONE_TYPE_HEATING
                for zone_id in zone_ids
            )
        ):
            _LOGGER.debug(
                "set_mode: boost=true ignored (not a Tado X heating-ON "
                "overlay request; home generation: %s, power: %s)",
                coordinator.generation,
                power,
            )
            boost = False
        elif temperature is None:
            # native boost heats to the maximum, not a comfort default
            temperature = TEMP_MAX_HEATING_X
        else:
            _LOGGER.info(
                "set_mode: explicit temperature %s together with boost=true "
                "sends a mixed overlay (isBoost=true with a custom setpoint); "
                "the Tado app may render it oddly",
                temperature,
            )

    await coordinator.async_set_multiple_zone_overlays(
        zone_ids=zone_ids,
        power=power,
        temperature=temperature,
        duration=duration,
        overlay_mode=overlay_mode,
        overlay_type=overlay_type,
        ac_mode=ac_mode,
        refresh_after=refresh_after,
        is_boost=boost,
    )


async def async_unload_services(hass: HomeAssistant) -> None:
    """Unload Tado Hijack services if no active entries remain."""
    if any(
        hasattr(e, "runtime_data") and e.runtime_data is not None
        for e in hass.config_entries.async_entries(DOMAIN)
    ):
        return

    hass.services.async_remove(DOMAIN, SERVICE_MANUAL_POLL)
    hass.services.async_remove(DOMAIN, SERVICE_RESUME_ALL_SCHEDULES)
    hass.services.async_remove(DOMAIN, SERVICE_TURN_OFF_ALL_ZONES)
    hass.services.async_remove(DOMAIN, SERVICE_BOOST_ALL_ZONES)
    hass.services.async_remove(DOMAIN, SERVICE_SET_MODE)
    hass.services.async_remove(DOMAIN, SERVICE_SET_DEFAULT_MANUAL_DURATION)
    hass.services.async_remove(DOMAIN, SERVICE_SET_DEVICE_OVERRIDE_DEFAULT)
    hass.services.async_remove(DOMAIN, SERVICE_GET_DEVICE_OVERRIDE_DEFAULT)
    hass.services.async_remove(DOMAIN, SERVICE_SET_MODE_ALL)
    hass.services.async_remove(DOMAIN, SERVICE_SET_WATER_HEATER_MODE)
    hass.services.async_remove(DOMAIN, SERVICE_ADD_METER_READING)
    hass.services.async_remove(DOMAIN, SERVICE_SET_SCHEDULE)
    hass.data.pop(f"{DOMAIN}_services_registered", None)
