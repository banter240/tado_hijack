"""Preserve Classic AC capabilities that tadoasync does not model."""

from __future__ import annotations

from typing import Any

from tadoasync.models import Capabilities

from .model_aliases import with_api_aliases

_AC_MODES = ("auto", "cool", "dry", "fan", "heat")


def _mode_payload(payload: dict[str, Any], mode: str) -> Any:
    return payload.get(mode.upper(), payload.get(mode))


def load_classic_capabilities(payload: dict[str, Any]) -> Capabilities:
    """Parse API or stored capabilities, including mode-specific swing."""
    caps = Capabilities.from_dict(with_api_aliases(payload, Capabilities))
    for mode in _AC_MODES:
        if (mode_caps := getattr(caps, mode)) is not None:
            raw_mode = _mode_payload(payload, mode)
            swing = raw_mode.get("swing") if isinstance(raw_mode, dict) else None
            mode_caps.swing = swing if isinstance(swing, list) else None
    return caps


def dump_classic_capabilities(caps: Capabilities) -> dict[str, Any]:
    """Store an explicit null for modes without single-axis swing."""
    payload: dict[str, Any] = with_api_aliases(caps.to_dict(), Capabilities)
    for mode in _AC_MODES:
        if (mode_caps := payload.get(mode.upper())) is not None:
            mode_caps["swing"] = getattr(getattr(caps, mode), "swing", None)
    return payload


def needs_swing_capabilities_refresh(payload: dict[str, Any]) -> bool:
    """Detect older cached AC modes whose raw swing capability was dropped."""
    return any(
        isinstance(raw_mode := _mode_payload(payload, mode), dict)
        and "swing" not in raw_mode
        for mode in _AC_MODES
    )
