"""Native single-zone boost write path (issue #218, live-test feature).

The Hops manualControl endpoint receives `isBoost: false` in every
recorded ON- and OFF-power payload. This suite pins the opt-in `boost`
write path: the default stays byte-identical, `is_boost=True` flips the
flag on ON-power writes, and OFF always sends `false` (never a boost).
Whether the live API honours a client-set `isBoost: true` is UNVERIFIED
— the maintainer live-tests before merge.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.tado_hijack import services
from custom_components.tado_hijack.const import TEMP_MAX_HEATING_X
from custom_components.tado_hijack.helpers.overlay_builder import build_overlay_data
from custom_components.tado_hijack.helpers.tadox.executor import TadoXExecutor
from custom_components.tado_hijack.lib.tadox_api import TadoXApi


def _api() -> tuple[Any, dict[str, Any]]:
    """A TadoXApi with a stubbed tado client; _request becomes an AsyncMock."""

    client = MagicMock()
    client._ensure_session.return_value = MagicMock()
    client._home_id = 1
    api: Any = TadoXApi(client)
    captured: dict[str, Any] = {}
    api._request = AsyncMock(
        side_effect=lambda method, endpoint, json_data=None, **_: (
            captured.update(
                {"method": method, "endpoint": endpoint, "json_data": json_data}
            )
            or {"success": True}
        )
    )
    return api, captured


class TestManualControlPayload:
    """async_set_manual_control payload shapes (recorded Hops contract)."""

    def test_default_on_payload_is_byte_identical(self) -> None:
        """(b) No boost: the payload matches today's shape exactly."""
        api, captured = _api()
        asyncio.run(
            api.async_set_manual_control(3, 21.5, power="ON", termination_type="MANUAL")
        )
        assert captured["method"] == "POST"
        assert captured["endpoint"] == "rooms/3/manualControl"
        payload = captured["json_data"]
        # Byte-pin incl. key order: power, isBoost, temperature (recordings).
        assert list(payload["setting"].keys()) == ["power", "isBoost", "temperature"]
        assert payload == {
            "setting": {
                "power": "ON",
                "isBoost": False,
                "temperature": {"value": 21.5},
            },
            "termination": {"type": "MANUAL"},
        }

    def test_boost_on_with_timer_sends_is_boost_true(self) -> None:
        """(a) boost=true sends isBoost: true with the TIMER termination intact."""
        api, captured = _api()
        asyncio.run(
            api.async_set_manual_control(
                3,
                TEMP_MAX_HEATING_X,
                power="ON",
                termination_type="TIMER",
                duration_seconds=900,
                is_boost=True,
            )
        )
        payload = captured["json_data"]
        assert payload["setting"]["isBoost"] is True
        assert payload["setting"]["temperature"] == {"value": 30.0}
        assert payload["termination"] == {"type": "TIMER", "durationInSeconds": 900}

    def test_boost_with_power_off_sends_is_boost_false(self) -> None:
        """(c) boost=true + power OFF: isBoost stays false, never true with OFF."""
        api, captured = _api()
        asyncio.run(
            api.async_set_manual_control(
                3, None, power="OFF", termination_type="MANUAL", is_boost=True
            )
        )
        payload = captured["json_data"]
        assert payload["setting"]["power"] == "OFF"
        assert payload["setting"]["isBoost"] is False
        assert "temperature" not in payload["setting"]

    def test_default_off_payload_keeps_recorded_shape(self) -> None:
        """OFF keeps the recorded shape: isBoost: false and no temperature."""
        api, captured = _api()
        asyncio.run(api.async_set_manual_control(3, None, power="OFF"))
        payload = captured["json_data"]
        assert payload["setting"]["isBoost"] is False
        assert "temperature" not in payload["setting"]


def _heating_zone() -> Any:
    """Minimal zones_meta entry resolving to a Tado X heating room."""
    return SimpleNamespace(id=3, name="Living Room", type="HEATING", room_id=3)


@pytest.mark.parametrize(("is_boost", "expect_flag"), [(False, False), (True, True)])
def test_build_overlay_data_carries_boost_flag(
    is_boost: bool, expect_flag: bool
) -> None:
    """Builder puts isBoost into the merged setting only when requested."""
    data = build_overlay_data(
        zone_id=3,
        zones_meta={3: _heating_zone()},
        power="ON",
        temperature=25.0,
        duration=15,
        overlay_mode="timer",
        is_boost=is_boost,
    )
    if expect_flag:
        assert data["setting"]["isBoost"] is True
    else:
        assert "isBoost" not in data["setting"]


def test_build_overlay_data_explicit_temperature_survives_boost() -> None:
    """(d) User temperature wins over the boost default."""
    data = build_overlay_data(
        zone_id=3,
        zones_meta={3: _heating_zone()},
        power="ON",
        temperature=22.5,
        overlay_mode="manual",
        is_boost=True,
    )
    assert data["setting"]["isBoost"] is True
    assert data["setting"]["temperature"]["celsius"] == 22.5


def test_build_overlay_data_classic_zone_never_gets_is_boost() -> None:
    """S2: classic (v3) zones never carry isBoost, even when requested."""
    zones_meta: dict[int, Any] = {
        5: SimpleNamespace(id=5, name="Classic Room", type="HEATING")
    }
    data = build_overlay_data(
        zone_id=5,
        zones_meta=zones_meta,
        power="ON",
        temperature=21.0,
        overlay_mode="manual",
        is_boost=True,
    )
    assert "isBoost" not in data["setting"]


def _boost_coordinator(generation: str = "x") -> tuple[MagicMock, AsyncMock]:
    """Coordinator mock for _execute_set_mode with one X heating zone."""
    coordinator = MagicMock()
    coordinator.generation = generation
    coordinator.zones_meta = {3: _heating_zone()}
    coordinator.async_set_multiple_zone_overlays = AsyncMock()
    return coordinator, coordinator.async_set_multiple_zone_overlays


def test_services_boost_defaults_to_max_heating_x() -> None:
    """(e) boost without temperature resolves to 30.0 for X heating."""

    coordinator, overlay_mock = _boost_coordinator()
    asyncio.run(
        services._execute_set_mode(
            coordinator,
            [3],
            {
                "operation_mode": "heat",
                "temperature": None,
                "duration": 15,
                "overlay": "timer",
                "boost": True,
                "refresh_after": False,
            },
        )
    )

    kwargs = overlay_mock.call_args.kwargs
    assert kwargs["is_boost"] is True
    assert kwargs["temperature"] == TEMP_MAX_HEATING_X


def test_services_boost_keeps_user_temperature() -> None:
    """(d, service layer) Explicit temperature is kept with boost=true."""

    coordinator, overlay_mock = _boost_coordinator()
    asyncio.run(
        services._execute_set_mode(
            coordinator,
            [3],
            {
                "operation_mode": "heat",
                "temperature": 23.0,
                "duration": None,
                "overlay": "manual",
                "boost": True,
                "refresh_after": False,
            },
        )
    )

    kwargs = overlay_mock.call_args.kwargs
    assert kwargs["is_boost"] is True
    assert kwargs["temperature"] == 23.0


def test_services_boost_ignored_on_classic_generation() -> None:
    """Classic homes never see isBoost — the flag is dropped before the coordinator."""

    coordinator, overlay_mock = _boost_coordinator(generation="v3")
    asyncio.run(
        services._execute_set_mode(
            coordinator,
            [3],
            {
                "operation_mode": "heat",
                "temperature": None,
                "duration": None,
                "overlay": "manual",
                "boost": True,
                "refresh_after": False,
            },
        )
    )

    kwargs = overlay_mock.call_args.kwargs
    assert kwargs["is_boost"] is False


def _make_executor() -> tuple[TadoXExecutor, Any, Any]:
    """Executor with a stubbed coordinator (no dummy/active zones) and bridge."""
    executor = TadoXExecutor(MagicMock(), MagicMock())
    coord: Any = executor.coordinator
    coord.get_active_zones.return_value = []
    coord.dummy_handler = None
    coord.generation = "x"
    coord.offline_fallback.active = False
    coord.optimistic = MagicMock()
    coord.async_update_listeners = MagicMock()
    coord.api_manager = MagicMock()
    bridge: Any = executor.bridge
    bridge.async_set_manual_control = AsyncMock()
    return executor, coord, bridge


def test_todox_executor_passes_boost_flag_to_bridge() -> None:
    """Merged 'isBoost': true lands in the bridge manualControl call."""

    executor, _coord, bridge = _make_executor()
    merged = {
        "zones": {
            3: {
                "setting": {
                    "power": "ON",
                    "temperature": {"celsius": 30.0},
                    "isBoost": True,
                },
                "termination": {
                    "typeSkillBasedApp": "TIMER",
                    "durationInSeconds": 900,
                },
            }
        },
        "rollback_zones": {},
    }

    asyncio.run(executor._execute_zone_actions(merged))

    kwargs = bridge.async_set_manual_control.call_args.kwargs
    assert kwargs["is_boost"] is True
    assert kwargs["termination_type"] == "TIMER"
    assert kwargs["duration_seconds"] == 900


def test_tadox_executor_no_boost_by_default() -> None:
    """Plain overlays pass is_boost=False, byte-compat with today."""

    executor, _coord, bridge = _make_executor()
    merged = {
        "zones": {
            3: {
                "setting": {"power": "ON", "temperature": {"celsius": 21.5}},
                "termination": {"typeSkillBasedApp": "MANUAL"},
            }
        },
        "rollback_zones": {},
    }

    asyncio.run(executor._execute_zone_actions(merged))

    kwargs = bridge.async_set_manual_control.call_args.kwargs
    assert kwargs["is_boost"] is False


@pytest.mark.parametrize(
    "termination",
    [
        {"typeSkillBasedApp": "TIMER", "durationInSeconds": 1200},
        {"type": "TIMER", "durationInSeconds": 1200},
    ],
)
def test_tadox_executor_keeps_single_room_timer_at_boost_temp(
    termination: dict[str, Any],
) -> None:
    """The only heating room's timed setpoint at 25 °C keeps its room and timer."""
    executor, coord, bridge = _make_executor()
    coord.get_active_zones.return_value = [3]
    bridge.async_boost_all = AsyncMock()
    merged = {
        "zones": {
            3: {
                "setting": {"power": "ON", "temperature": {"celsius": 25.0}},
                "termination": termination,
            }
        },
        "rollback_zones": {},
    }

    asyncio.run(executor._execute_zone_actions(merged))

    bridge.async_boost_all.assert_not_awaited()
    bridge.async_set_manual_control.assert_awaited_once_with(
        3,
        25.0,
        power="ON",
        termination_type="TIMER",
        duration_seconds=1200,
        is_boost=False,
    )


def test_tadox_executor_single_room_manual_at_boost_temp_still_folds() -> None:
    """A single MANUAL 25 °C command has no timer to lose: house boost stays."""
    executor, coord, bridge = _make_executor()
    coord.get_active_zones.return_value = [3]
    bridge.async_boost_all = AsyncMock()
    merged = {
        "zones": {
            3: {
                "setting": {"power": "ON", "temperature": {"celsius": 25.0}},
                "termination": {"typeSkillBasedApp": "MANUAL"},
            }
        },
        "rollback_zones": {},
    }

    asyncio.run(executor._execute_zone_actions(merged))

    bridge.async_boost_all.assert_awaited_once()
    bridge.async_set_manual_control.assert_not_awaited()


def test_tadox_executor_preserves_single_room_off_timer() -> None:
    """A timed off in the only active heating room still needs its duration."""
    executor, coord, _bridge = _make_executor()
    coord.get_active_zones.return_value = [3]
    api, _captured = _api()
    executor.bridge = api
    overlay = build_overlay_data(
        zone_id=3,
        zones_meta={3: _heating_zone()},
        power="OFF",
        duration=20,
        overlay_mode="timer",
    )

    asyncio.run(executor._execute_zone_actions({"zones": {3: overlay}}))

    api._request.assert_awaited_once_with(
        "POST",
        "rooms/3/manualControl",
        json_data={
            "setting": {"power": "OFF", "isBoost": False},
            "termination": {"type": "TIMER", "durationInSeconds": 1200},
        },
    )


def test_tadox_executor_never_folds_boost_into_quick_action() -> None:
    """S1 regression: isBoost zones keep their per-room manualControl.

    A batch where every heating room wants power ON at BOOST_MODE_TEMP
    normally folds into one house-wide quickActions/boost — which has its
    own termination semantics and would silently drop the requested
    TIMER. Client-set isBoost zones must never be covered by that call.
    """

    executor, coord, bridge = _make_executor()
    # All heating rooms in the home want the boost temperature.
    coord.get_active_zones.return_value = [3, 4]
    boost_overlay = {
        "setting": {
            "power": "ON",
            "temperature": {"celsius": 25.0},
            "isBoost": True,
        },
        "termination": {"typeSkillBasedApp": "TIMER", "durationInSeconds": 900},
    }
    assert (
        executor._infer_quick_action({3: boost_overlay, 4: dict(boost_overlay)}, [3, 4])
        is None
    )

    # End to end: one manualControl per room, no quick action.
    merged = {
        "zones": {3: dict(boost_overlay), 4: dict(boost_overlay)},
        "rollback_zones": {},
    }
    asyncio.run(executor._execute_zone_actions(merged))

    assert bridge.async_set_manual_control.await_count == 2
    for call in bridge.async_set_manual_control.await_args_list:
        assert call.kwargs["is_boost"] is True
        assert call.kwargs["termination_type"] == "TIMER"


def test_services_boost_ignored_on_non_heating_zone() -> None:
    """N5: boost=true on an AC zone is debug-logged, ignored, plain payload."""

    coordinator = MagicMock()
    coordinator.generation = "x"
    coordinator.zones_meta = {
        7: SimpleNamespace(id=7, name="Office AC", type="AIR_CONDITIONING", room_id=7)
    }
    coordinator.async_set_multiple_zone_overlays = AsyncMock()

    asyncio.run(
        services._execute_set_mode(
            coordinator,
            [7],
            {
                "operation_mode": "cool",
                "temperature": None,
                "duration": None,
                "overlay": "manual",
                "boost": True,
                "refresh_after": False,
            },
        )
    )

    kwargs = coordinator.async_set_multiple_zone_overlays.call_args.kwargs
    assert kwargs["is_boost"] is False
    # No temperature default was injected either.
    assert kwargs["temperature"] is None
