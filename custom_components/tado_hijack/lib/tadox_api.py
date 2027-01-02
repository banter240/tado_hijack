"""TadoX API client (hops.tado.com) - tadoasync compatible.

This module wraps the Tado X (Hops) API using tadoasync's session and authentication.
It accesses some private attributes from tadoasync that ideally should be public:
  - _ensure_session(): Get aiohttp session for requests
  - _refresh_auth(): Refresh OAuth token before requests
  - _access_token: Bearer token for Authorization header
  - _home_id: Home identifier for API endpoints
  - _headers: User-Agent and other headers

These private attribute usages are documented for potential upstream contribution.
See dev/workspace/context/tadoasync_coupling.md for details.
"""

from __future__ import annotations

import http
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from aiohttp import ClientResponseError, ClientTimeout

from ..const import HTTP_BAD_REQUEST
from ..helpers.logging_utils import get_redacted_logger, redact
from ..helpers.parsers import parse_ratelimit_headers
from ..helpers.tadox.const import HOPS_BASE_URL
from .tadox_models import (
    HopsRoomsAndDevicesResponse,
    TadoXFlowTempSettings,
    TadoXHotWaterState,
    TadoXZoneState,
)

if TYPE_CHECKING:
    from tadoasync import Tado

_LOGGER = get_redacted_logger(__name__)


class _HopsResponseError(ClientResponseError):
    """HTTP error whose log text is redacted, including the request URL."""

    def __str__(self) -> str:
        return str(redact(super().__str__()))


class TadoXApi:
    """Helper class to communicate with Hops API using tadoasync session."""

    def __init__(self, tado_client: Tado) -> None:
        """Initialize with an existing (and authenticated) tadoasync instance.

        Args:
            tado_client: Authenticated tadoasync.Tado instance

        Note:
            Accesses private attributes from tadoasync for compatibility:
            - _ensure_session(): aiohttp session
            - _home_id: home identifier
            These should ideally be public in tadoasync.

        """
        self._tado = tado_client
        self._session = tado_client._ensure_session()
        self._home_id = tado_client._home_id
        self.rate_limit_data: dict[str, Any] = {"limit": 0, "remaining": 0}
        _LOGGER.debug(
            "TadoXApi initialized: home_id=%s, session=%s",
            self._home_id,
            type(self._session).__name__,
        )

    async def _request(
        self,
        method: str,
        endpoint: str,
        json_data: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        *,
        before_send: Callable[[], None] | None = None,
    ) -> Any:
        """Perform an authenticated request to Hops API.

        Args:
            method: HTTP method (GET, POST, etc.)
            endpoint: API endpoint path (without base URL or home_id)
            json_data: Optional JSON payload
            params: Optional query parameters
            before_send: Recheck a delayed resume across the auth wait.

        Returns:
            Parsed JSON response or success dict

        Note:
            Uses tadoasync private methods:
            - _refresh_auth(): Refresh OAuth token
            - _access_token: Get current bearer token
            - _headers: Get User-Agent

        """
        if before_send is not None:
            before_send()
        await self._tado._refresh_auth()
        if before_send is not None:
            before_send()

        url = f"{HOPS_BASE_URL}/homes/{self._home_id}/{endpoint}"
        _LOGGER.debug(
            "TadoX API Request: %s %s (home_id=%s)", method, url, self._home_id
        )
        headers = {
            "Authorization": f"Bearer {self._tado._access_token}",
            "Content-Type": "application/json",
            "User-Agent": self._tado._headers.get("user-agent", "TadoHijack/1.0"),
        }

        # Tado X / Hops often requires bypassing the Service Worker cache
        hops_params = {"ngsw-bypass": "true"}
        if params:
            hops_params |= params

        try:
            async with self._session.request(
                method,
                url,
                headers=headers,
                json=json_data,
                params=hops_params,
                timeout=ClientTimeout(total=10),
            ) as response:
                if response.status == http.HTTPStatus.NO_CONTENT:
                    return {"success": True}
                if response.status == http.HTTPStatus.NOT_FOUND:
                    _LOGGER.info("Hops API returned 404 for %s", endpoint)
                    # Stand-in so a missing resource does not fail the poll.
                    # roomsAndDevices uses otherDevices; a live 200 empty body does too.
                    if "roomsAndDevices" in endpoint:
                        return {"rooms": [], "otherDevices": []}
                    return [] if "rooms" in endpoint else {}

                if response.status >= HTTP_BAD_REQUEST:
                    body = await response.text()
                    detail = redact(f"sent={json_data} response={body}")
                    _LOGGER.error(
                        "Hops API Error %d on %s %s. %s",
                        response.status,
                        method,
                        redact(endpoint),
                        detail,
                    )
                    raise _HopsResponseError(
                        response.request_info,
                        response.history,
                        status=response.status,
                        message=str(detail),
                        headers=response.headers,
                    )

                self._capture_rate_limit_headers(response.headers)

                # Parse JSON without Content-Type validation (Hops API omits it).
                # quickActions POST endpoints return 200 with empty body → raises → success.
                try:
                    return await response.json(content_type=None)
                except Exception:
                    return {"success": True}
        except ClientResponseError:
            raise
        except Exception as err:
            _LOGGER.error("Hops API Error on %s: %s", endpoint, err)
            raise

    def _capture_rate_limit_headers(self, headers: Any) -> None:
        """Capture rate limit headers from a Hops API response.

        Hops uses lowercase header names (ratelimit-policy, ratelimit).
        Normalise to match parse_ratelimit_headers expectations.
        """
        normalised = {k.lower(): v for k, v in headers.items()}
        title_cased = {
            "RateLimit-Policy": normalised.get("ratelimit-policy", ""),
            "RateLimit": normalised.get("ratelimit", ""),
        }
        if rl := parse_ratelimit_headers(title_cased):
            if rl.limit:
                self.rate_limit_data["limit"] = rl.limit
            self.rate_limit_data["remaining"] = rl.remaining
            self.rate_limit_data["updated_at"] = time.monotonic()
            _LOGGER.debug(
                "Hops rate limit: %d/%d remaining",
                self.rate_limit_data["remaining"],
                self.rate_limit_data["limit"],
            )

    async def async_get_rooms_and_devices(self) -> HopsRoomsAndDevicesResponse:
        """Fetch all rooms and devices snapshot."""
        data = await self._request("GET", "roomsAndDevices")
        return HopsRoomsAndDevicesResponse.model_validate(data)

    async def async_get_room_states(self) -> list[TadoXZoneState]:
        """Fetch all room states."""
        data = await self._request("GET", "rooms")
        return [TadoXZoneState.model_validate(room) for room in data]

    async def async_set_manual_control(
        self,
        room_id: int,
        temperature: float | None,
        power: str = "ON",
        termination_type: str = "MANUAL",
        duration_seconds: int | None = None,
        *,
        is_boost: bool = False,
    ) -> Any:
        """Set manual temperature control.

        `is_boost=True` asks the API for a native single-room boost overlay
        (`isBoost: true`), Tado X heating only. UNVERIFIED against the live
        API — see docs/TADO_API.md §4.2.
        """
        setting: dict[str, Any] = {
            "power": power,
            # Boost only makes sense with power ON; OFF always sends false.
            "isBoost": is_boost and power == "ON",
        }
        payload: dict[str, Any] = {
            "setting": setting,
            "termination": {"type": termination_type},
        }
        # Only add temperature if provided (OFF mode doesn't need temperature)
        if temperature is not None:
            payload["setting"]["temperature"] = {"value": temperature}
        if termination_type == "TIMER" and duration_seconds:
            payload["termination"]["durationInSeconds"] = duration_seconds
        return await self._request(
            "POST", f"rooms/{room_id}/manualControl", json_data=payload
        )

    async def async_resume_schedule(
        self, room_id: int, *, before_send: Callable[[], None] | None = None
    ) -> Any:
        """Delete manual control and resume schedule."""
        return await self._request(
            "DELETE", f"rooms/{room_id}/manualControl", before_send=before_send
        )

    async def async_set_room_schedule(
        self, room_id: int, payload: dict[str, Any]
    ) -> Any:
        """Replace one day's Smart Schedule for a Tado X room."""
        return await self._request(
            "POST", f"rooms/{room_id}/schedule", json_data=payload
        )

    async def async_get_room_schedule(self, room_id: int) -> Any:
        """GET the Smart Schedule for a Tado X room."""
        return await self._request("GET", f"rooms/{room_id}/schedule")

    async def async_get_hot_water_schedule(self) -> Any:
        """GET the domestic-hot-water week (ON/OFF blocks, no temperature)."""
        return await self._request("GET", "programmer/domesticHotWater/schedule")

    async def async_set_hot_water_schedule(self, payload: dict[str, Any]) -> Any:
        """Replace one domestic-hot-water weekday. Tado answers 204."""
        return await self._request(
            "PUT", "programmer/domesticHotWater/schedule", json_data=payload
        )

    async def async_get_home_state(self) -> Any:
        """Get home presence state."""
        return await self._tado.get_home_state()

    async def async_get_flow_temperature_optimization(
        self,
    ) -> TadoXFlowTempSettings | None:
        """Fetch flow temperature optimization settings.

        Returns None when no OpenTherm boiler control device is installed
        (the endpoint answers 404, which _request maps to an empty dict).
        """
        data = await self._request("GET", "settings/flowTemperatureOptimization")
        return TadoXFlowTempSettings.model_validate(data) if data else None

    async def async_patch_flow_temperature_optimization(
        self, payload: dict[str, Any]
    ) -> Any:
        """Patch flow temperature optimization settings (single combined call).

        Payload accepts ``{"maxFlowTemperature": int}`` and/or
        ``{"autoAdaptation": {"enabled": bool}}``.
        """
        return await self._request(
            "PATCH", "settings/flowTemperatureOptimization", json_data=payload
        )

    async def async_set_presence(self, presence: str) -> None:
        """Set home presence via v2 API (shared endpoint)."""
        await self._request_external(
            f"https://my.tado.com/api/v2/homes/{self._home_id}/presenceLock",
            "PUT" if presence.upper() != "AUTO" else "DELETE",
            json_data={"homePresence": presence}
            if presence.upper() != "AUTO"
            else None,
        )

    async def async_set_temperature_offset(self, device_id: str, offset: float) -> Any:
        """Set temperature offset for a device."""
        payload = {"temperatureOffset": offset}
        return await self._request(
            "PATCH", f"roomsAndDevices/devices/{device_id}", json_data=payload
        )

    async def async_boost_all(self) -> Any:
        """Activate boost mode for all rooms."""
        return await self._request("POST", "quickActions/boost")

    async def async_resume_all_schedules(
        self, *, before_send: Callable[[], None] | None = None
    ) -> Any:
        """Resume schedule for all rooms."""
        return await self._request(
            "POST", "quickActions/resumeSchedule", before_send=before_send
        )

    async def async_turn_off_all_zones(self) -> Any:
        """Turn off all rooms (frost protection mode)."""
        return await self._request("POST", "quickActions/allOff")

    async def async_get_hot_water_state(self) -> TadoXHotWaterState | None:
        """Fetch current hot water programmer state."""
        data = await self._request("GET", "programmer/domesticHotWater/state")
        return TadoXHotWaterState.model_validate(data) if data else None

    async def async_resume_hot_water_schedule(self) -> Any:
        """Resume hot water schedule (clear boost override)."""
        return await self._request("POST", "programmer/domesticHotWater/resumeSchedule")

    async def _async_set_hot_water_boost(self, boost: str) -> Any:
        """POST domesticHotWater/boost."""
        return await self._request(
            "POST",
            "programmer/domesticHotWater/boost",
            json_data={"boost": boost},
        )

    async def async_set_hot_water_off(self) -> Any:
        """Force hot water off."""
        return await self._async_set_hot_water_boost("OFF")

    async def async_set_hot_water_on(self) -> Any:
        """Boost hot water on."""
        return await self._async_set_hot_water_boost("ON")

    async def async_set_open_window_detection(self, room_id: int, enabled: bool) -> Any:
        """Enable or disable open window detection."""
        if enabled:
            return await self._request("POST", f"rooms/{room_id}/openWindow")
        return await self._request("DELETE", f"rooms/{room_id}/openWindow")

    async def _request_external(
        self, url: str, method: str, json_data: dict[str, Any] | None = None
    ) -> Any:
        """Handle requests to subdomains outside hops.tado.com.

        Note:
            Uses tadoasync private methods/attributes:
            - _refresh_auth(): Refresh OAuth token
            - _access_token: Get current bearer token

        """
        await self._tado._refresh_auth()
        headers = {
            "Authorization": f"Bearer {self._tado._access_token}",
            "Content-Type": "application/json",
        }
        async with self._session.request(
            method, url, headers=headers, json=json_data
        ) as response:
            response.raise_for_status()
            # 204 No Content or 200 with empty body
            if (
                response.status == http.HTTPStatus.NO_CONTENT
                or response.content_length == 0
            ):
                return None
            return await response.json(content_type=None)
