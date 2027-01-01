"""Classic AC capabilities that tadoasync does not model.

tadoasync's Capabilities mode models have no single-toggle ``swing`` field, so
``from_dict`` drops that list. Tado rejects an overlay carrying a field the
mode does not declare, so the capability has to survive fetch and cache.
"""

from __future__ import annotations

from typing import Any

from tadoasync.models import Capabilities

from ...const import AC_MODES as AC_MODE_NAMES
from ..model_aliases import with_api_aliases

AC_MODES: tuple[str, ...] = tuple(mode.lower() for mode in AC_MODE_NAMES)


def _raw_mode(payload: dict[str, Any], mode: str) -> Any:
    return payload.get(mode.upper(), payload.get(mode))


def _raw_swing(raw_mode: Any) -> list[str] | None:
    swing = raw_mode.get("swing") if isinstance(raw_mode, dict) else None
    return swing if isinstance(swing, list) else None


def load_classic_capabilities(payload: dict[str, Any]) -> Capabilities:
    """Parse capabilities, keeping each mode's single-toggle swing list."""
    caps = Capabilities.from_dict(with_api_aliases(payload, Capabilities))
    for mode in AC_MODES:
        mode_caps = getattr(caps, mode)
        if mode_caps is not None:
            mode_caps.swing = _raw_swing(_raw_mode(payload, mode))
    return caps


def dump_classic_capabilities(caps: Capabilities) -> dict[str, Any]:
    """API-aliased payload; a mode without single-toggle swing stores null."""
    payload: dict[str, Any] = with_api_aliases(caps.to_dict(), Capabilities)
    for mode in AC_MODES:
        mode_payload = payload.get(mode.upper())
        if isinstance(mode_payload, dict):
            mode_payload["swing"] = getattr(getattr(caps, mode), "swing", None)
    return payload


def classic_cache_needs_refresh(payload: dict[str, Any]) -> bool:
    """True for a stored AC record written before swing was kept."""
    return any(
        isinstance(mode_payload := _raw_mode(payload, mode), dict)
        and "swing" not in mode_payload
        for mode in AC_MODES
    )
