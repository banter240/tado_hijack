"""Shared AC overlay field resolution (requested value -> optimistic -> state -> caps)."""

from __future__ import annotations

from typing import Any

FAN_LEVEL_ALIASES: frozenset[str] = frozenset({"fan_speed"})
# The vertical swing select also drives single-toggle swing on AC models that
# only expose the legacy swing list.
_SWING_ALIASES: frozenset[str] = frozenset({"vertical_swing"})
_ATTR_ALIASES: dict[str, frozenset[str]] = {
    "fan_level": FAN_LEVEL_ALIASES,
    "swing": _SWING_ALIASES,
}

# (state attribute, overlay setting key) for every swing field Tado accepts.
AC_SWING_FIELDS: tuple[tuple[str, str], ...] = (
    ("vertical_swing", "verticalSwing"),
    ("horizontal_swing", "horizontalSwing"),
    ("swing", "swing"),
)


def resolve_ac_attr(
    optimistic: Any,
    zone_id: int,
    setting: Any,
    attr_name: str,
    *,
    requested_key: str | None = None,
    requested_value: Any = None,
    aliases: frozenset[str] | None = None,
) -> Any:
    """Return the value to send for one AC setting attribute.

    Prefer the value from the current user action, then optimistic state, then
    the last confirmed setting. ``aliases`` treats extra keys as the same
    attribute for all three lookups (fan_speed also drives fan_level).
    """
    extra = aliases if aliases is not None else _ATTR_ALIASES.get(attr_name)
    keys = (attr_name, *sorted(extra)) if extra else (attr_name,)
    if requested_key is not None and requested_key in keys:
        return requested_value
    if optimistic is not None:
        for key in keys:
            current = optimistic.get_optimistic("zone", zone_id, key)
            if current is not None:
                return current
    if setting is not None:
        for key in keys:
            if (value := getattr(setting, key, None)) is not None:
                return value
    return None


def pick_cap_value(
    current: Any,
    cap_values: Any,
    *,
    prefer_off: bool = False,
) -> str:
    """Uppercase ``current`` when it is in ``cap_values``, else a safe default."""
    val = str(current).upper() if current else None
    if val is not None and val in cap_values:
        return val
    if prefer_off and "OFF" in cap_values:
        return "OFF"
    return str(cap_values[0]).upper()


def ac_mode_capabilities(capabilities: Any, mode: str | None) -> Any:
    """Capabilities section for one AC mode (``"fan_only"`` maps to ``fan``)."""
    if capabilities is None or not mode:
        return None
    key = mode.lower()
    return getattr(capabilities, "fan" if key == "fan_only" else key, None)


def swing_capabilities(mode_caps: Any) -> dict[str, list[str]]:
    """Swing fields a mode declares: axes win over single-toggle swing."""
    axes = {
        attr: values
        for attr in ("vertical_swing", "horizontal_swing")
        if (values := getattr(mode_caps, attr, None))
    }
    if axes:
        return axes
    if swing := getattr(mode_caps, "swing", None):
        return {"swing": swing}
    return {}


def build_swing_fields(
    mode_caps: Any,
    *,
    optimistic: Any,
    zone_id: int,
    setting: Any,
    requested_key: str | None = None,
    requested_value: Any = None,
    last_swing: str | None = None,
) -> dict[str, str]:
    """Swing fields allowed by the mode's capabilities, for every AC path."""
    fields: dict[str, str] = {}
    caps = swing_capabilities(mode_caps)
    for attr, api_key in AC_SWING_FIELDS:
        if not (values := caps.get(attr)):
            continue
        current = resolve_ac_attr(
            optimistic,
            zone_id,
            setting,
            attr,
            requested_key=requested_key,
            requested_value=requested_value,
        )
        if current is None and attr == "swing":
            current = last_swing
        fields[api_key] = pick_cap_value(current, values, prefer_off=True)
    return fields


def apply_capped_attr(
    fields: dict[str, str],
    api_key: str,
    current: Any,
    cap_values: Any | None,
    *,
    prefer_off: bool = False,
    include_without_caps: bool = False,
) -> None:
    """Write ``api_key`` into ``fields`` from caps, or raw current if allowed."""
    if cap_values:
        fields[api_key] = pick_cap_value(current, cap_values, prefer_off=prefer_off)
    elif include_without_caps and current:
        fields[api_key] = str(current).upper()
