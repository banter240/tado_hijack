"""Data Update Coordinator for Tado Hijack."""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

import aiohttp
from homeassistant.core import (
    HomeAssistant,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from tadoasync import Tado, TadoError

if TYPE_CHECKING:
    from tadoasync.models import Device

    from . import TadoConfigEntry
    from .helpers.client import TadoHijackClient

from .const import (
    BOOST_MODE_TEMP,
    CIRCUIT_UNASSIGNED,
    CONF_API_PROXY_URL,
    CONF_AUTO_API_QUOTA_PERCENT,
    CONF_DEBOUNCE_TIME,
    CONF_DISABLE_POLLING_WHEN_THROTTLED,
    CONF_ENABLE_DUMMY_ZONES,  # [DUMMY_HOOK]
    CONF_FEATURE_FLOW_TEMP,
    CONF_FETCH_EXTENDED_DATA,
    CONF_FULL_CLOUD_MODE,
    CONF_GENERATION,
    CONF_JITTER_PERCENT,
    CONF_LINK_LOCAL_DEVICES,
    CONF_MIN_AUTO_QUOTA_INTERVAL_S,
    CONF_OFFSET_POLL_INTERVAL,
    CONF_PRESENCE_POLL_INTERVAL,
    CONF_PROXY_LOCAL_ENTITIES,
    CONF_QUOTA_SAFETY_RESERVE,
    CONF_RECOVERY_CLOUD_REPLAY,
    CONF_REDUCED_POLLING_ACTIVE,
    CONF_REDUCED_POLLING_END,
    CONF_REDUCED_POLLING_INTERVAL,
    CONF_REDUCED_POLLING_START,
    CONF_REFRESH_AFTER_RESUME,
    CONF_REFRESH_PLANS_AFTER_RESET,
    CONF_SIMULATED_DAILY_LIMIT,
    CONF_SLOW_POLL_INTERVAL,
    CONF_SUPPRESS_REDUNDANT_BUTTONS,
    CONF_SUPPRESS_REDUNDANT_CALLS,
    CONF_THROTTLE_THRESHOLD,
    CONF_ZONE_TEMP_ENTITIES,
    DEFAULT_AUTO_API_QUOTA_PERCENT,
    DEFAULT_DEBOUNCE_TIME,
    DEFAULT_FEATURE_FLOW_TEMP,
    DEFAULT_JITTER_PERCENT,
    DEFAULT_LINK_LOCAL_DEVICES,
    DEFAULT_MIN_AUTO_QUOTA_INTERVAL_S,
    DEFAULT_OFFSET_POLL_INTERVAL,
    DEFAULT_PRESENCE_POLL_INTERVAL,
    DEFAULT_PROXY_LOCAL_ENTITIES,
    DEFAULT_QUOTA_SAFETY_RESERVE,
    DEFAULT_RECOVERY_CLOUD_REPLAY,
    DEFAULT_REDUCED_POLLING_END,
    DEFAULT_REDUCED_POLLING_INTERVAL,
    DEFAULT_REDUCED_POLLING_START,
    DEFAULT_REFRESH_AFTER_RESUME,
    DEFAULT_REFRESH_PLANS_AFTER_RESET,
    DEFAULT_SIMULATED_DAILY_LIMIT,
    DEFAULT_SLOW_POLL_INTERVAL,
    DEFAULT_SUPPRESS_REDUNDANT_BUTTONS,
    DEFAULT_SUPPRESS_REDUNDANT_CALLS,
    DEFAULT_THROTTLE_THRESHOLD,
    DOMAIN,
    DUMMY_ZONE_ID_TADOX_HOT_WATER,
    GEN_CLASSIC,
    GEN_X,
    MIN_AUTO_QUOTA_INTERVAL_S,
    MIN_PROXY_INTERVAL_S,
    OVERLAY_MANUAL,
    OVERLAY_NEXT_BLOCK,
    OVERLAY_PRESENCE,
    OVERLAY_ROOM,
    OVERLAY_TIMER,
    POWER_OFF,
    POWER_ON,
    RESUME_REFRESH_DELAY_S,
    SECONDS_PER_HOUR,
    TADOX_VIRTUAL_HOT_WATER_ZONE_ID,
    TEMP_DEFAULT_AC,
    TEMP_DEFAULT_HEATING,
    TEMP_DEFAULT_HOT_WATER,
    TERMINATION_MANUAL,
    TERMINATION_TIMER,
    THROTTLE_RECOVERY_INTERVAL_S,
    TIMETABLE_SELECT_MIXED,
    TIMETABLE_SEVEN_DAY,
    TRANSIENT_BACKOFF_MAX_FACTOR,
    TRANSIENT_BACKOFF_START_S,
    ZONE_TYPE_AIR_CONDITIONING,
    ZONE_TYPE_HEATING,
    ZONE_TYPE_HOT_WATER,
)
from .dummy.dummy_handler import TadoDummyHandler  # [DUMMY_HOOK]
from .exceptions import TadoOfflineError, TadoRateLimitError
from .helpers.ac_overlay import pick_cap_value, resolve_ac_attr
from .helpers.ac_power_feedback import AcPowerFeedback
from .helpers.action_provider_base import TadoActionProvider
from .helpers.api_manager import TadoApiManager
from .helpers.auth_manager import AuthManager
from .helpers.availability_tracker import AvailabilityTracker
from .helpers.client import TadoHijackClient
from .helpers.cloud_open_window import CloudOpenWindowTracker
from .helpers.data_manager import TadoDataManager, UnifiedDataProvider
from .helpers.device_linker import get_climate_entity_id, update_serial_aliases
from .helpers.entity_resolver import EntityResolver
from .helpers.event_handlers import TadoEventHandler
from .helpers.hot_water_duration import (
    HoldMode,
    HotWaterDuration,
    programmer_next_block,
    programmer_return_mode,
)
from .helpers.linked_resume import LinkedResume
from .helpers.local_proxy import LocalProxyManager
from .helpers.logging_utils import get_redacted_logger, log_secrets, redact
from .helpers.offline_fallback import OfflineFallback
from .helpers.offset_cal_config import OffsetCalSchedulerMixin
from .helpers.optimistic_manager import OptimisticManager, ZoneOverlayFields
from .helpers.overlay_builder import (
    build_overlay_data,
    termination_from_default_overlay,
    until_next_block_termination,
)
from .helpers.poll_scheduler import PollScheduler
from .helpers.property_manager import PropertyManager
from .helpers.quota_math import (
    calculate_remaining_polling_budget,
    calculate_safety_reserve_interval,
    calculate_weighted_interval,
    check_quota_reset,
    get_seconds_until_reset,
    is_in_reset_safe_window,
)
from .helpers.rate_limit_manager import RateLimitManager
from .helpers.recovery_listener import LocalRecoveryListener
from .helpers.recovery_queue import LocalRecoveryQueue
from .helpers.reset_window_tracker import ResetWindowTracker
from .helpers.schedule import (
    blocks_from_schedule_state,
    build_classic_blocks,
    build_refresh_all_schedules_command,
    build_refresh_schedule_command,
    build_set_schedule_command,
    build_x_hot_water_payload,
    build_x_payload,
    ensure_full_day,
    ha_days_for_tado_day,
    next_block_start,
    parse_blocks,
    parse_classic_plan,
    parse_x_plan,
    plan_refresh_zone_ids,
    refresh_schedule_queue_key,
    resolve_day_types,
    resolve_timetable_type,
    schedule_capable_zone_ids,
    schedule_queue_key,
    setting_type_for_zone,
    tadox_hot_water_schedule_zone,
    zone_supports_schedule,
)
from .helpers.state_patcher import patch_zone_overlay, patch_zone_resume
from .helpers.storage import TadoStorage
from .helpers.tadov3.action_provider import TadoV3ActionProvider
from .helpers.tadov3.mapper import TadoV3Mapper
from .helpers.tadox.action_provider import TadoXActionProvider
from .helpers.tadox.mapper import TadoXMapper
from .helpers.timetable import (
    build_refresh_all_command,
    build_refresh_command,
    build_set_command,
    compatible_zone_ids,
    entry_for_type,
    normalize_api_entry,
    normalize_timetable_type,
    refresh_queue_key,
    set_queue_key,
    unique_zone_ids,
    zone_has_classic_timetable,
)
from .helpers.utils import apply_jitter
from .helpers.window_controller import WindowController
from .helpers.zone_utils import get_zone_type, open_window_timeout_seconds
from .lib.patches import get_handler
from .lib.tadox_api import TadoXApi
from .models import CommandType, RateLimit, TadoCommand, TadoData

_LOGGER = get_redacted_logger(__name__)
_PLAN_REFRESH_MIN_GAP = timedelta(hours=20)


def _reject_tadox_hot_water_presence(overlay_mode: str | None) -> None:
    """Tado X hot water has no presence end mode."""
    if overlay_mode == OVERLAY_PRESENCE:
        raise ServiceValidationError(
            "Tado X hot water cannot end when presence changes"
        )


@dataclass(frozen=True, slots=True)
class _TadoxHotWaterOp:
    """One Tado X programmer action. Power None resumes the plan."""

    action: str
    failure: str
    validate: Callable[[], tuple[bool, str | None]]
    skip: Callable[[int, Any, bool], bool]
    skip_reason: str
    mark_dummy: Callable[[Any, int], None]
    power: str | None
    send: Callable[[], Awaitable[Any]]


class TadoDataUpdateCoordinator(OffsetCalSchedulerMixin, DataUpdateCoordinator[Any]):
    """Orchestrates Tado integration logic via specialized managers."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: TadoConfigEntry,
        client: Tado,
        scan_interval: int,
    ):
        """Initialize Tado coordinator."""
        self._tado = client

        self.generation = entry.data.get(CONF_GENERATION, GEN_CLASSIC)

        # Migration: old values
        if self.generation in ("v2", "v3", "v2_v3", "classic"):
            self.generation = GEN_CLASSIC
        elif self.generation == GEN_X:
            self.generation = GEN_X

        self.full_cloud_mode = entry.data.get(CONF_FULL_CLOUD_MODE, False)
        self.link_local_devices = entry.data.get(
            CONF_LINK_LOCAL_DEVICES, DEFAULT_LINK_LOCAL_DEVICES
        )
        self.proxy_local_entities = entry.data.get(
            CONF_PROXY_LOCAL_ENTITIES, DEFAULT_PROXY_LOCAL_ENTITIES
        )
        self.fetch_extended_data = entry.data.get(CONF_FETCH_EXTENDED_DATA, True)
        self.provider: UnifiedDataProvider | None = None

        if self.generation == GEN_X:
            self.tadox_bridge = TadoXApi(client)
            self.provider = TadoXMapper(
                self.tadox_bridge,
                enable_flow_temp=entry.data.get(
                    CONF_FEATURE_FLOW_TEMP, DEFAULT_FEATURE_FLOW_TEMP
                ),
            )
            _LOGGER.debug("Initialized Tado X mode")
        elif self.generation == GEN_CLASSIC:
            self.provider = TadoV3Mapper(cast(TadoHijackClient, client))
            _LOGGER.info(
                "Initialized Classic mode (full_cloud=%s)", self.full_cloud_mode
            )
        else:
            raise ValueError(f"Unknown generation: {self.generation}")

        update_interval = (
            timedelta(seconds=scan_interval) if scan_interval > 0 else None
        )

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=update_interval,
        )

        throttle_threshold = int(
            entry.data.get(CONF_THROTTLE_THRESHOLD, DEFAULT_THROTTLE_THRESHOLD)
        )
        self._disable_polling_when_throttled: bool = bool(
            entry.data.get(CONF_DISABLE_POLLING_WHEN_THROTTLED, False)
        )
        self._debounce_time = int(
            entry.data.get(CONF_DEBOUNCE_TIME, DEFAULT_DEBOUNCE_TIME)
        )
        self._auto_api_quota_percent = int(
            entry.data.get(CONF_AUTO_API_QUOTA_PERCENT, DEFAULT_AUTO_API_QUOTA_PERCENT)
        )
        self._refresh_after_resume: bool = bool(
            entry.data.get(CONF_REFRESH_AFTER_RESUME, DEFAULT_REFRESH_AFTER_RESUME)
        )
        self._refresh_plans_after_reset: bool = bool(
            entry.data.get(
                CONF_REFRESH_PLANS_AFTER_RESET, DEFAULT_REFRESH_PLANS_AFTER_RESET
            )
        )
        self._last_plan_refresh_at: datetime | None = None
        self._suppress_redundant_calls: bool = bool(
            entry.data.get(
                CONF_SUPPRESS_REDUNDANT_CALLS, DEFAULT_SUPPRESS_REDUNDANT_CALLS
            )
        )
        self._suppress_redundant_buttons: bool = bool(
            entry.data.get(
                CONF_SUPPRESS_REDUNDANT_BUTTONS, DEFAULT_SUPPRESS_REDUNDANT_BUTTONS
            )
        )
        self._recovery_cloud_replay: bool = bool(
            entry.data.get(CONF_RECOVERY_CLOUD_REPLAY, DEFAULT_RECOVERY_CLOUD_REPLAY)
        )
        self._base_scan_interval = scan_interval  # Store original interval

        self.is_polling_enabled = True  # Master switch (always starts ON)
        self.is_reduced_polling_logic_enabled = bool(
            entry.data.get(CONF_REDUCED_POLLING_ACTIVE, False)
        )

        self.rate_limit = RateLimitManager(
            throttle_threshold,
            self.provider.get_rate_limit_source() if self.provider else get_handler(),
            simulated_limit=int(
                entry.data.get(
                    CONF_SIMULATED_DAILY_LIMIT, DEFAULT_SIMULATED_DAILY_LIMIT
                )
            ),
        )
        # v2 and Hops both spend the same account quota; watch whichever answered last.
        self.rate_limit.add_source(get_handler())
        if bridge := getattr(self, "tadox_bridge", None):
            self.rate_limit.add_source(bridge)
        self.auth_manager = AuthManager(hass, entry, client)
        self.property_manager = PropertyManager(self)

        slow_poll_s = entry.data.get(
            CONF_SLOW_POLL_INTERVAL, DEFAULT_SLOW_POLL_INTERVAL
        )
        offset_poll_s = entry.data.get(
            CONF_OFFSET_POLL_INTERVAL, DEFAULT_OFFSET_POLL_INTERVAL
        )
        presence_poll_s = entry.data.get(
            CONF_PRESENCE_POLL_INTERVAL, DEFAULT_PRESENCE_POLL_INTERVAL
        )
        self.data_manager = TadoDataManager(
            self,
            client,
            slow_poll_s,
            offset_poll_s,
            presence_poll_s,
            provider=self.provider,
        )
        self.api_manager = TadoApiManager(hass, self, self._debounce_time)
        self._zone_plan_locks: dict[int, asyncio.Lock] = {}
        self._offset_cal_unsub: Callable[[], None] | None = None
        self._plan_edge_unsub: Callable[[], None] | None = None
        self._plan_edge_stopped = False
        self._offset_cal_threshold_unsubs: list[Callable[[], None]] = []
        self._offset_cal_threshold_handle: Callable[[], None] | None = None
        self._offset_cal_threshold_retry: Callable[[], None] | None = None
        self._offset_cal_send_ready_at: dict[int, datetime] = {}
        # serial -> (inside temperature used, offset written)
        self._offset_cal_inside_anchor: dict[str, tuple[float, float]] = {}
        self._offset_cal_window_settle_until: dict[int, datetime] = {}
        self._offset_cal_window_was_open: set[int] = set()
        self._offset_cal_interval_pending: set[int] = set()
        self._offset_cal_interval_unsubs: list[Callable[[], None]] = []
        self._offset_cal_interval_watched: tuple[str, ...] = ()
        self._offset_cal_interval_retry: Callable[[], None] | None = None
        self._offset_cal_interval_flushing = False
        self._offset_cal_interval_flush_again = False
        self._last_offset_cal_at: datetime | None = None
        self._offset_cal_lock = asyncio.Lock()
        # [DUMMY_HOOK]
        self.dummy_handler = TadoDummyHandler(self) if CONF_ENABLE_DUMMY_ZONES else None
        _LOGGER.info(
            "Coordinator Init: Generation=%s, DummiesEnabled=%s, Proxy=%s",
            self.generation,
            CONF_ENABLE_DUMMY_ZONES,
            bool(entry.data.get(CONF_API_PROXY_URL)),
        )

        self.optimistic = OptimisticManager()
        self.entity_resolver = EntityResolver(self)
        self.event_handler = TadoEventHandler(self)
        self.ac_power_feedback = AcPowerFeedback(self)
        self.window_controller: WindowController = WindowController(self)
        self._window_controller_started = False
        self.availability_tracker = AvailabilityTracker(self)
        self.local_proxy = LocalProxyManager(self)
        self.recovery_queue = LocalRecoveryQueue(self, self.availability_tracker)
        self.linked_resume = LinkedResume(self)
        self.cloud_open_window = CloudOpenWindowTracker(self)
        self.offline_fallback = OfflineFallback(self)
        self.recovery_listener = LocalRecoveryListener(
            hass, self, self.availability_tracker, self.recovery_queue
        )
        self._recovery_started = False

        # Initialize action provider now that coordinator is ready
        if self.generation == GEN_X:
            self.action_provider: TadoActionProvider = TadoXActionProvider(self)
        else:
            self.action_provider = TadoV3ActionProvider(self)

        self.zones_meta: dict[int, Any] = {}
        self.devices_meta: dict[str, Device] = {}
        self.bridges: list[Device] = []
        self._climate_to_zone: dict[str, int] = {}
        self._default_termination: dict[int, dict[str, Any]] = {}
        self._default_termination_locks: dict[int, asyncio.Lock] = {}
        self._polling_calls_today = 0
        self._last_quota_reset: datetime | None = None
        self._last_remaining: int | None = None
        self._last_observed: datetime | None = None
        self._consecutive_transient_errors = 0
        self._force_next_update: bool = False
        self._last_ac_swing: dict[int, str] = {}

        # Adaptive quota reset window learning
        self.reset_tracker = ResetWindowTracker()
        self.storage = TadoStorage(hass, entry.entry_id)
        self.hot_water_duration = HotWaterDuration(
            hass,
            self.storage,
            send_boost=lambda: self._async_set_hot_water_tadox_boost(force=True),
            send_off=lambda: self._async_set_hot_water_tadox_off(force=True),
            send_resume=lambda: self._async_set_hot_water_tadox_resume(force=True),
        )

        self.poll_scheduler = PollScheduler(hass)
        self.api_manager.start(entry)
        self.event_handler.setup()
        self._schedule_reset_poll()

    async def async_setup(self) -> None:
        """Set up coordinator and load persistent state."""
        if self.generation == GEN_CLASSIC:
            self.ac_power_feedback.start()
        await self.cloud_open_window.async_restore()
        tracker_data = await self.storage.async_get("reset_tracker")
        if tracker_data:
            self.reset_tracker.load_dict(tracker_data)
            _LOGGER.debug(
                "Restored adaptive quota tracker state (history: %d)",
                self.reset_tracker.history_count,
            )
            if last_reset := self.reset_tracker.get_last_reset_original():
                self._last_quota_reset = last_reset
            self._schedule_reset_poll()

        # Restore persistent quota counters (P1: Quota-Härtung)
        counters = await self.storage.async_get("quota_counters")
        if isinstance(counters, dict):
            calls_today = counters.get("polling_calls_today")
            if isinstance(calls_today, int) and calls_today >= 0:
                self._polling_calls_today = calls_today
            remaining = counters.get("last_remaining")
            if isinstance(remaining, int):
                self._last_remaining = remaining
            observed = counters.get("last_observed")
            if isinstance(observed, str):
                self._last_observed = dt_util.parse_datetime(observed)
            _LOGGER.debug(
                "Restored quota counters: %d calls today, last remaining %s",
                self._polling_calls_today,
                self._last_remaining,
            )

        timetable_data = await self.storage.async_get("timetable_cache")
        if timetable_data:
            restored = {int(k): v for k, v in timetable_data.items()}
            self.data_manager.timetable_cache.update(restored)
            _LOGGER.debug(
                "Restored timetable cache for %d zone(s): %s",
                len(restored),
                restored,
            )

        plan_data = await self.storage.async_get("schedule_blocks_cache")
        if plan_data:
            restored_plans = {int(k): v for k, v in plan_data.items()}
            self.data_manager.schedule_blocks_cache.update(restored_plans)
            _LOGGER.debug(
                "Restored zone plan cache for %d zone(s)",
                len(restored_plans),
            )
        caps_data = await self.storage.async_get("capabilities_cache")
        if isinstance(caps_data, dict) and caps_data:
            restored_caps = self.data_manager.restore_capabilities_cache(caps_data)
            _LOGGER.debug("Restored capabilities cache for %d zone(s)", restored_caps)
        self._schedule_offset_cal_timer()
        self._schedule_plan_edge()
        held = await self.storage.async_get("held_commands")
        self.api_manager.restore_held(held)
        self.api_manager.release_held()

    def get_open_window_timeout_seconds(self, zone_id: int) -> int:
        """Resolve the open window timeout (optimistic > zone metadata)."""
        return open_window_timeout_seconds(self, zone_id)

    def _save_reset_tracker(self) -> None:
        """Persist reset tracker state to storage."""
        self.hass.async_create_task(
            self.storage.async_update("reset_tracker", self.reset_tracker.to_dict())
        )

    def _update_climate_map(self) -> None:
        """Map local climate entities (HomeKit / Matter) to Tado zones by serial."""
        from .helpers.discovery import yield_devices

        self._climate_to_zone.clear()
        for device, zone_id in yield_devices(self, {ZONE_TYPE_HEATING}):
            if climate_id := get_climate_entity_id(
                self.hass, device.serial_no, self.generation
            ):
                self._climate_to_zone[climate_id] = zone_id

    @property
    def client(self) -> TadoHijackClient:
        """Return the Tado client."""
        return cast("TadoHijackClient", self._tado)

    def get_zone_id_from_entity(self, entity_id: str) -> int | None:
        """Resolve a Tado zone ID from any entity ID (HomeKit or Hijack)."""
        return self.entity_resolver.get_zone_id(entity_id)

    def is_feature_supported(self, feature: str) -> bool:
        """Check if a feature is supported by the current hardware generation."""
        return self.provider.is_feature_supported(feature) if self.provider else True

    def get_device_offset(self, serial: str) -> Any:
        """Return the temperature offset for a device."""
        return self.data_manager.offsets_cache.get(serial)

    def get_away_config(self, zone_id: int) -> float | None:
        """Return the away temperature for a zone."""
        return self.data_manager.away_cache.get(zone_id)

    def zone_states_age(self, zone_id: int | None = None) -> float | None:
        """Seconds since room states last arrived, None before the first.

        With zone_id: age of the last fetch that may confirm this room's
        cloud mode (None while unconfirmed).
        """
        return self.data_manager.zone_states_age(zone_id)

    async def async_get_capabilities(self, zone_id: int) -> Any:
        """Return capabilities for a zone."""
        return await self.data_manager.async_get_capabilities(zone_id)

    async def async_refresh_zone_capabilities(self, zone_id: int) -> None:
        """Queue a debounced capabilities GET for one zone."""
        _LOGGER.info("Queued capabilities refresh for zone %s", zone_id)
        self.api_manager.queue_command(
            f"manual_poll_capabilities_{zone_id}",
            TadoCommand(
                CommandType.MANUAL_POLL,
                zone_id=zone_id,
                data={"type": "capabilities", "zone_id": zone_id},
            ),
        )

    def get_active_zones(
        self,
        include_heating: bool = True,
        include_ac: bool = False,
        include_hot_water: bool = False,
    ) -> list[int]:
        """Return a list of active zone IDs filtered by type.

        Delegates to generation-specific action provider.
        """
        return self.action_provider.get_active_zone_ids(
            include_heating=include_heating,
            include_hot_water=include_hot_water,
            include_ac=include_ac,
        )

    async def _async_update_data(self) -> TadoData:
        """Fetch update via DataManager."""
        client = self._tado
        with log_secrets(
            getattr(client, "proxy_token", None),
            getattr(client, "_access_token", None),
            getattr(client, "_refresh_token", None),
        ):
            return await self._fetch_tado_data()

    async def _fetch_tado_data(self) -> TadoData:
        """Fetch update via DataManager."""
        if (cached := self._cached_data_if_poll_skipped()) is not None:
            return cached
        try:
            return await self._run_full_fetch()
        except TadoRateLimitError as err:
            self._force_next_update = False
            self.rate_limit.mark_rate_limited()
            # HA honours retry_after only on UpdateFailed, not on cached data.
            self._set_update_interval(timedelta(seconds=err.retry_after))
            self.poll_scheduler.schedule_reset_poll(
                err.retry_after, self._on_reset_poll
            )
            _LOGGER.warning(
                "Tado API rate limited (429). Backing off for %ds.",
                err.retry_after,
            )
            if self.data:
                return cast(TadoData, self.data)
            raise UpdateFailed(
                redact(f"Tado API rate limited: {err}"),
                retry_after=err.retry_after,
            ) from None
        except (TimeoutError, TadoError, aiohttp.ClientError) as err:
            self._force_next_update = False
            self.offline_fallback.note_call_failed(err)
            if self.data:
                self._back_off_after_transient_error()
                _LOGGER.warning("Tado API transient error, using cached data: %s", err)
                return cast(TadoData, self.data)
            raise UpdateFailed(redact(f"Tado API error: {err}")) from None
        except Exception as err:
            self._force_next_update = False
            _LOGGER.error("Unexpected error fetching Tado data: %s", err, exc_info=True)
            if self.data:
                self._back_off_after_transient_error()
                return cast(TadoData, self.data)
            raise UpdateFailed(redact(f"Unexpected error: {err}")) from None

    def _back_off_after_transient_error(self) -> None:
        """Escalate the poll interval after a failed fetch.

        A failed fetch must not inherit the fast interval that was active
        before the error: returning cached data would keep that interval
        for the rest of the day. Backs off exponentially, capped, until a
        fetch succeeds.
        """
        self._consecutive_transient_errors += 1
        factor = min(
            TRANSIENT_BACKOFF_MAX_FACTOR,
            2 ** (self._consecutive_transient_errors - 1),
        )
        backoff_s = TRANSIENT_BACKOFF_START_S * factor
        _LOGGER.warning(
            "Backing off polling for %ds after %d consecutive fetch error(s)",
            backoff_s,
            self._consecutive_transient_errors,
        )
        self._set_update_interval(timedelta(seconds=backoff_s))

    def _reset_transient_error_backoff(self) -> None:
        """Clear the transient-error escalation after a successful fetch."""
        if self._consecutive_transient_errors:
            _LOGGER.debug(
                "Fetch succeeded again after %d error(s), resuming normal interval",
                self._consecutive_transient_errors,
            )
        self._consecutive_transient_errors = 0

    def _cached_data_if_poll_skipped(self) -> TadoData | None:
        """Return cached data when this cycle must not call Tado.

        None means the fetch continues. A disabled switch, a zero window, or
        a throttle with an empty cache still allows the first fetch.
        """
        if not self.is_polling_enabled and not self._force_next_update:
            _LOGGER.debug("Polling globally disabled via switch.")
            if self.data:
                return cast(TadoData, self.data)
            _LOGGER.info(
                "No data exists, allowing initial fetch despite disabled switch"
            )

        if self._active_zero_window_conf() is not None:
            _LOGGER.debug("In 0-polling window, skipping API call.")
            if self.data:
                self.async_update_interval_local()
                return cast(TadoData, self.data)

        if (
            self._disable_polling_when_throttled
            and self.rate_limit.is_throttled
            and not self._force_next_update
        ):
            _LOGGER.warning(
                "Throttled (remaining: %d, threshold: %d). Polling suspended.",
                self.rate_limit.remaining,
                self.rate_limit.throttle_threshold,
            )
            if self.data:
                if self.rate_limit.out_of_quota:
                    self.offline_fallback.note_quota_exhausted()
                return cast(TadoData, self.data)
            _LOGGER.info("No data exists, allowing initial fetch despite throttling")
        return None

    async def _run_full_fetch(self) -> TadoData:
        """Fetch, record quota cost, and start one-shot background work."""
        quota_start = self.rate_limit.remaining
        _LOGGER.debug("Starting data fetch (quota: %d)", quota_start)
        data = await self.data_manager.fetch_full_update()
        self._apply_fetched_metadata()
        self._record_poll_cost(quota_start)
        # _detect_quota_reset persists both quota counters on every
        # fetch (covers increments above and the remaining baseline).
        if self._detect_quota_reset():
            self._maybe_calibrate_offsets_on_reset()
        data.rate_limit = RateLimit(
            limit=self.rate_limit.limit, remaining=self.rate_limit.remaining
        )
        data.api_status = self.rate_limit.api_status
        self.offline_fallback.note_reachable()
        self.window_controller.note_fresh_cloud_data()
        self._reset_transient_error_backoff()
        self._adjust_interval_for_auto_quota()
        # Reset force flag only after a successful fetch
        self._force_next_update = False
        self._start_post_fetch_tasks()
        return cast(TadoData, data)

    def note_zone_poll(self, states: dict[str, Any]) -> None:
        """Fan a fresh zone-state observation out to the observers."""
        self.linked_resume.note_zone_poll(states)
        self.cloud_open_window.note_zone_poll(states)

    def _apply_fetched_metadata(self) -> None:
        """Copy zones, devices, and bridges from the fetch that just finished."""
        self.zones_meta = self.data_manager.zones_meta
        self.devices_meta = self.data_manager.devices_meta
        update_serial_aliases(self.devices_meta)
        entry = self.config_entry
        if entry is not None:
            from .helpers.device_linker import drop_absent_registry

            drop_absent_registry(
                self.hass,
                entry_id=entry.entry_id,
                zones_meta=self.zones_meta,
                devices_meta=self.devices_meta,
            )
        from .helpers.discovery import get_bridges

        self.bridges = get_bridges(self.devices_meta, self.generation)
        if not self.full_cloud_mode:
            self._update_climate_map()
        self.auth_manager.check_and_update_token()
        self.optimistic.cleanup()
        self.rate_limit.sync_from_headers()

    def _record_poll_cost(self, quota_start: int) -> None:
        """Count this fetch's zone polls, excluding capability and early-start."""
        actual_cost = quota_start - self.rate_limit.remaining
        cap_calls = self.data_manager.take_capabilities_refresh_count()
        es_calls = self.data_manager.take_early_start_refresh_count()
        if actual_cost <= 0:
            return
        poll_calls = max(0, actual_cost - cap_calls - es_calls)
        if poll_calls <= 0:
            return
        self.rate_limit.last_poll_cost = float(poll_calls)
        self._polling_calls_today += poll_calls

    def _start_post_fetch_tasks(self) -> None:
        """Start window and recovery once, then refresh availability.

        Zones have to exist before window and recovery can target them.
        """
        if not self._window_controller_started:
            self._window_controller_started = True
            self.hass.async_create_task(self.window_controller.async_start())
        if not self._recovery_started:
            self._recovery_started = True
            self.hass.async_create_task(self._async_start_recovery_stack())
        else:
            self.availability_tracker.refresh()
        if self._zones_on_threshold():
            self._on_threshold_sensor(None)

    def _handle_throttled_interval(self, seconds_until_reset: int) -> int:
        """Handle polling interval when throttled."""
        if self._disable_polling_when_throttled:
            _LOGGER.warning(
                "Throttled (remaining=%d). Polling suspended until reset.",
                self.rate_limit.remaining,
            )
            return max(THROTTLE_RECOVERY_INTERVAL_S, seconds_until_reset)
        return THROTTLE_RECOVERY_INTERVAL_S

    def _active_zero_window_conf(self) -> dict[str, Any] | None:
        """Reduced-window config while a 0-polling window is active now."""
        if not self.is_reduced_polling_logic_enabled:
            return None
        conf = self._get_reduced_window_config()
        if conf is None or conf.get("interval") != 0:
            return None
        return conf if self._is_in_reduced_window(dt_util.now(), conf) else None

    def _zero_window_sleep_seconds(self, conf: dict[str, Any] | None) -> int | None:
        """Seconds left in an active 0-polling window, or None."""
        now = dt_util.now()
        if not conf or conf.get("interval") != 0:
            return None
        if not self._is_in_reduced_window(now, conf):
            return None

        test_dt = now + timedelta(minutes=1)
        next_reset = self.reset_tracker.get_next_reset_time()
        while self._is_in_reduced_window(test_dt, conf) and test_dt < next_reset:
            test_dt += timedelta(minutes=15)
        diff = int((test_dt - now).total_seconds())
        _LOGGER.debug("In 0-polling window. Sleeping for %ds.", diff)
        return max(self._get_min_auto_quota_interval(), diff)

    def _handle_economy_window_interval(
        self, expected_hour: int | None, expected_minute: int | None
    ) -> int | None:
        """Handle polling interval during economy window."""
        if not self.is_reduced_polling_logic_enabled:
            return None
        conf = self._get_reduced_window_config()
        if not conf or not self._is_in_reduced_window(dt_util.now(), conf):
            return None

        if conf["interval"] == 0:
            return self._zero_window_sleep_seconds(conf)

        _LOGGER.debug("In economy window. Using interval: %ds", conf["interval"])
        return int(conf["interval"])

    def _handle_budget_exhausted(
        self, safety_reserve: int, expected_hour: int | None = None
    ) -> int | None:
        """Handle interval when budget is exhausted."""
        if is_in_reset_safe_window(expected_hour) and safety_reserve > 0:
            safety_interval = calculate_safety_reserve_interval(safety_reserve)
            _LOGGER.debug(
                "Budget exhausted, using safety reserve (%d calls @ %ds interval)",
                safety_reserve,
                safety_interval,
            )
            return safety_interval
        return (
            max(int(self._base_scan_interval), 300)
            if self._base_scan_interval > 0
            else None
        )

    def _calculate_simple_adaptive_interval(
        self, remaining_budget: float, seconds_until_reset: int, min_floor: int
    ) -> int:
        """Calculate simple adaptive interval without reduced window logic."""
        predicted_cost = self.data_manager._measure_zones_poll_cost()

        max_possible_polls = seconds_until_reset / min_floor
        budget_needed = max_possible_polls * predicted_cost

        if budget_needed <= remaining_budget:
            return min_floor

        remaining_polls = remaining_budget / predicted_cost
        if remaining_polls <= 0:
            return SECONDS_PER_HOUR

        adaptive_interval = seconds_until_reset / remaining_polls
        return int(max(min_floor, min(SECONDS_PER_HOUR, adaptive_interval)))

    def _calculate_auto_quota_interval(self) -> int | None:
        """Calculate optimal polling interval based on quota settings.

        Priority:
        1. Invalid limit → safety interval
        2. Throttled → recovery interval
        3. Economy window → reduced interval
        4. Auto quota disabled → None
        5. Budget exhausted → safety reserve or fallback
        6. Normal operation → adaptive interval
        """
        # 0. Validate quota limit
        if self.rate_limit.limit <= 0:
            _LOGGER.warning(
                "Invalid API limit (%d). Using safety interval.",
                self.rate_limit.limit,
            )
            return max(int(self._base_scan_interval), 300)

        expected_hour, expected_minute = self._get_learned_reset_window()
        seconds_until_reset = get_seconds_until_reset(
            self.reset_tracker.get_next_reset_time()
        )

        # 1. Throttling (Highest Priority). An active zero window still
        # wins: recovery polls would burn the last remaining calls.
        if self.rate_limit.is_throttled:
            if (
                sleep := self._zero_window_sleep_seconds(
                    self._active_zero_window_conf()
                )
            ) is not None:
                return sleep
            return self._handle_throttled_interval(seconds_until_reset)

        # 2. Economy Window (if active)
        if self.is_reduced_polling_logic_enabled:
            if interval := self._handle_economy_window_interval(
                expected_hour, expected_minute
            ):
                return interval

        # 3. Auto Quota disabled
        if self._auto_api_quota_percent <= 0:
            return None

        min_floor = self._get_min_auto_quota_interval()
        background_cost_24h, _ = self.data_manager.estimate_daily_reserved_cost()
        safety_reserve = int(
            self.config_entry.data.get(
                CONF_QUOTA_SAFETY_RESERVE, DEFAULT_QUOTA_SAFETY_RESERVE
            )
        )
        remaining_budget = calculate_remaining_polling_budget(
            limit=self.rate_limit.limit,
            remaining=self.rate_limit.remaining,
            background_cost_24h=background_cost_24h,
            throttle_threshold=self.rate_limit.throttle_threshold,
            auto_quota_percent=self._auto_api_quota_percent,
            seconds_until_reset=seconds_until_reset,
            safety_reserve=safety_reserve,
            actual_polls_today=self._polling_calls_today,
        )

        # 4. Budget exhausted
        if remaining_budget <= 0:
            return self._handle_budget_exhausted(safety_reserve, expected_hour)

        # 5. Normal operation - adaptive interval
        if not self.is_reduced_polling_logic_enabled:
            return self._calculate_simple_adaptive_interval(
                remaining_budget, seconds_until_reset, min_floor
            )

        # 6. Weighted interval with reduced window
        if conf := self._get_reduced_window_config():
            return calculate_weighted_interval(
                remaining_budget=remaining_budget,
                predicted_poll_cost=self.data_manager._measure_zones_poll_cost(),
                is_in_reduced_window_func=self._is_in_reduced_window,
                reduced_window_conf=conf,
                min_floor=min_floor,
                next_reset=self.reset_tracker.get_next_reset_time(),
            )

        return SECONDS_PER_HOUR

    def _get_learned_reset_window(self) -> tuple[int | None, int | None]:
        """Get learned reset window from tracker.

        Returns:
            (hour, minute) tuple or (None, None) if using default

        """
        expected = self.reset_tracker.get_expected_window()
        if expected.confidence == "learned":
            return expected.hour, expected.minute
        return None, None

    def _set_update_interval(self, interval: timedelta | None) -> None:
        """Store the next poll interval.

        None stops periodic polling. Pre-commit mypy cannot see
        DataUpdateCoordinator.update_interval, so the only assignment lives
        here and keeps the attribute typed as timedelta or None.
        """
        self.update_interval = interval

    def _base_poll_interval(self) -> timedelta | None:
        """Configured scan interval, or None when that interval is disabled."""
        if self._base_scan_interval > 0:
            return timedelta(seconds=self._base_scan_interval)
        return None

    def _adjust_interval_for_auto_quota(self) -> None:
        """Adjust update interval based on auto API quota percentage."""
        calculated_interval = self._calculate_auto_quota_interval()
        if calculated_interval is None:
            self._set_update_interval(self._base_poll_interval())
            return

        final_interval = float(calculated_interval)
        # Apply jitter only when using proxy (Standard requirement)
        if self.config_entry.data.get(CONF_API_PROXY_URL):
            jitter_percent = float(
                self.config_entry.data.get(CONF_JITTER_PERCENT, DEFAULT_JITTER_PERCENT)
            )
            final_interval = apply_jitter(final_interval, jitter_percent)
            _LOGGER.debug("Applied jitter to interval: %s", final_interval)

        self._set_update_interval(timedelta(seconds=final_interval))

    def _schedule_reset_poll(self) -> None:
        """Schedule automatic poll at daily quota reset time."""
        if self._auto_api_quota_percent <= 0 and not self._refresh_plans_after_reset:
            return

        next_reset = self.reset_tracker.get_next_reset_time()
        now = dt_util.now()
        delay = (next_reset - now).total_seconds()

        _LOGGER.debug(
            "Quota: Scheduling reset poll at %s (in %.1f hours)",
            next_reset.strftime("%Y-%m-%d %H:%M:%S %Z"),
            delay / SECONDS_PER_HOUR,
        )

        self.poll_scheduler.schedule_reset_poll(delay, self._on_reset_poll)

    def _detect_quota_reset(self, stamp_observation: bool = True) -> bool:
        """Detect quota reset by monitoring any increase in remaining quota.

        Since quota only decreases through usage, any upward movement
        unambiguously signals a reset. Uses adaptive learning to track actual
        reset times, independent of time-of-day.
        """
        reset = False
        # Real headers only: the simulated limit must not fake or mask a reset.
        if check_quota_reset(
            limit=self.rate_limit.header_limit,
            remaining=self.rate_limit.header_remaining,
            last_remaining=self._last_remaining,
        ):
            reset = True
            reset_time = dt_util.now()
            self._last_quota_reset = reset_time
            self._polling_calls_today = 0

            self.reset_tracker.record_reset(
                reset_time, observed_after=self._last_observed
            )
            self._save_reset_tracker()
            self._schedule_reset_poll()
            if self._refresh_plans_after_reset:
                self.hass.async_create_task(self._async_refresh_plans_after_reset())

            expected = self.reset_tracker.get_expected_window()
            _LOGGER.info(
                "Quota reset detected! remaining: %d/%d (%d -> %d), "
                "expected window: %s",
                self.rate_limit.header_remaining,
                self.rate_limit.header_limit,
                self._last_remaining,
                self.rate_limit.header_remaining,
                expected,
            )

        if stamp_observation:
            # Only a real fetch guarantees fresh headers; the local sync path
            # may still read the previous response, and stamping it later
            # would push the learning window past the true reset.
            self._last_observed = dt_util.now()
        self._last_remaining = self.rate_limit.header_remaining
        self._save_quota_counters()
        return reset

    def _save_quota_counters(self) -> None:
        """Persist polling_calls_today and last_remaining to storage."""
        self.hass.async_create_task(
            self.storage.async_update(
                "quota_counters",
                {
                    "polling_calls_today": self._polling_calls_today,
                    "last_remaining": self._last_remaining,
                    "last_observed": self._last_observed.isoformat()
                    if self._last_observed
                    else None,
                },
            )
        )

    async def _on_reset_poll(self) -> None:
        """Zone poll when auto quota is on, then weekly plans when that switch is on."""
        if self._auto_api_quota_percent > 0:
            _LOGGER.info("Quota: Executing scheduled reset poll to fetch fresh quota")
            self._force_next_update = True
            await self.async_refresh()
        await self._async_refresh_plans_after_reset()
        self._schedule_reset_poll()

    def _claim_plan_refresh(self) -> list[int] | None:
        """Zones whose stored plan is missing or older than a week."""
        if not self._refresh_plans_after_reset:
            return None
        now = dt_util.utcnow()
        last = self._last_plan_refresh_at
        if last is not None and now - last < _PLAN_REFRESH_MIN_GAP:
            return None
        zone_ids = plan_refresh_zone_ids(self)
        if not zone_ids:
            return None
        self._last_plan_refresh_at = now
        return zone_ids

    async def _async_refresh_plans_after_reset(self) -> None:
        """Fetch weekly plans that are missing or older than a week. No zone poll."""
        zone_ids = self._claim_plan_refresh()
        if not zone_ids:
            return
        _LOGGER.info(
            "Quota reset: refreshing %d weekly plan(s) (generation=%s)",
            len(zone_ids),
            self.generation,
        )
        await self._execute_zone_plan_refreshes(zone_ids)

    def _schedule_expiry_poll(self, delay_s: int) -> None:
        """Schedule a poll to run when a timer expires."""
        self.poll_scheduler.schedule_expiry_poll(
            delay_s, lambda: self.async_manual_poll("zone", silent=True)
        )

    def _schedule_queued_refresh(self) -> None:
        """Schedule a debounced refresh after a resume/off action."""
        self.poll_scheduler.schedule_queued_refresh(
            RESUME_REFRESH_DELAY_S, lambda: self.async_manual_poll("zone", silent=True)
        )

    def _cancel_plan_edge(self) -> None:
        if self._plan_edge_unsub:
            self._plan_edge_unsub()
            self._plan_edge_unsub = None

    def _soonest_plan_edge(self) -> datetime | None:
        """Earliest future block start across the cached weeks."""
        now = dt_util.now()
        soonest: datetime | None = None
        for entry in self.data_manager.schedule_blocks_cache.values():
            if not isinstance(entry, dict):
                continue
            days = entry.get("days")
            if not isinstance(days, dict) or not days:
                continue
            timetable = entry.get("timetable_type")
            start = next_block_start(
                days,
                now,
                str(timetable) if timetable else None,
            )
            if start is not None and (soonest is None or start < soonest):
                soonest = start
        return soonest

    def _schedule_plan_edge(self) -> None:
        """Refresh plan sensors when the next cached block starts. No Tado call."""
        self._cancel_plan_edge()
        if self._plan_edge_stopped:
            return
        when = self._soonest_plan_edge()
        if when is None:
            return
        when_utc = max(
            dt_util.as_utc(when),
            dt_util.utcnow() + timedelta(seconds=1),
        )
        self._plan_edge_unsub = async_track_point_in_utc_time(
            self.hass, self._on_plan_edge, when_utc
        )

    @callback
    def _on_plan_edge(self, _now: datetime) -> None:
        self._plan_edge_unsub = None
        if self._plan_edge_stopped:
            return
        self.async_update_listeners()
        if self.offline_fallback.active:
            self.hass.async_create_task(self.offline_fallback.async_apply_schedules())
        self._schedule_plan_edge()

    def shutdown(self) -> None:
        """Cleanup listeners and tasks."""
        self._plan_edge_stopped = True
        self._cancel_plan_edge()
        if self._offset_cal_unsub:
            self._offset_cal_unsub()
            self._offset_cal_unsub = None
        for unsub in self._offset_cal_threshold_unsubs:
            unsub()
        self._offset_cal_threshold_unsubs = []
        if self._offset_cal_threshold_handle:
            self._offset_cal_threshold_handle()
            self._offset_cal_threshold_handle = None
        if self._offset_cal_threshold_retry:
            self._offset_cal_threshold_retry()
            self._offset_cal_threshold_retry = None
        self._cancel_interval_cal_hold()
        self.hot_water_duration.shutdown()
        self.ac_power_feedback.shutdown()
        self.window_controller.shutdown()
        self.linked_resume.shutdown()
        self.cloud_open_window.shutdown()

        self.offline_fallback.shutdown()
        self.recovery_listener.shutdown()
        self.availability_tracker.shutdown()
        self.local_proxy.shutdown()
        self.recovery_queue.clear()
        self.event_handler.shutdown()
        self.poll_scheduler.shutdown()
        self.api_manager.shutdown()

    async def _async_start_recovery_stack(self) -> None:
        """Start availability tracking and the local recovery listener."""
        await self.availability_tracker.async_start()
        await self.local_proxy.async_start()
        await self.recovery_listener.async_start()
        self.offline_fallback.start()

    async def _execute_manual_poll(
        self,
        refresh_type: str | tuple[str, ...] | None = "all",
        *,
        capability_zone_ids: Iterable[int] = (),
        targeted_polls: Iterable[tuple[str, str]] = (),
    ) -> None:
        """Execute queued poll/refresh work after debounce."""
        unscoped: set[str] = set()
        if isinstance(refresh_type, str) and refresh_type:
            unscoped.add(refresh_type)
        elif isinstance(refresh_type, tuple):
            unscoped.update(refresh_type)
        if "all" in unscoped:
            self.data_manager.invalidate_cache("all")
            await self.async_refresh()
            return
        for kind in unscoped:
            self.data_manager.invalidate_cache(kind)
        skip_targeted = set(unscoped)
        if "capabilities" not in skip_targeted:
            for zone_id in capability_zone_ids:
                self.data_manager.capabilities_cache.pop(int(zone_id), None)
                await self.data_manager.async_get_capabilities(int(zone_id))
        else:
            skip_targeted.add("capabilities")
        for kind, entity_id in targeted_polls:
            if kind in skip_targeted:
                continue
            await self.data_manager.async_targeted_fetch(kind, entity_id)
        if unscoped:
            await self.async_refresh()
        elif capability_zone_ids or targeted_polls:
            self.async_update_listeners()

    async def async_manual_poll(
        self, refresh_type: str = "all", silent: bool = False
    ) -> None:
        """Trigger a manual poll (debounced)."""
        if not silent:
            _LOGGER.info("Queued manual poll (type: %s)", refresh_type)
        else:
            _LOGGER.debug("Queued silent manual poll (type: %s)", refresh_type)

        self._force_next_update = True
        self.api_manager.queue_command(
            f"manual_poll_{refresh_type}",
            TadoCommand(CommandType.MANUAL_POLL, data={"type": refresh_type}),
        )

    async def async_targeted_fetch(self, refresh_type: str, entity_id: str) -> None:
        """Queue a targeted fetch so it shares debounce with other Tado commands."""
        _LOGGER.info(
            "Queued targeted fetch: type=%s entity=%s", refresh_type, entity_id
        )
        self.api_manager.queue_command(
            f"manual_poll_{refresh_type}_{entity_id}",
            TadoCommand(
                CommandType.MANUAL_POLL,
                data={"type": refresh_type, "entity_id": entity_id},
            ),
        )

    def update_rate_limit_local(self, silent: bool = False) -> None:
        """Sync remaining from the newest v2/Hops headers."""
        self.rate_limit.sync_from_headers()
        if self.data:
            self.data.rate_limit = RateLimit(
                limit=self.rate_limit.limit,
                remaining=self.rate_limit.remaining,
            )
            self.data.api_status = self.rate_limit.api_status
        if self._detect_quota_reset(stamp_observation=False):
            self._maybe_calibrate_offsets_on_reset()
        if not silent:
            self.async_update_listeners()

    async def async_sync_states(self, types: list[str]) -> None:
        """Targeted refresh after worker actions."""
        if "presence" in types:
            self.data.home_state = await self._tado.get_home_state()
        if "zone" in types:
            self.data.zone_states = await self._tado.get_zone_states()
            self.note_zone_poll(self.data.zone_states)

        self.update_rate_limit_local(silent=False)

    async def async_set_zone_hvac_mode(
        self,
        zone_id: int,
        hvac_mode: str,
        temperature: float | None = None,
        duration: int | None = None,
        overlay_mode: str | None = None,
        ac_mode: str | None = None,
        refresh_after: bool = False,
    ) -> None:
        """Set HVAC mode for a zone with integrated type-specific logic (DRY)."""
        if hvac_mode == "auto":
            await self.async_set_zone_auto(zone_id, refresh_after=refresh_after)
            return

        power = POWER_OFF if hvac_mode == "off" else POWER_ON

        # Temperature resolution happens in async_set_zone_overlay -> _resolve_zone_temperature
        # No need to duplicate that logic here
        await self.async_set_zone_overlay(
            zone_id=zone_id,
            power=power,
            temperature=temperature,
            duration=duration,
            overlay_type=None,  # Auto-resolve
            overlay_mode=overlay_mode,
            ac_mode=ac_mode,
            refresh_after=refresh_after,
        )

    def _execute_overlay_command(
        self,
        zone_id: int,
        data: dict[str, Any],
        power: str | None = None,
        temperature: float | None = None,
        operation_mode: str | None = None,
        owd_timeout_s: float | None = None,
    ) -> None:
        """Apply optimistic overlay state and queue the SET_OVERLAY command."""
        old_state = patch_zone_overlay(self.data.zone_states.get(str(zone_id)), data)
        self.optimistic.apply_zone_state(
            zone_id,
            overlay=True,
            fields=ZoneOverlayFields(
                power=power,
                temperature=temperature,
                operation_mode=operation_mode,
            ),
        )
        self.async_update_listeners()
        self.offline_fallback.remember_manual(
            zone_id, power=power, temperature=temperature
        )
        self.api_manager.queue_command(
            f"zone_{zone_id}",
            TadoCommand(
                CommandType.SET_OVERLAY,
                zone_id=zone_id,
                data=data,
                rollback_context=old_state,
            ),
        )
        self.recovery_queue.capture_overlay(
            zone_id,
            power=power,
            temperature=temperature,
            expiry_s=owd_timeout_s
            if owd_timeout_s is not None and owd_timeout_s > 0
            else None,
        )

    def _execute_resume_command(
        self,
        zone_id: int,
        operation_mode: str | None = None,
        grace_period: float | None = None,
    ) -> None:
        """Apply optimistic resume state and queue the RESUME_SCHEDULE command."""
        old_state = patch_zone_resume(self.data.zone_states.get(str(zone_id)))
        self.optimistic.apply_zone_state(
            zone_id,
            overlay=False,
            fields=ZoneOverlayFields(operation_mode=operation_mode),
            grace_period=grace_period,
        )
        self.async_update_listeners()
        self.offline_fallback.remember_schedule(zone_id)
        self.api_manager.queue_command(
            f"zone_{zone_id}",
            TadoCommand(
                CommandType.RESUME_SCHEDULE,
                zone_id=zone_id,
                rollback_context=old_state,
            ),
        )
        self.recovery_queue.capture_resume(zone_id)

    async def async_set_zone_auto(
        self,
        zone_id: int,
        refresh_after: bool = False,
        ignore_global_config: bool = False,
    ) -> None:
        """Set zone to auto mode (resume schedule)."""
        if await self.offline_fallback.async_take_auto(zone_id):
            self._execute_resume_command(zone_id)
            return
        held = self.linked_resume.hold(zone_id)
        await self.offline_fallback.async_paint_cached_block(zone_id)
        if held:
            return
        self._execute_resume_command(zone_id)

        # Trigger refresh only for AC and Hot Water zones (TRVs are excluded)

        zone = self.zones_meta.get(zone_id)
        ztype = get_zone_type(zone, None)
        is_refresh_eligible = ztype in (
            ZONE_TYPE_AIR_CONDITIONING,
            ZONE_TYPE_HOT_WATER,
        )

        if (
            refresh_after or (self._refresh_after_resume and not ignore_global_config)
        ) and is_refresh_eligible:
            self._schedule_queued_refresh()

    async def async_set_zone_heat(
        self, zone_id: int, temp: float = BOOST_MODE_TEMP
    ) -> None:
        """Set zone to manual mode with temperature."""
        await self.offline_fallback.async_take_manual(zone_id, POWER_ON, temp)
        data = build_overlay_data(
            zone_id,
            self.zones_meta,
            power="ON",
            temperature=temp,
            supports_temp=self.supports_temperature(zone_id),
        )
        self._execute_overlay_command(zone_id, data, power="ON", temperature=temp)

    async def async_set_zone_off(
        self, zone_id: int, owd_timeout_s: float | None = None
    ) -> None:
        """Set zone to OFF (frost protection mode).

        OFF_MAGIC_TEMP is mapped to power=OFF by the executor. A positive
        owd_timeout_s is the cloud timer and the recovery deadline. Without
        it the off stays until resume.
        """
        await self.offline_fallback.async_take_manual(zone_id, POWER_OFF, None)
        from .const import OFF_MAGIC_TEMP

        minutes = (
            int(owd_timeout_s // 60) if owd_timeout_s and owd_timeout_s > 0 else None
        )
        data = build_overlay_data(
            zone_id,
            self.zones_meta,
            power="ON",
            temperature=OFF_MAGIC_TEMP,
            duration=minutes,
            overlay_mode=OVERLAY_TIMER if minutes else OVERLAY_MANUAL,
            supports_temp=self.supports_temperature(zone_id),
        )
        self._execute_overlay_command(
            zone_id,
            data,
            power="ON",
            temperature=OFF_MAGIC_TEMP,
            owd_timeout_s=owd_timeout_s,
        )

    async def async_set_hot_water_auto(
        self,
        zone_id: int,
        refresh_after: bool = False,
        ignore_global_config: bool = False,
    ) -> None:
        """Set hot water zone to auto mode (resume schedule)."""
        if await self.offline_fallback.async_take_auto(zone_id):
            if not self._is_tadox_hot_water_zone(zone_id):
                self._execute_resume_command(zone_id, operation_mode="auto")
            raise TadoOfflineError()
        if self._is_tadox_hot_water_zone(zone_id):
            await self.hot_water_duration.async_cancel()
            await self._async_set_hot_water_tadox_resume()
            return

        self._execute_resume_command(zone_id, operation_mode="auto")

        if refresh_after or (self._refresh_after_resume and not ignore_global_config):
            self._schedule_queued_refresh()

    async def _async_hot_water_overlay(
        self, zone_id: int, duration: int | None, overlay_mode: str | None
    ) -> tuple[str | None, int | None, dict[str, Any] | None]:
        """Explicit duration/mode wins; otherwise follow the Tado room default."""
        if not duration and overlay_mode is None:
            overlay_mode = OVERLAY_ROOM
        return await self._async_room_overlay(zone_id, overlay_mode, duration)

    @staticmethod
    def _hot_water_expiry_s(
        duration: int | None, termination: dict[str, Any] | None
    ) -> int | None:
        """Seconds until a timed hot-water overlay expires, if it is timed."""
        return (termination or {}).get("durationInSeconds") or (
            duration * 60 if duration else None
        )

    async def async_set_hot_water_off(
        self,
        zone_id: int,
        refresh_after: bool = False,
        duration: int | None = None,
        overlay_mode: str | None = None,
    ) -> None:
        """Set hot water zone to off (manual overlay)."""
        if await self.offline_fallback.async_take_manual(zone_id, POWER_OFF, None):
            if not self._is_tadox_hot_water_zone(zone_id):
                data = build_overlay_data(
                    zone_id,
                    self.zones_meta,
                    power="OFF",
                    overlay_type="HOT_WATER",
                    supports_temp=self.supports_temperature(zone_id),
                )
                self._execute_overlay_command(zone_id, data, power="OFF")
            raise TadoOfflineError()
        if self._is_tadox_hot_water_zone(zone_id):
            _reject_tadox_hot_water_presence(overlay_mode)
            if await self._async_arm_tadox_hot_water("off", duration, overlay_mode):
                return
            await self.hot_water_duration.async_cancel()
            await self._async_set_hot_water_tadox_off()
            return

        overlay_mode, duration, termination = await self._async_hot_water_overlay(
            zone_id, duration, overlay_mode
        )
        data = build_overlay_data(
            zone_id,
            self.zones_meta,
            power="OFF",
            overlay_type="HOT_WATER",
            duration=duration,
            overlay_mode=overlay_mode,
            termination=termination,
            supports_temp=self.supports_temperature(zone_id),
        )
        seconds = self._hot_water_expiry_s(duration, termination)
        self._execute_overlay_command(
            zone_id,
            data,
            power="OFF",
            owd_timeout_s=float(seconds) if seconds else None,
        )
        if seconds:
            self._schedule_expiry_poll(int(seconds))

        if refresh_after:
            self._schedule_queued_refresh()

    def _get_tadox_hot_water_zid(self) -> int:
        """Return the effective zone ID for TadoX hot water (real 9001 or test dummy 9997)."""
        if self.dummy_handler and self.dummy_handler.is_tadox_hot_water_test_dummy(
            DUMMY_ZONE_ID_TADOX_HOT_WATER
        ):
            return DUMMY_ZONE_ID_TADOX_HOT_WATER
        return TADOX_VIRTUAL_HOT_WATER_ZONE_ID

    def _is_tadox_hot_water_zone(self, zone_id: int) -> bool:
        """True for TadoX domesticHotWater programmer (real 9001 or test dummy 9997)."""
        if self.generation == GEN_X and zone_id == TADOX_VIRTUAL_HOT_WATER_ZONE_ID:
            return True
        return bool(
            self.dummy_handler
            and (
                self.dummy_handler.is_tadox_hot_water_dummy(zone_id)
                or self.dummy_handler.is_tadox_hot_water_test_dummy(zone_id)
            )
        )

    def _tadox_hot_water_state(self) -> Any:
        zones = getattr(self.data, "zone_states", None) or {}
        return zones.get(str(self._get_tadox_hot_water_zid()))

    async def _async_arm_tadox_hot_water(
        self,
        mode: HoldMode,
        duration: int | None,
        overlay_mode: str | None,
    ) -> bool:
        """Hold a Tado X hot-water mode until a local deadline. True when armed."""
        if not duration and overlay_mode != OVERLAY_NEXT_BLOCK:
            return False
        state = self._tadox_hot_water_state()
        return_mode = programmer_return_mode(state)
        if duration:
            await self.hot_water_duration.async_start(
                mode, minutes=duration, return_mode=return_mode
            )
            return True
        deadline = programmer_next_block(state, dt_util.utcnow())
        if deadline is None:
            _LOGGER.warning(
                "Tado X hot water has no upcoming schedule block to hold until"
            )
            return False
        await self.hot_water_duration.async_start(
            mode, deadline=deadline, return_mode=return_mode
        )
        return True

    def _release_optimistic_unless_held(self, zone_id: int, err: Exception) -> None:
        """Drop the optimistic row unless the call has to wait and be retried."""
        if not self.offline_fallback.note_call_failed(err):
            self.optimistic.clear_zone(zone_id)

    def _paint_tadox_hot_water(self, zone_id: int, power: str | None) -> None:
        """Show resume or a manual hot-water overlay until the programmer answers."""
        if power is None:
            self.optimistic.apply_zone_state(zone_id, overlay=False, grace_period=10.0)
        else:
            self.optimistic.apply_zone_state(
                zone_id,
                overlay=True,
                fields=ZoneOverlayFields(power=power),
                grace_period=10.0,
            )
        self.async_update_listeners()

    async def _async_tadox_hot_water(self, force: bool, op: _TadoxHotWaterOp) -> bool:
        """Run one Tado X programmer call. Power None resumes the plan."""
        zone_id = self._get_tadox_hot_water_zid()
        is_valid, error = op.validate()
        if not is_valid:
            _LOGGER.error("TadoX hot water %s validation failed: %s", op.action, error)
            return False

        if not force and op.skip(
            zone_id, self.data.zone_states, self._suppress_redundant_buttons
        ):
            _LOGGER.debug(
                "Skipping TadoX hot water %s for zone %s: %s",
                op.action,
                zone_id,
                op.skip_reason,
            )
            return True

        handler = self.dummy_handler
        if handler and (
            handler.is_tadox_hot_water_dummy(zone_id)
            or handler.is_tadox_hot_water_test_dummy(zone_id)
        ):
            op.mark_dummy(handler, zone_id)
            self._paint_tadox_hot_water(zone_id, op.power)
            _LOGGER.debug(
                "TadoX hot water dummy: %s handled for zone %s", op.action, zone_id
            )
            self._schedule_queued_refresh()
            return True

        self._paint_tadox_hot_water(zone_id, op.power)
        _LOGGER.debug("Sending TadoX hot water %s for zone %s", op.action, zone_id)
        if op.power is None:
            self.offline_fallback.remember_schedule(zone_id)
        else:
            self.offline_fallback.remember_manual(zone_id, power=op.power)
        try:
            await op.send()
        except Exception as err:
            _LOGGER.error("%s: %s", op.failure, err)
            self._release_optimistic_unless_held(zone_id, err)
            return False
        self.offline_fallback.note_reachable()
        if op.power is None:
            self.recovery_queue.capture_resume(zone_id)
        else:
            self.recovery_queue.capture_overlay(
                zone_id, power=op.power, temperature=None
            )
        self._schedule_queued_refresh()
        return True

    async def _async_set_hot_water_tadox_resume(self, *, force: bool = False) -> bool:
        from .helpers.overlay_validator import validate_tadox_hot_water_resume
        from .helpers.redundancy_checker import should_skip_hot_water_resume

        return await self._async_tadox_hot_water(
            force,
            _TadoxHotWaterOp(
                action="resumeSchedule",
                failure="Failed to resume Tado X hot water schedule",
                validate=validate_tadox_hot_water_resume,
                skip=should_skip_hot_water_resume,
                skip_reason="already on schedule",
                mark_dummy=lambda handler, zone_id: handler.set_tadox_hot_water_auto(
                    zone_id
                ),
                power=None,
                send=self.tadox_bridge.async_resume_hot_water_schedule,
            ),
        )

    async def _async_set_hot_water_tadox_off(self, *, force: bool = False) -> bool:
        from .helpers.overlay_validator import validate_tadox_hot_water_boost_off
        from .helpers.redundancy_checker import should_skip_hot_water_off

        return await self._async_tadox_hot_water(
            force,
            _TadoxHotWaterOp(
                action="boost OFF",
                failure="Failed to set Tado X hot water OFF",
                validate=validate_tadox_hot_water_boost_off,
                skip=should_skip_hot_water_off,
                skip_reason="already forced off",
                mark_dummy=lambda handler, zone_id: handler.set_tadox_hot_water_off(
                    zone_id
                ),
                power=POWER_OFF,
                send=self.tadox_bridge.async_set_hot_water_off,
            ),
        )

    async def _async_set_hot_water_tadox_boost(self, *, force: bool = False) -> bool:
        """Boost hot water ON via the TadoX programmer (Hops boost endpoint)."""
        from .helpers.overlay_validator import validate_tadox_hot_water_boost_on
        from .helpers.redundancy_checker import should_skip_hot_water_boost_on

        return await self._async_tadox_hot_water(
            force,
            _TadoxHotWaterOp(
                action="boost ON",
                failure="Failed to boost Tado X hot water ON",
                validate=validate_tadox_hot_water_boost_on,
                skip=should_skip_hot_water_boost_on,
                skip_reason="boost already active",
                mark_dummy=lambda handler, zone_id: handler.set_tadox_hot_water_on(
                    zone_id
                ),
                power=POWER_ON,
                send=self.tadox_bridge.async_set_hot_water_on,
            ),
        )

    async def async_set_hot_water_heat(
        self,
        zone_id: int,
        temperature: float | None = None,
        duration: int | None = None,
        overlay_mode: str | None = None,
    ) -> None:
        """Set hot water zone to heat mode (manual overlay)."""
        if await self.offline_fallback.async_take_manual(
            zone_id, POWER_ON, temperature
        ):
            if not self._is_tadox_hot_water_zone(zone_id):
                temp = temperature or TEMP_DEFAULT_HOT_WATER
                data = build_overlay_data(
                    zone_id,
                    self.zones_meta,
                    power="ON",
                    temperature=temp,
                    overlay_type="HOT_WATER",
                    supports_temp=self.supports_temperature(zone_id),
                )
                self._execute_overlay_command(
                    zone_id, data, operation_mode="heat", temperature=temp
                )
            raise TadoOfflineError()
        if self._is_tadox_hot_water_zone(zone_id):
            _reject_tadox_hot_water_presence(overlay_mode)
            if await self._async_arm_tadox_hot_water("boost", duration, overlay_mode):
                return
            await self.hot_water_duration.async_cancel()
            await self._async_set_hot_water_tadox_boost()
            return

        state = self.data.zone_states.get(str(zone_id))
        temp = temperature or TEMP_DEFAULT_HOT_WATER

        # If no temp provided, try to get from current state as fallback
        if (
            temperature is None
            and state
            and state.setting
            and hasattr(state.setting, "temperature")
            and state.setting.temperature
        ):
            temp = state.setting.temperature.celsius

        overlay_mode, duration, termination = await self._async_hot_water_overlay(
            zone_id, duration, overlay_mode
        )
        # Builder will only include temperature if supports_temp=True (OpenTherm)
        data = build_overlay_data(
            zone_id,
            self.zones_meta,
            power="ON",
            temperature=temp,
            overlay_type="HOT_WATER",
            duration=duration,
            overlay_mode=overlay_mode,
            termination=termination,
            supports_temp=self.supports_temperature(zone_id),
        )
        seconds = self._hot_water_expiry_s(duration, termination)
        self._execute_overlay_command(
            zone_id,
            data,
            operation_mode="heat",
            temperature=temp,
            owd_timeout_s=float(seconds) if seconds else None,
        )
        if seconds:
            self._schedule_expiry_poll(int(seconds))

    async def async_set_presence_debounced(self, presence: str) -> None:
        """Set presence mode (HOME/AWAY lock or AUTO/geofencing).

        The mode drives the select entity while the effective presence
        (binary sensor) keeps reflecting whatever Tado reports.
        """
        self.optimistic.set_presence(presence)

        old_presence = None
        old_locked = None
        if self.data and self.data.home_state:
            state = self.data.home_state
            old_presence = state.presence
            old_locked = getattr(state, "presence_locked", None)
            if presence.upper() == "AUTO":
                # Hand control back to geofencing; effective presence stays
                # as-is until the next presence poll confirms it.
                state.presence_locked = False
            else:
                state.presence = presence
                state.presence_locked = True

        self.async_update_listeners()

        self.api_manager.queue_command(
            "presence",
            TadoCommand(
                CommandType.SET_PRESENCE,
                data={
                    "presence": presence,
                    "old_presence": old_presence,
                    "old_locked": old_locked,
                },
            ),
        )

        if presence.upper() == "AUTO":
            # Geofencing took over; refresh effective presence through the
            # normal pipeline (batched/merged with other pending polls).
            self.api_manager.queue_command(
                "presence_refresh",
                TadoCommand(CommandType.MANUAL_POLL, data={"type": "presence"}),
            )

    async def async_set_max_flow_temperature(self, value: float) -> None:
        """Set the max flow temperature (Tado X, requires OpenTherm device)."""
        self.optimistic.set_max_flow_temp(value)

        rollback_context = None
        if self.data and self.data.flow_temp is not None:
            rollback_context = {
                "maxFlowTemperature": self.data.flow_temp.max_flow_temperature
            }

        self.async_update_listeners()

        self.api_manager.queue_command(
            "flow_temp",
            TadoCommand(
                CommandType.SET_FLOW_TEMP,
                data={"maxFlowTemperature": int(value)},
                rollback_context=rollback_context,
            ),
        )

    async def async_set_flow_auto_adaptation(self, enabled: bool) -> None:
        """Set flow temperature auto adaptation (Tado X, requires OpenTherm device)."""
        self.optimistic.set_flow_auto_adapt(enabled)

        rollback_context = None
        if self.data and self.data.flow_temp is not None:
            rollback_context = {
                "autoAdaptation": {
                    "enabled": bool(self.data.flow_temp.auto_adaptation.enabled)
                }
            }

        self.async_update_listeners()

        self.api_manager.queue_command(
            "flow_temp",
            TadoCommand(
                CommandType.SET_FLOW_TEMP,
                data={"autoAdaptation": {"enabled": enabled}},
                rollback_context=rollback_context,
            ),
        )

    def _get_reduced_window_config(self) -> dict[str, Any] | None:
        """Fetch and parse reduced window configuration."""
        try:
            start_str = self.config_entry.data.get(
                CONF_REDUCED_POLLING_START, DEFAULT_REDUCED_POLLING_START
            )
            end_str = self.config_entry.data.get(
                CONF_REDUCED_POLLING_END, DEFAULT_REDUCED_POLLING_END
            )
            interval = self.config_entry.data.get(
                CONF_REDUCED_POLLING_INTERVAL, DEFAULT_REDUCED_POLLING_INTERVAL
            )

            # Support HH:MM and HH:MM:SS formats from HA TimeSelector
            start_h, start_m = map(int, start_str.split(":")[:2])
            end_h, end_m = map(int, end_str.split(":")[:2])

            return {
                "start_h": start_h,
                "start_m": start_m,
                "end_h": end_h,
                "end_m": end_m,
                "interval": interval,
            }
        except Exception as e:
            _LOGGER.error("Error parsing reduced window config: %s", e)
            return None

    def _is_in_reduced_window(self, dt: datetime, conf: dict[str, Any]) -> bool:
        """Check if a given datetime is within the configured reduced window."""
        t = dt.time()
        start = dt.replace(
            hour=conf["start_h"], minute=conf["start_m"], second=0, microsecond=0
        ).time()
        end = dt.replace(
            hour=conf["end_h"], minute=conf["end_m"], second=0, microsecond=0
        ).time()

        return start <= t <= end if start <= end else t >= start or t <= end

    def _get_min_auto_quota_interval(self) -> int:
        """Get minimum auto quota interval with mode-specific floor enforcement.

        One field, two minimums:
        - Proxy mode: Minimum 120s (enforced even if user sets lower)
        - Standard mode: Minimum 5s (enforced even if user sets lower)
        """
        configured = self.config_entry.data.get(
            CONF_MIN_AUTO_QUOTA_INTERVAL_S, DEFAULT_MIN_AUTO_QUOTA_INTERVAL_S
        )

        if self.config_entry.data.get(CONF_API_PROXY_URL):
            # Proxy: Enforce 120s minimum
            return max(MIN_PROXY_INTERVAL_S, int(configured))

        # Standard: Enforce 5s minimum
        return max(MIN_AUTO_QUOTA_INTERVAL_S, int(configured))

    async def async_set_polling_active(self, enabled: bool) -> None:
        """Globally enable or disable periodic polling."""
        self.is_polling_enabled = enabled
        _LOGGER.info("Polling %s globally", "enabled" if enabled else "disabled")

        # If enabling, force a refresh to get latest data immediately
        if enabled:
            self._force_next_update = True
            await self.async_refresh()
        else:
            # If disabling, we just stop the interval
            self.async_update_interval_local()
            self.async_update_listeners()

    async def async_set_reduced_polling_logic(self, enabled: bool) -> None:
        """Enable or disable the reduced polling timeframe logic."""
        self.is_reduced_polling_logic_enabled = enabled
        _LOGGER.info("Reduced polling logic %s", "enabled" if enabled else "disabled")

        # Persist change to config entry
        new_data = {**self.config_entry.data, CONF_REDUCED_POLLING_ACTIVE: enabled}
        self.hass.config_entries.async_update_entry(self.config_entry, data=new_data)

        # Trigger re-calculation of interval
        self.async_update_interval_local()
        self.async_update_listeners()

    def async_update_interval_local(self) -> None:
        """Recalculate and set the update interval immediately.

        Delegates to _adjust_interval_for_auto_quota so proxy jitter is
        applied here too, not only after a fetch.
        """
        if not self.is_polling_enabled:
            self._set_update_interval(None)
            return
        self._adjust_interval_for_auto_quota()

    async def async_set_child_lock(self, serial_no: str, enabled: bool) -> None:
        """Set child lock for a device."""
        old_val = None
        if device := self.devices_meta.get(serial_no):
            old_val = getattr(device, "child_lock_enabled", None)
            device.child_lock_enabled = enabled

        await self.property_manager.async_set_device_property(
            serial_no,
            CommandType.SET_CHILD_LOCK,
            {"serial": serial_no, "enabled": enabled},
            self.optimistic.set_child_lock,
            enabled,
            rollback_context=old_val,
        )

    async def async_set_temperature_offset(self, serial_no: str, offset: float) -> None:
        """Set temperature offset for a device."""
        await self.action_provider.async_set_temperature_offset(serial_no, offset)

    def _maybe_calibrate_offsets_on_reset(self) -> None:
        """Fire once when remaining quota jumps up, if that mode is selected."""
        from .helpers.offset_calibrate import OFFSET_CAL_ON_RESET

        if self._offset_cal_option() != OFFSET_CAL_ON_RESET:
            return
        self.hass.async_create_task(self.async_calibrate_offsets("quota_reset"))

    def _log_offset_cal_skip(self, reason: str, detail: str) -> None:
        """Warn on a manual skip, debug otherwise."""
        if reason == "manual":
            _LOGGER.warning("Offset cal skipped: %s", detail)
        else:
            _LOGGER.debug("Skip offset cal (%s): %s", reason, detail)

    def _linked_zone_temp_sources(
        self, reason: str, zone_id: int | None = None
    ) -> dict[str, Any] | None:
        """Return zone_temp_source map, or None if empty."""
        linked = self.config_entry.data.get(CONF_ZONE_TEMP_ENTITIES) or {}
        if not isinstance(linked, dict):
            linked = {}
        if zone_id is not None:
            source = linked.get(str(zone_id))
            if not source:
                self._log_offset_cal_skip(
                    reason, f"no linked zone_temp_source for zone {zone_id}"
                )
                return None
            return {str(zone_id): source}
        if linked:
            return linked
        self._log_offset_cal_skip(reason, "no linked zone_temp_source")
        return None

    async def async_calibrate_offsets(
        self, reason: str, zone_id: int | None = None
    ) -> int:
        """Write TRV offset = linked thermostat minus Tado raw, then hold."""
        if self.rate_limit.is_throttled and reason != "quota_reset":
            self._log_offset_cal_skip(reason, "API throttled")
            return 0
        linked = self._linked_zone_temp_sources(reason, zone_id)
        if linked is None:
            return 0

        async with self._offset_cal_lock:
            if (
                reason == "quota_reset"
                and self._last_offset_cal_at
                and self._last_quota_reset
                and self._last_offset_cal_at >= self._last_quota_reset
            ):
                return 0
            wrote = await self._queue_offset_cal_writes(reason, linked, zone_id)
            if reason not in {"manual", "threshold"}:
                self._last_offset_cal_at = dt_util.now()
            if wrote:
                _LOGGER.info("Offset auto-cal (%s) queued %d device(s)", reason, wrote)
            elif reason == "manual":
                target = f"zone {zone_id}" if zone_id is not None else "home"
                _LOGGER.info("Offset cal (manual %s): no device needed a write", target)
            return wrote

    async def _queue_offset_cal_writes(
        self,
        reason: str,
        linked: dict[str, Any],
        zone_id: int | None = None,
    ) -> int:
        """Queue one offset PUT per measuring device that needs a change."""
        from .helpers.offset_calibrate import queue_offset_cal_writes

        return await queue_offset_cal_writes(self, reason, linked, zone_id)

    async def async_set_away_temperature(self, zone_id: int, temp: float) -> None:
        """Set away temperature for a zone."""
        old_val = self.data_manager.away_cache.get(zone_id)
        self.data_manager.away_cache[zone_id] = temp

        await self.property_manager.async_set_zone_property(
            zone_id,
            CommandType.SET_AWAY_TEMP,
            {"zone_id": zone_id, "temp": temp},
            self.optimistic.set_away_temp,
            temp,
            rollback_context=old_val,
        )

    async def async_set_dazzle_mode(self, zone_id: int, enabled: bool) -> None:
        """Set dazzle mode for a zone."""
        old_val = None
        if zone := self.zones_meta.get(zone_id):
            old_val = getattr(zone, "dazzle_enabled", None)
            zone.dazzle_enabled = enabled

        await self.property_manager.async_set_zone_property(
            zone_id,
            CommandType.SET_DAZZLE,
            {"zone_id": zone_id, "enabled": enabled},
            self.optimistic.set_dazzle,
            enabled,
            rollback_context=old_val,
        )

    async def async_set_early_start(self, zone_id: int, enabled: bool) -> None:
        """Set early start for a zone."""
        old_val = self.data_manager.known_early_start(zone_id)
        # tadoasync Zone model misses this field, so we set it dynamically
        self.data_manager._apply_early_start(zone_id, enabled)

        await self.property_manager.async_set_zone_property(
            zone_id,
            CommandType.SET_EARLY_START,
            {"zone_id": zone_id, "enabled": enabled},
            self.optimistic.set_early_start,
            enabled,
            rollback_context=old_val,
        )

    async def async_assign_zone_circuit(self, zone_id: int, option: str) -> None:
        """Queue a boiler-driver assignment. ``none`` clears it.

        The select updates immediately. The last write for the zone is the
        one sent, including while calls are held.
        """
        manager = self.data_manager
        if option.casefold() == CIRCUIT_UNASSIGNED:
            number: int | None = None
        else:
            number = manager.circuit_number_for_option(option)
            if number is None:
                _LOGGER.warning(
                    "Zone %s has no boiler driver named %s", zone_id, option
                )
                return
        known = zone_id in manager.zone_circuit_cache
        previous = manager.zone_circuit_cache.get(zone_id)
        manager.remember_zone_circuit(zone_id, number)
        token: int | str = CIRCUIT_UNASSIGNED if number is None else number
        await self.property_manager.async_set_zone_property(
            zone_id,
            CommandType.SET_ZONE_CIRCUIT,
            {"zone_id": zone_id, "circuit": number},
            self.optimistic.set_zone_circuit,
            token,
            rollback_context={"known": known, "circuit": previous},
        )

    async def async_set_open_window_detection(
        self, zone_id: int, enabled: bool, timeout_seconds: int | None = None
    ) -> None:
        """Set open window detection for a zone."""
        old_val = None
        if zone := self.zones_meta.get(zone_id):
            if zone.open_window_detection:
                old_val = (
                    zone.open_window_detection.enabled,
                    zone.open_window_detection.timeout_in_seconds,
                )
                zone.open_window_detection.enabled = enabled
                if timeout_seconds is not None:
                    zone.open_window_detection.timeout_in_seconds = timeout_seconds

        data = {"zone_id": zone_id, "enabled": enabled}
        if enabled and timeout_seconds is not None:
            data["timeout_seconds"] = timeout_seconds

        await self.property_manager.async_set_zone_property(
            zone_id,
            CommandType.SET_OPEN_WINDOW,
            data,
            self.optimistic.set_open_window,
            timeout_seconds if enabled else 0,
            rollback_context=old_val,
        )

    def _save_capabilities_cache(self) -> None:
        """Persist zone capabilities (min/max, AC modes) across restarts."""
        self.hass.async_create_task(
            self.storage.async_update(
                "capabilities_cache",
                self.data_manager.export_capabilities_cache(),
            )
        )

    def _save_timetable_cache(self) -> None:
        """Persist timetable cache to storage."""
        self.hass.async_create_task(
            self.storage.async_update(
                "timetable_cache",
                {
                    str(zone_id): entry
                    for zone_id, entry in self.data_manager.timetable_cache.items()
                },
            )
        )

    def _apply_timetable_cache(
        self, zone_id: int, entry: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Update the local timetable cache and persist. Return previous entry."""
        old_entry = self.data_manager.timetable_cache.get(zone_id)
        previous = dict(old_entry) if old_entry is not None else None
        self.data_manager.timetable_cache[zone_id] = entry
        self._save_timetable_cache()
        return previous

    async def async_set_timetable(self, zone_id: int, timetable_type: str) -> None:
        """Set the active timetable via classic v2. Tado X has no switch."""
        if self.generation == GEN_X:
            return
        canonical = normalize_timetable_type(timetable_type)
        entry = entry_for_type(canonical) if canonical else None
        if entry is None:
            _LOGGER.error(
                "Invalid timetable type %s for zone %s (generation=%s)",
                timetable_type,
                zone_id,
                self.generation,
            )
            return

        old_entry = self._apply_timetable_cache(zone_id, entry)
        self.async_update_listeners()
        old_id = old_entry.get("id") if old_entry else None

        _LOGGER.info(
            "Setting timetable for zone %s to %s (id=%s, generation=%s)",
            zone_id,
            canonical,
            entry["id"],
            self.generation,
        )
        self.api_manager.queue_command(
            set_queue_key(zone_id),
            build_set_command(zone_id, entry["id"], old_id),
        )
        plan = self.data_manager.schedule_blocks_cache.get(zone_id)
        if plan and plan.get("timetable_type") != canonical:
            self.data_manager.schedule_blocks_cache.pop(zone_id, None)
            self._save_schedule_blocks_cache()
            self.async_update_listeners()

    def _canonical_schedule_blocks(
        self,
        *,
        day_type: str,
        blocks: list[Any] | None,
        schedule_entity: str | None,
        geolocation_override: bool,
        reuse_blocks: list[dict[str, Any]] | None,
        require_temperature: bool = True,
    ) -> list[dict[str, Any]]:
        """Resolve one day's canonical blocks from raw blocks or a schedule helper."""
        if reuse_blocks is not None:
            return reuse_blocks
        if schedule_entity:
            state = self.hass.states.get(schedule_entity)
            if state is None or state.state in ("unknown", "unavailable"):
                raise ValueError(f"Schedule entity {schedule_entity} is not available.")
            ha_days = ha_days_for_tado_day(day_type)
            source = [ha_days[0]] if ha_days else ["monday"]
            return blocks_from_schedule_state(
                state,
                source,
                geolocation_override,
                require_temperature=require_temperature,
            )
        return ensure_full_day(
            parse_blocks(
                blocks or [],
                geolocation_override,
                require_temperature=require_temperature,
            )
        )

    async def _timetable_type_for_schedule(
        self, zone_id: int, timetable: str | None
    ) -> str:
        """Timetable type for one set_schedule call.

        Tado X is always seven weekdays. Classic reads the active type when
        the caller did not pass one and nothing is cached.
        """
        if self.generation == GEN_X:
            if timetable is not None:
                requested = normalize_timetable_type(timetable)
                if requested is None:
                    raise ValueError(f"Unknown timetable '{timetable}'.")
                if requested != TIMETABLE_SEVEN_DAY:
                    raise ValueError(
                        "Tado X schedules are per weekday (Monday through Sunday). "
                        "one_day and three_day are not available."
                    )
            return TIMETABLE_SEVEN_DAY

        cached = self.data_manager.timetable_cache.get(zone_id)
        cached_type = (cached or {}).get("type")
        if timetable is None and not cached_type and not self.offline_fallback.active:
            try:
                raw = await self.client.get_active_timetable(zone_id)
                self.update_rate_limit_local(silent=True)
                fetched = normalize_api_entry(raw)
                self._apply_timetable_cache(zone_id, fetched)
                cached_type = fetched.get("type")
            except Exception as err:
                self.update_rate_limit_local(silent=True)
                raise HomeAssistantError(
                    redact(f"Could not read active timetable for zone {zone_id}: {err}")
                ) from None
        return resolve_timetable_type(timetable, cached_type)

    async def async_set_schedule(
        self,
        zone_id: int,
        *,
        all_days: bool = False,
        days: list[str] | None = None,
        timetable: str | None = None,
        activate: bool = False,
        blocks: list[Any] | None = None,
        schedule_entity: str | None = None,
        geolocation_override: bool = False,
    ) -> None:
        """Queue timetable-block writes for one zone (debounced per dayType)."""
        if not zone_supports_schedule(self, zone_id):
            raise HomeAssistantError(
                f"Zone {zone_id} does not support schedule writes."
            )
        if bool(blocks) == bool(schedule_entity):
            raise ValueError("Provide either blocks or schedule_entity.")

        timetable_type = await self._timetable_type_for_schedule(zone_id, timetable)
        type_entry = entry_for_type(timetable_type)
        if type_entry is None:
            raise ValueError(f"Unknown timetable '{timetable_type}'.")
        timetable_id = int(type_entry["id"])
        day_types = resolve_day_types(timetable_type, all_days, days)
        setting_type = setting_type_for_zone(self, zone_id)
        power_only = tadox_hot_water_schedule_zone(self.generation, zone_id)
        shared_blocks = None
        if blocks is not None:
            shared_blocks = ensure_full_day(
                parse_blocks(
                    blocks,
                    geolocation_override,
                    require_temperature=not power_only,
                )
            )
        elif all_days and schedule_entity:
            shared_blocks = self._canonical_schedule_blocks(
                day_type=day_types[0],
                blocks=None,
                schedule_entity=schedule_entity,
                geolocation_override=geolocation_override,
                reuse_blocks=None,
                require_temperature=not power_only,
            )

        with self.api_manager.collecting():
            for day_type in day_types:
                canonical = self._canonical_schedule_blocks(
                    day_type=day_type,
                    blocks=blocks,
                    schedule_entity=schedule_entity,
                    geolocation_override=geolocation_override,
                    reuse_blocks=shared_blocks,
                    require_temperature=not power_only,
                )
                payload: dict[str, Any] | list[dict[str, Any]]
                if power_only:
                    payload = build_x_hot_water_payload(day_type, canonical)
                elif self.generation == GEN_X:
                    payload = build_x_payload(day_type, canonical)
                else:
                    payload = build_classic_blocks(day_type, setting_type, canonical)
                _LOGGER.info(
                    "Queued schedule write for zone %s day %s "
                    "(%d blocks, timetable=%s, generation=%s)",
                    zone_id,
                    day_type,
                    len(canonical),
                    timetable_type,
                    self.generation,
                )
                queue_key = schedule_queue_key(zone_id, timetable_id, day_type)
                rollback_blocks, replaced_timetable = self._schedule_rollback(
                    zone_id, timetable_id, timetable_type, day_type, queue_key
                )
                self._store_zone_plan_day(
                    zone_id, timetable_id, timetable_type, day_type, canonical
                )
                self.api_manager.queue_command(
                    queue_key,
                    build_set_schedule_command(
                        zone_id,
                        timetable_id,
                        day_type,
                        payload,
                        timetable_type,
                        canonical,
                        rollback_blocks,
                        replaced_timetable=replaced_timetable,
                    ),
                )

            if activate and self.generation != GEN_X:
                await self.async_set_timetable(zone_id, timetable_type)
            self._save_schedule_blocks_cache()
            self.async_update_listeners()
            await self.offline_fallback.note_plan_changed(zone_id)

    def _save_schedule_blocks_cache(self) -> None:
        """Persist zone plan cache."""
        self._schedule_plan_edge()
        self.hass.async_create_task(
            self.storage.async_update(
                "schedule_blocks_cache",
                {
                    str(zone_id): entry
                    for zone_id, entry in self.data_manager.schedule_blocks_cache.items()
                },
            )
        )

    def _store_zone_plan_day(
        self,
        zone_id: int,
        timetable_id: int,
        timetable_type: str,
        day_type: str,
        canonical: list[dict[str, Any]],
    ) -> None:
        """Merge one day of blocks into the zone plan cache."""
        entry = self.data_manager.schedule_blocks_cache.get(zone_id)
        if (
            not entry
            or entry.get("timetable_id") != timetable_id
            or entry.get("timetable_type") != timetable_type
        ):
            entry = {
                "timetable_id": timetable_id,
                "timetable_type": timetable_type,
                "days": {},
            }
            self.data_manager.schedule_blocks_cache[zone_id] = entry
        days = entry.setdefault("days", {})
        days[day_type] = canonical
        entry["updated_at"] = dt_util.utcnow().isoformat()

    def _schedule_rollback(
        self,
        zone_id: int,
        timetable_id: int,
        timetable_type: str,
        day_type: str,
        queue_key: str,
    ) -> tuple[list[dict[str, Any]] | None, bool]:
        """Day to restore if Tado refuses this write.

        A second write of the same day keeps the first snapshot. A different
        timetable cannot be rebuilt from one day.
        """
        existing = self.api_manager.queued_command(queue_key)
        if (
            existing
            and isinstance(existing.data, dict)
            and "rollback_blocks" in existing.data
        ):
            blocks = existing.data.get("rollback_blocks")
            saved = blocks if isinstance(blocks, list) else None
            return saved, bool(existing.data.get("replaced_timetable"))
        entry = self.data_manager.schedule_blocks_cache.get(zone_id)
        if (
            not isinstance(entry, dict)
            or entry.get("timetable_id") != timetable_id
            or entry.get("timetable_type") != timetable_type
        ):
            return None, True
        days = entry.get("days")
        raw = days.get(day_type) if isinstance(days, dict) else None
        if not isinstance(raw, list):
            return None, False
        return cast("list[dict[str, Any]]", copy.deepcopy(raw)), False

    async def revert_rejected_schedule_write(self, slot: dict[str, Any]) -> None:
        """Restore a day Tado refused. A held call keeps the edited plan."""
        if self.offline_fallback.active:
            return
        zone_id = int(slot["zone_id"])
        queue_key = schedule_queue_key(
            zone_id, int(slot["timetable_id"]), str(slot["day_type"])
        )
        if self.api_manager.queued_command(queue_key):
            return
        if slot.get("replaced_timetable"):
            await self.async_refresh_zone_plan(zone_id)
            return
        elif "rollback_blocks" not in slot:
            return
        entry = self.data_manager.schedule_blocks_cache.get(zone_id)
        if not isinstance(entry, dict) or int(entry.get("timetable_id", -1)) != int(
            slot["timetable_id"]
        ):
            await self.async_refresh_zone_plan(zone_id)
            return
        day_type = str(slot["day_type"])
        days = entry.setdefault("days", {})
        blocks = slot.get("rollback_blocks")
        if isinstance(blocks, list):
            days[day_type] = blocks
        else:
            days.pop(day_type, None)
            if not days:
                self.data_manager.schedule_blocks_cache.pop(zone_id, None)
        self._save_schedule_blocks_cache()
        self.async_update_listeners()

    def apply_successful_schedule_write(self, slot: dict[str, Any]) -> None:
        """Confirm a day Tado accepted. The service already stored it."""
        canonical = slot.get("canonical")
        if not isinstance(canonical, list):
            return
        zone_id = int(slot["zone_id"])
        timetable_id = int(slot["timetable_id"])
        day_type = str(slot["day_type"])
        queued = self.api_manager.queued_command(
            schedule_queue_key(zone_id, timetable_id, day_type)
        )
        if (
            queued
            and isinstance(queued.data, dict)
            and queued.data.get("canonical") != canonical
        ):
            return
        self._store_zone_plan_day(
            zone_id,
            timetable_id,
            str(slot["timetable_type"]),
            day_type,
            canonical,
        )
        self._save_schedule_blocks_cache()
        self.async_update_listeners()

    def _schedule_write_pending(self, zone_id: int) -> bool:
        """True while a set_schedule command for this zone is still queued."""
        prefix = f"{CommandType.SET_SCHEDULE.value}_{zone_id}_"
        return any(key.startswith(prefix) for key in self.api_manager.pending_keys)

    async def async_refresh_zone_plan(self, zone_id: int) -> None:
        """Queue a debounced weekly-plan GET for one zone."""
        _LOGGER.info(
            "Queued zone plan refresh for zone %s (generation=%s)",
            zone_id,
            self.generation,
        )
        self.api_manager.queue_command(
            refresh_schedule_queue_key(zone_id),
            build_refresh_schedule_command(zone_id),
        )

    async def async_refresh_all_zone_plans(self) -> None:
        """Queue a debounced weekly-plan GET for every schedule-capable zone."""
        zone_ids = schedule_capable_zone_ids(self)
        if not zone_ids:
            _LOGGER.debug("Queued zone plan refresh: no schedule-capable zones found")
            return
        _LOGGER.info(
            "Queued zone plan refresh for %d zone(s) (generation=%s): %s",
            len(zone_ids),
            self.generation,
            zone_ids,
        )
        self.api_manager.queue_command(
            refresh_schedule_queue_key(),
            build_refresh_all_schedules_command(zone_ids),
        )

    async def _execute_zone_plan_refreshes(
        self,
        zone_ids: Iterable[int],
        skip_zone_ids: Iterable[int] = (),
        *,
        notify: bool = True,
    ) -> None:
        """GET unique zone plans after debounce; skip dummy, pending SET, skip list."""
        to_fetch = unique_zone_ids(zone_ids, skip_zone_ids)
        if not to_fetch:
            return
        _LOGGER.info(
            "Fetching weekly plans for %d zone(s) (generation=%s): %s",
            len(to_fetch),
            self.generation,
            to_fetch,
        )
        for zid in to_fetch:
            await self._fetch_zone_plan(zid)
        if notify:
            self.async_update_listeners()

    async def _fetch_zone_plan(self, zone_id: int) -> None:
        """GET the zone's current plan (1 call when timetable id is cached)."""
        if not zone_supports_schedule(self, zone_id):
            return
        if self.dummy_handler and self.dummy_handler.is_dummy_zone(zone_id):
            return
        if self._schedule_write_pending(zone_id):
            _LOGGER.debug(
                "Skipping zone plan GET for zone %s (SET pending, generation=%s)",
                zone_id,
                self.generation,
            )
            return
        lock = self._zone_plan_locks.setdefault(zone_id, asyncio.Lock())
        async with lock:
            await self._fetch_zone_plan_locked(zone_id)

    async def _fetch_zone_plan_locked(self, zone_id: int) -> None:
        """GET one zone plan while holding the per-zone lock."""
        try:
            if self.generation == GEN_X:
                bridge = getattr(self, "tadox_bridge", None)
                if bridge is None:
                    return
                if tadox_hot_water_schedule_zone(self.generation, zone_id):
                    raw = await bridge.async_get_hot_water_schedule()
                else:
                    raw = await bridge.async_get_room_schedule(zone_id)
                days = parse_x_plan(raw)
                self.data_manager.schedule_blocks_cache[zone_id] = {
                    "timetable_id": None,
                    "timetable_type": TIMETABLE_SEVEN_DAY,
                    "days": days,
                    "updated_at": dt_util.utcnow().isoformat(),
                }
            else:
                cached = self.data_manager.timetable_cache.get(zone_id)
                if not cached or cached.get("id") is None:
                    raw_type = await self.client.get_active_timetable(zone_id)
                    cached = normalize_api_entry(raw_type)
                    self._apply_timetable_cache(zone_id, cached)
                timetable_id = int(cached["id"])
                raw_blocks = await self.client.get_timetable_blocks(
                    zone_id, timetable_id
                )
                self.data_manager.schedule_blocks_cache[zone_id] = {
                    "timetable_id": timetable_id,
                    "timetable_type": cached.get("type"),
                    "days": parse_classic_plan(raw_blocks),
                    "updated_at": dt_util.utcnow().isoformat(),
                }
        except Exception:
            _LOGGER.exception(
                "Failed to fetch weekly plan for zone %s (generation=%s)",
                zone_id,
                self.generation,
            )
            self.update_rate_limit_local(silent=True)
            return
        self.update_rate_limit_local(silent=True)
        cached = self.data_manager.schedule_blocks_cache.get(zone_id) or {}
        _LOGGER.debug(
            "Fetched weekly plan for zone %s (%d day slots, generation=%s)",
            zone_id,
            len(cached.get("days") or {}),
            self.generation,
        )
        self._save_schedule_blocks_cache()

    async def async_refresh_timetable(self, zone_id: int) -> None:
        """Queue a debounced activeTimetable GET for one zone."""
        if not zone_has_classic_timetable(self, zone_id):
            return
        _LOGGER.info(
            "Queued timetable refresh for zone %s (generation=%s)",
            zone_id,
            self.generation,
        )
        self.api_manager.queue_command(
            refresh_queue_key(zone_id),
            build_refresh_command(zone_id),
        )

    async def _execute_timetable_refresh(self, zone_id: int) -> None:
        """GET one zone's activeTimetable and update the cache (no listener notify)."""
        if not zone_has_classic_timetable(self, zone_id):
            return
        if self.dummy_handler and self.dummy_handler.is_dummy_zone(zone_id):
            return
        if set_queue_key(zone_id) in self.api_manager.pending_keys:
            _LOGGER.debug(
                "Skipping timetable GET for zone %s (SET pending, generation=%s)",
                zone_id,
                self.generation,
            )
            return

        _LOGGER.info(
            "Refreshing timetable for zone %s (generation=%s)",
            zone_id,
            self.generation,
        )
        try:
            raw = await self.client.get_active_timetable(zone_id)
            entry = normalize_api_entry(raw)
            if not entry.get("type"):
                _LOGGER.warning(
                    "Unexpected activeTimetable payload for zone %s "
                    "(generation=%s): %s",
                    zone_id,
                    self.generation,
                    raw,
                )
            self._apply_timetable_cache(zone_id, entry)
            _LOGGER.debug("Timetable refreshed for zone %s: %s", zone_id, entry)
        except Exception:
            _LOGGER.exception(
                "Failed to refresh timetable for zone %s (generation=%s)",
                zone_id,
                self.generation,
            )

    async def _execute_timetable_refreshes(
        self,
        zone_ids: Iterable[int],
        skip_zone_ids: Iterable[int] = (),
        *,
        notify: bool = True,
    ) -> None:
        """GET unique zones after debounce; skip dummy, pending SET, and just-written."""
        to_fetch = unique_zone_ids(zone_ids, skip_zone_ids)
        if not to_fetch:
            return

        _LOGGER.info(
            "Refreshing timetables for %d zone(s) (generation=%s): %s",
            len(to_fetch),
            self.generation,
            to_fetch,
        )
        await asyncio.gather(
            *(self._execute_timetable_refresh(zid) for zid in to_fetch)
        )
        if notify:
            self.async_update_listeners()

    def _compatible_timetable_zones(self, empty_log: str) -> list[int]:
        """Compatible zone ids, or [] after a debug log when none exist."""
        zone_ids = compatible_zone_ids(self)
        if not zone_ids:
            _LOGGER.debug("%s", empty_log)
        return zone_ids

    async def _async_for_timetable_zones(
        self, action: Callable[[int], Any], label: str
    ) -> None:
        """Run an async action on every timetable-compatible zone."""
        zone_ids = self._compatible_timetable_zones(
            f"{label}: no compatible zones found"
        )
        if not zone_ids:
            return

        _LOGGER.info(
            "%s for %d zone(s) (generation=%s): %s",
            label,
            len(zone_ids),
            self.generation,
            zone_ids,
        )
        await asyncio.gather(*(action(zone_id) for zone_id in zone_ids))

    async def async_refresh_all_timetables(self) -> None:
        """Queue a debounced activeTimetable GET for every compatible zone."""
        if self.generation == GEN_X:
            return
        zone_ids = self._compatible_timetable_zones(
            "Queued timetable refresh: no compatible zones found"
        )
        if not zone_ids:
            return

        _LOGGER.info(
            "Queued timetable refresh for %d zone(s) (generation=%s): %s",
            len(zone_ids),
            self.generation,
            zone_ids,
        )
        self.api_manager.queue_command(
            refresh_queue_key(),
            build_refresh_all_command(zone_ids),
        )

    async def async_set_timetable_all_zones(self, timetable_type: str) -> None:
        """Set one timetable type on every compatible zone. mixed is not sent."""
        if timetable_type.strip().lower() == TIMETABLE_SELECT_MIXED:
            return
        await self._async_for_timetable_zones(
            lambda zone_id: self.async_set_timetable(zone_id, timetable_type),
            f"Setting timetable type '{timetable_type}'",
        )

    async def async_identify_device(self, serial_no: str) -> None:
        """Identify a device."""
        self.api_manager.queue_command(
            f"identify_{serial_no}",
            TadoCommand(
                CommandType.IDENTIFY,
                data={"serial": serial_no},
            ),
        )

    async def async_add_meter_reading(
        self, reading: int, reading_date: datetime | None = None
    ) -> None:
        """Add a meter reading to Tado Energy IQ."""
        try:
            await self.client.set_meter_readings(reading=reading, date=reading_date)
        except Exception as e:
            _LOGGER.error("Failed to add meter reading: %s", e)
            raise HomeAssistantError(
                redact(f"Failed to add meter reading: {e}")
            ) from None

    async def async_set_ac_setting(self, zone_id: int, key: str, value: str) -> None:
        """Set an AC specific setting (fan speed, swing, temperature, etc.)."""
        await self.action_provider.async_set_ac_setting(zone_id, key, value)

    def _handle_overlay_side_effects(
        self,
        duration: int | None,
        overlay_mode: str | None,
        refresh_after: bool,
    ) -> None:
        """Handle side effects like expiry timers and automatic refreshes (DRY helper)."""
        if duration and duration > 0:
            self._schedule_expiry_poll(duration * 60)

        if (
            refresh_after
            and overlay_mode not in (OVERLAY_NEXT_BLOCK, "presence")
            and (not duration or self.generation == GEN_CLASSIC)
        ):
            self._schedule_queued_refresh()

    def supports_temperature(self, zone_id: int) -> bool:
        """Check if a zone supports temperature control in overlays."""
        if (
            self.generation == GEN_X and zone_id == TADOX_VIRTUAL_HOT_WATER_ZONE_ID
        ) or (
            self.dummy_handler
            and self.dummy_handler.is_tadox_hot_water_test_dummy(zone_id)
        ):
            # Tado X hot water programmer has no temperature control
            # (also for the dedicated TadoX test dummy)
            return False

        zone = self.zones_meta.get(zone_id)
        ztype = get_zone_type(zone)

        # Heating/AC zones always support temperature
        if ztype in (ZONE_TYPE_HEATING, ZONE_TYPE_AIR_CONDITIONING):
            return True

        # Hot water: Check capabilities
        if ztype == ZONE_TYPE_HOT_WATER:
            capabilities = self.data_manager.capabilities_cache.get(zone_id)
            return bool(capabilities and getattr(capabilities, "temperatures", None))

        return True

    def _resolve_zone_temperature(
        self, zone_id: int, temperature: float | None, power: str
    ) -> float | None:
        """Resolve temperature with simple fallback chain.

        Validator will catch invalid payloads later, no need for defensive logic here.
        """
        # If temperature provided, use it
        if temperature is not None:
            return temperature

        # If power OFF, no temperature needed
        if power != POWER_ON:
            return None

        # Fallback to zone-type defaults for power ON
        zone = self.zones_meta.get(zone_id)
        ztype = get_zone_type(zone)

        if ztype == ZONE_TYPE_HOT_WATER:
            return TEMP_DEFAULT_HOT_WATER
        if ztype == ZONE_TYPE_AIR_CONDITIONING:
            return TEMP_DEFAULT_AC
        return TEMP_DEFAULT_HEATING

    def _build_ac_fan_fields(
        self, zone_id: int, mode_caps: Any, setting: Any
    ) -> dict[str, Any]:
        """Return fanSpeed or fanLevel field for an AC overlay."""
        if fan_speeds := getattr(mode_caps, "fan_speeds", None):
            current = resolve_ac_attr(self.optimistic, zone_id, setting, "fan_speed")
            return {"fanSpeed": pick_cap_value(current, fan_speeds)}
        if fan_levels := getattr(mode_caps, "fan_level", None):
            current = resolve_ac_attr(self.optimistic, zone_id, setting, "fan_level")
            return {"fanLevel": pick_cap_value(current, fan_levels)}
        return {}

    def _build_ac_swing_fields(
        self, zone_id: int, mode_caps: Any, setting: Any
    ) -> dict[str, Any]:
        """Return swing fields for an AC overlay.

        Prefers axis swing (verticalSwing/horizontalSwing) when exposed by capabilities.
        Falls back to single-toggle swing - last cached value or "OFF" -
        because tadoasync does not parse single-toggle swing from mode capabilities.
        """
        fields: dict[str, Any] = {}
        has_axis_swing = False
        for cap_attr, api_key, state_attr in (
            ("vertical_swing", "verticalSwing", "vertical_swing"),
            ("horizontal_swing", "horizontalSwing", "horizontal_swing"),
        ):
            if swing_caps := getattr(mode_caps, cap_attr, None):
                has_axis_swing = True
                current = resolve_ac_attr(self.optimistic, zone_id, setting, state_attr)
                fields[api_key] = pick_cap_value(current, swing_caps, prefer_off=True)

        if not has_axis_swing:
            swing_val = resolve_ac_attr(
                self.optimistic, zone_id, setting, "swing"
            ) or self._last_ac_swing.get(zone_id)
            fields["swing"] = str(swing_val).upper() if swing_val else "OFF"

        return fields

    @staticmethod
    def _build_ac_light_fields(mode_caps: Any) -> dict[str, Any]:
        """Return light field for an AC overlay, defaulting to OFF."""
        if light_caps := getattr(mode_caps, "light", None):
            return {"light": pick_cap_value(None, light_caps, prefer_off=True)}
        return {}

    async def _ensure_ac_setting_fields(
        self, zone_id: int, ac_mode: str | None, power: str
    ) -> dict[str, Any]:
        """Return all AC-required fields for a power-on overlay."""
        if power != POWER_ON:
            return {}
        if get_zone_type(self.zones_meta.get(zone_id)) != ZONE_TYPE_AIR_CONDITIONING:
            return {}

        capabilities = await self.async_get_capabilities(zone_id)
        if not capabilities:
            return {}

        mode_key = (ac_mode or "HEAT").lower()
        mode_caps = getattr(capabilities, mode_key, None)
        if not mode_caps:
            return {}

        state = self.data.zone_states.get(str(zone_id))
        setting = getattr(state, "setting", None) if state else None

        if (swing_now := getattr(setting, "swing", None)) is not None:
            self._last_ac_swing[zone_id] = swing_now

        return (
            self._build_ac_fan_fields(zone_id, mode_caps, setting)
            | self._build_ac_swing_fields(zone_id, mode_caps, setting)
            | self._build_ac_light_fields(mode_caps)
        )

    async def async_default_termination(self, zone_id: int) -> dict[str, Any]:
        """Room default, read once per zone. Until next block when unread."""
        if self.generation == GEN_X:
            # defaultOverlay only exists on the v2 API; the TADO_MODE fallback
            # from a failed read would be rejected by manualControl.
            return {"typeSkillBasedApp": TERMINATION_MANUAL}
        try:
            value, _ = await self.async_get_device_override_default(zone_id)
            return value
        except Exception:
            _LOGGER.debug(
                "Default overlay for zone %s was not read", zone_id, exc_info=True
            )
            return until_next_block_termination()

    async def async_get_device_override_default(
        self, zone_id: int, *, refresh: bool = False
    ) -> tuple[dict[str, Any], str]:
        """Cached default termination, or a fresh cloud read for one zone.

        Serialized per zone: a read racing a write (or another read) on the
        same room must not interleave. Returns the parsed termination and
        where it came from ("cache" or "cloud").
        """
        async with self._default_termination_lock(zone_id):
            cached = self._default_termination.get(zone_id)
            if cached is not None and not refresh:
                return dict(cached), "cache"
            payload = await self.client.get_zone_default_overlay(zone_id)
            condition = payload.get("terminationCondition")
            if (
                isinstance(condition, dict)
                and condition.get("type") == TERMINATION_TIMER
            ):
                seconds = condition.get("durationInSeconds")
                if (
                    not isinstance(seconds, int)
                    or isinstance(seconds, bool)
                    or seconds <= 0
                ):
                    raise ServiceValidationError(
                        f"Invalid timer default for zone {zone_id}"
                    )
            parsed = termination_from_default_overlay(payload)
            if parsed is None:
                raise ServiceValidationError(f"Unknown default for zone {zone_id}")
            self._default_termination[zone_id] = parsed
            return dict(parsed), "cloud"

    async def async_set_device_override_default(
        self, zone_id: int, condition: dict[str, Any]
    ) -> None:
        """Write the room's default termination and cache the accepted value.

        Discards the old cache first: a timed-out write may still land on
        the server, so a stale cached value must not survive the failure.
        No readback — the accepted condition is what we just validated.
        """
        async with self._default_termination_lock(zone_id):
            self._default_termination.pop(zone_id, None)
            await self.client.set_zone_default_overlay(zone_id, condition)
            self._default_termination[zone_id] = {
                "typeSkillBasedApp": condition["type"],
                **(
                    {"durationInSeconds": condition["durationInSeconds"]}
                    if condition["type"] == TERMINATION_TIMER
                    else {}
                ),
            }

    def _default_termination_lock(self, zone_id: int) -> asyncio.Lock:
        """Per-zone lock for default-termination read/write pairs."""
        lock = self._default_termination_locks.get(zone_id)
        if lock is None:
            lock = self._default_termination_locks[zone_id] = asyncio.Lock()
        return lock

    async def _async_room_overlay(
        self,
        zone_id: int,
        overlay_mode: str | None,
        duration: int | None,
    ) -> tuple[str | None, int | None, dict[str, Any] | None]:
        """Resolve a room-default request. Other modes pass through."""
        if overlay_mode != OVERLAY_ROOM:
            return overlay_mode, duration, None
        return None, None, await self.async_default_termination(zone_id)

    def _queue_zone_overlay_command(
        self,
        zone_id: int,
        *,
        data: dict[str, Any],
        power: str,
        temperature: float | None,
        duration: int | None,
        is_boost: bool = False,
    ) -> None:
        """Rollback-safe, recovery-tracked queue of one SET_OVERLAY.

        Shared by the single-zone and batch overlay paths. Boost writes pass
        ``rollback_context=None`` — state is left to the next poll.
        """
        old_state = (
            None
            if is_boost
            else patch_zone_overlay(self.data.zone_states.get(str(zone_id)), data)
        )
        self.offline_fallback.remember_manual(
            zone_id, power=power, temperature=temperature
        )
        self.api_manager.queue_command(
            f"zone_{zone_id}",
            TadoCommand(
                CommandType.SET_OVERLAY,
                zone_id=zone_id,
                data=data,
                rollback_context=old_state,
            ),
        )
        self.recovery_queue.capture_overlay(
            zone_id,
            power=power,
            temperature=temperature,
            expiry_s=float(duration * 60) if duration else None,
        )

    async def async_set_zone_overlay(  # noqa: PLR0913 -- 11 args, HA-service surface
        self,
        zone_id: int,
        power: str = "ON",
        temperature: float | None = None,
        duration: int | None = None,
        overlay_type: str | None = None,
        overlay_mode: str | None = None,
        ac_mode: str | None = None,
        optimistic_value: bool = True,
        refresh_after: bool = False,
        additional_setting_fields: dict[str, Any] | None = None,
        *,
        is_boost: bool = False,
    ) -> None:
        """Set a manual overlay with timer/duration support.

        `is_boost` requests a native single-room boost overlay; the builder
        only honours it for Tado X rooms.
        """
        final_temp = self._resolve_zone_temperature(zone_id, temperature, power)
        await self.offline_fallback.async_take_manual(zone_id, power, final_temp)

        if additional_setting_fields is None and not self.offline_fallback.active:
            ac_fields = await self._ensure_ac_setting_fields(zone_id, ac_mode, power)
            if ac_fields:
                additional_setting_fields = ac_fields

        overlay_mode, duration, termination = await self._async_room_overlay(
            zone_id, overlay_mode, duration
        )
        data = build_overlay_data(
            zone_id=zone_id,
            zones_meta=self.zones_meta,
            power=power,
            temperature=final_temp,
            duration=duration,
            overlay_type=overlay_type,
            overlay_mode=overlay_mode,
            ac_mode=ac_mode,
            supports_temp=self.supports_temperature(zone_id),
            additional_setting_fields=additional_setting_fields,
            termination=termination,
            is_boost=is_boost,
        )

        self._queue_zone_overlay_command(
            zone_id,
            data=data,
            power=power,
            temperature=final_temp,
            duration=duration,
            is_boost=is_boost,
        )
        if not is_boost:  # boost writes leave state to the next poll
            self.optimistic.apply_zone_state(
                zone_id,
                optimistic_value,
                fields=ZoneOverlayFields(
                    power=power,
                    temperature=final_temp,
                    ac_mode=ac_mode,
                ),
            )
        self.async_update_listeners()

        self._handle_overlay_side_effects(duration, overlay_mode, refresh_after)

    def _paint_batched_overlays(
        self,
        zone_ids: list[int],
        power: str,
        temperature: float | None,
        ac_mode: str | None,
    ) -> None:
        """Optimistically paint the queued overlay before the API write."""
        for zone_id in zone_ids:
            self.optimistic.apply_zone_state(
                zone_id,
                overlay=True,
                fields=ZoneOverlayFields(
                    power=power,
                    temperature=temperature,
                    ac_mode=ac_mode,
                ),
            )

    async def async_set_multiple_zone_overlays(
        self,
        zone_ids: list[int],
        power: str = POWER_ON,
        temperature: float | None = None,
        duration: int | None = None,
        overlay_mode: str | None = None,
        overlay_type: str | None = None,
        ac_mode: str | None = None,
        refresh_after: bool = False,
        additional_setting_fields: dict[str, Any] | None = None,
        *,
        is_boost: bool = False,
    ) -> None:
        """Set manual overlays for multiple zones in a single batched process."""
        if not zone_ids:
            return
        if self.offline_fallback.active:
            with self.api_manager.collecting():
                for zone_id in zone_ids:
                    await self.async_set_zone_overlay(
                        zone_id,
                        power=power,
                        temperature=temperature,
                        duration=duration,
                        overlay_mode=overlay_mode,
                        overlay_type=overlay_type,
                        ac_mode=ac_mode,
                        refresh_after=refresh_after,
                        additional_setting_fields=additional_setting_fields,
                        is_boost=is_boost,
                    )
            return

        _LOGGER.debug(
            "Batched set_timer requested for zones: %s (mode: %s)",
            zone_ids,
            overlay_mode or "default",
        )

        if not is_boost:  # boost writes leave state to the next poll
            self._paint_batched_overlays(zone_ids, power, temperature, ac_mode)
        self.async_update_listeners()

        for zone_id in zone_ids:
            zone_temp = self._resolve_zone_temperature(zone_id, temperature, power)
            zone_mode, zone_duration, termination = await self._async_room_overlay(
                zone_id, overlay_mode, duration
            )

            zone_additional = additional_setting_fields
            if zone_additional is None:
                ac_fields = await self._ensure_ac_setting_fields(
                    zone_id, ac_mode, power
                )
                if ac_fields:
                    zone_additional = ac_fields

            data = build_overlay_data(
                zone_id=zone_id,
                zones_meta=self.zones_meta,
                power=power,
                temperature=zone_temp,
                duration=zone_duration,
                overlay_mode=zone_mode,
                overlay_type=overlay_type,
                ac_mode=ac_mode,
                supports_temp=self.supports_temperature(zone_id),
                additional_setting_fields=zone_additional,
                termination=termination,
                is_boost=is_boost,
            )

            self._queue_zone_overlay_command(
                zone_id,
                data=data,
                power=power,
                temperature=zone_temp,
                duration=duration,
                is_boost=is_boost,
            )

        self._handle_overlay_side_effects(duration, overlay_mode, refresh_after)

    def _bulk_control_zone_ids(self) -> list[int]:
        """Heating rooms, plus classic air conditioning. Same set as the bulk buttons."""
        return self.action_provider.get_active_zone_ids(
            include_heating=True,
            include_ac=self.generation != GEN_X,
        )

    async def async_resume_all_schedules(self) -> None:
        """Resume all heating zone schedules."""
        if self.offline_fallback.active:
            with self.api_manager.collecting():
                for zone_id in self._bulk_control_zone_ids():
                    await self.async_set_zone_auto(zone_id)
            return
        _LOGGER.debug("Resume all schedules triggered")

        # Redundancy check (Toggle 2 - Aggressive Button Suppression)
        from .helpers.redundancy_checker import should_skip_all_action_provider

        if should_skip_all_action_provider(
            action_type="resume_all",
            action_provider=self.action_provider,
            suppress_calls=self._suppress_redundant_calls,
            suppress_buttons=self._suppress_redundant_buttons,
        ):
            return

        # Delegate to generation-specific provider
        await self.action_provider.async_resume_all_schedules()

    async def async_turn_off_all_zones(self) -> None:
        """Turn off all heating zones."""
        if self.offline_fallback.active:
            with self.api_manager.collecting():
                for zone_id in self._bulk_control_zone_ids():
                    await self.async_set_zone_off(zone_id)
            return
        _LOGGER.debug("Turn off all zones triggered")

        # Redundancy check (Toggle 2 - Aggressive Button Suppression)
        from .helpers.redundancy_checker import should_skip_all_action_provider

        if should_skip_all_action_provider(
            action_type="turn_off_all",
            action_provider=self.action_provider,
            suppress_calls=self._suppress_redundant_calls,
            suppress_buttons=self._suppress_redundant_buttons,
        ):
            return

        # Delegate to generation-specific provider
        await self.action_provider.async_turn_off_all_zones()

    async def async_boost_all_zones(self) -> None:
        """Boost all heating zones (25C)."""
        if self.offline_fallback.active:
            with self.api_manager.collecting():
                for zone_id in self._bulk_control_zone_ids():
                    await self.async_set_zone_heat(zone_id, BOOST_MODE_TEMP)
            return
        _LOGGER.debug("Boost all zones triggered")

        # Redundancy check (Toggle 2 - Aggressive Button Suppression)
        from .helpers.redundancy_checker import should_skip_all_action_provider

        if should_skip_all_action_provider(
            action_type="boost_all",
            action_provider=self.action_provider,
            suppress_calls=self._suppress_redundant_calls,
            suppress_buttons=self._suppress_redundant_buttons,
        ):
            return

        # Delegate to generation-specific provider
        await self.action_provider.async_boost_all_zones()
