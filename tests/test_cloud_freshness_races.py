"""Cloud mode becomes trusted only after an uninterrupted authoritative poll."""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest
from homeassistant.core import State

from custom_components.tado_hijack.const import GEN_CLASSIC, GEN_X
from custom_components.tado_hijack.helpers import availability_tracker
from custom_components.tado_hijack.helpers.api_manager import TadoApiManager
from custom_components.tado_hijack.helpers.availability_tracker import (
    AvailabilityTracker,
)
from custom_components.tado_hijack.helpers.data_manager import TadoDataManager
from custom_components.tado_hijack.helpers.local_proxy import TadoLocalClimateProxy
from custom_components.tado_hijack.helpers.zone_utils import cloud_zone_data_is_live
from custom_components.tado_hijack.lib.tadox_models import TadoXZoneState
from custom_components.tado_hijack.models import CommandType, TadoCommand


def _setup() -> tuple[Any, Any, Any, Any]:
    zone = SimpleNamespace(link=SimpleNamespace(state="ONLINE"), overlay_active=False)
    coord: Any = SimpleNamespace(
        data=SimpleNamespace(zone_states={"1": zone}),
        generation=GEN_CLASSIC,
        full_cloud_mode=True,
        update_interval=timedelta(seconds=300),
        last_update_success=True,
        dummy_handler=None,
        note_zone_poll=Mock(),
        async_update_listeners=Mock(),
        zones_meta={1: SimpleNamespace(devices=[SimpleNamespace(serial_no="serial")])},
        hass=SimpleNamespace(),
        client=None,
        config_entry=None,
    )
    api: Any = TadoApiManager(coord.hass, coord, debounce_time=0)
    api._persist_held = Mock()
    api._rearm_pending_debounce = Mock()
    coord.api_manager = api
    manager: Any = TadoDataManager(
        coord, client=cast(Any, None), slow_poll_seconds=3600
    )
    coord.data_manager = manager
    coord.zone_states_age = manager.zone_states_age
    return coord, manager, api, zone


def _source(mode: str = "heat", target: float | None = 19, **extra: Any) -> State:
    return State("climate.local", mode, {"temperature": target, **extra})


def _event(old: State | None, new: State | None) -> Any:
    return SimpleNamespace(
        data={"entity_id": "climate.local", "old_state": old, "new_state": new}
    )


def _tracker(coord: Any) -> AvailabilityTracker:
    tracker = AvailabilityTracker(coord)
    tracker._serial_by_entity = {"climate.local": "serial"}
    tracker._available = {"serial": True}
    return tracker


@pytest.mark.parametrize(
    "status,expected",
    [("CONNECTED", True), ("DISCONNECTED", False), ("UNKNOWN", False), (None, False)],
)
def test_tado_x_requires_connected_state(status: str | None, expected: bool) -> None:
    coord, manager, _api, _zone = _setup()
    coord.generation = GEN_X
    coord.data.zone_states["1"] = SimpleNamespace(connection_state=status)
    manager._zone_fetched_at["1"] = 1
    coord.zone_states_age = lambda _zone_id: 0
    assert cloud_zone_data_is_live(coord, 1) is expected


@pytest.mark.parametrize(
    "status,expected", [("CONNECTED", True), ("DISCONNECTED", False)]
)
def test_real_tado_x_zone_connection(status: str, expected: bool) -> None:
    coord, _manager, _api, _zone = _setup()
    coord.generation = GEN_X
    coord.data.zone_states["1"] = TadoXZoneState.model_validate(
        {
            "id": 1,
            "name": "Room",
            "setting": {"power": "ON"},
            "connection": {"state": status},
        }
    )
    coord.zone_states_age = lambda _zone_id: 0
    assert cloud_zone_data_is_live(coord, 1) is expected


def test_only_control_changes_invalidate_and_reconnection_needs_poll() -> None:
    coord, manager, _api, _zone = _setup()
    tracker = _tracker(coord)
    manager._zone_fetched_at["1"] = 1
    tracker._async_on_state_change(
        _event(_source(current_temperature=18), _source(current_temperature=19))
    )
    assert "1" in manager._zone_fetched_at
    tracker._async_on_state_change(_event(_source(), _source("off", target=None)))
    assert "1" not in manager._zone_fetched_at
    manager._zone_fetched_at["1"] = 1
    tracker._async_on_state_change(
        _event(_source(), State("climate.local", "unavailable"))
    )
    assert "1" not in manager._zone_fetched_at
    manager._zone_fetched_at["1"] = 1
    tracker._async_on_state_change(
        _event(State("climate.local", "unavailable"), _source())
    )
    assert "1" not in manager._zone_fetched_at


@pytest.mark.parametrize("state", [None, "unknown", "unavailable"])
def test_local_unknown_is_not_published_as_available(
    monkeypatch: pytest.MonkeyPatch, state: str | None
) -> None:
    proxy = TadoLocalClimateProxy.__new__(TadoLocalClimateProxy)
    monkeypatch.setattr(
        proxy,
        "_source",
        lambda: None if state is None else State("climate.local", state),
    )
    assert proxy.available is False


def test_local_climate_is_available_when_source_reports_heat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proxy = TadoLocalClimateProxy.__new__(TadoLocalClimateProxy)
    monkeypatch.setattr(proxy, "_source", lambda: _source("heat", 19))
    assert proxy.available is True


def test_inflight_poll_cannot_confirm_zone_changed_locally() -> None:
    async def run() -> None:
        coord, manager, _api, zone = _setup()
        entered, release = asyncio.Event(), asyncio.Event()

        async def fetch() -> dict[str, Any]:
            entered.set()
            await release.wait()
            return {"1": zone}

        manager.provider = SimpleNamespace(async_fetch_zones=fetch)
        task = asyncio.create_task(manager._fetch_zones(1))
        await entered.wait()
        _tracker(coord)._async_on_state_change(_event(_source(), _source("off", None)))
        release.set()
        await task
        assert manager.zone_states_age(1) is None
        await manager._fetch_zones(2)
        assert manager.zone_states_age(1) is not None
        first = manager.zone_mode_fetched_at(1)
        assert first is not None and manager.zone_mode_fetched_at(1) == first

    asyncio.run(run())


def test_command_starts_and_finishes_inside_fetch_or_between_polls() -> None:
    async def run() -> None:
        _coord, manager, api, zone = _setup()
        entered, release = asyncio.Event(), asyncio.Event()

        async def fetch() -> dict[str, Any]:
            entered.set()
            await release.wait()
            return {"1": zone}

        manager.provider = SimpleNamespace(async_fetch_zones=fetch)
        task = asyncio.create_task(manager._fetch_zones(1))
        await entered.wait()
        command = TadoCommand(CommandType.RESUME_SCHEDULE, zone_id=1)
        api.queue_command("zone_1", command)
        api._finish_batch([("zone_1", command)])
        release.set()
        await task
        assert manager.zone_states_age(1) is None
        await manager._fetch_zones(2)
        assert manager.zone_states_age(1) is not None
        api.queue_command("zone_1", command)
        api._finish_batch([("zone_1", command)])
        assert manager.zone_states_age(1) is None
        await manager._fetch_zones(3)
        assert manager.zone_states_age(1) is not None

    asyncio.run(run())


def test_fresh_cloud_response_must_match_local_setpoint() -> None:
    coord, _manager, _api, zone = _setup()
    coord.zone_states_age = lambda _zone_id: 0
    zone.setting = SimpleNamespace(
        power="ON", temperature=SimpleNamespace(celsius=19.0)
    )
    coord.full_cloud_mode = False
    coord.availability_tracker = SimpleNamespace(
        initial_scan_complete=True, get_entity_id=lambda _serial: "climate.local"
    )
    coord.hass.states = SimpleNamespace(get=lambda _entity_id: _source("off", None))
    assert cloud_zone_data_is_live(coord, 1) is False
    coord.hass.states.get = lambda _entity_id: _source("heat", 19.0)
    assert cloud_zone_data_is_live(coord, 1) is True


@pytest.mark.parametrize("local_state", [None, "unknown", "unavailable"])
def test_mapped_unavailable_climate_cannot_confirm_cloud_mode(
    local_state: str | None,
) -> None:
    coord, _manager, _api, zone = _setup()
    coord.zone_states_age = lambda _zone_id: 0
    zone.setting = SimpleNamespace(
        power="ON", temperature=SimpleNamespace(celsius=19.0)
    )
    coord.full_cloud_mode = False
    coord.availability_tracker = SimpleNamespace(
        initial_scan_complete=True, get_entity_id=lambda _serial: "climate.local"
    )
    coord.hass.states = SimpleNamespace(
        get=lambda _entity_id: (
            State("climate.local", local_state) if local_state is not None else None
        )
    )
    assert cloud_zone_data_is_live(coord, 1) is False


def test_linked_cloud_mode_waits_for_initial_map_and_allows_unmapped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coord, manager, _api, _zone = _setup()
    coord.full_cloud_mode = False
    tracker = _tracker(coord)
    coord.availability_tracker = tracker
    coord.hass.states = SimpleNamespace(get=lambda _id: None)
    monkeypatch.setattr(availability_tracker, "get_climate_entity_id", lambda *_: None)
    monkeypatch.setattr(availability_tracker, "invalidate_cache", lambda: None)
    manager._zone_fetched_at["1"] = time.monotonic()
    assert cloud_zone_data_is_live(coord, 1) is False
    tracker.refresh()
    assert tracker.initial_scan_complete is True
    assert cloud_zone_data_is_live(coord, 1) is True
    coord.async_update_listeners.assert_called()
    tracker.shutdown()
    assert tracker.initial_scan_complete is False


def test_full_cloud_does_not_wait_for_local_map() -> None:
    coord, manager, _api, _zone = _setup()
    tracker = _tracker(coord)
    coord.availability_tracker = tracker
    manager._zone_fetched_at["1"] = time.monotonic()
    assert tracker.initial_scan_complete is False
    assert cloud_zone_data_is_live(coord, 1) is True


def test_initial_local_mapping_invalidates_earlier_cloud_poll(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coord, manager, _api, zone = _setup()
    coord.full_cloud_mode = False
    tracker = _tracker(coord)
    coord.availability_tracker = tracker
    coord.hass.states = SimpleNamespace(get=lambda _id: _source("heat", 19.0))
    zone.setting = SimpleNamespace(
        power="ON", temperature=SimpleNamespace(celsius=19.0)
    )
    monkeypatch.setattr(
        availability_tracker, "get_climate_entity_id", lambda *_: "climate.local"
    )
    monkeypatch.setattr(availability_tracker, "invalidate_cache", lambda: None)
    monkeypatch.setattr(tracker, "_resubscribe", lambda: None)
    manager._zone_fetched_at["1"] = time.monotonic()
    assert cloud_zone_data_is_live(coord, 1) is False
    tracker.refresh()
    assert tracker.initial_scan_complete is True
    assert tracker.get_entity_id("serial") == "climate.local"
    assert manager.zone_states_age(1) is None
    assert cloud_zone_data_is_live(coord, 1) is False
    manager._zone_fetched_at["1"] = time.monotonic()
    assert cloud_zone_data_is_live(coord, 1) is True


def test_room_move_invalidates_old_and_new_zone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coord, manager, _api, _zone = _setup()
    tracker = _tracker(coord)
    coord.hass.states = SimpleNamespace(get=lambda _id: _source())
    monkeypatch.setattr(
        availability_tracker, "get_climate_entity_id", lambda *_: "climate.local"
    )
    monkeypatch.setattr(availability_tracker, "invalidate_cache", lambda: None)
    monkeypatch.setattr(tracker, "_resubscribe", lambda: None)
    tracker.refresh()
    manager._zone_fetched_at.update(
        {"1": time.monotonic(), "2": time.monotonic(), "3": time.monotonic()}
    )
    coord.zones_meta = {
        1: SimpleNamespace(devices=[]),
        2: SimpleNamespace(devices=[SimpleNamespace(serial_no="serial")]),
        3: SimpleNamespace(devices=[]),
    }
    tracker.refresh()
    assert tracker.get_entity_id("serial") == "climate.local"
    assert manager.zone_states_age(1) is None
    assert manager.zone_states_age(2) is None
    assert manager.zone_states_age(3) is not None
