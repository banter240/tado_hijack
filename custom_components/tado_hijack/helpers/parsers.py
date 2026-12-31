"""Parsing utilities for Tado Hijack."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from ..const import (
    POWER_OFF,
    RETRY_AFTER_DEFAULT_S,
    RETRY_AFTER_MAX_S,
    RETRY_AFTER_MIN_S,
    ZONE_MODE_BOOST,
    ZONE_MODE_MANUAL,
    ZONE_MODE_OFF,
    ZONE_MODE_SCHEDULE,
)
from ..models import RateLimit

if TYPE_CHECKING:
    from tadoasync.models import Capabilities


_QUOTA_REGEX = re.compile(r"q=(\d+)")
_REMAINING_REGEX = re.compile(r"r=(\d+)")


def parse_ratelimit_headers(headers: dict[str, Any]) -> RateLimit | None:
    """Extract RateLimit information from Tado API headers."""

    def extract(pattern: re.Pattern[str], value: str) -> int | None:
        match = pattern.search(value)
        return int(match[1]) if match else None

    policy = headers.get("RateLimit-Policy", "")
    rl = headers.get("RateLimit", "")

    limit = extract(_QUOTA_REGEX, policy)
    remaining = extract(_REMAINING_REGEX, rl)

    if limit is not None or remaining is not None:
        return RateLimit(limit=limit or 0, remaining=remaining or 0)

    return None


def sanitize_retry_after(value: float | None) -> int:
    """Clamp a Retry-After value to [RETRY_AFTER_MIN_S, RETRY_AFTER_MAX_S]."""
    if value is None or value <= 0:
        return RETRY_AFTER_DEFAULT_S
    return int(min(max(value, RETRY_AFTER_MIN_S), RETRY_AFTER_MAX_S))


def parse_retry_after(headers: dict[str, Any]) -> int:
    """Extract the Retry-After header; Tado sends delta-seconds, not HTTP dates."""
    raw = str(headers.get("Retry-After", "")).strip()
    try:
        return sanitize_retry_after(float(raw))
    except ValueError:
        return RETRY_AFTER_DEFAULT_S


def get_ac_capabilities(capabilities: Capabilities) -> dict[str, set[str]]:
    """Extract all available AC options across all supported modes."""
    fan_speeds: set[str] = set()
    v_swings: set[str] = set()
    h_swings: set[str] = set()
    swings: set[str] = set()

    for mode_attr in ("auto", "cool", "dry", "fan", "heat"):
        if ac_mode := getattr(capabilities, mode_attr, None):
            if fan_speeds_attr := getattr(ac_mode, "fan_speeds", None):
                fan_speeds.update(fan_speeds_attr)
            if fan_level_attr := getattr(ac_mode, "fan_level", None):
                fan_speeds.update(fan_level_attr)
            if vertical_swing_attr := getattr(ac_mode, "vertical_swing", None):
                v_swings.update(vertical_swing_attr)
            if horizontal_swing_attr := getattr(ac_mode, "horizontal_swing", None):
                h_swings.update(horizontal_swing_attr)
            # Single-toggle swing is its own field, not a vertical swing.
            if swing_attr := getattr(ac_mode, "swing", None):
                swings.update(swing_attr)

    return {
        "fan_speeds": fan_speeds,
        "vertical_swings": v_swings,
        "horizontal_swings": h_swings,
        "swings": swings,
    }


def resolve_zone_mode(overlay_active: bool, power: str, is_boost: bool) -> str:
    """Resolve zone operating mode from overlay state.

    Args:
        overlay_active: Whether a manual overlay is active.
        power: Zone power state ("ON" or "OFF").
        is_boost: Whether the zone is currently in boost mode.

    """
    if not overlay_active:
        return ZONE_MODE_SCHEDULE
    if power == POWER_OFF:
        return ZONE_MODE_OFF
    return ZONE_MODE_BOOST if is_boost else ZONE_MODE_MANUAL


def zone_setting_power_temp(state: Any) -> tuple[str, float | None] | None:
    """Power and target on a zone state. Tado X exposes the target as celsius too."""
    setting = getattr(state, "setting", None) if state is not None else None
    power = getattr(setting, "power", None) if setting is not None else None
    if not isinstance(power, str) or not power:
        return None
    temp_obj = getattr(setting, "temperature", None)
    raw = getattr(temp_obj, "celsius", None) if temp_obj is not None else None
    temperature = float(raw) if isinstance(raw, int | float) else None
    return power, temperature


def termination_kind(termination: Any) -> str | None:
    """Termination type of an overlay termination: mapping or model attribute."""
    if isinstance(termination, dict):
        return termination.get("typeSkillBasedApp") or termination.get("type")
    if termination is None:
        return None
    return getattr(termination, "type_skill_based_app", None) or getattr(
        termination, "type", None
    )


def parse_heating_power_pct(state: Any) -> float | None:
    """Heating power % from a zone state, None without a reading."""
    activity = getattr(state, "activity_data_points", None)
    power = getattr(activity, "heating_power", None)
    percentage = getattr(power, "percentage", None)
    return float(percentage) if isinstance(percentage, int | float) else None


def parse_schedule_temperature(state: Any) -> float | None:
    """Extract the target temperature from the active schedule in zone state.

    Returns None if the schedule is OFF or no temperature is defined.
    """
    if not state or not (setting := getattr(state, "setting", None)):
        return None

    # If schedule power is explicitly OFF, there is no target temperature
    if getattr(setting, "power", "ON") == "OFF":
        return None

    if temp := getattr(setting, "temperature", None):
        celsius = getattr(temp, "celsius", None)
        return float(celsius) if celsius is not None else None
    return None
