"""Regression tests for swing in Classic AC overlays."""

from __future__ import annotations

import asyncio
from types import MethodType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

from custom_components.tado_hijack.climate_entity import TadoAirConditioning
from custom_components.tado_hijack.coordinator import TadoDataUpdateCoordinator
from custom_components.tado_hijack.helpers.classic_capabilities import (
    dump_classic_capabilities,
    load_classic_capabilities,
)
from custom_components.tado_hijack.helpers.data_manager import TadoDataManager
from custom_components.tado_hijack.helpers.tadov3.action_provider import (
    TadoV3ActionProvider,
)


def test_unsupported_swing_is_omitted_even_after_a_mode_change() -> None:
    caps = load_classic_capabilities(
        {
            "type": "AIR_CONDITIONING",
            "COOL": {"fanLevel": ["LEVEL1"]},
            "HEAT": {"swing": ["OFF", "ON"]},
        }
    )
    coord = SimpleNamespace(optimistic=None, _last_ac_swing={1: "ON"})
    previous = SimpleNamespace(swing="ON", horizontal_swing="ON")

    assert (
        TadoDataUpdateCoordinator._build_ac_swing_fields(coord, 1, caps.cool, previous)
        == {}
    )
    provider = SimpleNamespace(coordinator=coord)
    assert (
        TadoV3ActionProvider._build_ac_swing_settings(
            provider,
            caps.cool,
            "temperature",
            "26",
            SimpleNamespace(setting=previous),
            1,
        )
        == {}
    )


def test_single_swing_survives_cache_and_defaults_to_off() -> None:
    first = load_classic_capabilities(
        {
            "type": "AIR_CONDITIONING",
            "COOL": {"swing": ["OFF", "ON"]},
            "HEAT": {"fanLevel": ["LEVEL1"]},
        }
    )
    payload = dump_classic_capabilities(first)
    cache = SimpleNamespace(capabilities_cache={})
    assert (
        TadoDataManager.restore_capabilities_cache(cache, {"zones": {"1": payload}})
        == 1
    )
    caps = cache.capabilities_cache[1]
    coord = SimpleNamespace(optimistic=None, _last_ac_swing={})
    assert TadoDataUpdateCoordinator._build_ac_swing_fields(
        coord, 1, caps.cool, None
    ) == {"swing": "OFF"}
    assert TadoDataUpdateCoordinator._build_ac_swing_fields(
        coord, 1, caps.cool, SimpleNamespace(swing="ON")
    ) == {"swing": "ON"}
    assert (
        TadoDataUpdateCoordinator._build_ac_swing_fields(coord, 1, caps.heat, None)
        == {}
    )


def test_axis_swing_uses_supported_modes() -> None:
    caps = load_classic_capabilities(
        {"type": "AIR_CONDITIONING", "COOL": {"verticalSwing": ["OFF", "AUTO"]}}
    )
    coord = SimpleNamespace(optimistic=None, _last_ac_swing={})
    assert TadoDataUpdateCoordinator._build_ac_swing_fields(
        coord, 1, caps.cool, SimpleNamespace(vertical_swing="AUTO")
    ) == {"verticalSwing": "AUTO"}


def test_legacy_cache_refetches_ac_only() -> None:
    cache = SimpleNamespace(capabilities_cache={})
    stored = {
        "zones": {
            "1": {"type": "AIR_CONDITIONING", "COOL": {"fanLevel": ["LEVEL1"]}},
            "2": {"type": "HEATING"},
        }
    }
    assert TadoDataManager.restore_capabilities_cache(cache, stored) == 1
    assert cache.capabilities_cache.keys() == {2}


def test_legacy_swing_selection_targets_single_swing_field() -> None:
    caps = load_classic_capabilities(
        {"type": "AIR_CONDITIONING", "COOL": {"swing": ["OFF", "ON"]}}
    )
    setter = AsyncMock()
    climate = SimpleNamespace(
        _zone_id=1,
        _get_mode_swing_capabilities=lambda value: {"swing": value.cool.swing},
        tado_coordinator=SimpleNamespace(
            async_get_capabilities=AsyncMock(return_value=caps),
            async_set_ac_setting=setter,
        ),
    )
    asyncio.run(TadoAirConditioning.async_set_swing_mode(climate, "ON"))
    setter.assert_awaited_once_with(1, "swing", "ON")

    provider = SimpleNamespace(coordinator=SimpleNamespace(optimistic=None))
    state = SimpleNamespace(setting=SimpleNamespace(swing="OFF"))
    assert TadoV3ActionProvider._build_ac_swing_settings(
        provider, caps.cool, "swing", "ON", state, 1
    ) == {"swing": "ON"}


def test_mixed_capabilities_send_only_independent_axes() -> None:
    caps = load_classic_capabilities(
        {
            "type": "AIR_CONDITIONING",
            "COOL": {"swing": ["OFF", "ON"], "verticalSwing": ["OFF", "AUTO"]},
        }
    )
    provider = SimpleNamespace(coordinator=SimpleNamespace(optimistic=None))
    assert TadoV3ActionProvider._build_ac_swing_settings(
        provider, caps.cool, "vertical_swing", "AUTO", None, 1
    ) == {"verticalSwing": "AUTO"}


def test_transient_capability_error_is_retried_after_cooldown() -> None:
    caps = load_classic_capabilities(
        {"type": "AIR_CONDITIONING", "COOL": {"swing": ["OFF", "ON"]}}
    )
    fetch = AsyncMock(side_effect=[TimeoutError(), caps])
    manager = SimpleNamespace(
        capabilities_cache={},
        _capability_locks={},
        _capability_retry_after={},
        provider=SimpleNamespace(async_fetch_capabilities=fetch),
        coordinator=SimpleNamespace(generation="v3", _save_capabilities_cache=Mock()),
    )
    manager._fetch_capabilities = MethodType(
        TadoDataManager._fetch_capabilities, manager
    )
    manager._capabilities_need_fetch = MethodType(
        TadoDataManager._capabilities_need_fetch, manager
    )

    async def check() -> None:
        assert await TadoDataManager.async_get_capabilities(manager, 1) is None
        assert await TadoDataManager.async_get_capabilities(manager, 1) is None
        assert fetch.await_count == 1
        manager._capability_retry_after[1] = 0
        assert await TadoDataManager.async_get_capabilities(manager, 1) is caps
        assert fetch.await_count == 2

    asyncio.run(check())
