"""Regression tests for swing in Classic AC overlays."""

from __future__ import annotations

from types import SimpleNamespace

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
