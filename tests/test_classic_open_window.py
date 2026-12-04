"""Tests for Classic v3 openWindowDetected rescue and cloud_open_window sensor."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import orjson
from tadoasync import Tado
from tadoasync.models import OpenWindow, ZoneState

from custom_components.tado_hijack.definitions import ENTITY_DEFINITIONS
from custom_components.tado_hijack.helpers.client import TadoHijackClient
from custom_components.tado_hijack.lib.patches import patch_zone_state_deserialization


def _zone_payload(
    *,
    open_window: dict[str, Any] | None = None,
    open_window_detected: bool | dict[str, Any] | None = None,
    include_open_window_detected: bool = True,
    boiler_flow_celsius: float | None = None,
) -> dict[str, Any]:
    """Build a minimal Classic v3 zoneStates entry."""
    activity: dict[str, Any] = {
        "heatingPower": {
            "type": "PERCENTAGE",
            "percentage": 0.0,
            "timestamp": "2026-12-02T21:15:00.000Z",
        }
    }
    if boiler_flow_celsius is not None:
        activity["boilerFlowTemperature"] = {"celsius": boiler_flow_celsius}

    payload: dict[str, Any] = {
        "tadoMode": "HOME",
        "geolocationOverride": False,
        "geolocationOverrideDisableTime": None,
        "preparation": None,
        "setting": {
            "type": "HEATING",
            "power": "ON",
            "temperature": {"celsius": 20.5, "fahrenheit": 68.9},
        },
        "overlayType": "MANUAL",
        "overlay": None,
        "terminationCondition": None,
        "openWindow": open_window,
        "nextScheduleChange": None,
        "nextTimeBlock": {"start": "2026-12-02T22:00:00.000Z"},
        "link": {"state": "ONLINE"},
        "activityDataPoints": activity,
        "sensorDataPoints": {
            "insideTemperature": {
                "celsius": 19.8,
                "fahrenheit": 67.64,
                "timestamp": "2026-12-02T21:15:00.000Z",
                "type": "TEMPERATURE",
                "precision": {"celsius": 0.1, "fahrenheit": 0.1},
            },
            "humidity": {
                "type": "PERCENTAGE",
                "percentage": 68.0,
                "timestamp": "2026-12-02T21:15:00.000Z",
            },
        },
    }
    if include_open_window_detected:
        payload["openWindowDetected"] = open_window_detected
    return payload


def _cloud_open_window_value_fn() -> Callable[[Any, int], bool]:
    """Return the cloud_open_window entity value_fn from ENTITY_DEFINITIONS."""
    definition = next(
        item for item in ENTITY_DEFINITIONS if item.get("key") == "cloud_open_window"
    )
    return cast(Callable[[Any, int], bool], definition["value_fn"])


def _coord(states: dict[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(data=SimpleNamespace(zone_states=states))


def _deserialize_and_update(payload: dict[str, Any]) -> ZoneState:
    patch_zone_state_deserialization()
    state = ZoneState.from_dict(payload)
    tado = object.__new__(Tado)
    asyncio.run(tado.update_zone_data(state))
    return state


def test_patch_rescues_true_open_window_detected_without_open_window() -> None:
    state = _deserialize_and_update(
        _zone_payload(open_window=None, open_window_detected=True)
    )
    assert state.open_window_detected is True
    assert state.open_window_attr is None


def test_patch_keeps_false_open_window_detected_false() -> None:
    """Regression: update_zone_data treats non-None values as True."""
    state = _deserialize_and_update(
        _zone_payload(open_window=None, open_window_detected=False)
    )
    assert state.open_window_detected is False
    assert state.open_window_attr is None


def test_patch_omitted_open_window_detected_is_false() -> None:
    state = _deserialize_and_update(
        _zone_payload(open_window=None, include_open_window_detected=False)
    )
    assert state.open_window_detected is False
    assert state.open_window_attr is None


def test_patch_null_open_window_detected_is_false() -> None:
    state = _deserialize_and_update(
        _zone_payload(open_window=None, open_window_detected=None)
    )
    assert state.open_window_detected is False
    assert state.open_window_attr is None


def test_patch_active_open_window_object_preserves_attr() -> None:
    open_window_obj = {
        "detectedTime": "2026-12-02T21:15:00.000Z",
        "durationInSeconds": 900,
        "expiry": "2026-12-02T21:30:00.000Z",
        "remainingTimeInSeconds": 600,
    }
    state = _deserialize_and_update(
        _zone_payload(open_window=open_window_obj, open_window_detected=False)
    )
    assert state.open_window_detected is False
    assert state.open_window_attr is not None
    assert state.open_window_attr.remaining_time_in_seconds == 600


def test_patch_truthy_dict_open_window_detected_is_true() -> None:
    state = _deserialize_and_update(
        _zone_payload(
            open_window=None,
            open_window_detected={"detectedTime": "2026-12-02T21:15:00Z"},
        )
    )
    assert state.open_window_detected is True
    assert state.open_window_attr is None


def test_client_get_zone_states_rescues_open_window_detected_and_flow_temp() -> None:
    raw_body = orjson.dumps(
        {
            "zoneStates": {
                "1": _zone_payload(
                    open_window=None,
                    open_window_detected=True,
                    boiler_flow_celsius=54.5,
                ),
                "2": _zone_payload(
                    open_window=None,
                    open_window_detected=False,
                ),
                "3": _zone_payload(
                    open_window={
                        "detectedTime": "2026-12-02T21:15:00.000Z",
                        "durationInSeconds": 900,
                        "expiry": "2026-12-02T21:30:00.000Z",
                        "remainingTimeInSeconds": 300,
                    },
                    include_open_window_detected=False,
                ),
            }
        }
    ).decode("utf-8")

    client = object.__new__(TadoHijackClient)
    client._home_id = 12345

    with patch.object(client, "_request", new=AsyncMock(return_value=raw_body)):
        states = asyncio.run(client.get_zone_states())

    assert states["1"].open_window_detected is True
    assert states["1"].open_window_attr is None
    assert getattr(states["1"], "boiler_flow_temp", None) == 54.5

    assert states["2"].open_window_detected is False
    assert states["2"].open_window_attr is None

    assert states["3"].open_window_detected is False
    assert states["3"].open_window_attr is not None
    assert states["3"].open_window_attr.duration_in_seconds == 900


def test_cloud_open_window_definition_evaluates_classic_states() -> None:
    value_fn = _cloud_open_window_value_fn()

    detected_only = _coord(
        {"1": SimpleNamespace(open_window_detected=True, open_window_attr=None)}
    )
    active_mode = _coord(
        {
            "1": SimpleNamespace(
                open_window_detected=False,
                open_window_attr=OpenWindow(
                    detected_time="2026-12-02T21:15:00.000Z",
                    duration_in_seconds=900,
                    expiry="2026-12-02T21:30:00.000Z",
                    remaining_time_in_seconds=600,
                ),
            )
        }
    )
    closed = _coord(
        {"1": SimpleNamespace(open_window_detected=False, open_window_attr=None)}
    )

    assert bool(value_fn(detected_only, 1)) is True
    assert bool(value_fn(active_mode, 1)) is True
    assert bool(value_fn(closed, 1)) is False
    assert bool(value_fn(closed, 99)) is False
