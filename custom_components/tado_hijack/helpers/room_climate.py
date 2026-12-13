"""Room climate inputs and derivations for the diagnostic sensors.

Everything here reads room/outdoor conditions from one coordinator and
turns them into sensor values (dew point, absolute humidity, mold risk,
ventilation advice). The pure physics formulas live in
helpers/climate_physics.py; this module is the generation-agnostic
glue between coordinator state and those formulas.
"""

from __future__ import annotations

from typing import Any

from ..const import (
    CONF_OUTDOOR_HUMIDITY_ENTITY,
    CONF_OUTDOOR_TEMP_ENTITY,
    CONF_OUTDOOR_WEATHER_ENTITY,
    CONF_VENTILATION_AH_THRESHOLD,
    CONF_ZONE_HUMIDITY_ENTITIES,
    CONF_ZONE_TEMP_ENTITIES,
    DEFAULT_VENTILATION_AH_THRESHOLD,
)
from .climate_physics import (
    compute_absolute_humidity,
    compute_dew_point,
    compute_mold_risk_level,
    compute_ventilation_beneficial,
)
from .zone_utils import cloud_reading_is_live

__all__ = [
    "get_abs_humidity",
    "get_dew_point",
    "get_mold_risk",
    "get_outdoor_abs_humidity",
    "get_outdoor_conditions",
    "get_room_rh",
    "get_room_temp_celsius",
    "get_zone_sensor_data",
    "has_outdoor_source",
    "ventilation_recommended",
]


def get_zone_sensor_data(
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


def get_room_temp_celsius(c: Any, zid: int) -> float | None:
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


def get_room_rh(c: Any, zid: int) -> float | None:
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


def get_dew_point(c: Any, zid: int) -> float | None:
    """Compute dew point (°C) from room temp and humidity. Returns None if data missing."""
    temp = get_room_temp_celsius(c, zid)
    rh = get_room_rh(c, zid)
    if temp is None or rh is None or rh <= 0:
        return None
    return round(compute_dew_point(temp, rh), 1)


def get_abs_humidity(c: Any, zid: int) -> float | None:
    """Compute absolute humidity (g/m³). Returns None if data missing."""
    temp = get_room_temp_celsius(c, zid)
    rh = get_room_rh(c, zid)
    if temp is None or rh is None or rh <= 0:
        return None
    return round(compute_absolute_humidity(temp, rh), 1)


def has_outdoor_source(c: Any) -> bool:
    """Return True if any outdoor data source is configured."""
    data = c.config_entry.data
    return bool(
        data.get(CONF_OUTDOOR_WEATHER_ENTITY)
        or (
            data.get(CONF_OUTDOOR_TEMP_ENTITY)
            and data.get(CONF_OUTDOOR_HUMIDITY_ENTITY)
        )
    )


def get_outdoor_conditions(c: Any) -> tuple[float, float] | None:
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
            except ValueError, TypeError:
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


def get_outdoor_abs_humidity(c: Any) -> float | None:
    """Compute outdoor absolute humidity (g/m³) from the outdoor source."""
    conditions = get_outdoor_conditions(c)
    if conditions is None:
        return None
    outdoor_temp, outdoor_rh = conditions
    return round(compute_absolute_humidity(outdoor_temp, outdoor_rh), 1)


def get_mold_risk(c: Any, zid: int) -> str | None:
    """Compute mold risk level string. Returns None if data missing."""
    temp = get_room_temp_celsius(c, zid)
    rh = get_room_rh(c, zid)
    if temp is None or rh is None:
        return None
    return compute_mold_risk_level(temp, rh)


def ventilation_recommended(c: Any, zid: int) -> bool | None:
    """Return True if ventilating meaningfully reduces indoor moisture load.

    Reads outdoor T + RH from the configured outdoor source (sensor pair
    preferred, weather entity as fallback).
    Generation-agnostic: uses get_room_temp_celsius / get_room_rh for indoor data.
    """
    conditions = get_outdoor_conditions(c)
    if conditions is None:
        return None
    outdoor_temp, outdoor_rh = conditions
    threshold = float(
        c.config_entry.data.get(
            CONF_VENTILATION_AH_THRESHOLD, DEFAULT_VENTILATION_AH_THRESHOLD
        )
    )
    indoor_temp = get_room_temp_celsius(c, zid)
    indoor_rh = get_room_rh(c, zid)
    if indoor_temp is None or indoor_rh is None or indoor_rh <= 0:
        return None
    indoor_ah = compute_absolute_humidity(indoor_temp, indoor_rh)
    outdoor_ah = compute_absolute_humidity(outdoor_temp, outdoor_rh)
    return compute_ventilation_beneficial(indoor_ah, outdoor_ah, threshold)
