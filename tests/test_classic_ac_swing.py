"""Swing fields for Classic AC overlays follow the selected mode's capabilities."""

from __future__ import annotations

import asyncio
from types import MethodType, SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, Mock

from homeassistant.components.climate import HVACMode

from custom_components.tado_hijack.climate_entity import TadoAirConditioning
from custom_components.tado_hijack.coordinator import TadoDataUpdateCoordinator
from custom_components.tado_hijack.helpers import ac_overlay
from custom_components.tado_hijack.helpers.data_manager import TadoDataManager
from custom_components.tado_hijack.helpers.tadov3.action_provider import (
    TadoV3ActionProvider,
)
from custom_components.tado_hijack.helpers.tadov3.capabilities import (
    classic_cache_needs_refresh,
    dump_classic_capabilities,
    load_classic_capabilities,
)


def _caps(payload: dict[str, Any]) -> Any:
    return cast(Any, load_classic_capabilities(payload))


def _mode_swing(caps: Any, mode: str = "cool") -> Any:
    return getattr(caps, mode).swing


def _coord(last_swing: str | None = None) -> TadoDataUpdateCoordinator:
    coord = cast(Any, TadoDataUpdateCoordinator.__new__(TadoDataUpdateCoordinator))
    coord.optimistic = None
    coord._last_ac_swing = {1: last_swing} if last_swing else {}
    return cast(TadoDataUpdateCoordinator, coord)


def _swing_fields(
    mode_caps: Any, setting: Any = None, last: str | None = None
) -> dict[str, Any]:
    return TadoDataUpdateCoordinator._build_ac_swing_fields(
        _coord(last), 1, mode_caps, setting
    )


def _swing_settings(
    mode_caps: Any, key: str, value: str, setting: Any = None
) -> dict[str, str]:
    provider = cast(Any, SimpleNamespace(coordinator=SimpleNamespace(optimistic=None)))
    state = SimpleNamespace(setting=setting) if setting is not None else None
    return TadoV3ActionProvider._build_ac_swing_settings(
        provider, mode_caps, key, value, state, 1
    )


def test_single_toggle_swing_survives_parse_and_cache() -> None:
    caps = _caps({"type": "AIR_CONDITIONING", "COOL": {"swing": ["OFF", "ON"]}})
    assert _mode_swing(caps) == ["OFF", "ON"]

    payload = dump_classic_capabilities(caps)
    assert payload["COOL"]["swing"] == ["OFF", "ON"]
    assert not classic_cache_needs_refresh(payload)

    restored = _caps(payload)
    assert _mode_swing(restored) == ["OFF", "ON"]


def test_stored_record_without_swing_key_is_refetched() -> None:
    assert classic_cache_needs_refresh(
        {"type": "AIR_CONDITIONING", "COOL": {"fanLevel": ["LEVEL1"]}}
    )
    assert not classic_cache_needs_refresh({"type": "HEATING"})


def test_dump_stores_null_swing_for_mode_without_it() -> None:
    caps = _caps({"type": "AIR_CONDITIONING", "COOL": {"fanLevel": ["LEVEL1"]}})
    payload = dump_classic_capabilities(caps)
    assert payload["COOL"]["swing"] is None
    assert _mode_swing(_caps(payload)) is None


def test_mode_without_swing_capability_sends_no_swing() -> None:
    caps = _caps(
        {
            "type": "AIR_CONDITIONING",
            "COOL": {"fanLevel": ["LEVEL1"]},
            "HEAT": {"swing": ["OFF", "ON"]},
        }
    )
    previous = SimpleNamespace(swing="ON", horizontal_swing="ON")
    assert _swing_fields(caps.cool, previous, last="ON") == {}
    assert _swing_settings(caps.cool, "temperature", "26", previous) == {}


def test_single_toggle_swing_defaults_to_off_and_uses_state() -> None:
    caps = _caps({"type": "AIR_CONDITIONING", "COOL": {"swing": ["OFF", "ON"]}})
    assert _swing_fields(caps.cool) == {"swing": "OFF"}
    assert _swing_fields(caps.cool, SimpleNamespace(swing="ON")) == {"swing": "ON"}
    assert _swing_fields(caps.cool, None, last="ON") == {"swing": "ON"}


def test_legacy_swing_selection_drives_single_swing_field() -> None:
    caps = _caps({"type": "AIR_CONDITIONING", "COOL": {"swing": ["OFF", "ON"]}})
    setting = SimpleNamespace(swing="OFF")
    assert _swing_settings(caps.cool, "vertical_swing", "ON", setting) == {
        "swing": "ON"
    }
    assert _swing_settings(caps.cool, "swing", "ON", setting) == {"swing": "ON"}


def test_axis_swing_wins_over_single_toggle() -> None:
    caps = _caps(
        {
            "type": "AIR_CONDITIONING",
            "COOL": {"swing": ["OFF", "ON"], "verticalSwing": ["OFF", "AUTO"]},
        }
    )
    assert _swing_fields(caps.cool, SimpleNamespace(vertical_swing="AUTO")) == {
        "verticalSwing": "AUTO"
    }
    assert _swing_settings(caps.cool, "swing", "ON") == {"verticalSwing": "OFF"}


def test_swing_mode_uses_running_mode_capabilities() -> None:
    caps = _caps(
        {
            "type": "AIR_CONDITIONING",
            "COOL": {"swing": ["OFF", "ON"]},
            "HEAT": {"verticalSwing": ["OFF", "AUTO"]},
        }
    )
    setter = AsyncMock()
    climate = cast(
        Any,
        SimpleNamespace(
            _zone_id=1,
            _physical_mode=lambda: HVACMode.HEAT,
            _current_state=None,
            _store_last_state=Mock(),
            _get_last_state=lambda key, default=None: "AUTO",
            tado_coordinator=SimpleNamespace(
                data=SimpleNamespace(capabilities={1: caps}),
                async_get_capabilities=AsyncMock(return_value=caps),
                async_set_ac_setting=setter,
                optimistic=SimpleNamespace(
                    get_vertical_swing=lambda zone_id: None,
                    get_horizontal_swing=lambda zone_id: None,
                ),
            ),
        ),
    )
    climate._mode_swing_capabilities = MethodType(
        TadoAirConditioning._mode_swing_capabilities, climate
    )

    assert climate._mode_swing_capabilities(caps) == {"vertical_swing": ["OFF", "AUTO"]}
    assert ac_overlay.swing_capabilities(
        ac_overlay.ac_mode_capabilities(caps, "cool")
    ) == {"swing": ["OFF", "ON"]}

    asyncio.run(TadoAirConditioning.async_set_swing_mode(climate, "AUTO"))
    setter.assert_awaited_once_with(1, "vertical_swing", "AUTO")


def test_swing_mode_routes_single_toggle_field() -> None:
    caps = _caps({"type": "AIR_CONDITIONING", "COOL": {"swing": ["OFF", "ON"]}})
    setter = AsyncMock()
    climate = cast(
        Any,
        SimpleNamespace(
            _zone_id=1,
            _physical_mode=lambda: HVACMode.COOL,
            tado_coordinator=SimpleNamespace(
                data=SimpleNamespace(capabilities={1: caps}),
                async_get_capabilities=AsyncMock(return_value=caps),
                async_set_ac_setting=setter,
            ),
        ),
    )
    climate._mode_swing_capabilities = MethodType(
        TadoAirConditioning._mode_swing_capabilities, climate
    )
    asyncio.run(TadoAirConditioning.async_set_swing_mode(climate, "ON"))
    setter.assert_awaited_once_with(1, "swing", "ON")


def test_restore_skips_pre_swing_ac_records() -> None:
    manager = cast(Any, SimpleNamespace(capabilities_cache={}))
    stored = {
        "zones": {
            "1": {"type": "AIR_CONDITIONING", "COOL": {"fanLevel": ["LEVEL1"]}},
            "2": {"type": "AIR_CONDITIONING", "COOL": {"swing": None}},
            "3": {"type": "HEATING"},
        }
    }
    assert TadoDataManager.restore_capabilities_cache(manager, stored) == 2
    assert manager.capabilities_cache.keys() == {2, 3}


def test_transient_capability_failure_waits_before_retry() -> None:
    caps = _caps({"type": "AIR_CONDITIONING", "COOL": {"swing": ["OFF", "ON"]}})
    fetch = AsyncMock(side_effect=[TimeoutError(), caps])
    manager = cast(
        Any,
        SimpleNamespace(
            capabilities_cache={},
            _capability_locks={},
            _capability_retry_after={},
            provider=SimpleNamespace(async_fetch_capabilities=fetch),
            coordinator=SimpleNamespace(
                generation="v3", _save_capabilities_cache=Mock()
            ),
        ),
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
