"""Bridge API client for boiler wiring state (authKey, no OAuth).

Reads the measured boiler output (flow) temperature from
``GET /api/v2/homeByBridge/{bridgeSerial}/boilerWiringInstallationState``.
The endpoint authenticates with the authKey printed on the Internet Bridge,
not with the OAuth token, so it is independent of the cloud quota budget.
It is the source the Tado app itself uses (model-selector webapp, installer
app) and therefore also answers for boilers wired via proprietary bus
systems (EMS, eBUS) where the cloud zone-states poll never reports
``activityDataPoints.boilerFlowTemperature`` (Discussion #219).
"""

from __future__ import annotations

from dataclasses import dataclass
from http import HTTPStatus
from typing import Any

import aiohttp
from aiohttp import ClientTimeout

from ..exceptions import TadoCommunicationError, TadoCredentialError

_BRIDGE_API_BASE = "https://my.tado.com/api/v2/homeByBridge"

# The bridge answers within seconds on a healthy link.
_BRIDGE_API_TIMEOUT_S = 10

# Known thermInterfaceType values. Anything else surfaces as a one-time
# warning; the flow temperature read itself does not depend on the value.
KNOWN_THERM_INTERFACE_TYPES: frozenset[str] = frozenset({"OPENTHERM", "UBA_BUS"})

# HTTP statuses that mean the credential itself is wrong: the key is
# rejected (or the serial mistyped). Not worth retrying until the user
# changes it, so the caller latches the source off.
_CREDENTIAL_ERRORS = frozenset(
    {
        HTTPStatus.UNAUTHORIZED,
        HTTPStatus.FORBIDDEN,
        HTTPStatus.NOT_FOUND,
    }
)


@dataclass(frozen=True, slots=True)
class BridgeWiringState:
    """Parsed subset of the wiring-installation-state response.

    Only the fields the integration consumes are modelled; the endpoint
    returns more (installer-facing details) which is ignored on purpose.
    """

    output_temperature: float | None
    output_timestamp: str | None
    therm_interface_type: str | None
    device_connected: bool | None
    bridge_connected: bool | None
    installation_state: str | None


def parse_wiring_state(body: Any) -> BridgeWiringState:
    """Parse the wiring-state JSON body defensively.

    A structurally broken body yields an all-None state instead of raising:
    the sensor then simply has no value, matching transient-fetch semantics.
    """
    if not isinstance(body, dict):
        return BridgeWiringState(None, None, None, None, None, None)

    device = body.get("deviceWiredToBoiler")
    if not isinstance(device, dict):
        device = {}
    boiler = body.get("boiler")
    output = boiler.get("outputTemperature") if isinstance(boiler, dict) else None
    if not isinstance(output, dict):
        output = {}

    celsius = output.get("celsius")
    temp: float | None
    if isinstance(celsius, bool) or not isinstance(celsius, (int, float)):
        temp = None
    else:
        temp = float(celsius)

    interface = device.get("thermInterfaceType")

    connected = device.get("connected")
    bridge_connected = body.get("bridgeConnected")
    state = body.get("state")

    return BridgeWiringState(
        output_temperature=temp,
        output_timestamp=(
            output.get("timestamp")
            if isinstance(output.get("timestamp"), str)
            else None
        ),
        therm_interface_type=interface if isinstance(interface, str) else None,
        device_connected=connected if isinstance(connected, bool) else None,
        bridge_connected=(
            bridge_connected if isinstance(bridge_connected, bool) else None
        ),
        installation_state=state if isinstance(state, str) else None,
    )


class TadoBridgeWiringApi:
    """Talks to one Internet Bridge for the boiler wiring state."""

    def __init__(
        self,
        session: Any,
        bridge_serial: str,
        auth_key: str,
    ) -> None:
        """Initialize the client bound to one bridge serial + authKey."""
        self._session = session
        self._bridge_serial = bridge_serial
        self._auth_key = auth_key
        self._url = f"{_BRIDGE_API_BASE}/{bridge_serial}/boilerWiringInstallationState"

    def matches(self, bridge_serial: str, auth_key: str) -> bool:
        """Return True when this client already binds serial and authKey.

        Lets the caller rebuild after a config change without reaching
        into the client's attributes.
        """
        return self._bridge_serial == bridge_serial and self._auth_key == auth_key

    async def async_get_wiring_state(self) -> BridgeWiringState:
        """Fetch and parse the wiring installation state.

        Raises:
            TadoCredentialError: the bridge rejected the credentials; the
                caller should stop polling until the key changes.
            TadoCommunicationError: transport failure or unexpected status;
                the caller should treat the value as stale, not dead.
        """
        params = {"authKey": self._auth_key}
        try:
            async with self._session.get(
                self._url,
                params=params,
                timeout=ClientTimeout(total=_BRIDGE_API_TIMEOUT_S),
            ) as resp:
                if resp.status == HTTPStatus.OK:
                    try:
                        body = await resp.json()
                    except ValueError, aiohttp.ContentTypeError:
                        raise TadoCommunicationError(
                            "Bridge wiring state returned an unreadable body"
                        ) from None
                    return parse_wiring_state(body)
                if resp.status in _CREDENTIAL_ERRORS:
                    raise TadoCredentialError(
                        "Bridge rejected the wiring-state credentials "
                        f"(HTTP {resp.status})"
                    )
                raise TadoCommunicationError(
                    f"Bridge wiring state failed: HTTP {resp.status}"
                )
        except TimeoutError as err:
            raise TadoCommunicationError("Bridge wiring state timed out") from err
        except aiohttp.ClientError as err:
            raise TadoCommunicationError(
                f"Bridge wiring state network error: {type(err).__name__}"
            ) from None
