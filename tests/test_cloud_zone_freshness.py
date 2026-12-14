"""Cloud mode is trustworthy only after a connected zone fetch."""

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.tado_hijack.const import GEN_CLASSIC
from custom_components.tado_hijack.helpers import local_proxy
from custom_components.tado_hijack.helpers.zone_utils import cloud_zone_data_is_live


def coordinator(
    status: str | None = "ONLINE",
    age: int | None = 10,
    *,
    success: bool = True,
    zone: bool = True,
) -> Any:
    state = SimpleNamespace(link=SimpleNamespace(state=status)) if zone else None
    return SimpleNamespace(
        generation=GEN_CLASSIC,
        full_cloud_mode=True,
        update_interval=timedelta(seconds=300),
        last_update_success=success,
        zone_states_age=lambda _zone_id: age,
        data=SimpleNamespace(zone_states={"1": state}),
    )


@pytest.mark.parametrize("status", ["OFFLINE", "UNKNOWN", None])
def test_connected_api_does_not_make_offline_zone_live(status: str | None) -> None:
    assert not cloud_zone_data_is_live(coordinator(status), 1)


def test_zone_fetch_must_be_fresh_and_succeed() -> None:
    assert not cloud_zone_data_is_live(coordinator(age=None), 1)
    assert not cloud_zone_data_is_live(coordinator(age=601), 1)
    assert not cloud_zone_data_is_live(coordinator(success=False), 1)
    assert not cloud_zone_data_is_live(coordinator(zone=False), 1)
    assert cloud_zone_data_is_live(coordinator(), 1)


def test_local_proxy_does_not_claim_schedule_when_zone_offline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proxy: Any = local_proxy.TadoLocalClimateProxy.__new__(
        local_proxy.TadoLocalClimateProxy
    )
    proxy._host = SimpleNamespace(zone_id=1)
    monkeypatch.setattr(
        type(proxy), "tado_coordinator", property(lambda _self: coordinator("OFFLINE"))
    )
    monkeypatch.setattr(
        local_proxy, "cloud_climate_can_follow_schedule", lambda *_: True
    )
    monkeypatch.setattr(local_proxy, "zone_follows_cloud_schedule", lambda *_: True)
    assert proxy._on_cloud_schedule() is False


def test_zone_mode_sensor_does_not_expose_cached_offline_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from custom_components.tado_hijack import sensor  # noqa: PLC0415

    entity = sensor.TadoGenericZoneSensor.__new__(sensor.TadoGenericZoneSensor)
    entity._definition = {"key": "zone_mode"}
    entity._zone_id = 1
    coord = coordinator("OFFLINE")
    coord.api_manager = SimpleNamespace(pending_keys=set())
    monkeypatch.setattr(
        type(entity), "coordinator", property(lambda _self: coord), raising=False
    )
    assert entity.native_value is None


def test_zone_mode_sensor_exposes_fresh_connected_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from custom_components.tado_hijack import sensor  # noqa: PLC0415
    from custom_components.tado_hijack.helpers.tadov3.parsers import (  # noqa: PLC0415
        parse_zone_mode,
    )

    entity: Any = sensor.TadoGenericZoneSensor.__new__(sensor.TadoGenericZoneSensor)
    entity._definition = {
        "key": "zone_mode",
        "value_fn": lambda coord, zone_id: parse_zone_mode(
            coord.data.zone_states[str(zone_id)]
        ),
    }
    entity._zone_id = 1
    coord = coordinator()
    coord.api_manager = SimpleNamespace(pending_keys=set())
    monkeypatch.setattr(
        type(entity), "coordinator", property(lambda _self: coord), raising=False
    )
    assert entity.native_value == "schedule"
