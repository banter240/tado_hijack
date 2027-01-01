"""Unit tests for AC DRY and FAN schedule blocks without a temperature (#254)."""

from __future__ import annotations

import pytest

from custom_components.tado_hijack.helpers.schedule import (
    blocks_as_service,
    parse_blocks,
    parse_classic_plan,
)


def classic_block(setting: dict) -> dict:
    return {
        "dayType": "THURSDAY",
        "start": "00:00",
        "end": "08:00",
        "geolocationOverride": False,
        "setting": setting,
    }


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


def test_classic_plan_keeps_cool_block_with_temperature() -> None:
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
    assert "mode" not in blocks[0]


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
