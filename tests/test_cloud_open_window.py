"""Classic cloud open-window detection rescue and hold timeout (#230)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.tado_hijack.const import (
    CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
    GEN_CLASSIC,
    GEN_X,
)
from custom_components.tado_hijack.helpers.cloud_open_window import (
    CloudOpenWindowTracker,
)


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _tracker(timeout_min: int = 15) -> tuple[CloudOpenWindowTracker, _Clock, MagicMock]:
    coord = MagicMock()
    coord.generation = GEN_CLASSIC
    timeout_key = CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN
    coord.config_entry.data = {timeout_key: timeout_min}
    coord.storage.async_get = AsyncMock(return_value={})
    clock = _Clock()

    def _sched(delay_s: float, fired: Callable[[object], None]) -> Callable[[], None]:
        fired_cbs.append(fired)
        return lambda: None

    fired_cbs: list[Callable[[object], None]] = []
    tracker = CloudOpenWindowTracker(coord, clock=clock, scheduler=_sched)
    object.__setattr__(tracker, "_test_fired", fired_cbs)
    return tracker, clock, coord


def _fired_cbs(tracker: CloudOpenWindowTracker) -> list[Callable[[object], None]]:
    """Timer callbacks recorded by the fake scheduler."""
    return list(object.__getattribute__(tracker, "_test_fired"))


def _state(detected: bool, session: bool = False) -> Any:
    return SimpleNamespace(
        open_window_detected=detected,
        open_window_attr=SimpleNamespace() if session else None,
    )


def test_poll_starts_hold_for_detection_only() -> None:
    tracker, _, _ = _tracker()
    tracker.note_zone_poll({"1": _state(detected=True)})
    assert tracker.is_open(1, _state(detected=True))


def test_hold_expires_and_suppresses_stale_flag() -> None:
    tracker, clock, _ = _tracker()
    tracker.note_zone_poll({"1": _state(detected=True)})
    clock.now += 16 * 60
    _fired_cbs(tracker)[0](None)
    # Cloud still says true, but the hold stays suppressed.
    assert not tracker.is_open(1, _state(detected=True))


def test_suppression_ends_when_cloud_flips_false() -> None:
    tracker, clock, _ = _tracker()
    tracker.note_zone_poll({"1": _state(detected=True)})
    clock.now += 16 * 60
    _fired_cbs(tracker)[0](None)
    tracker.note_zone_poll({"1": _state(detected=False)})
    assert not tracker.is_open(1, _state(detected=False))
    # Re-arm: a later detection starts a fresh hold.
    tracker.note_zone_poll({"1": _state(detected=True)})
    assert tracker.is_open(1, _state(detected=True))


def test_session_overrides_hold() -> None:
    tracker, _, _ = _tracker()
    tracker.note_zone_poll({"1": _state(detected=True)})
    assert tracker.is_open(1, _state(detected=True, session=True))
    tracker.note_zone_poll({"1": _state(detected=False, session=True)})
    assert tracker.is_open(1, _state(detected=False, session=True))


def test_zero_timeout_mirrors_raw_flag() -> None:
    tracker, _, _ = _tracker(timeout_min=0)
    tracker.note_zone_poll({"1": _state(detected=True)})
    assert not tracker._holds
    assert tracker.is_open(1, _state(detected=True))
    assert not tracker.is_open(2, _state(detected=False))


def test_x_generation_untouched() -> None:
    tracker, _, coord = _tracker()
    coord.generation = GEN_X
    tracker.note_zone_poll({"1": _state(detected=True)})
    assert not tracker._holds
    assert tracker.is_open(1, _state(detected=True))  # raw X mirror


def test_shutdown_blocks_sensor_but_poll_ignores() -> None:
    tracker, _, _ = _tracker()
    tracker.note_zone_poll({"1": _state(detected=True)})
    tracker.shutdown()
    assert not tracker.is_open(1, _state(detected=True))
    tracker.note_zone_poll({"2": _state(detected=True)})
    assert 2 not in tracker._holds


def test_restore_caps_future_deadlines() -> None:
    tracker, clock, coord = _tracker()
    future = tracker._wall_offset + clock.now + 10_000
    coord.storage.async_get.return_value = {"1": future}
    asyncio.run(tracker.async_restore())
    # Skewed start stamps never land in the future.
    assert tracker._holds[1] == pytest.approx(tracker._wall_offset + clock.now)
    assert tracker._timers


def test_restore_reconciles_expired_holds() -> None:
    tracker, clock, coord = _tracker()
    stale = tracker._wall_offset + clock.now - 20 * 60
    coord.storage.async_get.return_value = {"1": stale}
    asyncio.run(tracker.async_restore())
    # Expired and no observation since the restart: suppressed until poll.
    assert tracker._holds.get(1) is None
    assert not tracker.is_open(1, _state(detected=True))


def test_set_timeout_reconciles_running_holds() -> None:
    tracker, clock, coord = _tracker()
    tracker.note_zone_poll({"1": _state(detected=True)})
    asyncio.run(tracker.async_set_timeout_minutes(1))
    assert coord.config_entry.data
    clock.now += 61
    _fired_cbs(tracker)[-1](None)
    assert tracker._holds.get(1) is None


def test_disabled_timeout_clears_holds() -> None:
    tracker, _, _ = _tracker()
    tracker.note_zone_poll({"1": _state(detected=True)})
    asyncio.run(tracker.async_set_timeout_minutes(0))
    assert not tracker._holds
    assert not tracker._timers
