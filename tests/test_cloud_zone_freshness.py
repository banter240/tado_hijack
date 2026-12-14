"""Cloud mode is trustworthy only after a connected, matched zone fetch.

Feature-A contract from PR #237 (rewritten): a cached cloud room mode
must never masquerade as the current mode while the room may have
moved on locally. The single gate is zone_utils.cloud_zone_data_is_live;
invalidation flows in through data_manager.invalidate_zone_mode.
"""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest
from homeassistant.core import State
from homeassistant.util import dt as dt_util

from custom_components.tado_hijack.const import GEN_CLASSIC, GEN_X
from custom_components.tado_hijack.helpers import availability_tracker
from custom_components.tado_hijack.helpers.api_manager import TadoApiManager
from custom_components.tado_hijack.helpers.availability_tracker import (
    AvailabilityTracker,
)
from custom_components.tado_hijack.helpers.data_manager import TadoDataManager
from custom_components.tado_hijack.helpers.zone_utils import cloud_zone_data_is_live
from custom_components.tado_hijack.models import CommandType, TadoCommand


def _setup() -> tuple[Any, TadoDataManager, TadoApiManager, SimpleNamespace]:
    """Coordinator stub wired the way data_manager and api_manager expect."""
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
        coord, client=cast("Any", None), slow_poll_seconds=3600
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
def test_tadox_requires_connected_state(status: str | None, expected: bool) -> None:
    """Tado X rooms confirm the mode only while their connection says CONNECTED."""
    coord, manager, _api, _zone = _setup()
    coord.generation = GEN_X
    coord.data.zone_states["1"] = SimpleNamespace(connection_state=status)
    manager._zone_fetched_at["1"] = 1
    coord.zone_states_age = lambda _zone_id: 0
    assert cloud_zone_data_is_live(coord, 1) is expected


@pytest.mark.parametrize("status", ["OFFLINE", "UNKNOWN", None])
def test_classic_offline_zone_is_not_live(status: str | None) -> None:
    """Classic rooms need an online link before the cloud mode counts."""
    coord, _manager, _api, _zone = _setup()
    coord.data.zone_states["1"] = SimpleNamespace(link=SimpleNamespace(state=status))
    coord.zone_states_age = lambda _zone_id: 0
    assert not cloud_zone_data_is_live(coord, 1)


def test_zone_fetch_must_be_fresh_and_succeed() -> None:
    """Age, success and presence of the zone row all gate the mode."""
    coord, manager, _api, _zone = _setup()
    manager._zone_fetched_at["1"] = time.monotonic()
    assert cloud_zone_data_is_live(coord, 1)
    manager._zone_fetched_at.pop("1", None)
    assert not cloud_zone_data_is_live(coord, 1)


def test_only_control_changes_invalidate_and_reconnection_needs_poll() -> None:
    """Temperature readings do not clear the confirmation; mode/target changes do."""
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


def test_fresh_cloud_response_must_match_local_setpoint() -> None:
    """A cloud target disagreeing with the local climate is not a confirmation."""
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
    """An unavailable local climate has no vote, so the mode stays unconfirmed."""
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


def test_linked_cloud_mode_waits_for_initial_map(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Before the first local-device scan, no cloud mode may be confirmed."""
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
    # Unmapped zones: nothing local can contradict the cloud.
    assert cloud_zone_data_is_live(coord, 1) is True
    coord.async_update_listeners.assert_called()
    tracker.shutdown()
    assert tracker.initial_scan_complete is False


def test_full_cloud_does_not_wait_for_local_map() -> None:
    """Full-cloud setups have no local voice, so the scan never gates them."""
    coord, manager, _api, _zone = _setup()
    tracker = _tracker(coord)
    coord.availability_tracker = tracker
    manager._zone_fetched_at["1"] = time.monotonic()
    assert tracker.initial_scan_complete is False
    assert cloud_zone_data_is_live(coord, 1) is True


def test_inflight_poll_cannot_confirm_zone_changed_locally() -> None:
    """A fetch racing a local invalidation must not confirm the old mode."""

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

    asyncio.run(run())


def test_command_queued_during_fetch_does_not_confirm() -> None:
    """A zone command queued inside the fetch window blocks the confirmation."""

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
        release.set()
        await task
        assert manager.zone_states_age(1) is None
        # Command finished -> still invalid until the next clean poll.
        api._finish_batch([("zone_1", command)])
        assert manager.zone_states_age(1) is None
        await manager._fetch_zones(2)
        assert manager.zone_states_age(1) is not None

    asyncio.run(run())


def test_zone_command_without_zone_id_never_invalidates() -> None:
    """Home-level commands (zone_id None) must not clear per-zone confirmations."""
    _coord, manager, api, _zone = _setup()
    manager._zone_fetched_at["1"] = time.monotonic()
    api.queue_command("presence", TadoCommand(CommandType.SET_PRESENCE))
    assert manager.zone_states_age(1) is not None


def test_device_setting_commands_do_not_invalidate_zone_mode() -> None:
    """Offset/child-lock/identify writes change device settings, not the mode.

    Only commands that can replace the zone's overlay or plan-derived
    mode (see _ZONE_MODE_COMMANDS) drop the confirmation; a mode-change
    followed by an offset write must not blank zone_mode for a cycle.
    """
    _coord, manager, api, _zone = _setup()
    manager._zone_fetched_at["1"] = time.monotonic()
    for key, command in [
        ("set_offset_SERIAL", TadoCommand(CommandType.SET_OFFSET, zone_id=1)),
        ("child_lock_1", TadoCommand(CommandType.SET_CHILD_LOCK, zone_id=1)),
        ("identify_1", TadoCommand(CommandType.IDENTIFY, zone_id=1)),
        ("set_early_start_1", TadoCommand(CommandType.SET_EARLY_START, zone_id=1)),
    ]:
        api.queue_command(key, command)
    assert manager.zone_states_age(1) is not None
    # A real mode-changing command still invalidates.
    api.queue_command("zone_1", TadoCommand(CommandType.RESUME_SCHEDULE, zone_id=1))
    assert manager.zone_states_age(1) is None


def test_zone_mode_sensor_hides_stale_cloud_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The zone_mode sensor reports unknown while the cloud mode is unusable."""
    from custom_components.tado_hijack import sensor  # noqa: PLC0415

    coord, manager, _api, _zone = _setup()
    coord.availability_tracker = SimpleNamespace(initial_scan_complete=True)
    entity: Any = sensor.TadoGenericZoneSensor.__new__(sensor.TadoGenericZoneSensor)
    entity._definition = {
        "key": "zone_mode",
        "value_fn": lambda c, zid: "manual",
    }
    entity._zone_id = 1
    coord.api_manager = SimpleNamespace(pending_keys=set())
    monkeypatch.setattr(
        type(entity), "coordinator", property(lambda _self: coord), raising=False
    )

    # No confirming fetch yet -> unknown, not a stale cloud value.
    assert entity.native_value is None

    manager._zone_fetched_at["1"] = time.monotonic()
    manager._zone_fetched_wall["1"] = dt_util.utcnow()
    assert entity.native_value == "manual"

    # A pending command also suppresses the value.
    coord.api_manager = SimpleNamespace(pending_keys={"zone_1"})
    assert entity.native_value is None

    coord.api_manager = SimpleNamespace(pending_keys=set())
    attrs = entity.extra_state_attributes
    assert attrs["cloud_data_connected"] is True
    assert attrs["cloud_data_max_age_seconds"] == 600  # 2 * 300s interval
    assert attrs["cloud_data_fetched_at"] is not None


def test_room_move_invalidates_old_and_new_zone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A TRV moving rooms retires both the old and the new room's mode."""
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
