"""Coordinator polling-interval behaviour: transient-error backoff,
throttle vs. 0-polling window priority, and the zero-window predicate.

Stub tests: the coordinator is built via __new__ with only the
quota/polling fields populated.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, cast

from homeassistant.util import dt as dt_util

from custom_components.tado_hijack.const import (
    THROTTLE_RECOVERY_INTERVAL_S,
    TRANSIENT_BACKOFF_MAX_FACTOR,
    TRANSIENT_BACKOFF_START_S,
)
from custom_components.tado_hijack.coordinator import TadoDataUpdateCoordinator
from custom_components.tado_hijack.helpers.reset_window_tracker import ResetWindow

_ZERO_CONF: dict[str, Any] = {
    "start_h": 22,
    "start_m": 0,
    "end_h": 6,
    "end_m": 0,
    "interval": 0,
}


class _FakeRateLimit:
    def __init__(self, throttled: bool = False) -> None:
        self.is_throttled = throttled
        self.limit = 1000
        self.remaining = 500


class _FakeResetTracker:
    def __init__(self) -> None:
        self.next_reset = dt_util.now() + timedelta(hours=8)

    def get_next_reset_time(self) -> datetime:
        return self.next_reset

    def get_expected_window(self) -> ResetWindow:
        return ResetWindow(hour=11, minute=30, confidence="default")


def _make_coordinator(
    *,
    reduced: bool = False,
    throttled: bool = False,
) -> TadoDataUpdateCoordinator:
    """Build a bare coordinator instance; only quota/poll fields populated."""
    coord = TadoDataUpdateCoordinator.__new__(TadoDataUpdateCoordinator)
    coord = cast(Any, coord)
    coord.is_reduced_polling_logic_enabled = reduced
    coord._consecutive_transient_errors = 0
    coord.rate_limit = _FakeRateLimit(throttled)
    coord.reset_tracker = _FakeResetTracker()
    coord._base_scan_interval = 1800
    coord._auto_api_quota_percent = 80
    coord._disable_polling_when_throttled = False
    coord.config_entry = None

    captured: list[timedelta | None] = []

    def _capture(interval: timedelta | None) -> None:
        captured.append(interval)

    coord._set_update_interval = _capture
    return cast(TadoDataUpdateCoordinator, coord)


def _captured(coord: TadoDataUpdateCoordinator) -> list[timedelta | None]:
    """Intervals recorded by the _set_update_interval stub."""
    fn: Callable[..., Any] | None = coord.__dict__.get("_set_update_interval")
    assert fn is not None
    closure = fn.__closure__
    assert closure is not None
    intervals: list[timedelta | None] = closure[0].cell_contents
    return intervals


class TestTransientErrorBackoff:
    def test_first_error_sets_base_backoff(self) -> None:
        coord = _make_coordinator()
        coord._back_off_after_transient_error()
        assert _captured(coord)[-1] == timedelta(seconds=TRANSIENT_BACKOFF_START_S)
        assert coord._consecutive_transient_errors == 1

    def test_backoff_doubles_and_caps(self) -> None:
        coord = _make_coordinator()
        coord._consecutive_transient_errors = 3
        coord._back_off_after_transient_error()
        expected = timedelta(
            seconds=TRANSIENT_BACKOFF_START_S * min(TRANSIENT_BACKOFF_MAX_FACTOR, 2**3)
        )
        assert _captured(coord)[-1] == expected

    def test_backoff_capped_at_max_factor(self) -> None:
        coord = _make_coordinator()
        coord._consecutive_transient_errors = 50
        coord._back_off_after_transient_error()
        expected = timedelta(
            seconds=TRANSIENT_BACKOFF_START_S * TRANSIENT_BACKOFF_MAX_FACTOR
        )
        assert _captured(coord)[-1] == expected

    def test_reset_clears_counter(self) -> None:
        coord = _make_coordinator()
        coord._consecutive_transient_errors = 4
        coord._reset_transient_error_backoff()
        assert coord._consecutive_transient_errors == 0


class TestZeroWindowPriority:
    def test_throttled_inside_zero_window_sleeps_to_window_end(self) -> None:
        coord = _make_coordinator(reduced=True, throttled=True)
        coord._active_zero_window_conf = (  # type: ignore[method-assign]
            lambda: _ZERO_CONF
        )

        def fake_sleep(conf: dict[str, Any] | None) -> int:
            return 4321

        coord._zero_window_sleep_seconds = fake_sleep  # type: ignore[method-assign]
        assert coord._calculate_auto_quota_interval() == 4321

    def test_throttled_outside_zero_window_uses_recovery(self) -> None:
        coord = _make_coordinator(reduced=True, throttled=True)
        coord._active_zero_window_conf = (  # type: ignore[method-assign]
            lambda: None
        )
        assert coord._calculate_auto_quota_interval() == THROTTLE_RECOVERY_INTERVAL_S


class TestActiveZeroWindowConf:
    def test_none_when_reduced_disabled(self) -> None:
        coord = _make_coordinator(reduced=False)
        coord._get_reduced_window_config = (  # type: ignore[method-assign]
            lambda: _ZERO_CONF
        )
        coord._is_in_reduced_window = (  # type: ignore[method-assign]
            lambda dt, conf: True
        )
        assert coord._active_zero_window_conf() is None

    def test_none_when_interval_nonzero(self) -> None:
        coord = _make_coordinator(reduced=True)
        conf = {**_ZERO_CONF, "interval": 3600}
        coord._get_reduced_window_config = (  # type: ignore[method-assign]
            lambda: conf
        )
        coord._is_in_reduced_window = (  # type: ignore[method-assign]
            lambda dt, conf: True
        )
        assert coord._active_zero_window_conf() is None

    def test_conf_when_active(self) -> None:
        coord = _make_coordinator(reduced=True)
        coord._get_reduced_window_config = (  # type: ignore[method-assign]
            lambda: _ZERO_CONF
        )
        coord._is_in_reduced_window = (  # type: ignore[method-assign]
            lambda dt, conf: True
        )
        assert coord._active_zero_window_conf() is _ZERO_CONF
