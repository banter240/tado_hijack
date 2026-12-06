"""Tests for Classic v3 openWindowDetected rescue and cloud_open_window sensor."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import orjson
import pytest
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import frame
from homeassistant.helpers.event import async_track_state_change_event
from tadoasync import Tado
from tadoasync.models import OpenWindow, ZoneState

from custom_components.tado_hijack.config_flow import TadoHijackOptionsFlowHandler
from custom_components.tado_hijack.const import (
    CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
    CONF_GENERATION,
    GEN_CLASSIC,
    GEN_X,
)
from custom_components.tado_hijack.definitions import (
    ENTITY_DEFINITIONS,
    _is_cloud_open_window,
)
from custom_components.tado_hijack.helpers.client import TadoHijackClient
from custom_components.tado_hijack.helpers.cloud_open_window import (
    CloudOpenWindowTracker,
)
from custom_components.tado_hijack.lib.patches import patch_zone_state_deserialization
from custom_components.tado_hijack.lib.tadox_models import TadoXZoneState


def _zone_payload(
    *,
    open_window: dict[str, Any] | None = None,
    open_window_detected: bool | dict[str, Any] | None = None,
    include_open_window_detected: bool = True,
    boiler_flow_celsius: float | None = None,
) -> dict[str, Any]:
    """Build a minimal Classic v3 zoneStates entry."""
    activity: dict[str, Any] = {
        "heatingPower": {
            "type": "PERCENTAGE",
            "percentage": 0.0,
            "timestamp": "2026-12-02T21:15:00.000Z",
        }
    }
    if boiler_flow_celsius is not None:
        activity["boilerFlowTemperature"] = {"celsius": boiler_flow_celsius}

    payload: dict[str, Any] = {
        "tadoMode": "HOME",
        "geolocationOverride": False,
        "geolocationOverrideDisableTime": None,
        "preparation": None,
        "setting": {
            "type": "HEATING",
            "power": "ON",
            "temperature": {"celsius": 20.5, "fahrenheit": 68.9},
        },
        "overlayType": "MANUAL",
        "overlay": None,
        "terminationCondition": None,
        "openWindow": open_window,
        "nextScheduleChange": None,
        "nextTimeBlock": {"start": "2026-12-02T22:00:00.000Z"},
        "link": {"state": "ONLINE"},
        "activityDataPoints": activity,
        "sensorDataPoints": {
            "insideTemperature": {
                "celsius": 19.8,
                "fahrenheit": 67.64,
                "timestamp": "2026-12-02T21:15:00.000Z",
                "type": "TEMPERATURE",
                "precision": {"celsius": 0.1, "fahrenheit": 0.1},
            },
            "humidity": {
                "type": "PERCENTAGE",
                "percentage": 68.0,
                "timestamp": "2026-12-02T21:15:00.000Z",
            },
        },
    }
    if include_open_window_detected:
        payload["openWindowDetected"] = open_window_detected
    return payload


def _cloud_open_window_value_fn() -> Callable[[Any, int], bool]:
    """Return the cloud_open_window entity value_fn from ENTITY_DEFINITIONS."""
    definition = next(
        item for item in ENTITY_DEFINITIONS if item.get("key") == "cloud_open_window"
    )
    return cast(Callable[[Any, int], bool], definition["value_fn"])


def _coord(states: dict[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(data=SimpleNamespace(zone_states=states))


def _deserialize_and_update(payload: dict[str, Any]) -> ZoneState:
    patch_zone_state_deserialization()
    state = ZoneState.from_dict(payload)
    tado = object.__new__(Tado)
    asyncio.run(tado.update_zone_data(state))
    return state


def test_patch_rescues_true_open_window_detected_without_open_window() -> None:
    state = _deserialize_and_update(
        _zone_payload(open_window=None, open_window_detected=True)
    )
    assert state.open_window_detected is True
    assert state.open_window_attr is None


def test_patch_keeps_false_open_window_detected_false() -> None:
    """Regression: update_zone_data treats non-None values as True."""
    state = _deserialize_and_update(
        _zone_payload(open_window=None, open_window_detected=False)
    )
    assert state.open_window_detected is False
    assert state.open_window_attr is None


def test_patch_omitted_open_window_detected_is_false() -> None:
    state = _deserialize_and_update(
        _zone_payload(open_window=None, include_open_window_detected=False)
    )
    assert state.open_window_detected is False
    assert state.open_window_attr is None


def test_patch_null_open_window_detected_is_false() -> None:
    state = _deserialize_and_update(
        _zone_payload(open_window=None, open_window_detected=None)
    )
    assert state.open_window_detected is False
    assert state.open_window_attr is None


def test_patch_active_open_window_object_preserves_attr() -> None:
    open_window_obj = {
        "detectedTime": "2026-12-02T21:15:00.000Z",
        "durationInSeconds": 900,
        "expiry": "2026-12-02T21:30:00.000Z",
        "remainingTimeInSeconds": 600,
    }
    state = _deserialize_and_update(
        _zone_payload(open_window=open_window_obj, open_window_detected=False)
    )
    assert state.open_window_detected is False
    assert state.open_window_attr is not None
    assert state.open_window_attr.remaining_time_in_seconds == 600


def test_patch_truthy_dict_open_window_detected_is_true() -> None:
    state = _deserialize_and_update(
        _zone_payload(
            open_window=None,
            open_window_detected={"detectedTime": "2026-12-02T21:15:00Z"},
        )
    )
    assert state.open_window_detected is True
    assert state.open_window_attr is None


def test_client_get_zone_states_rescues_open_window_detected_and_flow_temp() -> None:
    raw_body = orjson.dumps(
        {
            "zoneStates": {
                "1": _zone_payload(
                    open_window=None,
                    open_window_detected=True,
                    boiler_flow_celsius=54.5,
                ),
                "2": _zone_payload(
                    open_window=None,
                    open_window_detected=False,
                ),
                "3": _zone_payload(
                    open_window={
                        "detectedTime": "2026-12-02T21:15:00.000Z",
                        "durationInSeconds": 900,
                        "expiry": "2026-12-02T21:30:00.000Z",
                        "remainingTimeInSeconds": 300,
                    },
                    include_open_window_detected=False,
                ),
            }
        }
    ).decode("utf-8")

    client = object.__new__(TadoHijackClient)
    client._home_id = 12345

    with patch.object(client, "_request", new=AsyncMock(return_value=raw_body)):
        states = asyncio.run(client.get_zone_states())

    assert states["1"].open_window_detected is True
    assert states["1"].open_window_attr is None
    assert getattr(states["1"], "boiler_flow_temp", None) == 54.5

    assert states["2"].open_window_detected is False
    assert states["2"].open_window_attr is None

    assert states["3"].open_window_detected is False
    assert states["3"].open_window_attr is not None
    assert states["3"].open_window_attr.duration_in_seconds == 900


def test_cloud_open_window_definition_evaluates_classic_states() -> None:
    value_fn = _cloud_open_window_value_fn()

    detected_only = _coord(
        {"1": SimpleNamespace(open_window_detected=True, open_window_attr=None)}
    )
    active_mode = _coord(
        {
            "1": SimpleNamespace(
                open_window_detected=False,
                open_window_attr=OpenWindow(
                    detected_time="2026-12-02T21:15:00.000Z",
                    duration_in_seconds=900,
                    expiry="2026-12-02T21:30:00.000Z",
                    remaining_time_in_seconds=600,
                ),
            )
        }
    )
    closed = _coord(
        {"1": SimpleNamespace(open_window_detected=False, open_window_attr=None)}
    )

    assert bool(value_fn(detected_only, 1)) is True
    assert bool(value_fn(active_mode, 1)) is True
    assert bool(value_fn(closed, 1)) is False
    assert bool(value_fn(closed, 99)) is False


class _FakeTrackerEnv:
    """Minimal coordinator harness with controllable monotonic clock and timers."""

    def __init__(
        self, entry_data: dict[str, Any] | None = None, *, generation: str = GEN_CLASSIC
    ) -> None:
        self.now: float = 100.0
        self.scheduled: list[tuple[float, Callable[[object], None], list[bool]]] = []
        entry = SimpleNamespace(data=dict(entry_data or {}), entry_id="test-home")

        def _update_entry(target: SimpleNamespace, *, data: dict[str, Any]) -> None:
            target.data = dict(data)

        self.coordinator = SimpleNamespace(
            generation=generation,
            config_entry=entry,
            hass=SimpleNamespace(
                config_entries=SimpleNamespace(async_update_entry=_update_entry)
            ),
            async_update_listeners=MagicMock(),
            data=SimpleNamespace(zone_states={}),
        )
        self.tracker = CloudOpenWindowTracker(
            cast(Any, self.coordinator),
            clock=lambda: self.now,
            scheduler=self._schedule,
        )
        self.coordinator.cloud_open_window = self.tracker

    def _schedule(
        self, delay_s: float, callback_fn: Callable[[object], None]
    ) -> Callable[[], None]:
        cancelled = [False]
        self.scheduled.append((delay_s, callback_fn, cancelled))

        def _unsub() -> None:
            cancelled[0] = True

        return _unsub

    def poll(self, states: dict[str, Any]) -> None:
        self.coordinator.data.zone_states = states
        self.tracker.note_zone_poll(states)

    def fire_active_timers(self) -> int:
        fired = 0
        for _delay, callback_fn, cancelled in list(self.scheduled):
            if not cancelled[0]:
                cancelled[0] = True
                fired += 1
                callback_fn(self.now)
        return fired

    def active_timer_delays(self) -> list[float]:
        return [delay for delay, _cb, cancelled in self.scheduled if not cancelled[0]]


def _raw_state(
    *, detected: bool = False, open_window_attr: object | None = None
) -> SimpleNamespace:
    return SimpleNamespace(
        open_window_detected=detected,
        open_window_attr=open_window_attr,
    )


def test_tracker_default_timeout_and_persistence() -> None:
    env = _FakeTrackerEnv()
    assert env.tracker.timeout_minutes() == 15

    for invalid in (None, "bad", True, "nan", "inf"):
        env.coordinator.config_entry.data = {
            CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN: invalid
        }
        assert env.tracker.timeout_minutes() == 15

    asyncio.run(env.tracker.async_set_timeout_minutes(-5))
    assert env.coordinator.config_entry.data[CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN] == 0
    assert env.tracker.timeout_minutes() == 0

    asyncio.run(env.tracker.async_set_timeout_minutes(2000))
    assert env.coordinator.config_entry.data[CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN] == 1440

    asyncio.run(env.tracker.async_set_timeout_minutes(10.6))
    assert env.coordinator.config_entry.data[CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN] == 11

    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ServiceValidationError):
            asyncio.run(env.tracker.async_set_timeout_minutes(bad))


def test_tracker_holds_brief_pulse_for_full_timeout_and_clears() -> None:
    env = _FakeTrackerEnv()
    state_open = _raw_state(detected=True)
    env.poll({"1": state_open})

    assert env.active_timer_delays() == [900.0]
    assert _is_cloud_open_window(env.coordinator, 1) is True

    # Cloud drops flag early; hold continues until timeout expires.
    env.now += 120.0
    state_false = _raw_state(detected=False)
    env.poll({"1": state_false})
    assert _is_cloud_open_window(env.coordinator, 1) is True
    assert len(env.scheduled) == 1

    env.now += 780.0
    assert env.fire_active_timers() == 1
    assert _is_cloud_open_window(env.coordinator, 1) is False
    env.coordinator.async_update_listeners.assert_called_once()


def test_tracker_suppresses_lingering_flag_until_cloud_resets() -> None:
    env = _FakeTrackerEnv()
    env.poll({"1": _raw_state(detected=True)})
    assert len(env.scheduled) == 1
    assert _is_cloud_open_window(env.coordinator, 1) is True

    # Intermediate polls while flag remains True must not extend the timer.
    env.now += 300.0
    env.poll({"1": _raw_state(detected=True)})
    assert len(env.scheduled) == 1
    assert _is_cloud_open_window(env.coordinator, 1) is True

    # Timeout expires while cloud flag lingers True -> clears and backs off.
    env.now += 600.0
    assert env.fire_active_timers() == 1
    assert _is_cloud_open_window(env.coordinator, 1) is False

    # Subsequent polls with lingering True remain suppressed (OFF).
    env.now += 60.0
    env.poll({"1": _raw_state(detected=True)})
    assert _is_cloud_open_window(env.coordinator, 1) is False

    # Cloud flag resets to False -> re-arms detection.
    env.now += 60.0
    env.poll({"1": _raw_state(detected=False)})
    assert _is_cloud_open_window(env.coordinator, 1) is False

    # Next fresh True triggers a new hold.
    env.now += 60.0
    env.poll({"1": _raw_state(detected=True)})
    assert _is_cloud_open_window(env.coordinator, 1) is True
    assert len(env.scheduled) == 2


def test_tracker_active_open_window_attr_cancels_timer_and_clears_cleanly() -> None:
    env = _FakeTrackerEnv()
    env.poll({"1": _raw_state(detected=True)})
    assert env.active_timer_delays() == [900.0]

    ow_attr = OpenWindow(
        detected_time="2026-12-02T21:15:00.000Z",
        duration_in_seconds=900,
        expiry="2026-12-02T21:30:00.000Z",
        remaining_time_in_seconds=600,
    )
    env.poll({"1": _raw_state(detected=True, open_window_attr=ow_attr)})
    assert env.active_timer_delays() == []
    assert _is_cloud_open_window(env.coordinator, 1) is True

    # App cancels active Open Window mode while openWindowDetected lingers True.
    env.poll({"1": _raw_state(detected=True, open_window_attr=None)})
    assert _is_cloud_open_window(env.coordinator, 1) is False

    # Resets cleanly once cloud flag drops to False.
    env.poll({"1": _raw_state(detected=False, open_window_attr=None)})
    env.poll({"1": _raw_state(detected=True, open_window_attr=None)})
    assert _is_cloud_open_window(env.coordinator, 1) is True


def test_tracker_zero_timeout_disables_timer_and_mirrors_raw_state() -> None:
    env = _FakeTrackerEnv({CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN: 0})
    env.poll({"1": _raw_state(detected=True)})
    assert env.scheduled == []
    assert _is_cloud_open_window(env.coordinator, 1) is True

    env.poll({"1": _raw_state(detected=False)})
    assert _is_cloud_open_window(env.coordinator, 1) is False

    # Disabling live mid-hold cancels active timer and mirrors raw state.
    asyncio.run(env.tracker.async_set_timeout_minutes(15))
    env.poll({"1": _raw_state(detected=True)})
    env.poll({"1": _raw_state(detected=False)})
    assert env.active_timer_delays() == [900.0]
    assert _is_cloud_open_window(env.coordinator, 1) is True

    asyncio.run(env.tracker.async_set_timeout_minutes(0))
    assert env.active_timer_delays() == []
    assert _is_cloud_open_window(env.coordinator, 1) is False


def test_tracker_reenable_keeps_a_current_detection_on() -> None:
    env = _FakeTrackerEnv({CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN: 0})
    detected = {"1": _raw_state(detected=True)}
    env.poll(detected)
    assert _is_cloud_open_window(env.coordinator, 1) is True

    asyncio.run(env.tracker.async_set_timeout_minutes(15))
    assert _is_cloud_open_window(env.coordinator, 1) is True
    assert env.active_timer_delays() == [900.0]
    env.poll(detected)
    assert len(env.scheduled) == 1


def test_tado_x_mirrors_native_window_mode_without_an_auto_clear_timer() -> None:
    env = _FakeTrackerEnv(generation=GEN_X)
    active = TadoXZoneState.model_construct(
        open_window={"activated": True, "expiryInSeconds": 120}
    )
    closed = TadoXZoneState.model_construct(open_window={"activated": False})

    env.poll({"1": active})
    assert _is_cloud_open_window(env.coordinator, 1) is True
    env.poll({"1": closed})
    assert _is_cloud_open_window(env.coordinator, 1) is False
    assert not env.scheduled


def test_tracker_live_timeout_change_reschedules_or_expires_hold() -> None:
    env = _FakeTrackerEnv()
    env.poll({"1": _raw_state(detected=True)})
    assert env.active_timer_delays() == [900.0]

    # 5 minutes elapsed -> lowering timeout to 10 min reschedules for 5 min (300s).
    env.now += 300.0
    asyncio.run(env.tracker.async_set_timeout_minutes(10))
    assert env.active_timer_delays() == [300.0]
    assert _is_cloud_open_window(env.coordinator, 1) is True

    # Lowering timeout to 4 min (240s <= 300s elapsed) expires immediately.
    asyncio.run(env.tracker.async_set_timeout_minutes(4))
    assert env.active_timer_delays() == []
    assert _is_cloud_open_window(env.coordinator, 1) is False


def test_tracker_shutdown_cancels_active_timers() -> None:
    env = _FakeTrackerEnv()
    env.poll({"1": _raw_state(detected=True)})
    assert env.active_timer_delays() == [900.0]

    env.tracker.shutdown()
    assert env.active_timer_delays() == []
    assert _is_cloud_open_window(env.coordinator, 1) is False


def test_tracker_restores_original_deadline_and_backoff(tmp_path: Path) -> None:
    asyncio.run(_check_restored_deadline_and_backoff(tmp_path))


async def _check_restored_deadline_and_backoff(tmp_path: Path) -> None:
    hass = HomeAssistant(str(tmp_path))
    env = _FakeTrackerEnv()
    env.coordinator.hass = hass
    detected = {"1": _raw_state(detected=True)}
    await env.tracker.async_restore()
    env.poll(detected)
    env.tracker.shutdown()
    await env.tracker.async_flush()

    def restart(now: float) -> _FakeTrackerEnv:
        new_env = _FakeTrackerEnv()
        new_env.coordinator.hass = hass
        new_env.now = now
        return new_env

    reloaded = restart(now=400.0)
    await reloaded.tracker.async_restore()
    reloaded.poll(detected)
    assert _is_cloud_open_window(reloaded.coordinator, 1) is True
    assert reloaded.active_timer_delays() == [600.0]
    reloaded.tracker.shutdown()
    await reloaded.tracker.async_flush()

    # A deadline that passed while HA was down must not start over.
    expired = restart(now=1100.0)
    await expired.tracker.async_restore()
    expired.poll(detected)
    assert _is_cloud_open_window(expired.coordinator, 1) is False
    assert not expired.scheduled
    expired.tracker.shutdown()
    await expired.tracker.async_flush()

    suppressed = restart(now=1200.0)
    await suppressed.tracker.async_restore()
    suppressed.poll(detected)
    assert _is_cloud_open_window(suppressed.coordinator, 1) is False
    suppressed.poll({"1": _raw_state(detected=False)})
    suppressed.poll(detected)
    assert _is_cloud_open_window(suppressed.coordinator, 1) is True
    assert suppressed.active_timer_delays() == [900.0]
    suppressed.tracker.shutdown()
    await suppressed.tracker.async_flush()


def test_real_ha_scheduler_publishes_off_without_another_poll(tmp_path: Path) -> None:
    asyncio.run(_check_real_ha_scheduler(tmp_path))


async def _check_real_ha_scheduler(tmp_path: Path) -> None:
    hass = HomeAssistant(str(tmp_path))
    frame.async_setup(hass)
    entity_id = "binary_sensor.cloud_open_window"
    coordinator = SimpleNamespace(
        hass=hass,
        generation=GEN_CLASSIC,
        config_entry=SimpleNamespace(data={CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN: 1}),
        data=SimpleNamespace(zone_states={"1": _raw_state(detected=True)}),
    )
    elapsed = 100.0
    tracker = CloudOpenWindowTracker(cast(Any, coordinator), clock=lambda: elapsed)
    coordinator.cloud_open_window = tracker
    cleared = asyncio.Event()

    @callback
    def publish() -> None:
        hass.verify_event_loop_thread("cloud open-window expiry")
        hass.states.async_set(
            entity_id, "on" if _is_cloud_open_window(coordinator, 1) else "off"
        )

    @callback
    def state_changed(event: Any) -> None:
        if event.data["new_state"].state == "off":
            cleared.set()

    coordinator.async_update_listeners = publish
    unsub = async_track_state_change_event(hass, [entity_id], state_changed)
    try:
        tracker.note_zone_poll(coordinator.data.zone_states)
        publish()
        assert (state := hass.states.get(entity_id)) is not None and state.state == "on"

        # Simulate a hold already in progress, without replacing HA's scheduler.
        elapsed += 59.95
        tracker._reconcile_timeout(1)
        await asyncio.wait_for(cleared.wait(), timeout=2)
        assert (
            state := hass.states.get(entity_id)
        ) is not None and state.state == "off"
    finally:
        unsub()
        tracker.shutdown()


def test_options_flow_exposes_cloud_open_window_timeout_only_for_classic() -> None:
    def _window_keys(generation: str) -> set[str]:
        handler = TadoHijackOptionsFlowHandler()
        fake_entry = SimpleNamespace(data={CONF_GENERATION: generation}, options={})
        with patch.object(
            TadoHijackOptionsFlowHandler,
            "config_entry",
            new=fake_entry,
        ):
            result = asyncio.run(handler.async_step_init())
        data_schema = result["data_schema"]
        assert data_schema is not None
        schema = data_schema.schema
        window_section = next(
            val
            for key, val in schema.items()
            if getattr(key, "schema", key) == "window"
        )
        return {
            str(getattr(key, "schema", key)) for key in window_section.schema.schema
        }

    for classic_gen in (GEN_CLASSIC, "v2", "v3", "v2_v3"):
        assert CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN in _window_keys(classic_gen)
    assert CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN not in _window_keys(GEN_X)


def test_stale_queued_timer_callback_does_not_clear_rescheduled_hold() -> None:
    env = _FakeTrackerEnv({CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN: 5})
    env.poll({"1": _raw_state(detected=True)})
    assert len(env.scheduled) == 1
    stale_callback = env.scheduled[0][1]

    # Reschedule to a longer timeout, then simulate the old queued callback running.
    asyncio.run(env.tracker.async_set_timeout_minutes(30))
    assert env.active_timer_delays() == [1800.0]
    stale_callback(env.now)

    assert _is_cloud_open_window(env.coordinator, 1) is True
    assert env.active_timer_delays() == [1800.0]

    # The replacement timer still clears the hold when it fires.
    assert env.fire_active_timers() == 1
    assert _is_cloud_open_window(env.coordinator, 1) is False


def test_tracker_flush_clears_dirty_flag(tmp_path: Path) -> None:
    asyncio.run(_check_flush_clears_dirty_flag(tmp_path))


async def _check_flush_clears_dirty_flag(tmp_path: Path) -> None:
    hass = HomeAssistant(str(tmp_path))
    env = _FakeTrackerEnv()
    env.coordinator.hass = hass
    await env.tracker.async_restore()
    env.poll({"1": _raw_state(detected=True)})
    assert env.tracker._changed is True

    await env.tracker.async_flush()
    assert env.tracker._changed is False

    assert env.tracker._store is not None
    with patch.object(env.tracker._store, "async_save", new=AsyncMock()) as mock_save:
        await env.tracker.async_flush()
        mock_save.assert_not_awaited()
    env.tracker.shutdown()


def test_tracker_flush_handles_storage_error_without_raising(tmp_path: Path) -> None:
    asyncio.run(_check_flush_handles_storage_error(tmp_path))


async def _check_flush_handles_storage_error(tmp_path: Path) -> None:
    hass = HomeAssistant(str(tmp_path))
    env = _FakeTrackerEnv()
    env.coordinator.hass = hass
    await env.tracker.async_restore()
    env.poll({"1": _raw_state(detected=True)})

    assert env.tracker._store is not None
    with patch.object(
        env.tracker._store,
        "async_save",
        new=AsyncMock(side_effect=OSError("disk full")),
    ):
        await env.tracker.async_flush()

    assert env.tracker._changed is True
    env.tracker.shutdown()
