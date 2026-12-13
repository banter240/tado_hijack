"""Parsing utilities for Tado X (Hops API) zone state."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..parsers import resolve_zone_mode

if TYPE_CHECKING:
    from ...lib.tadox_models import TadoXDevice, TadoXZoneState


def parse_heating_power(state: TadoXZoneState | None) -> float:
    """Extract heating power percentage from Tado X zone state."""
    if not state or not state.heating_power:
        return 0.0
    return float(state.heating_power.percentage)


def parse_temperature_offset(device: TadoXDevice | None) -> float | None:
    """Extract temperature offset from Tado X device metadata."""
    if not device or device.temperature_offset is None:
        return None
    return float(device.temperature_offset)


def parse_zone_mode(state: TadoXZoneState | None) -> str | None:
    """Return the current operating mode of a Tado X zone."""
    if not state:
        return None
    return resolve_zone_mode(
        overlay_active=state.overlay_active,
        power=state.setting.power,
        is_boost=state.boost_mode is not None,
    )
