"""Entity Definitions for Tado Hijack."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Final, cast

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import UnitOfTemperature, UnitOfTime
from homeassistant.helpers.entity import EntityCategory
from homeassistant.util import dt as dt_util

from .const import (
    API_QUOTA_STANDARD,
    CAPABILITY_INSIDE_TEMP,
    CONF_API_PROXY_URL,
    CONF_AUTO_API_QUOTA_PERCENT,
    CONF_CALL_JITTER_ENABLED,
    CONF_CAPABILITIES_REFRESH_INTERVAL,
    CONF_DEBOUNCE_TIME,
    CONF_DISABLE_POLLING_WHEN_THROTTLED,
    CONF_FEATURE_DEW_POINT,
    CONF_FEATURE_FLOW_TEMP,
    CONF_FEATURE_MOLD_DETECTION,
    CONF_FETCH_EXTENDED_DATA,
    CONF_FULL_CLOUD_MODE,
    CONF_JITTER_PERCENT,
    CONF_LINK_LOCAL_DEVICES,
    CONF_LOG_LEVEL,
    CONF_LOG_VERSION_PREFIX,
    CONF_MIN_AUTO_QUOTA_INTERVAL_S,
    CONF_OFFSET_CAL_INTERVAL,
    CONF_OFFSET_CAL_SEND_COOLDOWN_S,
    CONF_OFFSET_CAL_WINDOW_SETTLE_S,
    CONF_OFFSET_POLL_INTERVAL,
    CONF_OUTDOOR_HUMIDITY_ENTITY,
    CONF_OUTDOOR_TEMP_ENTITY,
    CONF_OUTDOOR_WEATHER_ENTITY,
    CONF_PLAN_REFRESH_MAX_AGE_S,
    CONF_PRESENCE_POLL_INTERVAL,
    CONF_PROXY_LOCAL_ENTITIES,
    CONF_PROXY_TOKEN,
    CONF_QUOTA_SAFETY_RESERVE,
    CONF_RECOVERY_CLOUD_REPLAY,
    CONF_REDUCED_POLLING_ACTIVE,
    CONF_REDUCED_POLLING_END,
    CONF_REDUCED_POLLING_INTERVAL,
    CONF_REDUCED_POLLING_START,
    CONF_REFRESH_AFTER_RESUME,
    CONF_REFRESH_PLANS_AFTER_RESET,
    CONF_SCAN_INTERVAL,
    CONF_SIMULATED_DAILY_LIMIT,
    CONF_SLOW_POLL_INTERVAL,
    CONF_SUPPRESS_REDUNDANT_BUTTONS,
    CONF_SUPPRESS_REDUNDANT_CALLS,
    CONF_THROTTLE_THRESHOLD,
    CONF_VENTILATION_AH_THRESHOLD,
    CONF_WINDOW_RESUME_BATCH,
    CONF_WINDOW_RESUME_BATCH_S,
    CONF_ZONE_HUMIDITY_ENTITIES,
    CONF_ZONE_TEMP_ENTITIES,
    CONF_ZONE_WINDOW_CLOSE_DELAY_S,
    CONF_ZONE_WINDOW_OPEN_DELAY_S,
    DEFAULT_AUTO_API_QUOTA_PERCENT,
    DEFAULT_CAPABILITIES_REFRESH_INTERVAL,
    DEFAULT_DEBOUNCE_TIME,
    DEFAULT_FEATURE_DEW_POINT,
    DEFAULT_FEATURE_FLOW_TEMP,
    DEFAULT_FEATURE_MOLD_DETECTION,
    DEFAULT_JITTER_PERCENT,
    DEFAULT_LINK_LOCAL_DEVICES,
    DEFAULT_LOG_LEVEL,
    DEFAULT_LOG_VERSION_PREFIX,
    DEFAULT_MIN_AUTO_QUOTA_INTERVAL_S,
    DEFAULT_OFFSET_CAL_INTERVAL,
    DEFAULT_OFFSET_CAL_SEND_COOLDOWN_S,
    DEFAULT_OFFSET_CAL_WINDOW_SETTLE_S,
    DEFAULT_OFFSET_POLL_INTERVAL,
    DEFAULT_PLAN_REFRESH_MAX_AGE_S,
    DEFAULT_PRESENCE_POLL_INTERVAL,
    DEFAULT_PROXY_LOCAL_ENTITIES,
    DEFAULT_QUOTA_SAFETY_RESERVE,
    DEFAULT_RECOVERY_CLOUD_REPLAY,
    DEFAULT_REDUCED_POLLING_END,
    DEFAULT_REDUCED_POLLING_INTERVAL,
    DEFAULT_REDUCED_POLLING_START,
    DEFAULT_REFRESH_AFTER_RESUME,
    DEFAULT_REFRESH_PLANS_AFTER_RESET,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SIMULATED_DAILY_LIMIT,
    DEFAULT_SLOW_POLL_INTERVAL,
    DEFAULT_SUPPRESS_REDUNDANT_BUTTONS,
    DEFAULT_SUPPRESS_REDUNDANT_CALLS,
    DEFAULT_THROTTLE_THRESHOLD,
    DEFAULT_VENTILATION_AH_THRESHOLD,
    DEFAULT_WINDOW_RESUME_BATCH,
    DEFAULT_WINDOW_RESUME_BATCH_S,
    GEN_CLASSIC,
    GEN_X,
    MAX_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
    MAX_LINKED_RESUME_DELAY_S,
    MAX_WINDOW_DELAY_S,
    MIN_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
    MIN_OWD_TIMEOUT_MIN,
    MIN_OWD_TIMEOUT_S,
    PROTECTION_MODE_TEMP,
    TADOX_VIRTUAL_HOT_WATER_ZONE_ID,
    TEMP_MAX_AC,
    TEMP_MAX_HEATING,
    TEMP_MAX_HOT_WATER_OVERRIDE,
    TEMP_MIN_AC,
    TEMP_MIN_HOT_WATER,
    TEMP_STEP_HEATING,
    TIMETABLE_HOME_SELECT_OPTIONS,
    TIMETABLE_SELECT_OPTIONS,
    TIMETABLE_ZONE_TYPES,
    WINDOW_CONTACTS,
    ZONE_MODE_MIXED,
    ZONE_MODE_SCHEDULE,
    ZONE_TYPE_AIR_CONDITIONING,
    ZONE_TYPE_HEATING,
    ZONE_TYPE_HOT_WATER,
)
from .helpers.climate_physics import (
    compute_absolute_humidity,
    compute_dew_point,
    compute_mold_risk_level,
    compute_ventilation_beneficial,
)
from .helpers.offset_calibrate import OFFSET_CAL_INHERIT, OFFSET_CAL_OPTIONS
from .helpers.parsers import get_ac_capabilities
from .helpers.schedule import (
    cached_plan,
    next_block_start,
    next_setting_change,
    plan_span_mode,
    plan_span_temperature,
    zone_supports_schedule,
)
from .helpers.tadov3 import parsers as v3_parsers
from .helpers.tadox import parsers as tadox_parsers
from .helpers.timetable import home_select_value, zone_select_value
from .helpers.zone_utils import cloud_reading_is_live
from .models import TadoEntityDefinition


def _get_zone_sensor_data(
    c: Any, zid: int, attr: str, sub_attr: str = "percentage"
) -> float | None:
    """Read a specific sensor data point from the zone state."""
    state = c.data.zone_states.get(str(zid))
    if not state or not (sdp := getattr(state, "sensor_data_points", None)):
        return None

    if (data := getattr(sdp, attr, None)) is not None:
        if not cloud_reading_is_live(data):
            return None
        if (val := getattr(data, sub_attr, None)) is not None:
            return float(val)
    return None


def _get_fallback_climate_entity_id(c: Any, zid: int) -> str | None:
    """Find the fallback climate entity ID associated with this zone."""
    if getattr(c, "full_cloud_mode", False):
        from homeassistant.helpers import entity_registry as er

        ent_reg = er.async_get(c.hass)
        entry_id = c.config_entry.entry_id

        unique_id = f"{entry_id}_climate_heating_{zid}"
        if entity_id := ent_reg.async_get_entity_id(
            "climate", "tado_hijack", unique_id
        ):
            return str(entity_id)

        unique_id = f"{entry_id}_climate_ac_{zid}"
        if entity_id := ent_reg.async_get_entity_id(
            "climate", "tado_hijack", unique_id
        ):
            return str(entity_id)

    if hasattr(c, "_climate_to_zone"):
        for climate_id, mapped_zid in c._climate_to_zone.items():
            if mapped_zid == zid:
                return str(climate_id)

    return None


def _read_climate_or_sensor_value(
    c: Any, entity_id: str | None, attr_name: str
) -> float | None:
    """Read an attribute or state from a fallback entity."""
    if not entity_id:
        return None
    state = c.hass.states.get(entity_id)
    if state and state.state not in ("unavailable", "unknown"):
        val = state.attributes.get(attr_name)
        if val is not None:
            try:
                return float(val)
            except ValueError, TypeError:
                pass
        try:
            return float(state.state)
        except ValueError, TypeError:
            pass
    return None


def _get_room_temp_celsius(c: Any, zid: int) -> float | None:
    """Return current room temperature (°C) for indoor climate calculations.

    Priority:
    1. Linked temperature source entity (sensor or climate) from CONF_ZONE_TEMP_ENTITIES
    2. Fallback: Climate entity (Full-Cloud Hijack or HomeKit)
    3. Zone inside temperature, only while that sample's own timestamp is
       still current. A missing timestamp stays.
    """
    entity_id = c.config_entry.data.get(CONF_ZONE_TEMP_ENTITIES, {}).get(
        str(zid)
    ) or _get_fallback_climate_entity_id(c, zid)

    if (
        val := _read_climate_or_sensor_value(c, entity_id, "current_temperature")
    ) is not None:
        return val

    # Fallback: read from zone state (both GEN_CLASSIC and GEN_X)
    if zone_state := c.data.zone_states.get(str(zid)):
        if sdp := getattr(zone_state, "sensor_data_points", None):
            inside_temp = getattr(sdp, "inside_temperature", None)
            if inside_temp is not None and cloud_reading_is_live(inside_temp):
                # GEN_CLASSIC uses .celsius, GEN_X uses .value
                val = getattr(
                    inside_temp, "celsius", getattr(inside_temp, "value", None)
                )
                if val is not None:
                    return float(val)
    return None


def _get_fallback_humidity_entity_id(c: Any, zid: int) -> str | None:
    """Find the fallback humidity sensor entity ID created by this integration."""
    from homeassistant.helpers import entity_registry as er

    ent_reg = er.async_get(c.hass)
    entry_id = c.config_entry.entry_id

    unique_id = f"{entry_id}_zone_{zid}_humidity"
    if entity_id := ent_reg.async_get_entity_id("sensor", "tado_hijack", unique_id):
        return str(entity_id)

    return None


def _get_room_rh(c: Any, zid: int) -> float | None:
    """Return current relative humidity (%) for indoor climate calculations.

    Priority:
    1. Linked humidity source entity (sensor or climate) from CONF_ZONE_HUMIDITY_ENTITIES
    2. Fallback: The integration's own humidity sensor entity
    3. Zone humidity, only while that sample's own timestamp is still
       current. A missing timestamp stays.
    """
    entity_id = c.config_entry.data.get(CONF_ZONE_HUMIDITY_ENTITIES, {}).get(
        str(zid)
    ) or _get_fallback_humidity_entity_id(c, zid)

    if (
        val := _read_climate_or_sensor_value(c, entity_id, "current_humidity")
    ) is not None:
        return val

    if zone_state := c.data.zone_states.get(str(zid)):
        if sdp := getattr(zone_state, "sensor_data_points", None):
            humidity = getattr(sdp, "humidity", None)
            if humidity is not None and cloud_reading_is_live(humidity):
                pct = getattr(humidity, "percentage", None)
                if pct is not None:
                    return float(pct)
    return None


def _physics_dew_point(c: Any, zid: int) -> float | None:
    """Compute dew point (°C) from room temp and humidity. Returns None if data missing."""
    temp = _get_room_temp_celsius(c, zid)
    rh = _get_room_rh(c, zid)
    if temp is None or rh is None or rh <= 0:
        return None
    return round(compute_dew_point(temp, rh), 1)


def _physics_abs_humidity(c: Any, zid: int) -> float | None:
    """Compute absolute humidity (g/m³). Returns None if data missing."""
    temp = _get_room_temp_celsius(c, zid)
    rh = _get_room_rh(c, zid)
    if temp is None or rh is None or rh <= 0:
        return None
    return round(compute_absolute_humidity(temp, rh), 1)


def _has_outdoor_source(c: Any) -> bool:
    """Return True if any outdoor data source is configured."""
    data = c.config_entry.data
    return bool(
        data.get(CONF_OUTDOOR_WEATHER_ENTITY)
        or (
            data.get(CONF_OUTDOOR_TEMP_ENTITY)
            and data.get(CONF_OUTDOOR_HUMIDITY_ENTITY)
        )
    )


def _get_outdoor_conditions(c: Any) -> tuple[float, float] | None:
    """Read outdoor temperature (°C) and relative humidity (%) from config.

    Sources, in priority order:
    1. A dedicated outdoor sensor pair (temperature + humidity).
    2. A weather entity (attributes "temperature" and "humidity").

    Returns None when no source is configured or data is incomplete.
    """
    data = c.config_entry.data

    temp_entity = data.get(CONF_OUTDOOR_TEMP_ENTITY)
    rh_entity = data.get(CONF_OUTDOOR_HUMIDITY_ENTITY)
    if temp_entity and rh_entity:
        temp_state = c.hass.states.get(temp_entity)
        rh_state = c.hass.states.get(rh_entity)
        if (
            temp_state is not None
            and rh_state is not None
            and temp_state.state not in ("unknown", "unavailable")
            and rh_state.state not in ("unknown", "unavailable")
        ):
            try:
                return float(temp_state.state), float(rh_state.state)
            except TypeError, ValueError:
                return None

    weather_entity = data.get(CONF_OUTDOOR_WEATHER_ENTITY)
    if weather_entity:
        weather = c.hass.states.get(weather_entity)
        if weather is None:
            return None
        outdoor_temp = weather.attributes.get("temperature")
        outdoor_rh = weather.attributes.get("humidity")
        if outdoor_temp is None or outdoor_rh is None:
            return None
        return float(outdoor_temp), float(outdoor_rh)

    return None


def _physics_outdoor_abs_humidity(c: Any) -> float | None:
    """Compute outdoor absolute humidity (g/m³) from the outdoor source."""
    conditions = _get_outdoor_conditions(c)
    if conditions is None:
        return None
    outdoor_temp, outdoor_rh = conditions
    return round(compute_absolute_humidity(outdoor_temp, outdoor_rh), 1)


def _physics_mold_risk(c: Any, zid: int) -> str | None:
    """Compute mold risk level string. Returns None if data missing."""
    temp = _get_room_temp_celsius(c, zid)
    rh = _get_room_rh(c, zid)
    if temp is None or rh is None:
        return None
    return compute_mold_risk_level(temp, rh)


def _ventilation_recommended(c: Any, zid: int) -> bool | None:
    """Return True if ventilating meaningfully reduces indoor moisture load.

    Reads outdoor T + RH from the configured outdoor source (sensor pair
    preferred, weather entity as fallback).
    Generation-agnostic: uses _get_room_temp_celsius / _get_room_rh for indoor data.
    """
    conditions = _get_outdoor_conditions(c)
    if conditions is None:
        return None
    outdoor_temp, outdoor_rh = conditions
    threshold = float(
        c.config_entry.data.get(
            CONF_VENTILATION_AH_THRESHOLD, DEFAULT_VENTILATION_AH_THRESHOLD
        )
    )
    indoor_temp = _get_room_temp_celsius(c, zid)
    indoor_rh = _get_room_rh(c, zid)
    if indoor_temp is None or indoor_rh is None or indoor_rh <= 0:
        return None
    indoor_ah = compute_absolute_humidity(indoor_temp, indoor_rh)
    outdoor_ah = compute_absolute_humidity(outdoor_temp, outdoor_rh)
    return compute_ventilation_beneficial(indoor_ah, outdoor_ah, threshold)


def _get_owd_timeout(c: Any, zid: int) -> int:
    """Resolve open window detection timeout (optimistic > cache)."""
    opt = c.optimistic.get_open_window(zid)
    if opt is not None:
        return int(opt)

    zone = c.zones_meta.get(zid)
    if zone and zone.open_window_detection and zone.open_window_detection.enabled:
        return int(zone.open_window_detection.timeout_in_seconds)
    return 0


def _get_away_temp(c: Any, zid: int) -> float | None:
    """Resolve away temperature (optimistic > cache).

    Returns None when not yet fetched, 0.0 when disabled, or the actual value.
    """
    opt = c.optimistic.get_away_temp(zid)
    if opt is not None:
        return float(opt)

    if zid not in c.data.away_config:
        return None  # not yet fetched from API

    raw = c.data.away_config[zid]
    return float(raw) if raw is not None else 0.0


def _get_next_reset_timestamp(c: Any) -> Any:
    """Get next expected quota reset as datetime object."""
    try:
        return c.reset_tracker.get_next_reset_time()
    except Exception:
        return None


def _create_definition(
    key: str,
    platform: str,
    scope: str,
    value_fn: Any,
    icon: str | None = None,
    device_class: SensorDeviceClass | BinarySensorDeviceClass | None = None,
    state_class: SensorStateClass | None = None,
    unit: str | None = None,
    entity_category: EntityCategory | None = None,
    translation_key: str | None = None,
    enabled_default: bool = True,
    supported_zone_types: set[str] | None = None,
    supported_generations: set[str] | None = None,
    required_device_capabilities: list[str] | None = None,
    is_supported_fn: Any | None = None,
    press_fn: Any | None = None,
    set_fn: Any | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    step: float | None = None,
    min_fn: Any | None = None,
    max_fn: Any | None = None,
    step_fn: Any | None = None,
    optimistic_key: str | None = None,
    optimistic_scope: str | None = None,
    turn_on_fn: Any | None = None,
    turn_off_fn: Any | None = None,
    is_inverted: bool | None = None,
    options_fn: Any | None = None,
    select_option_fn: Any | None = None,
    unique_id_suffix: str | None = None,
    use_legacy_unique_id_format: bool | None = None,
    optimistic_value_map: dict[str, bool] | None = None,
    suggested_display_precision: int | None = None,
    on_bridge: bool | None = None,
) -> TadoEntityDefinition:
    """Create a TadoEntityDefinition."""
    return cast(
        TadoEntityDefinition,
        {
            "key": key,
            "translation_key": translation_key or key,
            "unique_id_suffix": unique_id_suffix,
            "use_legacy_unique_id_format": use_legacy_unique_id_format,
            "platform": platform,
            "scope": scope,
            "value_fn": value_fn,
            "is_supported_fn": is_supported_fn,
            "press_fn": press_fn,
            "set_fn": set_fn,
            "turn_on_fn": turn_on_fn,
            "turn_off_fn": turn_off_fn,
            "options_fn": options_fn,
            "select_option_fn": select_option_fn,
            "icon": icon,
            "ha_device_class": device_class,
            "ha_state_class": state_class,
            "ha_native_unit_of_measurement": unit,
            "suggested_display_precision": suggested_display_precision,
            "entity_category": entity_category,
            "entity_registry_enabled_default": enabled_default,
            "supported_zone_types": supported_zone_types,
            "supported_generations": supported_generations,
            "on_bridge": on_bridge,
            "required_device_capabilities": required_device_capabilities,
            "min_value": min_value,
            "max_value": max_value,
            "step": step,
            "min_fn": min_fn,
            "max_fn": max_fn,
            "step_fn": step_fn,
            "optimistic_key": optimistic_key,
            "optimistic_scope": optimistic_scope,
            "optimistic_value_map": optimistic_value_map,
            "is_inverted": is_inverted,
        },
    )


def _get_presence_mode_str(coordinator: Any) -> str:
    """Derive the presence MODE from the home state.

    Reflects who controls presence:
    - AUTO: Tado geofencing decides (presenceLocked is False / absent).
    - HOME/AWAY: presence is manually locked to that value.

    The *effective* presence (what Tado currently detects) is exposed separately
    by the `presence_state` binary sensor, since it diverges from the mode
    whenever AUTO (geofencing) is active.
    """
    home_state = getattr(coordinator.data, "home_state", None)
    if home_state is None:
        return "AUTO"
    presence_locked = getattr(home_state, "presence_locked", None)
    if presence_locked is False or presence_locked is None:
        return "AUTO"
    return str(getattr(home_state, "presence", "HOME"))


def _get_effective_presence(coordinator: Any) -> bool:
    """Return the effective presence: True = HOME, False = AWAY."""
    home_state = getattr(coordinator.data, "home_state", None)
    if home_state is None:
        return True
    return str(getattr(home_state, "presence", "HOME")) == "HOME"


def create_home_sensor(
    key: str,
    value_fn: Any,
    icon: str | None = None,
    device_class: SensorDeviceClass | None = None,
    state_class: SensorStateClass | None = None,
    unit: str | None = None,
    entity_category: EntityCategory | None = None,
    supported_generations: set[str] | None = None,
    is_supported_fn: Any = None,
) -> TadoEntityDefinition:
    """Create a sensor for the Tado Home (global scope)."""
    return _create_definition(
        key=key,
        platform="sensor",
        scope="home",
        value_fn=value_fn,
        icon=icon,
        device_class=device_class,
        state_class=state_class,
        unit=unit,
        entity_category=entity_category,
        supported_generations=supported_generations,
        is_supported_fn=is_supported_fn,
    )


def create_diagnostic_sensor(
    key: str,
    value_fn: Any,
    icon: str | None = None,
    unit: str | None = None,
    state_class: SensorStateClass | None = None,
    device_class: SensorDeviceClass | None = None,
) -> TadoEntityDefinition:
    """Create a diagnostic sensor (Home scope)."""
    return create_home_sensor(
        key=key,
        value_fn=value_fn,
        icon=icon,
        unit=unit,
        state_class=state_class,
        device_class=device_class,
        entity_category=EntityCategory.DIAGNOSTIC,
    )


def create_diagnostic_zone_sensor(
    key: str,
    value_fn: Any,
    icon: str | None = None,
    device_class: SensorDeviceClass | None = None,
    state_class: SensorStateClass | None = None,
    unit: str | None = None,
    supported_zone_types: set[str] | None = None,
    supported_generations: set[str] | None = None,
    unique_id_suffix: str | None = None,
) -> TadoEntityDefinition:
    """Create a diagnostic sensor for a Tado Zone."""
    return create_zone_sensor(
        key=key,
        value_fn=value_fn,
        icon=icon,
        device_class=device_class,
        state_class=state_class,
        unit=unit,
        entity_category=EntityCategory.DIAGNOSTIC,
        supported_zone_types=supported_zone_types,
        supported_generations=supported_generations,
        unique_id_suffix=unique_id_suffix,
    )


def create_device_sensor(
    key: str,
    value_fn: Any,
    icon: str | None = None,
    entity_category: EntityCategory | None = None,
    is_supported_fn: Any | None = None,
    supported_generations: set[str] | None = None,
    unique_id_suffix: str | None = None,
) -> TadoEntityDefinition:
    """Create a sensor for a Tado Device."""
    return _create_definition(
        key=key,
        platform="sensor",
        scope="device",
        value_fn=value_fn,
        icon=icon,
        entity_category=entity_category,
        is_supported_fn=is_supported_fn,
        supported_generations=supported_generations,
        unique_id_suffix=unique_id_suffix,
    )


def create_home_binary_sensor(
    key: str,
    value_fn: Any,
    icon: str | None = None,
    device_class: Any | None = None,
    entity_category: EntityCategory | None = None,
    translation_key: str | None = None,
    unique_id_suffix: str | None = None,
    supported_generations: set[str] | None = None,
    is_supported_fn: Any = None,
) -> TadoEntityDefinition:
    """Create a binary sensor for the Tado Home."""
    return _create_definition(
        key=key,
        platform="binary_sensor",
        scope="home",
        value_fn=value_fn,
        icon=icon,
        device_class=device_class,
        entity_category=entity_category,
        translation_key=translation_key,
        unique_id_suffix=unique_id_suffix,
        supported_generations=supported_generations,
        is_supported_fn=is_supported_fn,
    )


def create_zone_binary_sensor(
    key: str,
    value_fn: Any,
    icon: str | None = None,
    device_class: Any | None = None,
    entity_category: EntityCategory | None = None,
    supported_zone_types: set[str] | None = None,
    supported_generations: set[str] | None = None,
    translation_key: str | None = None,
    unique_id_suffix: str | None = None,
    is_supported_fn: Any | None = None,
) -> TadoEntityDefinition:
    """Create a binary sensor for a Tado Zone."""
    return _create_definition(
        key=key,
        platform="binary_sensor",
        scope="zone",
        value_fn=value_fn,
        icon=icon,
        device_class=device_class,
        entity_category=entity_category,
        supported_zone_types=supported_zone_types,
        supported_generations=supported_generations,
        translation_key=translation_key,
        unique_id_suffix=unique_id_suffix,
        is_supported_fn=is_supported_fn,
    )


def create_device_binary_sensor(
    key: str,
    value_fn: Any,
    icon: str | None = None,
    device_class: Any | None = None,
    entity_category: EntityCategory | None = None,
    translation_key: str | None = None,
    unique_id_suffix: str | None = None,
) -> TadoEntityDefinition:
    """Create a binary sensor for a Tado Device."""
    return _create_definition(
        key=key,
        platform="binary_sensor",
        scope="device",
        value_fn=value_fn,
        icon=icon,
        device_class=device_class,
        entity_category=entity_category,
        translation_key=translation_key,
        unique_id_suffix=unique_id_suffix,
    )


def _is_connected(state: Any) -> bool:
    """True when connection_state.value is connected."""
    if state is None:
        return False
    value = getattr(state, "value", None)
    if isinstance(value, bool):
        return value
    return isinstance(state, str) and state == "CONNECTED"


def _get_mounting_state(c: Any, serial: str) -> str | None:
    """mountingStateWithError from the device list, or None."""
    return getattr(c.devices_meta.get(serial), "mounting_state_with_error", None)


def create_bridge_binary_sensor(
    key: str,
    value_fn: Any,
    icon: str | None = None,
    device_class: BinarySensorDeviceClass | None = None,
    entity_category: EntityCategory | None = None,
    translation_key: str | None = None,
    unique_id_suffix: str | None = None,
) -> TadoEntityDefinition:
    """Create a binary sensor for a Tado Bridge."""
    return _create_definition(
        key=key,
        platform="binary_sensor",
        scope="bridge",
        value_fn=value_fn,
        icon=icon,
        device_class=device_class,
        entity_category=entity_category,
        translation_key=translation_key,
        unique_id_suffix=unique_id_suffix,
    )


def _get_flow_temp_settings(c: Any) -> Any:
    """Return the flow temperature settings if available."""
    return getattr(c.data, "flow_temp", None) if c.data else None


def _optional_float(value: Any) -> float | None:
    """Coerce a flow-temp field to float; `null` stays `None` (#225)."""
    return None if value is None else float(value)


def _get_max_flow_temperature(c: Any) -> float | None:
    """Return the configured max flow temperature.

    `None` when unset: until a maximum was configured once in the tado
    app the API answers null (#225); the number entity then reports
    unknown instead of hiding.
    """
    ft = _get_flow_temp_settings(c)
    return None if ft is None else _optional_float(ft.max_flow_temperature)


def _get_flow_auto_adaptation(c: Any) -> bool | None:
    """Return whether flow temperature auto adaptation is enabled."""
    ft = _get_flow_temp_settings(c)
    if ft is None or ft.auto_adaptation is None:
        return None
    return bool(ft.auto_adaptation.enabled)


def _get_current_flow_temperature(c: Any) -> float | None:
    """Return the current auto-adapted flow temperature.

    With auto adaptation on, Tado lowers the configured max flow temperature
    based on outdoor conditions; this is the value the Tado app shows.
    ``None`` while adaptation is off (no adapted value exists) — the
    effective value then equals ``max_flow_temperature``.
    """
    ft = _get_flow_temp_settings(c)
    if ft is None or ft.auto_adaptation is None:
        return None
    return _optional_float(ft.auto_adaptation.max_flow_temperature)


def _find_boiler_flow_temp(c: Any) -> tuple[float, str] | None:
    """First zone reporting a boiler flow temperature, with its zone id.

    Falls back to the authKey bridge wiring state for homes whose cloud
    poll never carries the field (EMS-class buses, Discussion #219). The
    zone-states value wins when present: it rides the regular poll and is
    fresher than the bridge's cached snapshot.
    """
    for zid, state in (c.data.zone_states or {}).items():
        flow = getattr(state, "boiler_flow_temp", None)
        if flow is not None:
            return float(flow), str(zid)
    wiring = _last_wiring_state(c)
    if wiring is not None and wiring.output_temperature is not None:
        return float(wiring.output_temperature), "bridge"
    return None


def _last_wiring_state(c: Any) -> Any:
    """Return the last bridge wiring state, or None (single accessor)."""
    return getattr(c.data, "boiler_wiring", None)


def _get_wiring_field(c: Any, field: str) -> Any:
    """Return a scalar field of the last bridge wiring state."""
    wiring = _last_wiring_state(c)
    return getattr(wiring, field, None) if wiring is not None else None


def _wiring_supported(c: Any) -> bool:
    """Bridge-wiring entities exist once the first wiring state arrived."""
    return _last_wiring_state(c) is not None


def _boiler_flow_supported(c: Any) -> bool:
    return _find_boiler_flow_temp(c) is not None


def _get_flow_temp_min(c: Any, _ctx: Any = None) -> float:
    """Return the minimum max-flow-temperature allowed by the API."""
    ft = _get_flow_temp_settings(c)
    if ft is not None and ft.max_flow_temperature_constraints is not None:
        return float(ft.max_flow_temperature_constraints.min)
    return 20.0


def _get_flow_temp_max(c: Any, _ctx: Any = None) -> float:
    """Return the maximum max-flow-temperature allowed by the API."""
    ft = _get_flow_temp_settings(c)
    if ft is not None and ft.max_flow_temperature_constraints is not None:
        return float(ft.max_flow_temperature_constraints.max)
    return 75.0


def _flow_temp_supported(c: Any) -> bool:
    """Only create flow temp entities when settings were fetched."""
    return _get_flow_temp_settings(c) is not None


def create_home_number(
    key: str,
    value_fn: Any,
    set_fn: Any,
    min_value: float | None = None,
    max_value: float | None = None,
    step: float | None = None,
    min_fn: Any | None = None,
    max_fn: Any | None = None,
    unit: str | None = None,
    icon: str | None = None,
    optimistic_key: str | None = None,
    entity_category: EntityCategory | None = None,
    supported_generations: set[str] | None = None,
    unique_id_suffix: str | None = None,
    is_supported_fn: Any | None = None,
    suggested_display_precision: int | None = None,
    translation_key: str | None = None,
) -> TadoEntityDefinition:
    """Create a number entity for the Tado Home."""
    return _create_definition(
        key=key,
        platform="number",
        scope="home",
        value_fn=value_fn,
        set_fn=set_fn,
        min_value=min_value,
        max_value=max_value,
        step=step,
        min_fn=min_fn,
        max_fn=max_fn,
        unit=unit,
        icon=icon,
        optimistic_key=optimistic_key,
        optimistic_scope="home",
        entity_category=entity_category,
        supported_generations=supported_generations,
        unique_id_suffix=unique_id_suffix,
        is_supported_fn=is_supported_fn,
        suggested_display_precision=suggested_display_precision,
        translation_key=translation_key,
    )


def create_home_switch(
    key: str,
    value_fn: Any,
    turn_on_fn: Any,
    turn_off_fn: Any,
    icon: str | None = None,
    entity_category: EntityCategory | None = None,
    optimistic_key: str | None = None,
    is_inverted: bool | None = None,
    unique_id_suffix: str | None = None,
    optimistic_value_map: dict[str, bool] | None = None,
    supported_generations: set[str] | None = None,
    translation_key: str | None = None,
    is_supported_fn: Any | None = None,
) -> TadoEntityDefinition:
    """Create a switch for the Tado Home."""
    return _create_definition(
        key=key,
        platform="switch",
        scope="home",
        value_fn=value_fn,
        turn_on_fn=turn_on_fn,
        turn_off_fn=turn_off_fn,
        icon=icon,
        entity_category=entity_category,
        optimistic_key=optimistic_key,
        optimistic_scope="home",
        is_inverted=is_inverted,
        unique_id_suffix=unique_id_suffix,
        optimistic_value_map=optimistic_value_map,
        supported_generations=supported_generations,
        translation_key=translation_key,
        is_supported_fn=is_supported_fn,
    )


def create_zone_switch(
    key: str,
    value_fn: Any,
    turn_on_fn: Any,
    turn_off_fn: Any,
    icon: str | None = None,
    entity_category: EntityCategory | None = None,
    optimistic_key: str | None = None,
    supported_zone_types: set[str] | None = None,
    supported_generations: set[str] | None = None,
    is_inverted: bool | None = None,
    translation_key: str | None = None,
    unique_id_suffix: str | None = None,
    is_supported_fn: Any | None = None,
) -> TadoEntityDefinition:
    """Create a switch for a Tado Zone."""
    return _create_definition(
        key=key,
        platform="switch",
        scope="zone",
        value_fn=value_fn,
        turn_on_fn=turn_on_fn,
        turn_off_fn=turn_off_fn,
        icon=icon,
        entity_category=entity_category,
        optimistic_key=optimistic_key,
        optimistic_scope="zone",
        supported_zone_types=supported_zone_types,
        supported_generations=supported_generations,
        is_inverted=is_inverted,
        translation_key=translation_key,
        unique_id_suffix=unique_id_suffix,
        is_supported_fn=is_supported_fn,
    )


def create_device_switch(
    key: str,
    value_fn: Any,
    turn_on_fn: Any,
    turn_off_fn: Any,
    icon: str | None = None,
    entity_category: EntityCategory | None = None,
    optimistic_key: str | None = None,
    unique_id_suffix: str | None = None,
    is_supported_fn: Any | None = None,
) -> TadoEntityDefinition:
    """Create a switch for a Tado Device."""
    return _create_definition(
        key=key,
        platform="switch",
        scope="device",
        value_fn=value_fn,
        turn_on_fn=turn_on_fn,
        turn_off_fn=turn_off_fn,
        icon=icon,
        entity_category=entity_category,
        optimistic_key=optimistic_key,
        optimistic_scope="device",
        unique_id_suffix=unique_id_suffix,
        is_supported_fn=is_supported_fn,
    )


def create_device_number(
    key: str,
    value_fn: Any,
    set_fn: Any,
    min_value: float,
    max_value: float,
    step: float,
    unit: str | None = None,
    optimistic_key: str | None = None,
    entity_category: EntityCategory | None = None,
    unique_id_suffix: str | None = None,
    use_legacy_unique_id_format: bool | None = None,
    required_device_capabilities: list[str] | None = None,
    supported_generations: set[str] | None = None,
    suggested_display_precision: int | None = None,
) -> TadoEntityDefinition:
    """Create a number entity for a Tado Device."""
    return _create_definition(
        key=key,
        platform="number",
        scope="device",
        value_fn=value_fn,
        set_fn=set_fn,
        min_value=min_value,
        max_value=max_value,
        step=step,
        unit=unit,
        optimistic_key=optimistic_key,
        optimistic_scope="device",
        entity_category=entity_category,
        unique_id_suffix=unique_id_suffix,
        use_legacy_unique_id_format=use_legacy_unique_id_format,
        required_device_capabilities=required_device_capabilities,
        supported_generations=supported_generations,
        suggested_display_precision=suggested_display_precision,
    )


def create_zone_number(
    key: str,
    value_fn: Any,
    set_fn: Any,
    min_value: float | None = None,
    max_value: float | None = None,
    step: float | None = None,
    min_fn: Any | None = None,
    max_fn: Any | None = None,
    step_fn: Any | None = None,
    unit: str | None = None,
    optimistic_key: str | None = None,
    entity_category: EntityCategory | None = None,
    supported_zone_types: set[str] | None = None,
    supported_generations: set[str] | None = None,
    unique_id_suffix: str | None = None,
    use_legacy_unique_id_format: bool | None = None,
    is_supported_fn: Any | None = None,
    suggested_display_precision: int | None = None,
    icon: str | None = None,
    translation_key: str | None = None,
) -> TadoEntityDefinition:
    """Create a number entity for a Tado Zone."""
    return _create_definition(
        key=key,
        platform="number",
        scope="zone",
        value_fn=value_fn,
        set_fn=set_fn,
        min_value=min_value,
        max_value=max_value,
        step=step,
        min_fn=min_fn,
        max_fn=max_fn,
        step_fn=step_fn,
        unit=unit,
        optimistic_key=optimistic_key,
        optimistic_scope="zone",
        entity_category=entity_category,
        supported_zone_types=supported_zone_types,
        supported_generations=supported_generations,
        unique_id_suffix=unique_id_suffix,
        use_legacy_unique_id_format=use_legacy_unique_id_format,
        is_supported_fn=is_supported_fn,
        suggested_display_precision=suggested_display_precision,
        icon=icon,
        translation_key=translation_key,
    )


_WINDOW_ZONE_TYPES = {
    ZONE_TYPE_HEATING,
    ZONE_TYPE_AIR_CONDITIONING,
    ZONE_TYPE_HOT_WATER,
}


def _is_cloud_open_window(c: Any, zid: int) -> bool:
    """Cloud-side window detection, with the Classic hold applied."""
    state = c.data.zone_states.get(str(zid))
    if state is None:
        return False
    if c.generation == GEN_CLASSIC:
        return bool(c.cloud_open_window.is_open(zid, state))
    return bool(getattr(state, "open_window_detected", False)) or (
        getattr(state, "open_window_attr", None) is not None
    )


def _not_dummy_zone(coordinator: Any, zone_id: int) -> bool:
    """Real rooms only. A dummy zone has no window contacts."""
    dummy = coordinator.dummy_handler
    return not (dummy and dummy.is_dummy_zone(zone_id))


def _window_delay_number(key: str, conf_key: str) -> TadoEntityDefinition:
    """Zone number for the open wait or the close wait. Timeout is a second clock."""
    return create_zone_number(
        key=key,
        value_fn=lambda c, zid, conf_key=conf_key: (
            c.window_controller.get_zone_window_delay(zid, conf_key)
        ),
        set_fn=lambda c, zid, val, conf_key=conf_key: (
            c.window_controller.async_set_zone_window_delay(zid, conf_key, val)
        ),
        min_value=0,
        max_value=MAX_WINDOW_DELAY_S,
        step=1,
        unit=UnitOfTime.SECONDS,
        icon="mdi:timer-sand",
        entity_category=EntityCategory.CONFIG,
        supported_zone_types=_WINDOW_ZONE_TYPES,
        supported_generations={GEN_CLASSIC, GEN_X},
        unique_id_suffix=key,
        translation_key=key,
        suggested_display_precision=0,
        is_supported_fn=_not_dummy_zone,
    )


def create_home_button(
    key: str,
    press_fn: Any,
    icon: str | None = None,
    entity_category: EntityCategory | None = None,
    translation_key: str | None = None,
    unique_id_suffix: str | None = None,
    supported_generations: set[str] | None = None,
) -> TadoEntityDefinition:
    """Create a button for the Tado Home."""
    return _create_definition(
        key=key,
        platform="button",
        scope="home",
        value_fn=lambda _: None,
        press_fn=press_fn,
        icon=icon,
        entity_category=entity_category,
        translation_key=translation_key,
        unique_id_suffix=unique_id_suffix,
        supported_generations=supported_generations,
    )


def create_zone_button(
    key: str,
    press_fn: Any,
    icon: str | None = None,
    entity_category: EntityCategory | None = None,
    supported_zone_types: set[str] | None = None,
    supported_generations: set[str] | None = None,
    translation_key: str | None = None,
    unique_id_suffix: str | None = None,
    is_supported_fn: Any | None = None,
) -> TadoEntityDefinition:
    """Create a button for a Tado Zone."""
    return _create_definition(
        key=key,
        platform="button",
        scope="zone",
        value_fn=lambda *_: None,
        press_fn=press_fn,
        icon=icon,
        entity_category=entity_category,
        supported_zone_types=supported_zone_types,
        supported_generations=supported_generations,
        translation_key=translation_key,
        unique_id_suffix=unique_id_suffix,
        is_supported_fn=is_supported_fn,
    )


def create_device_button(
    key: str,
    press_fn: Any,
    icon: str | None = None,
    entity_category: EntityCategory | None = None,
    translation_key: str | None = None,
    unique_id_suffix: str | None = None,
    is_supported_fn: Any | None = None,
    supported_generations: set[str] | None = None,
) -> TadoEntityDefinition:
    """Create a button for a Tado Device."""
    return _create_definition(
        key=key,
        platform="button",
        scope="device",
        value_fn=lambda *_: None,
        press_fn=press_fn,
        icon=icon,
        entity_category=entity_category,
        translation_key=translation_key,
        unique_id_suffix=unique_id_suffix,
        is_supported_fn=is_supported_fn,
        supported_generations=supported_generations,
    )


def create_home_select(
    key: str,
    value_fn: Any,
    options: list[str],
    select_option_fn: Any,
    icon: str | None = None,
    entity_category: EntityCategory | None = None,
    unique_id_suffix: str | None = None,
    supported_generations: set[str] | None = None,
    translation_key: str | None = None,
    on_bridge: bool | None = None,
) -> TadoEntityDefinition:
    """Create a select entity for the Tado Home."""
    return _create_definition(
        key=key,
        platform="select",
        scope="home",
        value_fn=value_fn,
        options_fn=lambda _c: options,
        select_option_fn=select_option_fn,
        icon=icon,
        entity_category=entity_category,
        unique_id_suffix=unique_id_suffix,
        supported_generations=supported_generations,
        translation_key=translation_key,
        on_bridge=on_bridge,
    )


def create_zone_select(
    key: str,
    value_fn: Any,
    options_fn: Any,
    select_option_fn: Any,
    icon: str | None = None,
    entity_category: EntityCategory | None = None,
    optimistic_key: str | None = None,
    supported_zone_types: set[str] | None = None,
    supported_generations: set[str] | None = None,
    unique_id_suffix: str | None = None,
    is_supported_fn: Any | None = None,
    translation_key: str | None = None,
) -> TadoEntityDefinition:
    """Create a select entity for a Tado Zone."""
    return _create_definition(
        key=key,
        platform="select",
        scope="zone",
        value_fn=value_fn,
        options_fn=options_fn,
        select_option_fn=select_option_fn,
        icon=icon,
        entity_category=entity_category,
        optimistic_key=optimistic_key,
        optimistic_scope="zone",
        supported_zone_types=supported_zone_types or {ZONE_TYPE_AIR_CONDITIONING},
        supported_generations=supported_generations,
        unique_id_suffix=unique_id_suffix,
        is_supported_fn=is_supported_fn,
        translation_key=translation_key,
    )


def create_zone_sensor(
    key: str,
    value_fn: Any,
    icon: str | None = None,
    device_class: SensorDeviceClass | None = None,
    state_class: SensorStateClass | None = None,
    unit: str | None = None,
    entity_category: EntityCategory | None = None,
    supported_zone_types: set[str] | None = None,
    supported_generations: set[str] | None = None,
    unique_id_suffix: str | None = None,
    is_supported_fn: Any | None = None,
) -> TadoEntityDefinition:
    """Create a sensor for a Tado Zone."""
    return _create_definition(
        key=key,
        platform="sensor",
        scope="zone",
        value_fn=value_fn,
        icon=icon,
        device_class=device_class,
        state_class=state_class,
        unit=unit,
        entity_category=entity_category,
        supported_zone_types=supported_zone_types,
        supported_generations=supported_generations,
        unique_id_suffix=unique_id_suffix,
        is_supported_fn=is_supported_fn,
    )


def _zone_room_label(zmeta: Any, zid: int) -> str:
    """Room name as shown in Tado. Classic uses name, Tado X uses room_name."""
    name = getattr(zmeta, "name", None) or getattr(zmeta, "room_name", None)
    return str(name) if name else str(zid)


def _home_zone_modes(c: Any) -> list[tuple[str, str]]:
    """Heating and AC rooms with a known mode, sorted by room name.

    Same rooms as the home mode aggregate. A repeated name keeps the zone id
    so two rooms cannot collapse into one attribute entry.
    """
    zone_states = getattr(getattr(c, "data", None), "zone_states", None)
    zones_meta = getattr(c, "zones_meta", None)
    if not zone_states or not zones_meta:
        return []

    parse_fn = (
        tadox_parsers.parse_zone_mode
        if c.generation == GEN_X
        else v3_parsers.parse_zone_mode
    )
    pending: list[tuple[int, str, str]] = []
    for zid, zmeta in zones_meta.items():
        if getattr(zmeta, "type", ZONE_TYPE_HEATING) not in {
            ZONE_TYPE_HEATING,
            ZONE_TYPE_AIR_CONDITIONING,
        }:
            continue
        mode = parse_fn(zone_states.get(str(zid)))
        if mode is None:
            continue
        pending.append((int(zid), _zone_room_label(zmeta, int(zid)), str(mode)))

    pending.sort(key=lambda row: (row[1].casefold(), row[0]))
    counts: dict[str, int] = {}
    for _zid, label, _mode in pending:
        counts[label] = counts.get(label, 0) + 1
    return [
        (f"{label} ({zid})" if counts[label] > 1 else label, mode)
        for zid, label, mode in pending
    ]


def _parse_home_zone_mode(c: Any) -> str | None:
    """Return the combined zone mode across all heating/AC zones."""
    if modes := {mode for _name, mode in _home_zone_modes(c)}:
        return next(iter(modes)) if len(modes) == 1 else ZONE_MODE_MIXED
    return None


def home_mode_room_attributes(c: Any) -> dict[str, Any]:
    """Per-room split behind a mixed home mode.

    The state stays `mixed`. These attributes name the rooms still on the
    schedule and the rooms that left it, with that room's own mode.
    """
    rows = _home_zone_modes(c)
    if not rows or all(mode == rows[0][1] for _name, mode in rows):
        return {}
    return {
        "on_schedule": [name for name, mode in rows if mode == ZONE_MODE_SCHEDULE],
        "off_schedule": {
            name: mode for name, mode in rows if mode != ZONE_MODE_SCHEDULE
        },
    }


def _parse_zone_heating_power(c: Any, zid: int) -> float:
    """Heating power % for a zone via the generation-specific parser."""
    state = c.data.zone_states.get(str(zid))
    if c.generation == GEN_X:
        return tadox_parsers.parse_heating_power(state)
    ztype = getattr(c.zones_meta.get(zid), "type", None) if c.zones_meta else None
    return v3_parsers.parse_heating_power(state, ztype)


def _zone_plan(c: Any, zid: int) -> tuple[dict[str, Any], str | None]:
    """Cached week for a zone. Same store as the plan calendar."""
    return cached_plan(c.data_manager.schedule_blocks_cache, zid)


def _next_setting_span(c: Any, zid: int) -> Any:
    days, timetable = _zone_plan(c, zid)
    return next_setting_change(days, dt_util.now(), timetable) if days else None


def _next_schedule_change(c: Any, zid: int) -> datetime | None:
    span = _next_setting_span(c, zid)
    return None if span is None else span.start


def _next_schedule_temp(c: Any, zid: int) -> float | None:
    span = _next_setting_span(c, zid)
    return None if span is None else plan_span_temperature(span)


def _next_schedule_mode(c: Any, zid: int) -> str | None:
    span = _next_setting_span(c, zid)
    return None if span is None else plan_span_mode(span)


def _next_time_block_start(c: Any, zid: int) -> datetime | None:
    days, timetable = _zone_plan(c, zid)
    return next_block_start(days, dt_util.now(), timetable) if days else None


def _parse_home_heating_demand(c: Any) -> bool:
    """True if any heating zone reports heating power greater than zero."""
    if not getattr(c, "data", None) or not c.data.zone_states or not c.zones_meta:
        return False
    return any(
        getattr(zmeta, "type", ZONE_TYPE_HEATING) == ZONE_TYPE_HEATING
        and _parse_zone_heating_power(c, zid) > 0
        for zid, zmeta in c.zones_meta.items()
    )


ENTITY_DEFINITIONS: Final[list[TadoEntityDefinition]] = [
    create_diagnostic_sensor(
        key="api_status",
        value_fn=lambda c: str(c.data.api_status),
        device_class=SensorDeviceClass.ENUM,
    ),
    create_home_sensor(
        key="home_mode",
        value_fn=_parse_home_zone_mode,
        device_class=SensorDeviceClass.ENUM,
        icon="mdi:home-thermometer",
    ),
    create_home_sensor(
        key="boiler_flow_temperature",
        value_fn=lambda c: (found := _find_boiler_flow_temp(c)) and found[0],
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        unit=UnitOfTemperature.CELSIUS,
        icon="mdi:water-boiler",
        is_supported_fn=_boiler_flow_supported,
    ),
    create_home_sensor(
        key="current_flow_temperature",
        value_fn=_get_current_flow_temperature,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        unit=UnitOfTemperature.CELSIUS,
        icon="mdi:water-boiler",
        supported_generations={GEN_X},
        is_supported_fn=_flow_temp_supported,
    ),
    create_home_sensor(
        key="boiler_therm_interface",
        value_fn=lambda c: _get_wiring_field(c, "therm_interface_type"),
        icon="mdi:cable-data",
        entity_category=EntityCategory.DIAGNOSTIC,
        supported_generations={GEN_CLASSIC},
        is_supported_fn=_wiring_supported,
    ),
    create_home_binary_sensor(
        key="boiler_wiring_connected",
        value_fn=lambda c: _get_wiring_field(c, "device_connected"),
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        icon="mdi:boiler",
        supported_generations={GEN_CLASSIC},
        is_supported_fn=_wiring_supported,
    ),
    create_home_binary_sensor(
        key="heating_demand",
        value_fn=_parse_home_heating_demand,
        icon="mdi:radiator",
    ),
    create_diagnostic_sensor(
        key="tado_generation",
        value_fn=lambda c: "Tado X" if c.generation == GEN_X else "Classic",
        icon="mdi:chip",
    ),
    create_diagnostic_sensor(
        key="proxy_url",
        value_fn=lambda c: (
            str(c.config_entry.data.get(CONF_API_PROXY_URL)).rstrip("/")
            if c.config_entry.data.get(CONF_API_PROXY_URL)
            else None
        ),
        icon="mdi:server-network",
    ),
    create_diagnostic_sensor(
        key="proxy_token",
        value_fn=lambda c: (
            (
                (token := c.config_entry.data.get(CONF_PROXY_TOKEN))
                and f"****{str(token)[-3:]}"
            )
            if c.config_entry.data.get(CONF_PROXY_TOKEN)
            else None
        ),
        icon="mdi:key-variant",
    ),
    create_diagnostic_sensor(
        key="api_limit",
        value_fn=lambda c: int(c.rate_limit.limit),
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="api_remaining",
        value_fn=lambda c: int(c.rate_limit.remaining),
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="outdoor_absolute_humidity",
        value_fn=_physics_outdoor_abs_humidity,
        unit="g/m³",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="quota_reset_last",
        value_fn=lambda c: c.reset_tracker.get_last_reset_original(),
        icon="mdi:clock-check",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    create_diagnostic_sensor(
        key="quota_reset_expected_window",
        value_fn=lambda c: str(c.reset_tracker.get_expected_window()),
        icon="mdi:clock-time-four",
    ),
    create_diagnostic_sensor(
        key="quota_reset_next",
        value_fn=_get_next_reset_timestamp,
        icon="mdi:clock-alert",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    create_diagnostic_sensor(
        key="quota_reset_pattern_confidence",
        value_fn=lambda c: c.reset_tracker.get_expected_window().confidence,
        icon="mdi:chart-timeline-variant",
        device_class=SensorDeviceClass.ENUM,
    ),
    create_diagnostic_sensor(
        key="quota_reset_history_count",
        value_fn=lambda c: c.reset_tracker.history_count,
        icon="mdi:counter",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="current_zone_interval",
        value_fn=lambda c: (
            int(c.update_interval.total_seconds()) if c.update_interval else None
        ),
        icon="mdi:timer",
        unit="s",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="min_interval_configured",
        value_fn=lambda c: int(
            c.config_entry.data.get(
                CONF_MIN_AUTO_QUOTA_INTERVAL_S,
                DEFAULT_MIN_AUTO_QUOTA_INTERVAL_S,
            )
        ),
        icon="mdi:timer-cog",
        unit="s",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="min_interval_enforced",
        value_fn=lambda c: c._get_min_auto_quota_interval(),
        icon="mdi:timer-check",
        unit="s",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="reduced_polling_interval",
        value_fn=lambda c: int(
            c.config_entry.data.get(
                CONF_REDUCED_POLLING_INTERVAL, DEFAULT_REDUCED_POLLING_INTERVAL
            )
        ),
        icon="mdi:timer-pause",
        unit="s",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="debounce_time",
        value_fn=lambda c: int(
            c.config_entry.data.get(CONF_DEBOUNCE_TIME, DEFAULT_DEBOUNCE_TIME)
        ),
        icon="mdi:timer-sand",
        unit="s",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="presence_poll_interval",
        value_fn=lambda c: int(
            c.config_entry.data.get(
                CONF_PRESENCE_POLL_INTERVAL, DEFAULT_PRESENCE_POLL_INTERVAL
            )
        ),
        icon="mdi:home-account",
        unit="s",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="slow_poll_interval",
        value_fn=lambda c: int(
            c.config_entry.data.get(CONF_SLOW_POLL_INTERVAL, DEFAULT_SLOW_POLL_INTERVAL)
        ),
        icon="mdi:database-clock",
        unit="s",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="capabilities_refresh_interval",
        value_fn=lambda c: int(
            c.config_entry.data[CONF_CAPABILITIES_REFRESH_INTERVAL]
            if CONF_CAPABILITIES_REFRESH_INTERVAL in c.config_entry.data
            else c.config_entry.data.get(
                CONF_SLOW_POLL_INTERVAL, DEFAULT_CAPABILITIES_REFRESH_INTERVAL
            )
        ),
        icon="mdi:cog-sync",
        unit="s",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="plan_refresh_max_age",
        value_fn=lambda c: int(
            c.config_entry.data.get(
                CONF_PLAN_REFRESH_MAX_AGE_S, DEFAULT_PLAN_REFRESH_MAX_AGE_S
            )
        ),
        icon="mdi:calendar-clock",
        unit="s",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="offset_poll_interval",
        value_fn=lambda c: int(
            c.config_entry.data.get(
                CONF_OFFSET_POLL_INTERVAL, DEFAULT_OFFSET_POLL_INTERVAL
            )
        ),
        icon="mdi:thermometer-lines",
        unit="s",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="auto_quota_percent",
        value_fn=lambda c: int(
            c.config_entry.data.get(
                CONF_AUTO_API_QUOTA_PERCENT, DEFAULT_AUTO_API_QUOTA_PERCENT
            )
        ),
        icon="mdi:chart-pie",
        unit="%",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="throttle_threshold",
        value_fn=lambda c: int(
            c.config_entry.data.get(CONF_THROTTLE_THRESHOLD, DEFAULT_THROTTLE_THRESHOLD)
        ),
        icon="mdi:speedometer-slow",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="jitter_percent",
        value_fn=lambda c: float(
            c.config_entry.data.get(CONF_JITTER_PERCENT, DEFAULT_JITTER_PERCENT)
        ),
        icon="mdi:chart-scatter-plot",
        unit="%",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="reduced_polling_start",
        value_fn=lambda c: str(
            c.config_entry.data.get(
                CONF_REDUCED_POLLING_START, DEFAULT_REDUCED_POLLING_START
            )
        ),
        icon="mdi:clock-start",
    ),
    create_diagnostic_sensor(
        key="reduced_polling_end",
        value_fn=lambda c: str(
            c.config_entry.data.get(
                CONF_REDUCED_POLLING_END, DEFAULT_REDUCED_POLLING_END
            )
        ),
        icon="mdi:clock-end",
    ),
    create_diagnostic_sensor(
        key="suppress_redundant_calls",
        value_fn=lambda c: bool(
            c.config_entry.data.get(
                CONF_SUPPRESS_REDUNDANT_CALLS, DEFAULT_SUPPRESS_REDUNDANT_CALLS
            )
        ),
        icon="mdi:phone-hangup",
        device_class=SensorDeviceClass.ENUM,
    ),
    create_diagnostic_sensor(
        key="suppress_redundant_buttons",
        value_fn=lambda c: bool(
            c.config_entry.data.get(
                CONF_SUPPRESS_REDUNDANT_BUTTONS, DEFAULT_SUPPRESS_REDUNDANT_BUTTONS
            )
        ),
        icon="mdi:gesture-double-tap",
        device_class=SensorDeviceClass.ENUM,
    ),
    create_zone_sensor(
        key="heating_power",
        supported_generations={GEN_CLASSIC, GEN_X},
        value_fn=_parse_zone_heating_power,
        unit="%",
        state_class=SensorStateClass.MEASUREMENT,
        supported_zone_types={ZONE_TYPE_HEATING},
        unique_id_suffix="pwr",
    ),
    create_zone_sensor(
        key="zone_mode",
        supported_generations={GEN_CLASSIC},
        value_fn=lambda c, zid: v3_parsers.parse_zone_mode(
            c.data.zone_states.get(str(zid))
        ),
        device_class=SensorDeviceClass.ENUM,
        icon="mdi:thermostat",
        supported_zone_types={ZONE_TYPE_HEATING, ZONE_TYPE_AIR_CONDITIONING},
        unique_id_suffix="mode",
    ),
    create_zone_sensor(
        key="zone_mode",
        supported_generations={GEN_X},
        value_fn=lambda c, zid: tadox_parsers.parse_zone_mode(
            c.data.zone_states.get(str(zid))
        ),
        device_class=SensorDeviceClass.ENUM,
        icon="mdi:thermostat",
        supported_zone_types={ZONE_TYPE_HEATING, ZONE_TYPE_AIR_CONDITIONING},
        unique_id_suffix="mode",
    ),
    create_zone_sensor(
        key="temperature",
        value_fn=lambda c, zid: _get_zone_sensor_data(
            c, zid, "inside_temperature", "celsius"
        ),
        unit=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        supported_zone_types={ZONE_TYPE_HEATING, ZONE_TYPE_AIR_CONDITIONING},
        unique_id_suffix="temp",
    ),
    create_zone_sensor(
        key="humidity",
        value_fn=lambda c, zid: _get_zone_sensor_data(c, zid, "humidity"),
        unit="%",
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.HUMIDITY,
        supported_zone_types={ZONE_TYPE_HEATING, ZONE_TYPE_AIR_CONDITIONING},
        unique_id_suffix="hum",
    ),
    create_zone_sensor(
        key="dew_point",
        supported_generations={GEN_CLASSIC, GEN_X},
        value_fn=lambda c, zid: (
            _physics_dew_point(c, zid)
            if c.config_entry.data.get(
                CONF_FEATURE_DEW_POINT, DEFAULT_FEATURE_DEW_POINT
            )
            else None
        ),
        unit=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        supported_zone_types={ZONE_TYPE_HEATING, ZONE_TYPE_AIR_CONDITIONING},
        unique_id_suffix="dew",
        is_supported_fn=lambda c, zid: c.config_entry.data.get(
            CONF_FEATURE_DEW_POINT, DEFAULT_FEATURE_DEW_POINT
        ),
    ),
    create_zone_sensor(
        key="mold_risk_level",
        supported_generations={GEN_CLASSIC, GEN_X},
        value_fn=lambda c, zid: (
            _physics_mold_risk(c, zid)
            if c.config_entry.data.get(
                CONF_FEATURE_MOLD_DETECTION, DEFAULT_FEATURE_MOLD_DETECTION
            )
            else None
        ),
        device_class=SensorDeviceClass.ENUM,
        supported_zone_types={ZONE_TYPE_HEATING, ZONE_TYPE_AIR_CONDITIONING},
        unique_id_suffix="mold_lvl",
        is_supported_fn=lambda c, zid: c.config_entry.data.get(
            CONF_FEATURE_MOLD_DETECTION, DEFAULT_FEATURE_MOLD_DETECTION
        ),
    ),
    create_zone_binary_sensor(
        key="cloud_open_window",
        supported_generations={GEN_CLASSIC, GEN_X},
        value_fn=_is_cloud_open_window,
        device_class=BinarySensorDeviceClass.WINDOW,
        supported_zone_types={ZONE_TYPE_HEATING},
        unique_id_suffix="cloud_open_window",
        is_supported_fn=lambda c, _zid: c.rate_limit.limit >= API_QUOTA_STANDARD,
    ),
    create_zone_binary_sensor(
        key="mold_risk",
        supported_generations={GEN_CLASSIC, GEN_X},
        value_fn=lambda c, zid: (
            _physics_mold_risk(c, zid) in ("medium", "high")
            if c.config_entry.data.get(
                CONF_FEATURE_MOLD_DETECTION, DEFAULT_FEATURE_MOLD_DETECTION
            )
            else False
        ),
        device_class=BinarySensorDeviceClass.PROBLEM,
        supported_zone_types={ZONE_TYPE_HEATING, ZONE_TYPE_AIR_CONDITIONING},
        unique_id_suffix="mold",
        is_supported_fn=lambda c, zid: c.config_entry.data.get(
            CONF_FEATURE_MOLD_DETECTION, DEFAULT_FEATURE_MOLD_DETECTION
        ),
    ),
    create_zone_sensor(
        key="indoor_absolute_humidity",
        supported_generations={GEN_CLASSIC, GEN_X},
        value_fn=lambda c, zid: (
            _physics_abs_humidity(c, zid) if _has_outdoor_source(c) else None
        ),
        unit="g/m³",
        state_class=SensorStateClass.MEASUREMENT,
        supported_zone_types={ZONE_TYPE_HEATING, ZONE_TYPE_AIR_CONDITIONING},
        unique_id_suffix="indoor_ah",
        is_supported_fn=lambda c, zid: _has_outdoor_source(c),
    ),
    create_zone_binary_sensor(
        key="ventilation_recommended",
        supported_generations={GEN_CLASSIC, GEN_X},
        value_fn=_ventilation_recommended,
        device_class=None,
        supported_zone_types={ZONE_TYPE_HEATING, ZONE_TYPE_AIR_CONDITIONING},
        unique_id_suffix="vent_rec",
        is_supported_fn=lambda c, zid: _has_outdoor_source(c),
    ),
    create_diagnostic_zone_sensor(
        key="next_schedule_change",
        value_fn=_next_schedule_change,
        device_class=SensorDeviceClass.TIMESTAMP,
        unique_id_suffix="next_sch",
    ),
    create_diagnostic_zone_sensor(
        key="next_schedule_temp",
        value_fn=_next_schedule_temp,
        unit=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        unique_id_suffix="next_sch_temp",
        supported_generations={GEN_CLASSIC, GEN_X},
    ),
    create_diagnostic_zone_sensor(
        key="next_schedule_mode",
        value_fn=_next_schedule_mode,
        unique_id_suffix="next_sch_mode",
        supported_generations={GEN_CLASSIC, GEN_X},
    ),
    create_diagnostic_zone_sensor(
        key="next_time_block_start",
        value_fn=_next_time_block_start,
        device_class=SensorDeviceClass.TIMESTAMP,
        unique_id_suffix="next_block_start",
        supported_generations={GEN_CLASSIC, GEN_X},
    ),
    create_home_binary_sensor(
        key="reduced_polling_active",
        value_fn=lambda c: bool(
            c.config_entry.data.get(CONF_REDUCED_POLLING_ACTIVE, False)
        ),
        icon="mdi:sleep",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    create_home_binary_sensor(
        key="call_jitter_enabled",
        value_fn=lambda c: bool(
            c.config_entry.data.get(CONF_CALL_JITTER_ENABLED, False)
        ),
        icon="mdi:waveform",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    create_home_binary_sensor(
        key="disable_polling_when_throttled",
        value_fn=lambda c: bool(
            c.config_entry.data.get(CONF_DISABLE_POLLING_WHEN_THROTTLED, False)
        ),
        icon="mdi:stop-circle-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    create_home_binary_sensor(
        key="refresh_after_resume",
        value_fn=lambda c: bool(
            c.config_entry.data.get(
                CONF_REFRESH_AFTER_RESUME, DEFAULT_REFRESH_AFTER_RESUME
            )
        ),
        icon="mdi:refresh-auto",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    create_home_binary_sensor(
        key="refresh_plans_after_reset",
        value_fn=lambda c: bool(
            c.config_entry.data.get(
                CONF_REFRESH_PLANS_AFTER_RESET, DEFAULT_REFRESH_PLANS_AFTER_RESET
            )
        ),
        icon="mdi:calendar-refresh",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    create_diagnostic_sensor(
        key="log_level",
        value_fn=lambda c: str(
            c.config_entry.data.get(CONF_LOG_LEVEL, DEFAULT_LOG_LEVEL)
        ),
        icon="mdi:math-log",
    ),
    create_diagnostic_sensor(
        key="quota_safety_reserve",
        value_fn=lambda c: int(
            c.config_entry.data.get(
                CONF_QUOTA_SAFETY_RESERVE, DEFAULT_QUOTA_SAFETY_RESERVE
            )
        ),
        icon="mdi:shield-check",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="simulated_daily_limit",
        value_fn=lambda c: int(
            c.config_entry.data.get(
                CONF_SIMULATED_DAILY_LIMIT, DEFAULT_SIMULATED_DAILY_LIMIT
            )
        ),
        icon="mdi:counter",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_home_binary_sensor(
        key="full_cloud_mode",
        value_fn=lambda c: bool(c.config_entry.data.get(CONF_FULL_CLOUD_MODE, False)),
        icon="mdi:cloud-check-variant",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    create_home_binary_sensor(
        key="link_local_devices",
        value_fn=lambda c: bool(
            c.config_entry.data.get(CONF_LINK_LOCAL_DEVICES, DEFAULT_LINK_LOCAL_DEVICES)
        ),
        icon="mdi:link-variant",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    create_home_binary_sensor(
        key="proxy_local_entities",
        value_fn=lambda c: bool(
            c.config_entry.data.get(
                CONF_PROXY_LOCAL_ENTITIES, DEFAULT_PROXY_LOCAL_ENTITIES
            )
        ),
        icon="mdi:content-copy",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    create_home_binary_sensor(
        key="feature_dew_point",
        value_fn=lambda c: bool(
            c.config_entry.data.get(CONF_FEATURE_DEW_POINT, DEFAULT_FEATURE_DEW_POINT)
        ),
        icon="mdi:water-thermometer",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    create_home_binary_sensor(
        key="feature_mold_detection",
        value_fn=lambda c: bool(
            c.config_entry.data.get(
                CONF_FEATURE_MOLD_DETECTION, DEFAULT_FEATURE_MOLD_DETECTION
            )
        ),
        icon="mdi:mushroom",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    create_diagnostic_sensor(
        key="outdoor_weather_entity",
        value_fn=lambda c: str(
            c.config_entry.data.get(CONF_OUTDOOR_WEATHER_ENTITY, "None")
        ),
        icon="mdi:weather-partly-cloudy",
    ),
    create_diagnostic_sensor(
        key="outdoor_temp_entity",
        value_fn=lambda c: str(
            c.config_entry.data.get(CONF_OUTDOOR_TEMP_ENTITY, "None")
        ),
        icon="mdi:thermometer",
    ),
    create_diagnostic_sensor(
        key="outdoor_humidity_entity",
        value_fn=lambda c: str(
            c.config_entry.data.get(CONF_OUTDOOR_HUMIDITY_ENTITY, "None")
        ),
        icon="mdi:water-percent",
    ),
    create_diagnostic_sensor(
        key="ventilation_ah_threshold",
        value_fn=lambda c: float(
            c.config_entry.data.get(
                CONF_VENTILATION_AH_THRESHOLD, DEFAULT_VENTILATION_AH_THRESHOLD
            )
        ),
        icon="mdi:window-open",
        unit="g/m³",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_home_binary_sensor(
        key="fetch_extended_data",
        value_fn=lambda c: bool(
            c.config_entry.data.get(CONF_FETCH_EXTENDED_DATA, False)
        ),
        icon="mdi:database-plus",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    create_diagnostic_sensor(
        key="scan_interval",
        value_fn=lambda c: int(
            c.config_entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        ),
        icon="mdi:update",
        unit="s",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_home_binary_sensor(
        key="window_resume_batch",
        value_fn=lambda c: bool(
            c.config_entry.data.get(
                CONF_WINDOW_RESUME_BATCH, DEFAULT_WINDOW_RESUME_BATCH
            )
        ),
        icon="mdi:calendar-clock",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    create_diagnostic_sensor(
        key="window_resume_batch_s",
        value_fn=lambda c: int(
            c.config_entry.data.get(
                CONF_WINDOW_RESUME_BATCH_S, DEFAULT_WINDOW_RESUME_BATCH_S
            )
        ),
        icon="mdi:timer-outline",
        unit="s",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="offset_cal_window_settle_s",
        value_fn=lambda c: int(
            c.config_entry.data.get(
                CONF_OFFSET_CAL_WINDOW_SETTLE_S, DEFAULT_OFFSET_CAL_WINDOW_SETTLE_S
            )
        ),
        icon="mdi:window-closed",
        unit="s",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_diagnostic_sensor(
        key="offset_cal_send_cooldown_s",
        value_fn=lambda c: int(
            c.config_entry.data.get(
                CONF_OFFSET_CAL_SEND_COOLDOWN_S, DEFAULT_OFFSET_CAL_SEND_COOLDOWN_S
            )
        ),
        icon="mdi:timer-cog",
        unit="s",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    create_home_binary_sensor(
        key="recovery_cloud_replay",
        value_fn=lambda c: bool(
            c.config_entry.data.get(
                CONF_RECOVERY_CLOUD_REPLAY, DEFAULT_RECOVERY_CLOUD_REPLAY
            )
        ),
        icon="mdi:cloud-refresh",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    create_home_binary_sensor(
        key="feature_flow_temperature_optimization",
        value_fn=lambda c: bool(
            c.config_entry.data.get(CONF_FEATURE_FLOW_TEMP, DEFAULT_FEATURE_FLOW_TEMP)
        ),
        icon="mdi:water-boiler",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    create_home_binary_sensor(
        key="log_version_prefix",
        value_fn=lambda c: bool(
            c.config_entry.options.get(
                CONF_LOG_VERSION_PREFIX,
                c.config_entry.data.get(
                    CONF_LOG_VERSION_PREFIX, DEFAULT_LOG_VERSION_PREFIX
                ),
            )
        ),
        icon="mdi:tag-text",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    create_device_binary_sensor(
        key="battery_state",
        value_fn=lambda c, serial: bool(
            c.devices_meta.get(serial)
            and c.devices_meta.get(serial).battery_state == "LOW"
        ),
        device_class=BinarySensorDeviceClass.BATTERY,
        unique_id_suffix="bat",
    ),
    create_device_binary_sensor(
        key="connection_state",
        value_fn=lambda c, serial: _is_connected(
            getattr(c.devices_meta.get(serial), "connection_state", None)
        ),
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        unique_id_suffix="conn",
    ),
    create_device_sensor(
        key="mounting_state",
        value_fn=_get_mounting_state,
        icon="mdi:tune",
        entity_category=EntityCategory.DIAGNOSTIC,
        is_supported_fn=lambda c, serial: _get_mounting_state(c, serial) is not None,
        supported_generations={GEN_CLASSIC},
    ),
    create_bridge_binary_sensor(
        key="cloud_connection",
        value_fn=lambda c, serial: next(
            (
                _is_connected(b.connection_state)
                for b in c.bridges
                if b.serial_no == serial
            ),
            False,
        ),
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        translation_key="bridge_connection",
        unique_id_suffix="bridge",
    ),
    create_zone_binary_sensor(
        key="overlay",
        value_fn=lambda c, zid: bool(
            getattr(c.data.zone_states.get(str(zid)), "overlay_active", False)
        ),
        supported_zone_types={ZONE_TYPE_HOT_WATER},
        translation_key="overlay",
        unique_id_suffix="hw_overlay",
    ),
    create_zone_binary_sensor(
        key="power",
        value_fn=lambda c, zid: (
            (
                getattr(
                    getattr(c.data.zone_states.get(str(zid)), "setting", None),
                    "power",
                    "OFF",
                )
                == "ON"
            )
            if c.data.zone_states.get(str(zid))
            else False
        ),
        device_class=BinarySensorDeviceClass.POWER,
        supported_zone_types={ZONE_TYPE_HOT_WATER},
        translation_key="power",
        unique_id_suffix="hw_power",
    ),
    create_zone_binary_sensor(
        key="connectivity",
        value_fn=lambda c, zid: any(
            _is_connected(
                getattr(c.devices_meta.get(d.serial_no), "connection_state", None)
            )
            for d in (c.zones_meta.get(zid).devices if c.zones_meta.get(zid) else [])
        ),
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        supported_zone_types={ZONE_TYPE_HOT_WATER},
        translation_key="connectivity",
        unique_id_suffix="hw_conn",
    ),
    create_device_number(
        key="temperature_offset",
        value_fn=lambda c, serial: v3_parsers.parse_temperature_offset(
            c.data.offsets.get(serial)
        ),
        set_fn=lambda c, serial, val: c.async_set_temperature_offset(serial, val),
        min_value=-10.0,
        max_value=10.0,
        step=0.1,
        unit=UnitOfTemperature.CELSIUS,
        optimistic_key="offset",
        entity_category=EntityCategory.CONFIG,
        unique_id_suffix="temperature_offset",
        required_device_capabilities=[CAPABILITY_INSIDE_TEMP],
        supported_generations={GEN_CLASSIC},
    ),
    create_device_number(
        key="temperature_offset",
        value_fn=lambda c, serial: tadox_parsers.parse_temperature_offset(
            c.devices_meta.get(serial)
        ),
        set_fn=lambda c, serial, val: c.async_set_temperature_offset(serial, val),
        min_value=-10.0,
        max_value=10.0,
        step=0.1,
        unit=UnitOfTemperature.CELSIUS,
        optimistic_key="offset",
        entity_category=EntityCategory.CONFIG,
        unique_id_suffix="temperature_offset",
        required_device_capabilities=[CAPABILITY_INSIDE_TEMP],
        supported_generations={GEN_X},
    ),
    create_zone_number(
        key="away_temperature",
        value_fn=lambda c, zid: (
            None
            if (val := _get_away_temp(c, zid)) is None
            else (0.0 if val <= PROTECTION_MODE_TEMP else val)
        ),
        set_fn=lambda c, zid, val: c.async_set_away_temperature(
            zid, None if val < PROTECTION_MODE_TEMP else val
        ),
        min_value=0,
        max_value=TEMP_MAX_HEATING,
        step=0.1,
        unit=UnitOfTemperature.CELSIUS,
        optimistic_key="away_temp",
        supported_zone_types={ZONE_TYPE_HEATING},
        entity_category=EntityCategory.CONFIG,
        unique_id_suffix="away_temperature",
        is_supported_fn=lambda c, zid: c.generation == GEN_CLASSIC,
    ),
    create_zone_number(
        key="target_temperature",
        value_fn=lambda c, zid: (
            float(state.setting.temperature.celsius)
            if (state := c.data.zone_states.get(str(zid)))
            and hasattr(state, "setting")
            and state.setting
            and hasattr(state.setting, "temperature")
            and state.setting.temperature is not None
            and hasattr(state.setting.temperature, "celsius")
            and state.setting.temperature.celsius is not None
            else None
        ),
        set_fn=lambda c, zid, val: (
            c.async_set_hot_water_heat(zid, val)
            if c.zones_meta.get(zid)
            and c.zones_meta.get(zid).type == ZONE_TYPE_HOT_WATER
            else c.async_set_ac_setting(zid, "temperature", str(val))
        ),
        min_fn=lambda c, zid: (
            float(caps.temperatures.celsius.min)
            if (caps := c.data_manager.capabilities_cache.get(zid))
            and caps.temperatures
            else (
                TEMP_MIN_HOT_WATER
                if c.zones_meta.get(zid)
                and c.zones_meta.get(zid).type == ZONE_TYPE_HOT_WATER
                else TEMP_MIN_AC
            )
        ),
        max_fn=lambda c, zid: (
            float(caps.temperatures.celsius.max)
            if (caps := c.data_manager.capabilities_cache.get(zid))
            and caps.temperatures
            else (
                TEMP_MAX_HOT_WATER_OVERRIDE
                if c.zones_meta.get(zid)
                and c.zones_meta.get(zid).type == ZONE_TYPE_HOT_WATER
                else TEMP_MAX_AC
            )
        ),
        step_fn=lambda c, zid: (
            float(caps.temperatures.celsius.step)
            if (caps := c.data_manager.capabilities_cache.get(zid))
            and caps.temperatures
            else TEMP_STEP_HEATING
        ),
        unit=UnitOfTemperature.CELSIUS,
        optimistic_key="temperature",
        supported_zone_types={ZONE_TYPE_AIR_CONDITIONING, ZONE_TYPE_HOT_WATER},
        unique_id_suffix="target_temp",
    ),
    create_zone_number(
        key="open_window_timeout",
        value_fn=lambda c, zid: (
            round(_get_owd_timeout(c, zid) / 60)
            if _get_owd_timeout(c, zid) >= MIN_OWD_TIMEOUT_S
            else 0
        ),
        set_fn=lambda c, zid, val: c.async_set_open_window_detection(
            zid,
            enabled=val >= MIN_OWD_TIMEOUT_MIN,
            timeout_seconds=int(val * 60) if val >= MIN_OWD_TIMEOUT_MIN else None,
        ),
        min_value=0,
        max_value=1439,
        step=1,
        unit=UnitOfTime.MINUTES,
        supported_zone_types={ZONE_TYPE_HEATING},
        entity_category=EntityCategory.CONFIG,
        unique_id_suffix="open_window_timeout",
        is_supported_fn=lambda c, zid: (
            (owd := getattr(c.zones_meta.get(zid), "open_window_detection", None))
            and owd.supported
        ),
        suggested_display_precision=0,
    ),
    _window_delay_number("window_open_delay", CONF_ZONE_WINDOW_OPEN_DELAY_S),
    _window_delay_number("window_close_delay", CONF_ZONE_WINDOW_CLOSE_DELAY_S),
    create_zone_switch(
        key="window_resume_schedule",
        value_fn=lambda c, zid: c.window_controller.zone_resumes_schedule(zid),
        turn_on_fn=lambda c, zid: (
            c.window_controller.async_set_zone_window_resume_schedule(zid, True)
        ),
        turn_off_fn=lambda c, zid: (
            c.window_controller.async_set_zone_window_resume_schedule(zid, False)
        ),
        icon="mdi:calendar-sync",
        entity_category=EntityCategory.CONFIG,
        supported_zone_types=_WINDOW_ZONE_TYPES,
        supported_generations={GEN_CLASSIC, GEN_X},
        translation_key="window_resume_schedule",
        unique_id_suffix="window_resume_schedule",
        is_supported_fn=_not_dummy_zone,
    ),
    create_zone_sensor(
        key=WINDOW_CONTACTS,
        value_fn=lambda c, zid: c.window_controller.zone_window_contacts_state(zid),
        icon="mdi:format-list-bulleted",
        entity_category=EntityCategory.DIAGNOSTIC,
        supported_zone_types=_WINDOW_ZONE_TYPES,
        supported_generations={GEN_CLASSIC, GEN_X},
        is_supported_fn=_not_dummy_zone,
    ),
    create_home_button(
        key="refresh_metadata",
        press_fn=lambda c: c.async_manual_poll("metadata"),
        entity_category=EntityCategory.CONFIG,
    ),
    create_home_button(
        key="refresh_capabilities",
        press_fn=lambda c: c.async_manual_poll("capabilities"),
        icon="mdi:tune",
        entity_category=EntityCategory.CONFIG,
        supported_generations={GEN_CLASSIC},
    ),
    create_zone_button(
        key="refresh_capability",
        press_fn=lambda c, zid: c.async_refresh_zone_capabilities(zid),
        icon="mdi:tune",
        entity_category=EntityCategory.CONFIG,
        supported_zone_types={
            ZONE_TYPE_HEATING,
            ZONE_TYPE_AIR_CONDITIONING,
            ZONE_TYPE_HOT_WATER,
        },
        supported_generations={GEN_CLASSIC},
        unique_id_suffix="refresh_capability",
        is_supported_fn=lambda c, zid: (
            not (c.dummy_handler and c.dummy_handler.is_dummy_zone(zid))
        ),
    ),
    create_home_button(
        key="refresh_offsets",
        press_fn=lambda c: c.async_manual_poll("offsets"),
        entity_category=EntityCategory.CONFIG,
    ),
    create_home_button(
        key="refresh_away",
        press_fn=lambda c: c.async_manual_poll("away"),
        entity_category=EntityCategory.CONFIG,
    ),
    create_home_button(
        key="refresh_presence",
        press_fn=lambda c: c.async_manual_poll("presence"),
        entity_category=EntityCategory.CONFIG,
    ),
    create_home_button(
        key="full_manual_poll",
        press_fn=lambda c: c.async_manual_poll(),
        entity_category=EntityCategory.CONFIG,
    ),
    create_home_number(
        key="linked_resume_delay",
        value_fn=lambda c: c.linked_resume.delay_s(),
        set_fn=lambda c, val: c.linked_resume.async_set_delay(val),
        min_value=0,
        max_value=MAX_LINKED_RESUME_DELAY_S,
        step=1,
        unit=UnitOfTime.SECONDS,
        icon="mdi:timer-sand",
        entity_category=EntityCategory.CONFIG,
        supported_generations={GEN_CLASSIC, GEN_X},
        translation_key="linked_resume_delay",
        suggested_display_precision=0,
    ),
    create_home_number(
        key="cloud_open_window_timeout",
        value_fn=lambda c: c.cloud_open_window.timeout_minutes(),
        set_fn=lambda c, val: c.cloud_open_window.async_set_timeout_minutes(val),
        min_value=MIN_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
        max_value=MAX_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
        step=1,
        unit=UnitOfTime.MINUTES,
        icon="mdi:window-open-variant",
        entity_category=EntityCategory.CONFIG,
        supported_generations={GEN_CLASSIC},
        translation_key="cloud_open_window_timeout",
        suggested_display_precision=0,
        is_supported_fn=lambda c: c.rate_limit.limit >= API_QUOTA_STANDARD,
    ),
    create_home_button(
        key="resume_all_schedules",
        press_fn=lambda c: c.async_resume_all_schedules(),
        unique_id_suffix="resume_all",
    ),
    create_home_button(
        key="turn_off_all_zones",
        press_fn=lambda c: c.async_turn_off_all_zones(),
        unique_id_suffix="turn_off_all",
    ),
    create_home_button(
        key="boost_all_zones",
        press_fn=lambda c: c.async_boost_all_zones(),
        unique_id_suffix="boost_all",
    ),
    create_zone_button(
        key="resume_schedule",
        press_fn=lambda c, zid: c.async_set_zone_auto(zid),
        supported_zone_types={ZONE_TYPE_HEATING, ZONE_TYPE_AIR_CONDITIONING},
        unique_id_suffix="resume",
    ),
    create_home_select(
        key="presence_mode",
        value_fn=_get_presence_mode_str,
        options=["HOME", "AWAY", "AUTO"],
        select_option_fn=lambda c, option: c.async_set_presence_debounced(option),
        icon="mdi:home-account",
    ),
    create_home_binary_sensor(
        key="presence_state",
        value_fn=_get_effective_presence,
        icon="mdi:home-map-marker",
        translation_key="presence_state",
    ),
    create_home_switch(
        key="polling_active",
        value_fn=lambda c: c.is_polling_enabled,
        turn_on_fn=lambda c: c.async_set_polling_active(True),
        turn_off_fn=lambda c: c.async_set_polling_active(False),
        icon="mdi:sync",
        entity_category=EntityCategory.CONFIG,
    ),
    create_home_number(
        key="max_flow_temperature",
        value_fn=_get_max_flow_temperature,
        set_fn=lambda c, value: c.async_set_max_flow_temperature(value),
        min_fn=_get_flow_temp_min,
        max_fn=_get_flow_temp_max,
        step=1,
        unit=UnitOfTemperature.CELSIUS,
        icon="mdi:thermometer-high",
        optimistic_key="max_flow_temperature",
        entity_category=EntityCategory.CONFIG,
        supported_generations={GEN_X},
        unique_id_suffix="max_flow_temperature",
        is_supported_fn=_flow_temp_supported,
        suggested_display_precision=0,
    ),
    create_home_switch(
        key="flow_auto_adaptation",
        value_fn=lambda c: bool(_get_flow_auto_adaptation(c)),
        turn_on_fn=lambda c: c.async_set_flow_auto_adaptation(True),
        turn_off_fn=lambda c: c.async_set_flow_auto_adaptation(False),
        icon="mdi:tune-variant",
        entity_category=EntityCategory.CONFIG,
        optimistic_key="flow_auto_adaptation",
        supported_generations={GEN_X},
        unique_id_suffix="flow_auto_adaptation",
        is_supported_fn=_flow_temp_supported,
    ),
    create_home_switch(
        key="reduced_polling_logic",
        value_fn=lambda c: c.is_reduced_polling_logic_enabled,
        turn_on_fn=lambda c: c.async_set_reduced_polling_logic(True),
        turn_off_fn=lambda c: c.async_set_reduced_polling_logic(False),
        icon="mdi:clock-check-outline",
        entity_category=EntityCategory.CONFIG,
    ),
    create_home_select(
        key="offset_cal_interval",
        value_fn=lambda c: str(
            c.config_entry.data.get(
                CONF_OFFSET_CAL_INTERVAL, DEFAULT_OFFSET_CAL_INTERVAL
            )
        ),
        options=list(OFFSET_CAL_OPTIONS),
        select_option_fn=lambda c, val: c.async_set_offset_cal_interval(val),
        icon="mdi:thermometer-adjust",
        entity_category=EntityCategory.CONFIG,
        supported_generations={GEN_CLASSIC, GEN_X},
        translation_key="offset_cal_interval",
    ),
    create_home_number(
        key="offset_cal_spread_threshold",
        value_fn=lambda c: c.get_offset_cal_threshold(),
        set_fn=lambda c, val: c.async_set_offset_cal_threshold(val),
        min_value=0.1,
        max_value=5.0,
        step=0.1,
        suggested_display_precision=1,
        unit="°C",
        icon="mdi:thermometer-chevron-up",
        entity_category=EntityCategory.CONFIG,
        supported_generations={GEN_CLASSIC, GEN_X},
        translation_key="offset_cal_spread_threshold",
    ),
    create_home_button(
        key="calibrate_offsets",
        press_fn=lambda c: c.async_calibrate_offsets("manual"),
        icon="mdi:thermometer-check",
        supported_generations={GEN_CLASSIC, GEN_X},
    ),
    create_zone_button(
        key="calibrate_offset",
        press_fn=lambda c, zid: c.async_calibrate_offsets("manual", zone_id=zid),
        icon="mdi:thermometer-check",
        entity_category=EntityCategory.CONFIG,
        supported_zone_types={ZONE_TYPE_HEATING},
        supported_generations={GEN_CLASSIC, GEN_X},
        unique_id_suffix="calibrate_offset",
        is_supported_fn=lambda c, zid: (
            not (c.dummy_handler and c.dummy_handler.is_dummy_zone(zid))
        ),
    ),
    create_zone_select(
        key="offset_cal_interval",
        value_fn=lambda c, zid: c.get_zone_offset_cal_interval(zid),
        options_fn=lambda c, zid: [OFFSET_CAL_INHERIT, *list(OFFSET_CAL_OPTIONS)],
        select_option_fn=lambda c, zid, val: c.async_set_zone_offset_cal_interval(
            zid, val
        ),
        icon="mdi:timer-sand",
        entity_category=EntityCategory.CONFIG,
        supported_zone_types={ZONE_TYPE_HEATING},
        supported_generations={GEN_CLASSIC, GEN_X},
        translation_key="offset_cal_interval",
        is_supported_fn=lambda c, zid: (
            not (c.dummy_handler and c.dummy_handler.is_dummy_zone(zid))
        ),
    ),
    create_zone_number(
        key="offset_cal_spread_threshold",
        value_fn=lambda c, zid: c.get_zone_offset_cal_threshold(zid),
        set_fn=lambda c, zid, val: c.async_set_offset_cal_threshold(val, zone_id=zid),
        min_value=0.0,
        max_value=5.0,
        step=0.1,
        suggested_display_precision=1,
        unit="°C",
        icon="mdi:thermometer-chevron-up",
        entity_category=EntityCategory.CONFIG,
        supported_zone_types={ZONE_TYPE_HEATING},
        supported_generations={GEN_CLASSIC, GEN_X},
        translation_key="offset_cal_spread_threshold",
        is_supported_fn=lambda c, zid: (
            not (c.dummy_handler and c.dummy_handler.is_dummy_zone(zid))
        ),
    ),
    create_device_switch(
        key="child_lock",
        value_fn=lambda c, serial: bool(
            getattr(c.devices_meta.get(serial), "child_lock_enabled", False)
        ),
        turn_on_fn=lambda c, serial: c.async_set_child_lock(serial, True),
        turn_off_fn=lambda c, serial: c.async_set_child_lock(serial, False),
        optimistic_key="child_lock",
        entity_category=EntityCategory.CONFIG,
        unique_id_suffix="childlock",
        is_supported_fn=lambda c, serial: (
            getattr(c.devices_meta.get(serial), "child_lock_enabled", None) is not None
        ),
    ),
    create_device_button(
        key="identify",
        press_fn=lambda c, serial: c.async_identify_device(serial),
        icon="mdi:lightbulb-on-outline",
        entity_category=EntityCategory.CONFIG,
        translation_key="identify_device",
        unique_id_suffix="identify",
        is_supported_fn=lambda c, serial: c.full_cloud_mode,
    ),
    create_zone_switch(
        key="schedule",
        value_fn=lambda c, zid: (
            not bool(getattr(c.data.zone_states.get(str(zid)), "overlay_active", False))
        ),
        turn_on_fn=lambda c, zid: c.async_set_zone_auto(zid),
        turn_off_fn=lambda c, zid: c.async_set_zone_off(zid),
        optimistic_key="overlay",
        is_inverted=True,
        supported_zone_types={ZONE_TYPE_HEATING, ZONE_TYPE_AIR_CONDITIONING},
        translation_key="schedule",
        unique_id_suffix="sch",
    ),
    create_zone_switch(
        key="dazzle_mode",
        value_fn=lambda c, zid: bool(
            getattr(c.zones_meta.get(zid), "dazzle_enabled", False)
        ),
        turn_on_fn=lambda c, zid: c.async_set_dazzle_mode(zid, True),
        turn_off_fn=lambda c, zid: c.async_set_dazzle_mode(zid, False),
        optimistic_key="dazzle",
        entity_category=EntityCategory.CONFIG,
        translation_key="dazzle_mode",
        unique_id_suffix="dazzle",
        is_supported_fn=lambda c, zid: (
            c.generation == GEN_CLASSIC
            and getattr(c.zones_meta.get(zid), "supports_dazzle", False)
        ),
    ),
    create_zone_switch(
        key="early_start",
        value_fn=lambda c, zid: c.data_manager.known_early_start(zid),
        turn_on_fn=lambda c, zid: c.async_set_early_start(zid, True),
        turn_off_fn=lambda c, zid: c.async_set_early_start(zid, False),
        optimistic_key="early_start",
        entity_category=EntityCategory.CONFIG,
        supported_zone_types={ZONE_TYPE_HEATING},
        translation_key="early_start",
        unique_id_suffix="early",
        is_supported_fn=lambda c, zid: c.generation == GEN_CLASSIC,
    ),
    create_zone_select(
        key="zone_circuit",
        value_fn=lambda c, zid: c.data_manager.zone_circuit_option(zid),
        options_fn=lambda c, _zid: c.data_manager.zone_circuit_options(),
        select_option_fn=lambda c, zid, val: c.async_assign_zone_circuit(zid, val),
        icon="mdi:radiator",
        entity_category=EntityCategory.CONFIG,
        optimistic_key="zone_circuit",
        supported_zone_types={ZONE_TYPE_HEATING},
        supported_generations={GEN_CLASSIC},
        translation_key="zone_circuit",
        unique_id_suffix="zone_circuit",
        is_supported_fn=lambda c, _zid: bool(c.data_manager.boiler_drivers),
    ),
    create_zone_select(
        key="fan_speed",
        value_fn=lambda c, zid: (
            getattr(c.data.zone_states.get(str(zid)).setting, "fan_speed", None)
            or getattr(c.data.zone_states.get(str(zid)).setting, "fan_level", None)
            if c.data.zone_states.get(str(zid))
            and c.data.zone_states.get(str(zid)).setting
            else None
        ),
        options_fn=lambda c, zid: (
            get_ac_capabilities(c.data.capabilities.get(zid)).get("fan_speeds")
            if c.data.capabilities.get(zid)
            else []
        ),
        select_option_fn=lambda c, zid, val: c.async_set_ac_setting(
            zid, "fan_speed", val
        ),
        supported_generations={GEN_CLASSIC},
    ),
    create_zone_select(
        key="vertical_swing",
        value_fn=lambda c, zid: (
            c.optimistic.get_vertical_swing(zid)
            or (
                getattr(
                    c.data.zone_states.get(str(zid)).setting,
                    "vertical_swing",
                    None,
                )
                if c.data.zone_states.get(str(zid))
                and c.data.zone_states.get(str(zid)).setting
                else None
            )
        ),
        options_fn=lambda c, zid: (
            get_ac_capabilities(c.data.capabilities.get(zid)).get("vertical_swings")
            if c.data.capabilities.get(zid)
            else []
        ),
        select_option_fn=lambda c, zid, val: c.async_set_ac_setting(
            zid, "vertical_swing", val
        ),
        optimistic_key="vertical_swing",
        supported_generations={GEN_CLASSIC},
    ),
    create_zone_select(
        key="horizontal_swing",
        value_fn=lambda c, zid: (
            c.optimistic.get_horizontal_swing(zid)
            or (
                getattr(
                    c.data.zone_states.get(str(zid)).setting,
                    "horizontal_swing",
                    None,
                )
                if c.data.zone_states.get(str(zid))
                and c.data.zone_states.get(str(zid)).setting
                else None
            )
        ),
        options_fn=lambda c, zid: (
            get_ac_capabilities(c.data.capabilities.get(zid)).get("horizontal_swings")
            if c.data.capabilities.get(zid)
            else []
        ),
        select_option_fn=lambda c, zid, val: c.async_set_ac_setting(
            zid, "horizontal_swing", val
        ),
        optimistic_key="horizontal_swing",
        supported_generations={GEN_CLASSIC},
    ),
    create_home_select(
        key="timetable_type_all_zones",
        value_fn=home_select_value,
        options=TIMETABLE_HOME_SELECT_OPTIONS,
        select_option_fn=lambda c, val: c.async_set_timetable_all_zones(val),
        icon="mdi:calendar-week",
        entity_category=EntityCategory.CONFIG,
        unique_id_suffix="timetable_type_all",
        supported_generations={GEN_CLASSIC},
        translation_key="timetable_type",
    ),
    create_home_button(
        key="refresh_all_timetables",
        press_fn=lambda c: c.async_refresh_all_timetables(),
        icon="mdi:calendar-refresh",
        entity_category=EntityCategory.CONFIG,
        supported_generations={GEN_CLASSIC},
    ),
    create_zone_select(
        key="timetable_type",
        value_fn=lambda c, zid: zone_select_value(c.data_manager.timetable_cache, zid),
        options_fn=lambda _c, _zid: TIMETABLE_SELECT_OPTIONS,
        select_option_fn=lambda c, zid, val: c.async_set_timetable(zid, val),
        icon="mdi:calendar-week",
        entity_category=EntityCategory.CONFIG,
        supported_zone_types=TIMETABLE_ZONE_TYPES,
        supported_generations={GEN_CLASSIC},
        unique_id_suffix="timetable_type",
        is_supported_fn=lambda _c, zid: zid != TADOX_VIRTUAL_HOT_WATER_ZONE_ID,
    ),
    create_zone_button(
        key="refresh_timetable",
        press_fn=lambda c, zid: c.async_refresh_timetable(zid),
        icon="mdi:calendar-refresh",
        entity_category=EntityCategory.CONFIG,
        supported_zone_types=TIMETABLE_ZONE_TYPES,
        supported_generations={GEN_CLASSIC},
        unique_id_suffix="refresh_timetable",
        is_supported_fn=lambda _c, zid: zid != TADOX_VIRTUAL_HOT_WATER_ZONE_ID,
    ),
    create_home_button(
        key="refresh_all_zone_plans",
        press_fn=lambda c: c.async_refresh_all_zone_plans(),
        icon="mdi:calendar-sync",
        supported_generations={GEN_CLASSIC, GEN_X},
    ),
    create_zone_button(
        key="refresh_zone_plan",
        press_fn=lambda c, zid: c.async_refresh_zone_plan(zid),
        icon="mdi:calendar-sync",
        supported_zone_types=TIMETABLE_ZONE_TYPES,
        supported_generations={GEN_CLASSIC, GEN_X},
        unique_id_suffix="refresh_zone_plan",
        is_supported_fn=zone_supports_schedule,
    ),
]
