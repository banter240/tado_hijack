"""Mapper and Data Orchestrator for Tado X."""

from __future__ import annotations

import logging
from typing import Any

from pydantic import ValidationError

from ...const import (
    GEN_X,
    KNOWN_CONNECTION_STATES,
    KNOWN_POWER_STATES,
    KNOWN_PRESENCE_STATES,
    KNOWN_TERMINATION_TYPES,
    TADOX_VIRTUAL_HOT_WATER_ZONE_ID,
)
from ...lib.tadox_api import TadoXApi
from ...lib.tadox_models import (
    KNOWN_PROGRAMMER_STATES,
    TadoXDevice,
    TadoXFlowTempSettings,
    TadoXHotWaterState,
    TadoXZoneState,
    fold_written_flow_temp,
)
from ..logging_utils import get_redacted_logger, warn_unknown_enum
from ..models_unified import UnifiedTadoData

_LOGGER = get_redacted_logger(__name__)


class TadoXMapper:
    """Orchestrates Tado X data fetching and maps it to Unified models.

    This keeps the Coordinator generic.
    """

    def __init__(self, bridge: TadoXApi, enable_flow_temp: bool = False) -> None:
        """Initialize the Tado X mapper."""
        self.bridge = bridge
        # None = not probed; True = installed; False = not installed (skip future calls)
        self._hot_water_available: bool | None = None
        self.enable_flow_temp = enable_flow_temp
        self._flow_temp_available: bool | None = None
        self._flow_temp_cached: TadoXFlowTempSettings | None = None

    async def _fetch_flow_temp_safe(self) -> TadoXFlowTempSettings | None:
        """Fetch flow temperature optimization settings (opt-in, 404-cached).

        A 404 (no OpenTherm device) is cached so later polls skip the call.
        """
        if not self.enable_flow_temp:
            return None
        if self._flow_temp_available is False:
            return None

        try:
            result = await self.bridge.async_get_flow_temperature_optimization()
        except ValidationError as e:
            _LOGGER.warning(
                "Tado X flow temperature optimization settings failed schema "
                "validation; the API shape may have changed",
                exc_info=e,
            )
            return None
        except Exception as e:
            _LOGGER.debug("Tado X flow temp fetch failed (transient): %s", e)
            return None

        if result is None:
            if self._flow_temp_available is not False:
                _LOGGER.debug(
                    "Tado X flow temperature optimization not available "
                    "(no OpenTherm boiler control device)"
                )
                self._flow_temp_available = False
            return None

        self._flow_temp_available = True
        return result

    async def async_fetch_unified_data(self) -> UnifiedTadoData:
        """Fetch all relevant Tado X data and return a UnifiedTadoData container."""
        _LOGGER.debug("Fetching unified Tado X data from Hops")

        try:
            room_states = await self.bridge.async_get_room_states()
            snapshot = await self.bridge.async_get_rooms_and_devices()
        except Exception as e:
            _LOGGER.error(
                "Tado X unified data fetch FAILED: %s (type: %s)",
                e,
                type(e).__name__,
                exc_info=True,
            )
            room_states = []
            snapshot = None

        home_state = await self.async_fetch_home_state()
        # Preserve full HomeState object (includes presence_locked) instead of stripping fields
        rooms = snapshot.rooms if snapshot else []
        other_devices = snapshot.other_devices if snapshot else []

        unified_data = UnifiedTadoData(
            home_state=home_state,
            api_status="online",
            zones={room.room_id: room for room in rooms},
            limit=0,
            remaining=0,
            generation=GEN_X,
        )

        if (flow_temp := await self._fetch_flow_temp_safe()) is not None:
            unified_data.flow_temp = flow_temp
            self._flow_temp_cached = flow_temp
        elif self._flow_temp_available is True:
            # Keep last known settings on transient failures
            unified_data.flow_temp = self._flow_temp_cached

        for state in room_states:
            self._audit_zone_state(state)
            self._log_raw_open_window(state)
            unified_data.zone_states[str(state.room_id)] = state

        await self._augment_with_hot_water(unified_data.zone_states)

        all_hops_devices = other_devices + [
            dev for room in rooms for dev in room.devices
        ]
        for dev in all_hops_devices:
            self._audit_device(dev)
            unified_data.devices[dev.serial_no] = dev

        return unified_data

    def has_flow_temp_optimization(self) -> bool:
        """True when flow temperature optimization settings were fetched."""
        return self._flow_temp_cached is not None

    async def async_fetch_zones(self) -> dict[str, Any]:
        """Fetch Tado X room states (fast poll)."""
        try:
            room_states = await self.bridge.async_get_room_states()
        except Exception as e:
            _LOGGER.error(
                "Tado X room states fetch FAILED: %s (type: %s)",
                e,
                type(e).__name__,
                exc_info=True,
            )
            return {}
        result: dict[str, Any] = {}
        for state in room_states:
            self._audit_zone_state(state)
            self._log_raw_open_window(state)
            result[str(state.room_id)] = state
        await self._augment_with_hot_water(result)
        return result

    async def async_fetch_metadata(self) -> tuple[dict[int, Any], dict[str, Any]]:
        """Fetch Tado X metadata (slow poll): rooms and devices."""
        try:
            snapshot = await self.bridge.async_get_rooms_and_devices()
        except Exception as e:
            _LOGGER.error(
                "Tado X metadata fetch FAILED: %s (type: %s)",
                e,
                type(e).__name__,
                exc_info=True,
            )
            return {}, {}

        rooms = snapshot.rooms if snapshot else []
        other_devices = snapshot.other_devices if snapshot else []

        zones_meta: dict[int, Any] = {room.room_id: room for room in rooms}
        all_devices = other_devices + [dev for room in rooms for dev in room.devices]
        for dev in all_devices:
            self._audit_device(dev)
        devices_meta: dict[str, Any] = {dev.serial_no: dev for dev in all_devices}

        if (flow_temp := await self._fetch_flow_temp_safe()) is not None:
            self._flow_temp_cached = flow_temp

        return zones_meta, devices_meta

    def get_flow_temp_cached(self) -> TadoXFlowTempSettings | None:
        """Return the last fetched flow temperature settings (None = off/404)."""
        return self._flow_temp_cached

    def note_written_flow_temp(self, payload: dict[str, Any]) -> None:
        """Fold a successful write into the cached flow settings.

        The regular poll does not read the flow endpoint, so after the
        optimistic grace expires the entities would fall back to the
        pre-write cached value. Folding the written fields into the cache
        keeps them true until the next real GET replaces them (#215).
        """
        self._flow_temp_cached = fold_written_flow_temp(self._flow_temp_cached, payload)

    def is_feature_supported(self, feature: str) -> bool:
        """Check if a specific Hijack feature is supported by Tado X hardware."""
        unsupported = ("dazzle_mode", "early_start")
        return feature not in unsupported

    def is_device_compatible(self, device_type: str) -> bool:
        """Check if device is compatible with Tado X generation."""
        from ...const import DEVICE_SUFFIXES_TADO_X, DEVICE_TYPE_IB02

        # X uses IB02 (Bridge X) and devices ending in "04" or "05"
        return (
            device_type == DEVICE_TYPE_IB02
            or device_type.endswith(DEVICE_SUFFIXES_TADO_X)
            or "DUMMY" in device_type
        )

    def get_bridge_device_types(self) -> set[str]:
        """Get bridge device types for Tado X."""
        from ...const import TADOX_BRIDGE_DEVICE_TYPES

        return set(TADOX_BRIDGE_DEVICE_TYPES)

    def get_rate_limit_source(self) -> TadoXApi:
        """Return the Hops API bridge as the rate limit data source."""
        return self.bridge

    def _log_raw_open_window(self, state: TadoXZoneState) -> None:
        """Log the raw openWindow field of a room poll (#232).

        Classic logs the same pair in TadoHijackClient.get_zone_states().
        The raw value is logged even when it is None so a missing field is
        distinguishable from a poll that never ran.
        """
        if _LOGGER.isEnabledFor(logging.DEBUG):
            _LOGGER.debug(
                "Raw rooms openWindow for room %s: %s (activated: %s)",
                state.room_id,
                state.open_window,
                state.open_window_detected,
            )

    def _audit_zone_state(self, state: TadoXZoneState) -> None:
        """Surface unknown enum values from the zone state poll."""
        if state.connection is not None:
            warn_unknown_enum(
                _LOGGER,
                "connection state",
                state.connection.state,
                KNOWN_CONNECTION_STATES,
            )
        if state.manual_control_termination is not None:
            warn_unknown_enum(
                _LOGGER,
                "termination type",
                state.manual_control_termination.type,
                KNOWN_TERMINATION_TYPES,
            )
        warn_unknown_enum(
            _LOGGER, "setting power", state.setting.power, KNOWN_POWER_STATES
        )

    def _audit_device(self, device: TadoXDevice) -> None:
        warn_unknown_enum(
            _LOGGER,
            "connection state",
            device.connection.state,
            KNOWN_CONNECTION_STATES,
        )

    async def async_fetch_home_state(self) -> Any:
        """Fetch presence/home state."""
        state = await self.bridge.async_get_home_state()
        warn_unknown_enum(
            _LOGGER, "presence", getattr(state, "presence", None), KNOWN_PRESENCE_STATES
        )
        return state

    async def async_fetch_capabilities(self, zone_id: int) -> Any:
        """Not used for Tado X — no separate capabilities endpoint."""
        return None

    async def async_fetch_away_config(self, zone_id: int) -> float | None:
        """Not used for Tado X — no away configuration endpoint."""
        return None

    async def async_fetch_early_start(self, zone_id: int) -> bool | None:
        """Not used for Tado X — no early start endpoint."""
        return None

    async def async_set_temperature_offset(self, serial_no: str, offset: float) -> None:
        """Set temperature offset via Hops API."""
        await self.bridge.async_set_temperature_offset(serial_no, offset)

    async def _fetch_hot_water_state_safe(self) -> TadoXHotWaterState | None:
        """Fetch hot water state with caching for unavailable/uncontrollable."""
        if self._hot_water_available is False:
            return None

        try:
            result = await self.bridge.async_get_hot_water_state()
        except ValidationError:
            _LOGGER.warning(
                "Tado X hot water programmer state failed schema validation; "
                "the API shape may have changed"
            )
            return None
        except Exception as e:
            _LOGGER.debug("Tado X hot water state fetch failed (transient): %s", e)
            return None

        if result is None or not result.is_controllable:
            if self._hot_water_available is not False:
                if result is None:
                    _LOGGER.debug(
                        "Tado X hot water programmer not detected (no hardware)"
                    )
                else:
                    _LOGGER.info(
                        "Tado X hot water not controllable via "
                        "programmer/domesticHotWater (state=%s); "
                        "skipping water_heater entity",
                        result.state,
                    )
                self._hot_water_available = False
            return None

        self._hot_water_available = True
        warn_unknown_enum(
            _LOGGER, "hot water programmer state", result.state, KNOWN_PROGRAMMER_STATES
        )
        _LOGGER.debug("Tado X hot water state: %s", result.state)
        return result

    async def _augment_with_hot_water(self, zones: dict[str, Any]) -> None:
        """Inject Tado X hot water state from Hops (real hardware, synthetic ID)."""
        if (hw := await self._fetch_hot_water_state_safe()) is not None:
            zones[str(TADOX_VIRTUAL_HOT_WATER_ZONE_ID)] = hw
