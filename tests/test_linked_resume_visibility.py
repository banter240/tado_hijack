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
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest

import custom_components.tado_hijack.helpers.linked_resume as lr
from custom_components.tado_hijack.const import (
    DEFAULT_LINKED_RESUME_DELAY_S,
    GEN_CLASSIC,
    GEN_X,
)
from custom_components.tado_hijack.helpers.api_manager import TadoApiManager
from custom_components.tado_hijack.helpers.client import TadoHijackClient
from custom_components.tado_hijack.helpers.offline_fallback import OfflineFallback
from custom_components.tado_hijack.helpers.optimistic_manager import OptimisticManager
from custom_components.tado_hijack.helpers.window_controller import WindowController
from custom_components.tado_hijack.lib.tadox_api import TadoXApi
from custom_components.tado_hijack.models import CommandType, TadoCommand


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
        zone_id: int,
        operation_mode: Any = None,
        grace_period: Any = None,
        hold_token: Any = None,
    ) -> None:
        sent.append(zone_id)
        object.__setattr__(coord, "_test_token", hold_token)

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


def _window_controller(
    coord: MagicMock, tracker: lr.LinkedResume, monkeypatch: pytest.MonkeyPatch
) -> WindowController:
    coord.linked_resume = tracker
    coord.optimistic = OptimisticManager()
    windows = WindowController(coord)
    monkeypatch.setattr(windows, "_local_entity_ids", lambda z: ["climate.kitchen"])
    monkeypatch.setattr(windows, "_schedule_persist", lambda: None)
    return windows


def test_window_off_cancels_only_its_own_linked_resume(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A previous close handed its resume to LinkedResume before the re-open."""
    coord = _linked_coord(monkeypatch)
    _with_timer(coord, monkeypatch)
    tracker = lr.LinkedResume(coord)
    windows = _window_controller(coord, tracker, monkeypatch)

    # The old timer can come due while the local off is in progress.
    off = AsyncMock(side_effect=tracker._on_due)
    monkeypatch.setattr(windows, "_async_local_off", off)

    async def _run() -> None:
        assert tracker.hold(1)
        assert tracker.hold(2)
        await windows._async_handle_open(1, startup=False)
        assert coord.optimistic.get_zone_overlay(1) is None
        assert coord.optimistic.get_zone_overlay(2) is False
        await tracker._on_due(2)

    asyncio.run(_run())
    off.assert_awaited_once_with(1)
    assert object.__getattribute__(coord, "_test_sent") == [2]


def test_dispatched_callback_cannot_advance_a_replacement_hold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancelling a timer need not retract a callback already dispatched."""
    coord = _linked_coord(monkeypatch)
    later = MagicMock()
    monkeypatch.setattr(lr, "async_call_later", later)
    tracker = lr.LinkedResume(coord)

    assert tracker.hold(1)
    old = later.call_args.args[2]
    tracker.drop(1)
    assert tracker.hold(1)
    new = later.call_args.args[2]
    asyncio.run(old(None))
    assert object.__getattribute__(coord, "_test_sent") == []
    asyncio.run(new(None))
    assert object.__getattribute__(coord, "_test_sent") == [1]


@pytest.mark.parametrize("failed", [False, True])
def test_reopen_during_flush_keeps_the_new_pause(
    monkeypatch: pytest.MonkeyPatch, failed: bool
) -> None:
    """Finishing an earlier close cannot release or retry over a later open."""
    coord = _linked_coord(monkeypatch)
    coord.optimistic = OptimisticManager()
    windows = WindowController(coord)
    monkeypatch.setattr(windows, "_local_entity_ids", lambda z: ["climate.kitchen"])
    monkeypatch.setattr(windows, "_schedule_persist", lambda: None)
    monkeypatch.setattr(windows, "_arm_batch", lambda: None)
    monkeypatch.setattr(windows, "_async_local_off", AsyncMock())
    monkeypatch.setattr(windows, "zone_window_guards_writes", lambda z: True)

    async def _reopen(zone_id: int) -> None:
        await windows._async_handle_open(zone_id, startup=False)
        if failed:
            raise RuntimeError("interrupted resume")

    coord.async_set_zone_auto = _reopen

    async def _run() -> None:
        await windows._async_handle_open(1, startup=True)
        await windows._async_resume(1, still_open=False)
        assert windows._snaps[1].pending == "resume"
        await windows._async_flush()
        assert windows._hold_active(1)
        assert windows._snaps[1].pending is None
        # A real timeout must still work with the contact open.
        await windows._async_resume(1, still_open=True)
        assert windows._snaps[1].pending == "resume"

    asyncio.run(_run())


def test_reopen_stops_local_restore_between_service_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An intervening local off must be the last command to both TRVs."""
    coord = _linked_coord(monkeypatch)
    ids = ["climate.first", "climate.second"]
    coord.hass.states = {
        eid: SimpleNamespace(state="off", attributes={"hvac_modes": ["heat", "off"]})
        for eid in ids
    }
    windows = WindowController(coord)
    monkeypatch.setattr(windows, "_local_entity_ids", lambda z: ids)
    monkeypatch.setattr(windows, "_schedule_persist", lambda: None)
    monkeypatch.setattr(windows, "_async_local_off", AsyncMock())
    calls: list[tuple[str, str]] = []

    async def _call(
        domain: str, name: str, data: dict[str, Any], **kwargs: Any
    ) -> None:
        calls.append((name, data["entity_id"]))
        if len(calls) == 1:
            await windows._async_handle_open(1, startup=False)

    coord.hass.services.async_call = _call
    asyncio.run(windows._async_local_temperature(1, 20.0))
    assert calls == [("set_hvac_mode", ids[0])]


def test_drop_clears_pending_schedule_preview(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The optimistic schedule shown by hold() must not outlive the hold."""
    coord = _linked_coord(monkeypatch)
    _with_timer(coord, monkeypatch)
    tracker = lr.LinkedResume(coord)
    coord.optimistic = OptimisticManager()
    assert tracker.hold(1) is True

    tracker.drop(1, clear_preview=True)

    assert coord.optimistic.get_zone_overlay(1) is None


def test_queued_resume_of_revoked_hold_is_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A RESUME_SCHEDULE already queued by a hold is dropped after a re-open."""
    coord = _linked_coord(monkeypatch)
    _with_timer(coord, monkeypatch)
    tracker = lr.LinkedResume(coord)
    coord.linked_resume = tracker
    assert tracker.hold(1) is True
    token = tracker._holds[1].token

    api = TadoApiManager(MagicMock(), coord, debounce_time=0)
    monkeypatch.setattr(api, "_persist_held", lambda: None)
    monkeypatch.setattr(api, "_invalidate_zone_mode", lambda command: None)
    monkeypatch.setattr(api, "_holding", lambda: False)
    api.queue_command(
        "zone_1",
        TadoCommand(CommandType.RESUME_SCHEDULE, zone_id=1, data={"hold_token": token}),
    )
    queued = api._action_queue["zone_1"]
    batch = [("zone_1", queued)]
    executed = AsyncMock()
    monkeypatch.setattr(api._executor, "execute_batch", executed)

    tracker.drop(1, clear_preview=True)
    asyncio.run(api._process_batch(batch))

    executed.assert_not_awaited()
    assert "zone_1" not in api.pending_keys


def test_persisted_resume_drops_hold_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The hold token is in-memory only, so a restored resume is not revoked."""
    coord = _linked_coord(monkeypatch)
    api = TadoApiManager(MagicMock(), coord, debounce_time=0)
    updates: list[Any] = []

    async def _record(key: str, payload: Any) -> None:
        updates.append(payload)

    coord.storage.async_update = AsyncMock(side_effect=_record)
    cast(Any, api.hass).async_create_task.side_effect = asyncio.run
    api._action_queue["zone_1"] = TadoCommand(
        CommandType.RESUME_SCHEDULE, zone_id=1, data={"hold_token": 4}
    )

    api._persist_held()

    assert updates[0][0]["data"] is None


@pytest.mark.parametrize("reopen_first", [True, False])
def test_reopen_drops_offline_resume_for_one_room(
    monkeypatch: pytest.MonkeyPatch, reopen_first: bool
) -> None:
    """A cancelled command must not return after a quota or connection failure."""
    coord = _linked_coord(monkeypatch)
    _with_timer(coord, monkeypatch)
    tracker = lr.LinkedResume(coord)
    windows = _window_controller(coord, tracker, monkeypatch)
    monkeypatch.setattr(windows, "_async_local_off", AsyncMock())
    fallback = coord.offline_fallback = OfflineFallback(coord)
    coord.api_manager.held_zone_ids.return_value = set()
    coord.data_manager.schedule_blocks_cache = {}
    coord._is_tadox_hot_water_zone.return_value = False
    coord.async_set_zone_auto = AsyncMock()
    monkeypatch.setattr(fallback, "async_apply_entered", AsyncMock())

    async def _run() -> None:
        jobs: list[Any] = []
        coord.hass.async_create_task.side_effect = jobs.append
        for zone_id in (1, 2):
            assert tracker.hold(zone_id)
            await tracker._on_due(zone_id)
            fallback.remember_schedule(zone_id)
        if reopen_first:
            await windows._async_handle_open(1, startup=False)
        fallback.note_quota_exhausted()
        await asyncio.gather(*jobs)
        if not reopen_first:
            await windows._async_handle_open(1, startup=False)
        await fallback.async_flush()

    asyncio.run(_run())
    coord.async_set_zone_auto.assert_awaited_once_with(2)


def test_discard_resume_keeps_a_pending_manual_overlay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A bulk manual overlay remembered while the zone follows schedule survives."""
    coord = _linked_coord(monkeypatch)
    fallback = OfflineFallback(coord)
    coord.api_manager.held_zone_ids.return_value = set()
    coord._is_tadox_hot_water_zone.return_value = False
    fallback._offline = True
    fallback._mode[1] = "schedule"
    fallback._dirty.add(1)
    fallback.remember_manual(1, power="ON", temperature=21.0)
    coord.async_set_zone_overlay = AsyncMock()
    coord.async_set_zone_auto = AsyncMock()

    fallback.discard_resume(1)
    asyncio.run(fallback.async_flush())

    coord.async_set_zone_overlay.assert_awaited_once_with(
        1, power="ON", temperature=21.0, overlay_mode="room"
    )
    coord.async_set_zone_auto.assert_not_awaited()


@pytest.mark.parametrize(
    ("generation", "case", "expected"),
    [
        (GEN_X, "single", []),
        (GEN_X, "inferred", ["DELETE rooms/1/manualControl"]),
        (GEN_X, "between_rooms", ["DELETE rooms/1/manualControl"]),
        (GEN_CLASSIC, "bulk", ["DELETE overlay?rooms=1"]),
        (GEN_X, "explicit", ["POST quickActions/resumeSchedule"]),
        (GEN_X, "replacement", ["DELETE rooms/2/manualControl"]),
    ],
)
def test_reopen_before_resume_dispatch(
    monkeypatch: pytest.MonkeyPatch, generation: str, case: str, expected: list[str]
) -> None:
    """Room 2 reopens during auth or while room 1's request is in flight."""
    coord = _linked_coord(monkeypatch)
    _with_timer(coord, monkeypatch)
    tracker = coord.linked_resume = lr.LinkedResume(coord)
    coord.generation = generation
    active = [1, 2, 3] if case == "between_rooms" else [1, 2]
    coord.get_active_zones.return_value = active
    coord.zones_meta = {z: SimpleNamespace(type="HEATING") for z in active}
    coord._suppress_redundant_calls = False
    coord.offline_fallback.active = False
    coord.dummy_handler = None
    coord._execute_zone_plan_refreshes = AsyncMock()
    coord._execute_timetable_refreshes = AsyncMock()

    async def refresh() -> None:
        if case != "between_rooms":
            tracker.drop(2)

    async def reply() -> SimpleNamespace:
        if case == "between_rooms":
            tracker.drop(2)
        return SimpleNamespace(status=204, headers={})

    session = MagicMock()
    session.request.return_value.__aenter__.side_effect = reply
    client: Any = object.__new__(TadoHijackClient)
    client._home_id = 1
    client._headers = {}
    client._access_token = "test"
    client._ensure_session = lambda: session
    client._refresh_auth = refresh
    client.proxy_url = client.proxy_token = None
    coord.client = client
    coord.tadox_bridge = TadoXApi(client)
    api = TadoApiManager(coord.hass, coord, debounce_time=0)
    batch = []
    rooms = [2] if case in ("single", "replacement") else [1, 2]
    for zid in rooms:
        assert tracker.hold(zid)
        cmd = TadoCommand(
            CommandType.RESUME_SCHEDULE,
            zone_id=zid,
            data={"hold_token": tracker._holds[zid].token},
        )
        batch.append((f"zone_{zid}", cmd))
    if case == "replacement":
        batch.append(("zone_2", TadoCommand(CommandType.RESUME_SCHEDULE, zone_id=2)))
    if case == "explicit":
        action = TadoCommand(CommandType.QUICK_ACTION, data={"action": "resume_all"})
        batch.append(("x_quick_action", action))

    asyncio.run(api._process_batch(batch))

    sent = []
    for call in session.request.call_args_list:
        method = call.args[0] if call.args else call.kwargs["method"]
        url = call.args[1] if call.args else call.kwargs["url"]
        sent.append(f"{method} {url.split('/homes/1/')[1]}")
    assert sent == expected
    coord.offline_fallback.note_call_failed.assert_not_called()
    assert coord.offline_fallback.note_reachable.call_count == len(expected)
