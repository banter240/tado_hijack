"""Linked resume holds must not fail silently (#235).

A per-zone resume on a linked (HomeKit/Matter) climate is delayed so the
local setpoint upload is not undone. That delay is invisible at INFO and
a hold that expires un-sent left the zone stuck on its overlay without
any log line. These tests pin the visibility contract.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

import custom_components.tado_hijack.helpers.linked_resume as lr
from custom_components.tado_hijack.const import DEFAULT_LINKED_RESUME_DELAY_S
from custom_components.tado_hijack.helpers.window_controller import WindowController


@pytest.fixture(autouse=True)
def _quiet(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="custom_components.tado_hijack")


def _coord(zone_id: int = 1, delay_s: int = 120) -> MagicMock:
    coord = MagicMock()
    coord.config_entry.data = {"linked_resume_delay_s": delay_s}
    coord.full_cloud_mode = False
    zone = SimpleNamespace(type="HEATING", devices=[])
    coord.zones_meta.get.return_value = zone
    coord.optimistic.get_zone_overlay.return_value = None
    coord.data.zone_states.get.return_value = None
    coord.api_manager.pending_keys = set()
    return coord


def _linked_coord(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Coordinator whose zone looks linked and has a schedule block."""
    coord = _coord()

    monkeypatch.setattr(lr, "local_heating_zone", lambda c, z: True)
    monkeypatch.setattr(lr, "linked_climate_ids", lambda c, z: ["climate.kitchen"])
    monkeypatch.setattr(
        lr,
        "cached_current_span",
        lambda cache, z, now: SimpleNamespace(power="ON", temperature=20.0),
    )
    monkeypatch.setattr(lr, "known_zone_power_temp", lambda c, z: None)
    monkeypatch.setattr(lr, "climate_power_temp", lambda state: None)
    coord.hass.states = {}

    sent: list[int] = []

    def _fake_execute(
        zone_id: int, operation_mode: Any = None, grace_period: Any = None
    ) -> None:
        sent.append(zone_id)

    coord._execute_resume_command = _fake_execute
    object.__setattr__(coord, "_test_sent", sent)
    return coord


def _with_timer(coord: MagicMock, monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Capture async_call_later delays; return the stored fire callbacks."""
    armed: list[float] = []

    def _fake_call_later(hass: Any, delay: float, action: Any) -> Any:
        armed.append(delay)

        async def _fire(_now: object) -> None:
            await action(1)

        return lambda: None

    monkeypatch.setattr(lr, "async_call_later", _fake_call_later)
    object.__setattr__(coord, "_test_armed", armed)
    return armed


def test_hold_is_logged_at_info(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The delayed resume must be visible in a default-level log (#235)."""
    coord = _linked_coord(monkeypatch)
    _with_timer(coord, monkeypatch)
    tracker = lr.LinkedResume(coord)

    with caplog.at_level(logging.INFO, logger="custom_components.tado_hijack"):
        held = tracker.hold(1)

    assert held is True
    assert "Delaying cloud resume for zone 1" in caplog.text
    assert str(DEFAULT_LINKED_RESUME_DELAY_S) in caplog.text


def test_window_off_cancels_only_its_own_linked_resume(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A previous close handed its resume to LinkedResume before the re-open."""
    coord = _linked_coord(monkeypatch)
    _with_timer(coord, monkeypatch)
    tracker = lr.LinkedResume(coord)
    coord.linked_resume = tracker
    windows = WindowController(coord)
    monkeypatch.setattr(windows, "_local_entity_ids", lambda z: ["climate.kitchen"])
    monkeypatch.setattr(windows, "_schedule_persist", lambda: None)

    # The old timer can come due while the local off is in progress.
    off = AsyncMock(side_effect=tracker._on_due)
    monkeypatch.setattr(windows, "_async_local_off", off)

    async def _run() -> None:
        assert tracker.hold(1)
        assert tracker.hold(2)
        await windows._async_handle_open(1, startup=False)
        await tracker._on_due(2)

    asyncio.run(_run())
    off.assert_awaited_once_with(1)
    assert object.__getattribute__(coord, "_test_sent") == [2]


def test_expired_hold_without_send_warns(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A hold that expires before sending warns instead of passing silently."""
    coord = _linked_coord(monkeypatch)
    tracker = lr.LinkedResume(coord)
    assert tracker.hold(1) is True
    hold = tracker._holds[1]

    # Time passes beyond the whole wait window without any send.
    monkeypatch.setattr(lr.time, "monotonic", lambda: hold.until + 1.0)

    state = SimpleNamespace(
        overlay_active=True,
        setting=SimpleNamespace(power="ON", temperature=SimpleNamespace(celsius=20.0)),
    )
    with caplog.at_level(logging.WARNING, logger="custom_components.tado_hijack"):
        tracker.note_zone_poll({"1": state})

    assert "expired" in caplog.text
    assert "resume was sent" in caplog.text
    assert 1 not in tracker._holds


def test_expired_hold_after_send_does_not_warn(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The normal flow (sent, then expiry) stays quiet."""
    coord = _linked_coord(monkeypatch)
    tracker = lr.LinkedResume(coord)
    assert tracker.hold(1) is True
    hold = tracker._holds[1]

    # First poll sees the expected manual overlay -> the resume fires.
    state = SimpleNamespace(
        overlay_active=True,
        setting=SimpleNamespace(power="ON", temperature=SimpleNamespace(celsius=20.0)),
    )
    monkeypatch.setattr(lr.time, "monotonic", lambda: hold.until - 1.0)
    tracker.note_zone_poll({"1": state})
    assert object.__getattribute__(coord, "_test_sent") == [1]

    monkeypatch.setattr(lr.time, "monotonic", lambda: hold.until + 1.0)
    with caplog.at_level(logging.WARNING, logger="custom_components.tado_hijack"):
        tracker.note_zone_poll({"1": state})

    assert "expired" not in caplog.text
