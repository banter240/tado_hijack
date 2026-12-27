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
from homeassistant.exceptions import ServiceValidationError

from custom_components.tado_hijack.climate_entity import TadoAirConditioning
from custom_components.tado_hijack.coordinator import TadoDataUpdateCoordinator
from custom_components.tado_hijack.helpers import ac_power_feedback as feedback
from custom_components.tado_hijack.helpers.tadov3.executor import TadoV3Executor
from custom_components.tado_hijack.models import CommandType, TadoCommand
from custom_components.tado_hijack.select import TadoAcPowerSourceSelect

_SENSOR = "sensor.ac_power"
_NOW = datetime(2026, 1, 1, tzinfo=UTC)
_ZONE = 1


class Meter:
    """Fake Home Assistant state machine, timers and event subscriptions."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, start: str = "0") -> None:
        self.update = Mock()
        self.pending: dict[str, TadoCommand] = {}
        self._sample_callback: Callable[[Any], None] | None = None
        self.timers: dict[float, Callable[[datetime], None]] = {}
        self._state = self._make_state(start)
        self.now = _NOW
        self.unsubscribed = Mock()
        self.hass = SimpleNamespace(
            states=SimpleNamespace(
                get=lambda _sensor: self._state, async_all=lambda _d: []
            ),
            config_entries=SimpleNamespace(async_update_entry=self._update_entry),
        )
        self.entry = SimpleNamespace(
            data={"ac_power_feedback": {"1": {"sensor": _SENSOR}}}
        )
        monkeypatch.setattr(feedback, "async_call_later", self._schedule)
        monkeypatch.setattr(feedback, "async_track_state_change_event", self._listen)
        monkeypatch.setattr(feedback, "async_track_state_report_event", self._listen)
        monkeypatch.setattr(feedback.dt_util, "utcnow", lambda: self.now)
        self.monitor = feedback.AcPowerFeedback(
            cast(
                TadoDataUpdateCoordinator,
                SimpleNamespace(
                    hass=self.hass,
                    config_entry=self.entry,
                    async_update_listeners=self.update,
                    api_manager=SimpleNamespace(pending_command=self.pending.get),
                ),
            )
        )
        self.monitor.start()

    def _update_entry(self, _entry: Any, *, data: dict[str, Any]) -> None:
        self.entry.data = data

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
        self.timers.pop(delay)(self.now + timedelta(seconds=delay))

    def status(self) -> str | None:
        return self.monitor.attributes(_ZONE)["power_command_confirmation"]


def _overlay(power: str) -> list[dict[str, Any]]:
    return [
        {
            "room": _ZONE,
            "overlay": {"setting": {"type": "AIR_CONDITIONING", "power": power}},
        }
    ]


def _climate(monitor: feedback.AcPowerFeedback) -> TadoAirConditioning:
    climate = object.__new__(TadoAirConditioning)
    climate._zone_id = _ZONE
    climate._state_memory = {}
    climate.coordinator = cast(
        TadoDataUpdateCoordinator,
        SimpleNamespace(
            ac_power_feedback=monitor,
            optimistic=SimpleNamespace(
                get_zone_ac_mode=lambda _: None, get_zone_overlay=lambda _: True
            ),
            data=SimpleNamespace(zone_states={}),
        ),
    )
    return climate


def test_startup_reading_waits_for_settling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meter = Meter(monkeypatch, start="25")
    assert meter.monitor.observed(_ZONE) is None
    meter.fire(5)
    assert meter.monitor.observed(_ZONE) is True
    assert meter.update.call_count == 1


@pytest.mark.parametrize("accepted", [True, False])
def test_cool_is_selected_while_start_is_pending_then_reverts_to_meter(
    monkeypatch: pytest.MonkeyPatch, accepted: bool
) -> None:
    meter = Meter(monkeypatch)
    meter.fire(5)
    climate = _climate(meter.monitor)
    monkeypatch.setattr(TadoAirConditioning, "_resolve_state", lambda _: "OFF")

    overlay = _overlay("ON")
    payload = overlay[0]["overlay"]
    payload["setting"]["mode"] = "COOL"
    meter.pending["zone_1"] = TadoCommand(
        CommandType.SET_OVERLAY, zone_id=1, data=payload
    )

    assert climate.hvac_mode is HVACMode.COOL
    assert climate.hvac_action is HVACAction.IDLE
    assert meter.monitor.attributes(_ZONE) == {
        "observed_power": "off",
        "power_command_target": "on",
        "power_command_confirmation": "pending",
    }

    dispatched = meter.monitor.begin_overlays(overlay)
    meter.monitor.finish_overlays(dispatched, accepted=accepted)
    meter.pending.clear()
    if accepted:
        assert climate.hvac_mode is HVACMode.COOL
        assert climate.hvac_action is HVACAction.IDLE
        meter.fire(120)

    assert climate.hvac_mode is HVACMode.OFF
    assert climate.hvac_action is HVACAction.OFF
    assert meter.status() == ("unconfirmed" if accepted else "api_error")


def test_latest_queued_direction_takes_precedence_while_meter_stays_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meter = Meter(monkeypatch)
    meter.fire(5)
    climate = _climate(meter.monitor)
    monkeypatch.setattr(TadoAirConditioning, "_resolve_state", lambda _: "OFF")
    first = meter.monitor.begin_overlays(_overlay("ON"))
    meter.monitor.finish_overlays(first, accepted=True)
    assert climate.hvac_mode is HVACMode.COOL

    payload = _overlay("OFF")[0]["overlay"]
    command = TadoCommand(CommandType.SET_OVERLAY, zone_id=1, data=payload)
    meter.pending["zone_1"] = command
    assert climate.hvac_mode is HVACMode.OFF
    assert meter.monitor.attributes(_ZONE)["power_command_target"] == "off"
    assert meter.status() == "pending"


def test_manual_changes_are_stable_and_independent_of_cloud(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meter = Meter(monkeypatch)
    meter.fire(5)
    climate = _climate(meter.monitor)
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
    attrs = climate.extra_state_attributes
    assert attrs["observed_power"] is None
    assert attrs["power_command_target"] is None
    assert attrs["power_command_confirmation"] is None


def test_on_confirmation_needs_report_newer_than_acceptance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meter = Meter(monkeypatch)
    meter.sample("0")
    meter.fire(5)
    on = meter.monitor.begin_overlays(_overlay("ON"))
    meter.sample("23")
    meter.fire(5)
    assert meter.monitor.observed(_ZONE) is True
    assert meter.status() == "pending"

    # Settled before the API accepted it: not a confirmation.
    meter.now = _NOW + timedelta(seconds=30)
    meter.monitor.finish_overlays(on, accepted=True)
    assert meter.status() == "pending"
    assert 120 in meter.timers
    meter.sample("23", elapsed=40)
    assert meter.status() == "confirmed"
    assert meter.monitor.begin_overlays(_overlay("ON")) == {}


def test_off_confirmation_and_attributes(monkeypatch: pytest.MonkeyPatch) -> None:
    meter = Meter(monkeypatch, start="25")
    meter.fire(5)
    meter.sample("24")
    off = meter.monitor.begin_overlays(_overlay("OFF"))
    meter.monitor.finish_overlays(off, accepted=True)
    meter.sample("8", elapsed=0)
    meter.fire(5)
    assert meter.status() == "pending"
    meter.sample("8", elapsed=10)
    assert meter.status() == "confirmed"
    assert meter.monitor.attributes(_ZONE)["power_command_target"] == "off"
    assert meter.monitor.observed(_ZONE) is False


def test_repeated_direction_skipped_while_opposite_in_flight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meter = Meter(monkeypatch)
    meter.fire(5)
    # Meter already reports OFF: no new OFF attempt.
    assert meter.monitor.begin_overlays(_overlay("OFF")) == {}
    on = meter.monitor.begin_overlays(_overlay("ON"))
    assert on
    # OFF while ON is in flight starts a new OFF attempt.
    off = meter.monitor.begin_overlays(_overlay("OFF"))
    assert off and off is not on
    meter.monitor.finish_overlays(on, accepted=False)
    assert meter.status() == "pending"
    meter.monitor.finish_overlays(off, accepted=False)
    assert meter.status() == "api_error"
    assert not meter.timers


def test_unconfirmed_overlay_does_not_send_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meter = Meter(monkeypatch)
    meter.fire(5)
    meter.now = _NOW + timedelta(seconds=20)
    send = AsyncMock()
    executor = SimpleNamespace(
        coordinator=SimpleNamespace(ac_power_feedback=meter.monitor),
        client=SimpleNamespace(set_all_zones_overlay=send),
    )
    asyncio.run(
        TadoV3Executor._send_overlays(cast(TadoV3Executor, executor), _overlay("ON"))
    )
    meter.sample("12")
    assert 5 not in meter.timers
    meter.sample("25")
    meter.fire(5)
    assert meter.monitor.observed(_ZONE) is True
    assert meter.status() == "pending"
    meter.fire(120)
    assert meter.status() == "unconfirmed"
    send.assert_awaited_once()


def test_cancelled_write_clears_pending(monkeypatch: pytest.MonkeyPatch) -> None:
    meter = Meter(monkeypatch)
    meter.fire(5)
    sends = 0

    async def hang(_overlays: list[dict[str, Any]]) -> None:
        nonlocal sends
        sends += 1
        await asyncio.Event().wait()

    executor = SimpleNamespace(
        coordinator=SimpleNamespace(ac_power_feedback=meter.monitor),
        client=SimpleNamespace(set_all_zones_overlay=hang),
    )

    async def cancel_after_start() -> None:
        runner = asyncio.create_task(
            TadoV3Executor._send_overlays(
                cast(TadoV3Executor, executor), _overlay("ON")
            )
        )
        await asyncio.sleep(0)
        assert meter.status() == "pending"
        runner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await runner

    asyncio.run(cancel_after_start())
    assert sends == 1
    assert meter.status() == "api_error"
    assert not meter.timers


def test_reconfigure_keeps_in_flight_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    meter = Meter(monkeypatch)
    meter.fire(5)
    on = meter.monitor.begin_overlays(_overlay("ON"))
    asyncio.run(meter.monitor.async_configure(_ZONE, off_watts=10, on_watts=20))
    meter.sample("24")
    meter.fire(5)
    meter.now = _NOW + timedelta(seconds=30)
    meter.monitor.finish_overlays(on, accepted=True)
    meter.sample("24", elapsed=40)
    assert meter.status() == "confirmed"
    assert meter.monitor.settings(_ZONE).off_watts == 10


def test_validation_rejects_bad_thresholds_and_unusable_meters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meter = Meter(monkeypatch)
    meter.entry.data = {}
    meter.hass.states.async_all = lambda _domain: [
        State("sensor.kw", "1", {"device_class": "power", "unit_of_measurement": "kW"}),
        State("sensor.unitless", "1", {"device_class": "power"}),
    ]
    assert meter.monitor.sensor_options(_ZONE) == ["none", "sensor.kw"]

    with pytest.raises(ServiceValidationError, match="standby threshold"):
        asyncio.run(meter.monitor.async_configure(_ZONE, on_watts=8))
    with pytest.raises(ServiceValidationError, match="timeout"):
        asyncio.run(meter.monitor.async_configure(_ZONE, timeout=5))
    with pytest.raises(ServiceValidationError, match="power sensor"):
        asyncio.run(meter.monitor.async_configure(_ZONE, sensor="sensor.unitless"))
    asyncio.run(meter.monitor.async_configure(_ZONE, sensor="sensor.kw"))
    saved = meter.entry.data["ac_power_feedback"]["1"]
    assert saved["sensor"] == "sensor.kw"
    assert meter.monitor.sensor_options(_ZONE) == ["none", "sensor.kw"]


def test_shutdown_removes_listeners_and_attributes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    meter = Meter(monkeypatch)
    meter.monitor.shutdown()
    assert meter.unsubscribed.call_count == 2
    assert meter.monitor.attributes(_ZONE) == {}
    assert meter.monitor.observed(_ZONE) is None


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
    states.append(
        State(_SENSOR, "42", {"device_class": "power", "unit_of_measurement": "W"})
    )
    assert selector.options == ["none", _SENSOR]

    written = Mock()
    cast(Any, selector).async_write_ha_state = written
    TadoAcPowerSourceSelect._handle_sensor_registry_change(selector, Mock())
    written.assert_called_once()
