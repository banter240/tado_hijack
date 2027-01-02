"""Custom Tado client implementation for Tado Hijack."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, cast

import orjson
from tadoasync import Tado
from tadoasync.const import HttpMethod
from tadoasync.models import Capabilities, ZoneState
from tadoasync.tadoasync import API_URL

from ..lib.patches import get_handler
from .logging_utils import get_redacted_logger
from .tadov3.capabilities import load_classic_capabilities

_LOGGER = get_redacted_logger(__name__)


class TadoHijackClient(Tado):
    """Custom Tado client that uses TadoRequestHandler and adds bulk methods."""

    def __init__(
        self,
        *args: Any,
        proxy_url: str | None = None,
        proxy_token: str | None = None,
        **kwargs: Any,
    ) -> None:
        """Initialize the client with optional proxy URL and token."""
        super().__init__(*args, **kwargs)
        self.proxy_url = proxy_url
        self.proxy_token = proxy_token
        self._on_token_rotated: Callable[[str], None] | None = None

    def use_home(self, home_id: int) -> None:
        """Point later calls at this home.

        tadoasync always starts on the first home returned for the account.
        """
        self._home_id = home_id

    def set_on_token_rotated(self, callback: Callable[[str], None] | None) -> None:
        self._on_token_rotated = callback

    async def _refresh_auth(self) -> None:
        rotated = await get_handler().refresh_auth(self)
        # The request that triggered this continues after the return. The new
        # refresh token has to be stored first.
        if rotated is not None and self._on_token_rotated is not None:
            self._on_token_rotated(rotated)

    async def _request(
        self,
        uri: str | Callable[[], str] | None = None,
        endpoint: str = API_URL,
        data: dict[str, object] | None = None,
        method: HttpMethod = HttpMethod.GET,
    ) -> str:
        """Override _request to use our robust TadoRequestHandler."""
        return await get_handler().robust_request(
            self, uri, endpoint, data, method, self.proxy_url, self.proxy_token
        )

    async def get_zone_states(self) -> dict[str, ZoneState]:
        """Zone states with the boiler flow temperature rescued.

        tadoasync's ActivityDataPoints drops `boilerFlowTemperature` on
        OpenTherm homes, so the raw poll body is the only carrier. Attached
        per zone as a dynamic attribute like tadoasync's own enrichment.
        """
        response = await self._request(f"homes/{self._home_id}/zoneStates")
        obj = orjson.loads(response)
        zone_states = {
            zone_id: ZoneState.from_dict(zone_state_dict)
            for zone_id, zone_state_dict in obj["zoneStates"].items()
        }

        for zone_id, zone_state in zone_states.items():
            raw_zone = obj["zoneStates"].get(zone_id) or {}
            activity = raw_zone.get("activityDataPoints") or {}
            flow = (activity.get("boilerFlowTemperature") or {}).get("celsius")
            if flow is not None:
                cast(Any, zone_state).boiler_flow_temp = float(flow)
            await self.update_zone_data(zone_state)
            # tadoasync conflates non-None with True and update_zone_data()
            # resolves None to False, so the raw payload is authoritative.
            zone_state.open_window_detected = bool(raw_zone.get("openWindowDetected"))
            if (
                _LOGGER.isEnabledFor(logging.DEBUG)
                and raw_zone.get("openWindowDetected") is not None
            ):
                _LOGGER.debug(
                    "Raw zoneStates openWindowDetected for zone %s: %s "
                    "(openWindow: %s)",
                    zone_id,
                    raw_zone.get("openWindowDetected"),
                    raw_zone.get("openWindow"),
                )

        return zone_states

    async def reset_all_zones_overlay(
        self, zones: list[int], *, before_send: Callable[[], None] | None = None
    ) -> None:
        """Reset overlay for multiple zones (Bulk API)."""
        if not zones:
            return

        def uri() -> str:
            if before_send is not None:
                before_send()
            rooms = ",".join(str(z) for z in zones)
            return f"homes/{self._home_id}/overlay?rooms={rooms}"

        if before_send is not None:
            before_send()
        await self._request(uri if before_send else uri(), method=HttpMethod.DELETE)

    async def set_all_zones_overlay(self, overlays: list[dict[str, Any]]) -> None:
        """Set overlay for multiple zones (Bulk API)."""
        if not overlays:
            return

        await self._request(
            f"homes/{self._home_id}/overlay",
            data={"overlays": overlays},
            method=HttpMethod.POST,
        )

    async def set_hot_water_zone_overlay(
        self, zone_id: int, data: dict[str, Any]
    ) -> None:
        """Set overlay for a hot water zone."""
        await self._request(
            f"homes/{self._home_id}/zones/{zone_id}/overlay",
            data=data,
            method=HttpMethod.PUT,
        )

    async def reset_hot_water_zone_overlay(self, zone_id: int) -> None:
        """Reset overlay for a hot water zone."""
        await self._request(
            f"homes/{self._home_id}/zones/{zone_id}/overlay",
            method=HttpMethod.DELETE,
        )

    async def set_temperature_offset(self, serial_no: str, offset: float) -> None:
        """Set the temperature offset for a device."""
        await self._request(
            f"devices/{serial_no}/temperatureOffset",
            data={"celsius": offset},
            method=HttpMethod.PUT,
        )

    async def get_zone_default_overlay(self, zone_id: int) -> dict[str, Any]:
        """Room default termination. One read per zone, not part of the poll."""
        response = await self._request(
            f"homes/{self._home_id}/zones/{zone_id}/defaultOverlay"
        )
        payload = orjson.loads(response)
        if not isinstance(payload, dict):
            raise ValueError(f"Zone {zone_id} default overlay was not an object")
        return cast(dict[str, Any], payload)

    async def set_zone_default_overlay(
        self, zone_id: int, termination: dict[str, Any]
    ) -> None:
        """Set the Classic room's default device-override termination."""
        await self._request(
            f"homes/{self._home_id}/zones/{zone_id}/defaultOverlay",
            data={"terminationCondition": termination},
            method=HttpMethod.PUT,
        )

    async def get_away_configuration(self, zone_id: int) -> dict[str, Any]:
        """Get the away configuration for a zone."""
        response = await self._request(
            f"homes/{self._home_id}/zones/{zone_id}/awayConfiguration"
        )
        return cast(dict[str, Any], orjson.loads(response))

    async def set_away_configuration(
        self,
        zone_id: int,
        temp: float | None,
        preheating_level: str = "OFF",
        mode: str = "HEATING",
    ) -> None:
        """Set the away configuration for a zone.

        Pass temp=None to disable away temperature (power OFF).
        """
        data: dict[str, Any] = {"type": mode, "preheatingLevel": preheating_level}
        if temp is not None:
            data["minimumAwayTemperature"] = {"celsius": temp}
        await self._request(
            f"homes/{self._home_id}/zones/{zone_id}/awayConfiguration",
            data=data,
            method=HttpMethod.PUT,
        )

    async def set_dazzle_mode(self, zone_id: int, enabled: bool) -> None:
        """Set dazzle mode for a zone."""
        await self._request(
            f"homes/{self._home_id}/zones/{zone_id}/dazzle",
            data={"enabled": enabled},
            method=HttpMethod.PUT,
        )

    async def get_early_start(self, zone_id: int) -> bool | None:
        """Return whether early start is enabled for a zone."""
        response = await self._request(
            f"homes/{self._home_id}/zones/{zone_id}/earlyStart"
        )
        data = orjson.loads(response)
        if isinstance(data, dict) and "enabled" in data:
            return bool(data["enabled"])
        return None

    async def set_early_start(self, zone_id: int, enabled: bool) -> None:
        """Set early start configuration for a zone."""
        await self._request(
            f"homes/{self._home_id}/zones/{zone_id}/earlyStart",
            data={"enabled": enabled},
            method=HttpMethod.PUT,
        )

    async def set_open_window_detection(
        self, zone_id: int, enabled: bool, timeout_seconds: int | None = None
    ) -> None:
        """Set open window detection configuration for a zone."""
        data: dict[str, Any] = {"enabled": enabled}
        if enabled and timeout_seconds is not None:
            data["timeoutInSeconds"] = timeout_seconds

        await self._request(
            f"homes/{self._home_id}/zones/{zone_id}/openWindowDetection",
            data=data,
            method=HttpMethod.PUT,
        )

    async def get_capabilities(self, zone: int) -> Capabilities:
        """Get capabilities, keeping the single-toggle swing list per mode."""
        response = await self._request(
            f"homes/{self._home_id}/zones/{zone}/capabilities"
        )
        return load_classic_capabilities(orjson.loads(response))

    async def identify_device(self, serial_no: str) -> None:
        """Identify a device (make it flash)."""
        await self._request(
            f"devices/{serial_no}/identify",
            method=HttpMethod.POST,
        )

    def _active_timetable_uri(self, zone_id: int) -> str:
        """Classic v2 activeTimetable path for a zone."""
        return f"homes/{self._home_id}/zones/{zone_id}/schedule/activeTimetable"

    async def get_active_timetable(self, zone_id: int) -> dict[str, Any]:
        """Get the active timetable for a classic zone."""
        response = await self._request(self._active_timetable_uri(zone_id))
        return cast(dict[str, Any], orjson.loads(response))

    async def set_active_timetable(self, zone_id: int, timetable_id: int) -> None:
        """Set the active timetable id for a classic zone (0/1/2)."""
        await self._request(
            self._active_timetable_uri(zone_id),
            data={"id": timetable_id},
            method=HttpMethod.PUT,
        )

    def _timetable_blocks_uri(
        self, zone_id: int, timetable_id: int, day_type: str
    ) -> str:
        """Classic v2 timetable blocks path for one dayType."""
        return (
            f"homes/{self._home_id}/zones/{zone_id}/schedule/"
            f"timetables/{timetable_id}/blocks/{day_type}"
        )

    async def set_timetable_blocks(
        self,
        zone_id: int,
        timetable_id: int,
        day_type: str,
        blocks: list[dict[str, Any]],
    ) -> None:
        """Replace all blocks for one zone/timetable/dayType (classic v2 PUT)."""
        await self._request(
            self._timetable_blocks_uri(zone_id, timetable_id, day_type),
            data=cast(Any, blocks),
            method=HttpMethod.PUT,
        )

    async def get_timetable_blocks(
        self, zone_id: int, timetable_id: int
    ) -> list[dict[str, Any]]:
        """GET all blocks for one timetable type (all dayTypes in one call)."""
        response = await self._request(
            f"homes/{self._home_id}/zones/{zone_id}/schedule/"
            f"timetables/{timetable_id}/blocks"
        )
        parsed = orjson.loads(response)
        return parsed if isinstance(parsed, list) else []

    async def list_boiler_drivers(self) -> list[dict[str, Any]]:
        """Return the home's boiler drivers.

        Each row has ``number`` and usually ``driverShortSerialNo``.
        An empty list means this home has nothing to assign.
        """
        response = await self._request(f"homes/{self._home_id}/heatingCircuits")
        parsed = orjson.loads(response)
        if not isinstance(parsed, list):
            return []
        return [row for row in parsed if isinstance(row, dict)]

    async def read_zone_control(self, zone_id: int) -> dict[str, Any]:
        """Return one zone's control block, including its driver number."""
        response = await self._request(f"homes/{self._home_id}/zones/{zone_id}/control")
        parsed = orjson.loads(response)
        return parsed if isinstance(parsed, dict) else {}

    async def assign_zone_circuit(
        self, zone_id: int, circuit_number: int | None
    ) -> None:
        """Put a heating zone on a boiler driver. None clears it."""
        payload: dict[str, object] = {"circuitNumber": circuit_number}
        await self._request(
            f"homes/{self._home_id}/zones/{zone_id}/control/heatingCircuit",
            data=payload,
            method=HttpMethod.PUT,
        )
