"""Regression tests for Classic AC wattage feedback."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components.climate import HVACAction, HVACMode
from homeassistant.core import State

from custom_components.tado_hijack.climate_entity import TadoAirConditioning
from custom_components.tado_hijack.coordinator import TadoDataUpdateCoordinator
from custom_components.tado_hijack.helpers import ac_power_feedback as feedback
from custom_components.tado_hijack.helpers.tadov3.executor import TadoV3Executor
from custom_components.tado_hijack.select import TadoAcPowerSourceSelect

_SENSOR = "sensor.ac_power"
_NOW = datetime(2026, 1, 1, tzinfo=UTC)
_ZONE = 1


class Meter:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.update = Mock()
        self._sample_callback: Callable[[Any], None] | None = None
        self.timers: dict[float, Callable[[datetime], None]] = {}
        self._state = self._make_state("0")
        self.unsubscribed = Mock()
        self.hass = SimpleNamespace(
            states=SimpleNamespace(get=lambda _sensor: self._state),
            config_entries=SimpleNamespace(async_update_entry=Mock()),
        )
        self.entry = SimpleNamespace(
            data={"ac_power_feedback": {"1": {"sensor": _SENSOR}}}
        )
        monkeypatch.setattr(feedback, "async_call_later", self._schedule)
        monkeypatch.setattr(feedback, "async_track_state_change_event", self._listen)
        monkeypatch.setattr(feedback, "async_track_state_report_event", self._listen)
        monkeypatch.setattr(feedback.dt_util, "utcnow", lambda: _NOW)
        self.monitor = feedback.AcPowerFeedback(
            cast(
                TadoDataUpdateCoordinator,
                SimpleNamespace(
                    hass=self.hass,
                    config_entry=self.entry,
                    async_update_listeners=self.update,
                ),
            )
        )
        self.monitor.start()

    def _listen(
        self, _hass: Any, _sensor: str, callback: Callable[[Any], None]
    ) -> Callable[[], None]:
        self._sample_callback = callback
        return self.unsubscribed

    def _schedule(
        self, _hass: Any, delay: float, callback: Callable[[datetime], None]
    ) -> Callable[[], None]:
        self.timers[delay] = callback

        def cancel() -> None:
            self.timers.pop(delay, None)

        return cancel

    @staticmethod
    def _make_state(value: str, *, unit: str = "W", when: datetime = _NOW) -> State:
        return State(
            _SENSOR,
            value,
            {"unit_of_measurement": unit},
            last_reported=when,
        )

    def sample(self, value: str, *, unit: str = "W", elapsed: int = 1) -> None:
        self._state = self._make_state(
            value, unit=unit, when=_NOW + timedelta(seconds=elapsed)
        )
        assert self._sample_callback is not None
        self._sample_callback(None)

    def fire(self, delay: int) -> None:
        self.timers.pop(delay)(_NOW + timedelta(seconds=delay))

    def status(self) -> str | None:
        return self.monitor.attributes(_ZONE)["power_command_confirmation"]


def _overlay(power: str) -> list[dict[str, Any]]:
    return [
        {
            "room": _ZONE,
            "overlay": {"setting": {"type": "AIR_CONDITIONING", "power": power}},
        }
    ]


def test_manual_changes_are_stable_and_independent_of_cloud(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meter = Meter(monkeypatch)
    climate = object.__new__(TadoAirConditioning)
    climate._zone_id = _ZONE
    climate.coordinator = cast(
        TadoDataUpdateCoordinator,
        SimpleNamespace(
            ac_power_feedback=meter.monitor,
            optimistic=SimpleNamespace(
                get_zone_ac_mode=lambda _: None, get_zone_overlay=lambda _: True
            ),
            data=SimpleNamespace(zone_states={}),
        ),
    )
    monkeypatch.setattr(TadoAirConditioning, "_resolve_state", lambda _: "OFF")
    assert climate.hvac_mode is HVACMode.OFF
    assert climate.hvac_action is HVACAction.OFF
    meter.sample("0.024", unit="kW")
    assert meter.monitor.observed(_ZONE) is False
    meter.sample("12")
    assert 5 not in meter.timers
    meter.sample("24")
    meter.fire(5)
    assert meter.monitor.observed(_ZONE) is True
    assert climate.hvac_mode is HVACMode.COOL
    assert climate.hvac_action is HVACAction.IDLE
    meter.sample("12")
    assert meter.monitor.observed(_ZONE) is True
    meter.sample("5")
    meter.fire(5)
    assert meter.monitor.observed(_ZONE) is False
    meter.sample("unavailable")
    assert meter.monitor.observed(_ZONE) is None
    assert meter.status() is None


def test_on_and_off_require_api_acceptance_and_fresh_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meter = Meter(monkeypatch)
    on = meter.monitor.begin_overlays(_overlay("ON"))
    meter.sample("23")
    meter.fire(5)
    assert meter.status() == "pending"
    meter.monitor.finish_overlays(on, accepted=True)
    assert meter.status() == "confirmed"
    assert meter.monitor.begin_overlays(_overlay("ON")) == {}

    off = meter.monitor.begin_overlays(_overlay("OFF"))
    meter.monitor.finish_overlays(off, accepted=True)
    meter.sample("8", elapsed=0)
    meter.fire(5)
    assert meter.status() == "pending"
    meter.sample("8", elapsed=10)
    assert meter.status() == "confirmed"
    assert meter.monitor.attributes(_ZONE)["power_command_target"] == "off"


def test_unconfirmed_overlay_does_not_send_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meter = Meter(monkeypatch)
    send = AsyncMock()
    executor = SimpleNamespace(
        coordinator=SimpleNamespace(ac_power_feedback=meter.monitor),
        client=SimpleNamespace(set_all_zones_overlay=send),
    )
    asyncio.run(
        TadoV3Executor._send_overlays(cast(TadoV3Executor, executor), _overlay("ON"))
    )
    meter.sample("11")
    meter.fire(120)
    assert meter.status() == "unconfirmed"
    send.assert_awaited_once()


def test_api_error_and_superseded_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    meter = Meter(monkeypatch)
    first = meter.monitor.begin_overlays(_overlay("ON"))
    second = meter.monitor.begin_overlays(_overlay("OFF"))
    meter.monitor.finish_overlays(first, accepted=False)
    assert meter.status() == "pending"
    meter.monitor.finish_overlays(second, accepted=False)
    assert meter.status() == "api_error"
    assert not meter.timers
    meter.monitor.shutdown()
    assert meter.unsubscribed.call_count == 2
    assert meter.monitor.attributes(_ZONE) == {}


def test_sensor_options_include_devices_registered_after_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meter = Meter(monkeypatch)
    states: list[State] = []
    meter.hass.states.async_all = lambda _domain: states
    selector = object.__new__(TadoAcPowerSourceSelect)
    selector._zone_id = 2
    selector.coordinator = cast(
        TadoDataUpdateCoordinator, SimpleNamespace(ac_power_feedback=meter.monitor)
    )
    assert selector.options == ["none"]
    states.append(State(_SENSOR, "42", {"device_class": "power"}))
    assert selector.options == ["none", _SENSOR]
