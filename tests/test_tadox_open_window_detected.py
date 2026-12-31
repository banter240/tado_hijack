"""Tado X openWindow detection with activated=False and a future expiry (#232).

The hops rooms poll reports openWindow with activated=False while a
detection is projected to end in the future (projectedExpiry ISO stamp,
expiryInSeconds Unix epoch). The sensor must stay on until that expiry.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.tado_hijack.lib.tadox_models import TadoXZoneState


def _room(open_window: Any) -> TadoXZoneState:
    return TadoXZoneState.model_validate(
        {
            "id": 5,
            "name": "Room",
            "setting": {"power": "ON"},
            "openWindow": open_window,
        }
    )


def test_activated_is_open() -> None:
    assert _room({"activated": True}).open_window_detected is True


def test_future_projected_expiry_is_open() -> None:
    future = (datetime.now(UTC) + timedelta(minutes=14)).isoformat()
    room = _room({"activated": False, "projectedExpiry": future})
    assert room.open_window_detected is True


def test_past_projected_expiry_is_closed() -> None:
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    room = _room({"activated": False, "projectedExpiry": past})
    assert room.open_window_detected is False


def test_future_epoch_expiry_is_open() -> None:
    future = (datetime.now(UTC) + timedelta(minutes=14)).timestamp()
    room = _room({"activated": False, "expiryInSeconds": int(future)})
    assert room.open_window_detected is True


def test_past_epoch_expiry_is_closed() -> None:
    past = (datetime.now(UTC) - timedelta(minutes=1)).timestamp()
    room = _room({"activated": False, "expiryInSeconds": int(past)})
    assert room.open_window_detected is False


def test_object_form_future_expiry_is_open() -> None:
    future = (datetime.now(UTC) + timedelta(minutes=14)).isoformat()
    room = _room(SimpleNamespace(activated=False, projectedExpiry=future))
    assert room.open_window_detected is True


def test_missing_or_unparsable_expiry_is_closed() -> None:
    assert _room({"activated": False}).open_window_detected is False
    assert (
        _room({"activated": False, "projectedExpiry": "junk"}).open_window_detected
        is False
    )


@pytest.mark.parametrize("open_window", [None, {"activated": False}])
def test_no_detection_closed(open_window: dict[str, Any] | None) -> None:
    assert _room(open_window).open_window_detected is False
