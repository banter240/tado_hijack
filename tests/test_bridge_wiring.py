"""Tests for the authKey bridge wiring state (Discussion #219)."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from homeassistant.helpers.redact import async_redact_data

from custom_components.tado_hijack.const import (
    DIAGNOSTICS_TO_REDACT_CONFIG_KEYS,
    DIAGNOSTICS_TO_REDACT_DATA_KEYS,
)
from custom_components.tado_hijack.definitions import (
    _boiler_flow_supported,
    _find_boiler_flow_temp,
    _wiring_supported,
)
from custom_components.tado_hijack.diagnostics import _redact_pii
from custom_components.tado_hijack.exceptions import (
    TadoCommunicationError,
    TadoCredentialError,
)
from custom_components.tado_hijack.lib.bridge_wiring_api import (
    BridgeWiringState,
    TadoBridgeWiringApi,
    parse_wiring_state,
)


def run(coro: Coroutine[Any, Any, Any]) -> Any:
    """Run one coroutine; the repo test suite is sync-only."""
    return asyncio.new_event_loop().run_until_complete(coro)


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def _body(**overrides: object) -> dict[str, Any]:
    body: dict[str, Any] = {
        "state": "INSTALLATION_COMPLETED",
        "deviceWiredToBoiler": {
            "type": "BR02",
            "serialNo": "BR123456789",
            "thermInterfaceType": "UBA_BUS",
            "connected": True,
        },
        "bridgeConnected": True,
        "boiler": {
            "outputTemperature": {
                "celsius": 56.0,
                "timestamp": "2026-12-07T10:58:44.000Z",
            }
        },
    }
    for key, value in overrides.items():
        if value is None:
            body.pop(key, None)
        else:
            body[key] = value
    return body


def test_parses_full_body() -> None:
    state = parse_wiring_state(_body())
    assert state.output_temperature == 56.0
    assert state.therm_interface_type == "UBA_BUS"
    assert state.device_connected is True
    assert state.bridge_connected is True
    assert state.installation_state == "INSTALLATION_COMPLETED"
    assert state.output_timestamp == "2026-12-07T10:58:44.000Z"


def test_parses_opentherm_interface() -> None:
    body = _body()
    body["deviceWiredToBoiler"]["thermInterfaceType"] = "OPENTHERM"
    assert parse_wiring_state(body).therm_interface_type == "OPENTHERM"


def test_broken_body_yields_all_none() -> None:
    broken: tuple[Any, ...] = (None, [], "text", {}, {"boiler": None})
    for bad in broken:
        state = parse_wiring_state(bad)
        assert state.output_temperature is None
        assert state.therm_interface_type is None


def test_string_temperature_is_rejected() -> None:
    state = parse_wiring_state(_body(boiler={"outputTemperature": {"celsius": "56"}}))
    assert state.output_temperature is None


def test_bool_temperature_is_rejected() -> None:
    state = parse_wiring_state(_body(boiler={"outputTemperature": {"celsius": True}}))
    assert state.output_temperature is None


def test_missing_output_temperature_is_none() -> None:
    state = parse_wiring_state(_body(boiler={}))
    assert state.output_temperature is None


def test_non_string_interface_passes_through_as_none() -> None:
    state = parse_wiring_state(_body(deviceWiredToBoiler={"thermInterfaceType": 42}))
    assert state.therm_interface_type is None


def test_integer_temperature_is_accepted() -> None:
    state = parse_wiring_state(_body(boiler={"outputTemperature": {"celsius": 40}}))
    assert state.output_temperature == 40.0


# ---------------------------------------------------------------------------
# Sensor fallback precedence
# ---------------------------------------------------------------------------


def _coord(
    states: dict[str, object], wiring: BridgeWiringState | None
) -> SimpleNamespace:
    return SimpleNamespace(
        data=SimpleNamespace(zone_states=states, boiler_wiring=wiring)
    )


_WIRING = BridgeWiringState(51.5, None, "UBA_BUS", True, True, "OK")


def test_zone_states_value_wins_over_bridge() -> None:
    c = _coord({"1": SimpleNamespace(boiler_flow_temp=52.5)}, _WIRING)
    assert _find_boiler_flow_temp(c) == (52.5, "1")


def test_bridge_value_used_when_no_zone_reports() -> None:
    c = _coord({"1": SimpleNamespace()}, _WIRING)
    assert _find_boiler_flow_temp(c) == (51.5, "bridge")
    assert _boiler_flow_supported(c)


def test_no_sources_means_unsupported() -> None:
    c = _coord({}, None)
    assert _find_boiler_flow_temp(c) is None
    assert not _boiler_flow_supported(c)


def test_bridge_without_temperature_does_not_enable_sensor() -> None:
    wiring = BridgeWiringState(None, None, "UBA_BUS", True, True, "OK")
    c = _coord({}, wiring)
    assert not _boiler_flow_supported(c)


def test_bridge_zero_is_a_reading() -> None:
    wiring = BridgeWiringState(0.0, None, None, True, True, "OK")
    c = _coord({}, wiring)
    assert _find_boiler_flow_temp(c) == (0.0, "bridge")


def test_wiring_supported_gates_diagnostics() -> None:
    assert _wiring_supported(_coord({}, _WIRING))
    assert not _wiring_supported(_coord({}, None))


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


def _client() -> tuple[MagicMock, TadoBridgeWiringApi]:
    session = MagicMock()
    return session, TadoBridgeWiringApi(session, "IB1234567890", "authkey123")


def _mock_get(session: MagicMock, **kwargs: Any) -> MagicMock:
    """Patch the mocked session's GET; constant setattr trips B010."""
    get_mock = MagicMock(**kwargs)
    attr = "get"
    setattr(session, attr, get_mock)
    return get_mock


def _response(status: int, body: object = None) -> MagicMock:
    """Build an `async with`-able response mock."""
    resp = MagicMock()
    resp.status = status
    json_attr = "json"
    setattr(resp, json_attr, AsyncMock(return_value=body))

    ctx = MagicMock()
    enter_attr = "__aenter__"
    exit_attr = "__aexit__"
    setattr(ctx, enter_attr, AsyncMock(return_value=resp))
    setattr(ctx, exit_attr, AsyncMock(return_value=None))
    return ctx


def test_ok_body_is_parsed() -> None:
    session, client = _client()
    get_mock = _mock_get(session, return_value=_response(200, _body()))
    state = run(client.async_get_wiring_state())
    assert state.output_temperature == 56.0
    call = get_mock.call_args
    assert call is not None
    assert call.args[0].endswith("/boilerWiringInstallationState")
    assert call.kwargs["params"] == {"authKey": "authkey123"}


def test_credential_status_raises_credential_error() -> None:
    for status in (401, 403, 404):
        session, client = _client()
        _mock_get(session, return_value=_response(status))
        with pytest.raises(TadoCredentialError):
            run(client.async_get_wiring_state())


def test_other_status_raises_communication_error() -> None:
    session, client = _client()
    _mock_get(session, return_value=_response(502))
    with pytest.raises(TadoCommunicationError):
        run(client.async_get_wiring_state())


def test_transport_error_raises_communication_error() -> None:
    session, client = _client()
    _mock_get(session, side_effect=aiohttp.ClientError("boom"))
    with pytest.raises(TadoCommunicationError):
        run(client.async_get_wiring_state())


def test_timeout_raises_communication_error() -> None:
    session, client = _client()
    _mock_get(session, side_effect=TimeoutError())
    with pytest.raises(TadoCommunicationError):
        run(client.async_get_wiring_state())


# ---------------------------------------------------------------------------
# Diagnostics: the authKey must never reach a diagnostics dump
# ---------------------------------------------------------------------------

_POISON_KEY = "POISON-AUTHKEY-9f2e7c"


def _assert_no_poison(node: object, path: str = "") -> None:
    """Recursively assert the poison plaintext never survived redaction."""
    if isinstance(node, str):
        assert _POISON_KEY not in node, f"leaked at {path}"
        return
    if isinstance(node, dict):
        for k, v in node.items():
            _assert_no_poison(k, f"{path}.{k}")
            _assert_no_poison(v, f"{path}.{k}")
    elif isinstance(node, (list, tuple)):
        for i, item in enumerate(node):
            _assert_no_poison(item, f"{path}[{i}]")


def test_diagnostics_never_leak_auth_key() -> None:
    """The full redact pipeline must swallow the key in every casing."""

    # Every channel a real dump touches, with the key in every plausible shape.
    entry_data = {
        "bridge_auth_key": _POISON_KEY,
        "authKey": _POISON_KEY,
        "nested": {"bridge_auth_key": _POISON_KEY, "authKey": _POISON_KEY},
        "url": f"https://x/?authKey={_POISON_KEY}",
    }
    options = {"bridge_auth_key": _POISON_KEY, "authKey": _POISON_KEY}

    # Layer 1: HA redact on config-entry data and options.
    layer1_data = async_redact_data(entry_data, DIAGNOSTICS_TO_REDACT_CONFIG_KEYS)
    layer1_options = async_redact_data(options, DIAGNOSTICS_TO_REDACT_CONFIG_KEYS)

    # Layer 2: the integration's recursive PII pass.
    layer2 = _redact_pii(
        {"config_entry": {"data": layer1_data, "options": layer1_options}}
    )

    # Layer 3: the final HA pass from async_get_config_entry_diagnostics.
    dump = async_redact_data(layer2, DIAGNOSTICS_TO_REDACT_DATA_KEYS)

    _assert_no_poison(dump)
