"""Parsing utilities for Tado v3 (Classic) zone state."""

from __future__ import annotations

from typing import Any

from ...const import BOOST_MODE_TEMP, TEMP_TOLERANCE
from ..parsers import resolve_zone_mode


def parse_heating_power(state: Any, zone_type: str | None = None) -> float:
    """Extract heating power percentage from v3 zone state.

    Hot Water Power: ON -> 100%, OFF -> 0% (Dev.2 Logic)
    Regular Heating: Percentage from activityDataPoints
    """
    if not state:
        return 0.0

    # Handle Hot Water (Dev.2 Logic)
    if zone_type == "HOT_WATER":
        if setting := getattr(state, "setting", None):
            return 100.0 if getattr(setting, "power", "OFF") == "ON" else 0.0
        return 0.0

    # Regular Heating Power (%)
    if not getattr(state, "activity_data_points", None):
        return 0.0

    if (
        hasattr(state.activity_data_points, "heating_power")
        and state.activity_data_points.heating_power
    ):
        return float(state.activity_data_points.heating_power.percentage)

    return 0.0


def get_overlay_type(state: Any) -> str | None:
    """Extract overlay type from v3 zone state setting (e.g. 'HEATING')."""
    setting = getattr(state, "setting", None)
    return getattr(setting, "type", None) if setting else None


def resolve_ac_mode(opt_mode: str | None, state: Any) -> str:
    """Resolve AC mode for v3 Classic (mode exists in state.setting).

    Returns a physical AC mode (COOL, HEAT, DRY, FAN) — never AUTO.
    """
    setting = getattr(state, "setting", None)
    state_mode = getattr(setting, "mode", None) if setting else None

    current_mode = opt_mode or state_mode
    if current_mode == "AUTO":
        current_mode = state_mode or "COOL"
    return current_mode or "COOL"


def parse_temperature_offset(offset: Any) -> float | None:
    """Extract temperature offset from v3 offset cache entry."""
    if offset is None or isinstance(offset, bool):
        return None
    if isinstance(offset, int | float):
        return float(offset)
    celsius = getattr(offset, "celsius", None)
    return float(celsius) if celsius is not None else None


def parse_zone_mode(state: Any) -> str | None:
    """Return the current operating mode of a v3 zone."""
    if not state:
        return None
    setting = getattr(state, "setting", None)
    power = getattr(setting, "power", "OFF") if setting else "OFF"
    temp_obj = getattr(setting, "temperature", None) if setting else None
    celsius = getattr(temp_obj, "celsius", None) if temp_obj else None
    is_boost = celsius is not None and abs(celsius - BOOST_MODE_TEMP) <= TEMP_TOLERANCE
    return resolve_zone_mode(
        overlay_active=getattr(state, "overlay_active", False),
        power=power,
        is_boost=is_boost,
    )
