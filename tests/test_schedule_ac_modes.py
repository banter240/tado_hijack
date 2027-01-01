"""AC schedule blocks carry their mode and a temperature only where one is used (#254)."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.util import dt as dt_util

from custom_components.tado_hijack.const import GEN_CLASSIC, GEN_X
from custom_components.tado_hijack.helpers.schedule import (
    blocks_as_service,
    blocks_from_schedule_state,
    build_classic_blocks,
    build_x_payload,
    ensure_zone_can_run_modes,
    iter_plan_blocks,
    next_setting_change,
    parse_blocks,
    parse_classic_plan,
    parse_x_plan,
    plan_span_mode,
)


def classic_block(setting: dict[str, Any]) -> dict[str, Any]:
    return {
        "dayType": "THURSDAY",
        "start": "00:00",
        "end": "08:00",
        "geolocationOverride": False,
        "setting": setting,
    }


def x_payload(*settings: dict[str, Any]) -> dict[str, Any]:
    return {
        "dayType": "THURSDAY",
        "daySchedule": [
            {"start": "00:00", "end": "08:00", "dayType": "THURSDAY", "setting": s}
            for s in settings
        ],
    }


def _state(entries: list[dict[str, Any]]) -> Any:
    return SimpleNamespace(attributes={"monday": entries})


def test_classic_plan_keeps_dry_block_without_temperature() -> None:
    days = parse_classic_plan(
        [
            classic_block({"type": "AIR_CONDITIONING", "power": "ON", "mode": "DRY"}),
            classic_block({"type": "AIR_CONDITIONING", "power": "OFF"}),
        ]
    )
    blocks = days["THURSDAY"]
    assert len(blocks) == 2
    assert blocks[0]["power"] == "ON"
    assert blocks[0]["temperature"] is None
    assert blocks[0]["mode"] == "DRY"
    assert blocks[1]["power"] == "OFF"
    assert "mode" not in blocks[1]


def test_classic_plan_keeps_fan_block_without_temperature() -> None:
    days = parse_classic_plan(
        [classic_block({"type": "AIR_CONDITIONING", "power": "ON", "mode": "fan"})]
    )
    blocks = days["THURSDAY"]
    assert len(blocks) == 1
    assert blocks[0]["power"] == "ON"
    assert blocks[0]["temperature"] is None
    assert blocks[0]["mode"] == "FAN"


def test_classic_plan_still_skips_cool_block_without_temperature() -> None:
    days = parse_classic_plan(
        [classic_block({"type": "AIR_CONDITIONING", "power": "ON", "mode": "COOL"})]
    )
    assert days == {}


def test_classic_plan_keeps_auto_block_without_temperature() -> None:
    days = parse_classic_plan(
        [classic_block({"type": "AIR_CONDITIONING", "power": "ON", "mode": "auto"})]
    )
    blocks = days["THURSDAY"]
    assert len(blocks) == 1
    assert blocks[0]["power"] == "ON"
    assert blocks[0]["temperature"] is None
    assert blocks[0]["mode"] == "AUTO"


def test_classic_plan_keeps_cool_block_with_temperature_and_mode() -> None:
    days = parse_classic_plan(
        [
            classic_block(
                {
                    "type": "AIR_CONDITIONING",
                    "power": "ON",
                    "mode": "COOL",
                    "temperature": {"celsius": 20},
                }
            )
        ]
    )
    blocks = days["THURSDAY"]
    assert len(blocks) == 1
    assert blocks[0]["temperature"] == 20
    assert blocks[0]["mode"] == "COOL"


def test_x_plan_keeps_dry_block_and_skips_cool_block() -> None:
    days = parse_x_plan(
        x_payload(
            {"power": "ON", "mode": "DRY"},
            {"power": "ON", "mode": "COOL"},
        )
    )
    assert days == {
        "THURSDAY": [
            {
                "start_min": 0,
                "end_min": 480,
                "power": "ON",
                "temperature": None,
                "geolocation_override": False,
                "mode": "DRY",
            }
        ]
    }


def test_zone_gate_rejects_modes_where_they_cannot_run() -> None:
    blocks = parse_blocks(
        [{"start": "00:00", "end": "08:00", "power": "ON", "mode": "DRY"}]
    )
    with pytest.raises(ValueError, match="air-conditioning zone"):
        ensure_zone_can_run_modes(blocks, zone_type="HEATING", generation=GEN_CLASSIC)
    ensure_zone_can_run_modes(
        blocks, zone_type="AIR_CONDITIONING", generation=GEN_CLASSIC
    )
    ensure_zone_can_run_modes(blocks, zone_type="HEATING", generation=GEN_X)


def test_zone_gate_ignores_blocks_without_a_mode() -> None:
    blocks = parse_blocks([{"start": "00:00", "end": "08:00", "temperature": 20}])
    ensure_zone_can_run_modes(blocks, zone_type="HEATING", generation=GEN_CLASSIC)


def test_dry_block_round_trips_through_service_and_parse_blocks() -> None:
    days = parse_classic_plan(
        [classic_block({"type": "AIR_CONDITIONING", "power": "ON", "mode": "DRY"})]
    )
    service = blocks_as_service(days["THURSDAY"])
    assert service == [
        {
            "start": "00:00",
            "end": "08:00",
            "power": "ON",
            "mode": "DRY",
        }
    ]
    parsed = parse_blocks(service)
    assert len(parsed) == 1
    assert parsed[0]["power"] == "ON"
    assert parsed[0]["temperature"] is None
    assert parsed[0]["mode"] == "DRY"


def test_parse_blocks_rejects_cool_without_temperature() -> None:
    with pytest.raises(ValueError, match="ON blocks need a temperature"):
        parse_blocks(
            [{"start": "00:00", "end": "08:00", "power": "ON", "mode": "COOL"}]
        )


def test_parse_blocks_accepts_auto_without_temperature() -> None:
    parsed = parse_blocks([{"start": "00:00", "end": "08:00", "mode": "AUTO"}])
    assert parsed[0]["power"] == "ON"
    assert parsed[0]["temperature"] is None
    assert parsed[0]["mode"] == "AUTO"


def test_cool_and_heat_round_trip_with_mode() -> None:
    days = parse_classic_plan(
        [
            classic_block(
                {
                    "type": "AIR_CONDITIONING",
                    "power": "ON",
                    "mode": "COOL",
                    "temperature": {"celsius": 23},
                }
            ),
            {
                "dayType": "THURSDAY",
                "start": "08:00",
                "end": "00:00",
                "setting": {
                    "type": "AIR_CONDITIONING",
                    "power": "ON",
                    "mode": "HEAT",
                    "temperature": {"celsius": 21},
                },
            },
        ]
    )["THURSDAY"]
    service = blocks_as_service(days)
    assert service == [
        {"start": "00:00", "end": "08:00", "temperature": 23, "mode": "COOL"},
        {"start": "08:00", "end": "00:00", "temperature": 21, "mode": "HEAT"},
    ]
    assert parse_blocks(service) == days
    classic = build_classic_blocks("THURSDAY", "AIR_CONDITIONING", days)
    assert classic[0]["setting"] == {
        "type": "AIR_CONDITIONING",
        "power": "ON",
        "temperature": {"celsius": 23},
        "mode": "COOL",
    }
    assert classic[1]["setting"]["mode"] == "HEAT"
    x = build_x_payload("THURSDAY", days)
    assert x["daySchedule"][0]["setting"] == {
        "power": "ON",
        "temperature": {"value": 23},
        "mode": "COOL",
    }


def test_builders_emit_the_stored_mode() -> None:
    blocks = parse_classic_plan(
        [
            classic_block({"type": "AIR_CONDITIONING", "power": "ON", "mode": "FAN"}),
            {
                "dayType": "THURSDAY",
                "start": "08:00",
                "end": "00:00",
                "setting": {"type": "AIR_CONDITIONING", "power": "OFF"},
            },
        ]
    )["THURSDAY"]
    classic = build_classic_blocks("THURSDAY", "AIR_CONDITIONING", blocks)
    assert classic[0]["setting"] == {
        "type": "AIR_CONDITIONING",
        "power": "ON",
        "mode": "FAN",
    }
    x = build_x_payload("THURSDAY", blocks)
    assert x["daySchedule"][0]["setting"] == {"power": "ON", "mode": "FAN"}
    assert x["daySchedule"][1]["setting"] == {"power": "OFF"}


def test_schedule_entity_segment_keeps_mode() -> None:
    state = _state(
        [
            {
                "from": "00:00:00",
                "to": "08:00:00",
                "data": {"power": "ON", "mode": "dry"},
            },
            {"from": "08:00:00", "to": "00:00:00", "data": {"power": "OFF"}},
        ]
    )
    blocks = blocks_from_schedule_state(state, ["monday"])
    assert blocks[0]["mode"] == "DRY"
    assert blocks[0]["temperature"] is None
    assert "mode" not in blocks[1]


def test_plan_span_carries_mode_and_reports_it() -> None:
    days = parse_classic_plan(
        [
            classic_block({"type": "AIR_CONDITIONING", "power": "ON", "mode": "DRY"}),
            {
                "dayType": "THURSDAY",
                "start": "08:00",
                "end": "00:00",
                "setting": {"type": "AIR_CONDITIONING", "power": "OFF"},
            },
        ]
    )
    now = dt_util.as_utc(datetime(2026, 1, 1, 1, 0))
    spans = list(iter_plan_blocks(days, now, now + timedelta(hours=1)))
    assert len(spans) == 1
    assert spans[0].mode == "DRY"
    assert plan_span_mode(spans[0]) == "DRY"


def test_next_setting_change_sees_mode_transition() -> None:
    days = parse_classic_plan(
        [
            classic_block({"type": "AIR_CONDITIONING", "power": "ON", "mode": "DRY"}),
            {
                "dayType": "THURSDAY",
                "start": "08:00",
                "end": "10:00",
                "setting": {"power": "ON", "mode": "FAN", "type": "AIR_CONDITIONING"},
            },
            {
                "dayType": "THURSDAY",
                "start": "10:00",
                "end": "00:00",
                "setting": {"power": "OFF", "type": "AIR_CONDITIONING"},
            },
        ]
    )
    now = dt_util.as_utc(datetime(2026, 1, 1, 1, 0))
    change = next_setting_change(days, now)
    assert change is not None
    assert plan_span_mode(change) == "FAN"
