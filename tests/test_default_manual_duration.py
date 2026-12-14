"""Tests for the default duration of device-originated overrides."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.exceptions import ServiceValidationError
from tadoasync.const import HttpMethod

from custom_components.tado_hijack import services
from custom_components.tado_hijack.coordinator import TadoDataUpdateCoordinator
from custom_components.tado_hijack.helpers.client import TadoHijackClient


def test_client_writes_the_classic_default_overlay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = object.__new__(TadoHijackClient)
    client._home_id = 42
    request = AsyncMock()
    monkeypatch.setattr(client, "_request", request)

    asyncio.run(client.set_zone_default_overlay(8, {"type": "MANUAL"}))

    request.assert_awaited_once_with(
        "homes/42/zones/8/defaultOverlay",
        data={"terminationCondition": {"type": "MANUAL"}},
        method=HttpMethod.PUT,
    )


def _handler(
    monkeypatch: pytest.MonkeyPatch,
    mapping: dict[Any, list[int]],
    name: str = "set_default_manual_duration",
) -> Any:
    register = Mock()
    hass = SimpleNamespace(data={}, services=SimpleNamespace(async_register=register))
    monkeypatch.setattr(services, "_coord_zones_for_entities", lambda *_args: mapping)
    asyncio.run(services.async_setup_services(cast(Any, hass)))
    return next(
        call.args[2] for call in register.call_args_list if call.args[1] == name
    )


def _coordinator(readback: str = "MANUAL", generation: str = "classic") -> Any:
    class Coordinator:
        async_get_device_override_default = (
            TadoDataUpdateCoordinator.async_get_device_override_default
        )
        async_set_device_override_default = (
            TadoDataUpdateCoordinator.async_set_device_override_default
        )

        def __init__(self) -> None:
            self.generation = generation
            self.config_entry = SimpleNamespace(entry_id="entry")
            self._default_termination = {3: {"typeSkillBasedApp": "TADO_MODE"}}
            self._default_termination_locks: dict[int, asyncio.Lock] = {}
            self.client = SimpleNamespace(
                set_zone_default_overlay=AsyncMock(),
                get_zone_default_overlay=AsyncMock(
                    return_value={"terminationCondition": {"type": readback}}
                ),
            )

    return Coordinator()


def test_all_targets_validated_before_writing(monkeypatch: pytest.MonkeyPatch) -> None:
    coord = _coordinator()
    handler = _handler(monkeypatch, {coord: [3]})
    call = SimpleNamespace(data={"entity_id": ["climate.bad", "climate.missing"]})
    with pytest.raises(ServiceValidationError, match="could not be resolved"):
        asyncio.run(handler(call))
    coord.client.set_zone_default_overlay.assert_not_awaited()


def test_tado_x_rejected_before_writing(monkeypatch: pytest.MonkeyPatch) -> None:
    coord = _coordinator(generation="x")
    handler = _handler(monkeypatch, {coord: [3]})
    with pytest.raises(ServiceValidationError, match="Tado Classic"):
        asyncio.run(handler(SimpleNamespace(data={"entity_id": ["climate.bad"]})))
    coord.client.set_zone_default_overlay.assert_not_awaited()


def test_successful_write_caches_manual_without_readback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coord = _coordinator()
    handler = _handler(monkeypatch, {coord: [3]})
    asyncio.run(handler(SimpleNamespace(data={"entity_id": ["climate.bad"]})))
    coord.client.set_zone_default_overlay.assert_awaited_once_with(
        3, {"type": "MANUAL"}
    )
    coord.client.get_zone_default_overlay.assert_not_awaited()
    assert coord._default_termination[3] == {"typeSkillBasedApp": "MANUAL"}


def test_multiple_zones_are_written_and_cached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coord = _coordinator()
    coord._default_termination[4] = {"type": "TADO_MODE"}
    handler = _handler(monkeypatch, {coord: [3, 4]})
    asyncio.run(
        handler(SimpleNamespace(data={"entity_id": ["climate.bad", "climate.kitchen"]}))
    )
    assert [
        call.args[0] for call in coord.client.set_zone_default_overlay.await_args_list
    ] == [3, 4]
    coord.client.get_zone_default_overlay.assert_not_awaited()
    assert coord._default_termination == {
        3: {"typeSkillBasedApp": "MANUAL"},
        4: {"typeSkillBasedApp": "MANUAL"},
    }


def test_failed_write_does_not_leave_a_stale_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coord = _coordinator()
    coord.client.set_zone_default_overlay.side_effect = TimeoutError("write timed out")
    handler = _handler(monkeypatch, {coord: [3]})
    with pytest.raises(TimeoutError):
        asyncio.run(handler(SimpleNamespace(data={"entity_id": ["climate.bad"]})))
    assert 3 not in coord._default_termination


def test_failed_later_write_keeps_only_confirmed_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coord = _coordinator()
    coord._default_termination[4] = {"typeSkillBasedApp": "TADO_MODE"}
    coord.client.set_zone_default_overlay.side_effect = [None, TimeoutError("timeout")]
    handler = _handler(monkeypatch, {coord: [3, 4]})
    with pytest.raises(TimeoutError):
        asyncio.run(
            handler(SimpleNamespace(data={"entity_id": ["climate.a", "climate.b"]}))
        )
    assert coord._default_termination == {3: {"typeSkillBasedApp": "MANUAL"}}
    coord.client.get_zone_default_overlay.assert_not_awaited()


@pytest.mark.parametrize(
    ("mode", "seconds", "expected"),
    [
        ("manual", None, {"type": "MANUAL"}),
        ("next_block", None, {"type": "TADO_MODE"}),
        ("timer", 3600, {"type": "TIMER", "durationInSeconds": 3600}),
    ],
)
def test_set_device_defaults(
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    seconds: int | None,
    expected: dict[str, str | int],
) -> None:
    coord = _coordinator()
    handler = _handler(monkeypatch, {coord: [3]}, "set_device_override_default")
    data: dict[str, Any] = {"entity_id": ["climate.room"], "mode": mode}
    if seconds is not None:
        data["duration_seconds"] = seconds
    asyncio.run(handler(SimpleNamespace(data=data)))
    coord.client.set_zone_default_overlay.assert_awaited_once_with(3, expected)
    coord.client.get_zone_default_overlay.assert_not_awaited()
    assert coord._default_termination[3]["typeSkillBasedApp"] == expected["type"]
    if seconds:
        assert coord._default_termination[3]["durationInSeconds"] == seconds


@pytest.mark.parametrize(
    "mode,seconds",
    [("timer", None), ("timer", 0), ("timer", True), ("manual", 5), ("bad", None)],
)
def test_invalid_device_defaults_never_write(
    monkeypatch: pytest.MonkeyPatch, mode: str, seconds: int | bool | None
) -> None:
    coord = _coordinator()
    handler = _handler(monkeypatch, {coord: [3]}, "set_device_override_default")
    data: dict[str, Any] = {"entity_id": ["climate.room"], "mode": mode}
    if seconds is not None:
        data["duration_seconds"] = seconds
    with pytest.raises(ServiceValidationError):
        asyncio.run(handler(SimpleNamespace(data=data)))
    coord.client.set_zone_default_overlay.assert_not_awaited()


def test_read_default_cache_and_forced_refresh(monkeypatch: pytest.MonkeyPatch) -> None:
    coord = _coordinator()
    coord._default_termination[3] = {"typeSkillBasedApp": "TADO_MODE"}
    handler = _handler(monkeypatch, {coord: [3]}, "get_device_override_default")
    cached = asyncio.run(handler(SimpleNamespace(data={"entity_id": "climate.room"})))
    assert cached["zones"][0]["mode"] == "next_block"
    assert cached["zones"][0]["source"] == "cache"
    coord.client.get_zone_default_overlay.assert_not_awaited()
    refreshed = asyncio.run(
        handler(SimpleNamespace(data={"entity_id": "climate.room", "refresh": True}))
    )
    assert refreshed["zones"][0]["mode"] == "manual"
    assert refreshed["zones"][0]["source"] == "cloud"
    assert coord._default_termination[3] == {"typeSkillBasedApp": "MANUAL"}


def test_read_invalid_timer_does_not_guess(monkeypatch: pytest.MonkeyPatch) -> None:
    coord = _coordinator()
    coord.client.get_zone_default_overlay.return_value = {
        "terminationCondition": {"type": "TIMER"}
    }
    handler = _handler(monkeypatch, {coord: [3]}, "get_device_override_default")
    with pytest.raises(ServiceValidationError, match="Invalid timer"):
        asyncio.run(
            handler(
                SimpleNamespace(data={"entity_id": "climate.room", "refresh": True})
            )
        )


def test_duplicate_entities_for_one_room_are_written_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coord = _coordinator()
    handler = _handler(monkeypatch, {coord: [3, 3]}, "set_device_override_default")
    asyncio.run(
        handler(
            SimpleNamespace(
                data={"entity_id": ["climate.a", "climate.b"], "mode": "manual"}
            )
        )
    )
    coord.client.set_zone_default_overlay.assert_awaited_once_with(
        3, {"type": "MANUAL"}
    )


def test_room_default_read_and_write_are_serialized() -> None:
    async def scenario() -> None:
        coord = _coordinator()
        coord._default_termination.clear()
        read_started, finish_read = asyncio.Event(), asyncio.Event()

        async def old_read(_zone_id: int) -> dict[str, Any]:
            read_started.set()
            await finish_read.wait()
            return {"terminationCondition": {"type": "TADO_MODE"}}

        coord.client.get_zone_default_overlay.side_effect = old_read
        read = asyncio.create_task(
            TadoDataUpdateCoordinator.async_default_termination(coord, 3)
        )
        await read_started.wait()
        write = asyncio.create_task(
            coord.async_set_device_override_default(3, {"type": "MANUAL"})
        )
        await asyncio.sleep(0)
        coord.client.set_zone_default_overlay.assert_not_awaited()
        finish_read.set()
        assert await read == {"typeSkillBasedApp": "TADO_MODE"}
        await write
        assert coord._default_termination[3] == {"typeSkillBasedApp": "MANUAL"}

    asyncio.run(scenario())


def test_competing_default_writes_are_serialized() -> None:
    async def scenario() -> None:
        coord = _coordinator()
        started, finish = asyncio.Event(), asyncio.Event()

        async def write(_zone_id: int, condition: dict[str, Any]) -> None:
            if condition["type"] == "MANUAL":
                started.set()
                await finish.wait()

        coord.client.set_zone_default_overlay.side_effect = write
        first = asyncio.create_task(
            coord.async_set_device_override_default(3, {"type": "MANUAL"})
        )
        await started.wait()
        second = asyncio.create_task(
            coord.async_set_device_override_default(3, {"type": "TADO_MODE"})
        )
        await asyncio.sleep(0)
        assert coord.client.set_zone_default_overlay.await_count == 1
        finish.set()
        await asyncio.gather(first, second)
        assert coord._default_termination[3] == {"typeSkillBasedApp": "TADO_MODE"}

    asyncio.run(scenario())


def test_read_next_time_block_default(monkeypatch: pytest.MonkeyPatch) -> None:
    coord = _coordinator(readback="NEXT_TIME_BLOCK")
    handler = _handler(monkeypatch, {coord: [3]}, "get_device_override_default")
    result = asyncio.run(
        handler(SimpleNamespace(data={"entity_id": "climate.room", "refresh": True}))
    )
    assert result["zones"][0]["mode"] == "next_block"
    assert result["zones"][0]["source"] == "cloud"
