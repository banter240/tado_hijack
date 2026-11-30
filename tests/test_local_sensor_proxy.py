"""native_value of the reverse-linked sensor proxy (issue #224).

Timestamp and date device classes require real datetime/date objects,
not the raw source string; anything unparseable becomes unavailable.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.components.sensor import SensorDeviceClass

from custom_components.tado_hijack.helpers.local_proxy import TadoLocalSensorProxy


def _proxy(device_class: SensorDeviceClass | None) -> TadoLocalSensorProxy:
    """Bare proxy instance without Home Assistant wiring."""
    proxy = TadoLocalSensorProxy.__new__(TadoLocalSensorProxy)
    proxy._source_entity_id = "sensor.source"
    proxy._attr_device_class = device_class
    return proxy


def _value(
    monkeypatch: pytest.MonkeyPatch,
    device_class: SensorDeviceClass | None,
    raw: str | None,
) -> Any:
    """Run native_value against a faked source state."""
    proxy = _proxy(device_class)
    state = None if raw is None else SimpleNamespace(state=raw, attributes={})
    monkeypatch.setattr(proxy, "_source", lambda: state, raising=False)
    return proxy.native_value


def test_timestamp_string_becomes_datetime(monkeypatch: pytest.MonkeyPatch) -> None:
    value = _value(
        monkeypatch,
        SensorDeviceClass.TIMESTAMP,
        "2026-10-03T15:01:07+00:00",
    )
    assert value == datetime(2026, 10, 3, 15, 1, 7, tzinfo=UTC)


def test_timestamp_invalid_string_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _value(monkeypatch, SensorDeviceClass.TIMESTAMP, "not-a-date") is None


def test_timestamp_unknown_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _value(monkeypatch, SensorDeviceClass.TIMESTAMP, "unknown") is None


def test_timestamp_unavailable_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _value(monkeypatch, SensorDeviceClass.TIMESTAMP, "unavailable") is None


def test_timestamp_missing_source_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _value(monkeypatch, SensorDeviceClass.TIMESTAMP, None) is None


def test_date_string_becomes_date(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _value(monkeypatch, SensorDeviceClass.DATE, "2026-10-03") == date(
        2026, 10, 3
    )


def test_date_invalid_string_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _value(monkeypatch, SensorDeviceClass.DATE, "nope") is None


def test_plain_sensor_keeps_raw_string(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _value(monkeypatch, None, "21.5") == "21.5"


def test_plain_sensor_unknown_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _value(monkeypatch, None, "unknown") is None
