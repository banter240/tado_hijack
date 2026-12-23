"""Raw openWindow logging on the Tado X room poll (#232).

The Classic path logs the raw openWindowDetected/openWindow pair in
TadoHijackClient.get_zone_states(). Tado X must offer the same evidence
on the rooms poll, including a missing field, so a reporter can tell a
cloud that never sets the flag from a code path that drops it.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from unittest.mock import AsyncMock

import pytest

from custom_components.tado_hijack.helpers.tadox.mapper import TadoXMapper
from custom_components.tado_hijack.lib.tadox_models import TadoXZoneState


def _mapper(states: list[TadoXZoneState]) -> TadoXMapper:
    mapper = object.__new__(TadoXMapper)
    mapper._hot_water_available = False
    bridge = AsyncMock()
    bridge.async_get_room_states.return_value = states
    mapper.bridge = bridge
    return mapper


def _room(room_id: int, open_window: Any) -> TadoXZoneState:
    payload: dict[str, Any] = {
        "id": room_id,
        "name": "Room",
        "setting": {"power": "ON"},
        "openWindow": open_window,
    }
    return TadoXZoneState.model_validate(payload)


@pytest.fixture(autouse=True)
def _quiet(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="custom_components.tado_hijack")


def test_activated_flag_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    mapper = _mapper(
        [_room(1, {"activated": True, "expiryInSeconds": 180}), _room(2, None)]
    )

    asyncio.run(mapper.async_fetch_zones())

    lines = [r.getMessage() for r in caplog.records if "Raw rooms" in r.getMessage()]
    assert any("room 1" in line and "True" in line for line in lines)
    assert any("room 2" in line and "None" in line for line in lines)


def test_missing_field_is_logged_as_none(caplog: pytest.LogCaptureFixture) -> None:
    state = TadoXZoneState.model_validate(
        {"id": 3, "name": "Room", "setting": {"power": "ON"}}
    )
    mapper = _mapper([state])

    asyncio.run(mapper.async_fetch_zones())

    assert "Raw rooms openWindow for room 3: None (activated: False)" in caplog.text


def test_debug_off_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="custom_components.tado_hijack")
    mapper = _mapper([_room(1, {"activated": True})])

    asyncio.run(mapper.async_fetch_zones())

    assert "Raw rooms" not in caplog.text
