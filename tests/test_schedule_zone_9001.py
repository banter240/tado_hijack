"""Classic 9001 guard for schedule/timetable fetches (issue #242 side note)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from custom_components.tado_hijack.const import (
    GEN_CLASSIC,
    GEN_X,
    TADOX_VIRTUAL_HOT_WATER_ZONE_ID,
)
from custom_components.tado_hijack.helpers.schedule import (
    schedule_capable_zone_ids,
)


def _coordinator(generation: str, zone_types: dict[int, str]) -> MagicMock:
    coord = MagicMock()
    coord.generation = generation
    coord.config_entry = SimpleNamespace(
        data={}, entry_id="test", data_get=lambda *_: None
    )
    coord.zones_meta = {
        zid: SimpleNamespace(id=zid, type=ztype) for zid, ztype in zone_types.items()
    }
    return coord


def _classic_coordinator() -> MagicMock:
    return _coordinator(
        GEN_CLASSIC,
        {1: "HEATING", 2: "HOT_WATER", 3: "AIR_CONDITIONING"},
    )


def test_classic_never_lists_virtual_hot_water_zone() -> None:
    """The virtual 9001 zone is Tado X-only and must not hit classic v2 APIs."""
    coord = _classic_coordinator()
    # Simulate a leaked/stale 9001 entry in classic zones_meta.
    coord.zones_meta[TADOX_VIRTUAL_HOT_WATER_ZONE_ID] = SimpleNamespace(
        id=TADOX_VIRTUAL_HOT_WATER_ZONE_ID, type=None
    )
    ids = schedule_capable_zone_ids(coord)
    assert TADOX_VIRTUAL_HOT_WATER_ZONE_ID not in ids
    assert 1 in ids and 2 in ids


def test_classic_without_leak_is_unchanged() -> None:
    """Normal classic homes list heating and hot water, nothing virtual."""
    ids = schedule_capable_zone_ids(_classic_coordinator())
    assert sorted(ids) == [1, 2, 3]


def test_x_appends_virtual_hot_water_zone() -> None:
    """Tado X keeps appending the virtual hot-water zone when controllable."""
    coord = _coordinator(GEN_X, {1: "HEATING"})
    state = SimpleNamespace(is_controllable=True)
    data = SimpleNamespace(zone_states={str(TADOX_VIRTUAL_HOT_WATER_ZONE_ID): state})
    coord.data = data
    ids = schedule_capable_zone_ids(coord)
    assert TADOX_VIRTUAL_HOT_WATER_ZONE_ID in ids


def test_x_skips_uncontrollable_virtual_hot_water() -> None:
    """A non-controllable programmer adds no virtual hot-water plan zone."""
    coord = _coordinator(GEN_X, {1: "HEATING"})
    state = SimpleNamespace(is_controllable=False)
    coord.data = SimpleNamespace(
        zone_states={str(TADOX_VIRTUAL_HOT_WATER_ZONE_ID): state}
    )
    assert schedule_capable_zone_ids(coord) == [1]
