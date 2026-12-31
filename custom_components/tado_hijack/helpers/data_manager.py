"""Manages data fetching and caching for Tado Hijack."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any, cast

from homeassistant.util import dt as dt_util
from tadoasync import Tado, TadoConnectionError, TadoServerError
from tadoasync.models import TemperatureOffset

from .models_unified import UnifiedDataProvider, UnifiedTadoData

if TYPE_CHECKING:
    from ..coordinator import TadoDataUpdateCoordinator
    from .client import TadoHijackClient
    # Import specific mappers for type checking/special handling

from ..const import (
    BRIDGE_WIRING_MIN_POLL_S,
    CAPABILITY_INSIDE_TEMP,
    CIRCUIT_UNASSIGNED,
    CONF_BRIDGE_AUTH_KEY,
    CONF_CAPABILITIES_REFRESH_INTERVAL,
    CONF_FEATURE_BRIDGE_FLOW_TEMP,
    CONF_FEATURE_ZONE_CIRCUIT,
    DEFAULT_FEATURE_BRIDGE_FLOW_TEMP,
    DEFAULT_FEATURE_ZONE_CIRCUIT,
    DEFAULT_PRESENCE_POLL_INTERVAL,
    GEN_CLASSIC,
    GEN_X,
    MIN_BOILER_DRIVERS_FOR_SELECT,
    SLOW_POLL_CYCLE_S,
    ZONE_TYPE_HEATING,
)
from ..exceptions import (
    TadoCommunicationError,
    TadoCredentialError,
    TadoRateLimitError,
)
from ..lib.bridge_wiring_api import (
    KNOWN_THERM_INTERFACE_TYPES,
    BridgeWiringState,
    TadoBridgeWiringApi,
)
from ..models import CommandType, TadoData
from .logging_utils import get_redacted_logger, partial_serial, warn_unknown_enum
from .tadov3.capabilities import (
    classic_cache_needs_refresh,
    dump_classic_capabilities,
    load_classic_capabilities,
)
from .zone_utils import get_zone_type, zone_queue_key

_LOGGER = get_redacted_logger(__name__)

# Tolerance for polling intervals to handle scheduler jitter (5% of interval, max 10s)
_JITTER_TOLERANCE_FACTOR = 0.05
_MAX_JITTER_TOLERANCE_S = 10.0
# Cooldown before a transient capabilities failure is retried.
_CAPABILITIES_RETRY_DELAY_S = 60


def _driver_number(raw: object) -> int | None:
    """Parse a boiler-driver number. Booleans are not numbers."""
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        text = raw.strip()
        if text.lstrip("-").isdigit():
            return int(text)
    return None


def _label_taken(label: str, used: set[str]) -> bool:
    """True when this select label is reserved or already shown."""
    folded = label.casefold()
    return (
        not label
        or folded == CIRCUIT_UNASSIGNED
        or folded in used
        or label.lower() in used
    )


def _free_driver_label(preferred: str, number: int, used: set[str]) -> str:
    """A label the select can show once. The option list is lowercased."""
    candidates = [preferred, str(number)] if preferred else [str(number)]
    for candidate in candidates:
        if not _label_taken(candidate, used):
            return candidate
    extra = 2
    while _label_taken(candidate := f"{number}-{extra}", used):
        extra += 1
    return candidate


def _boiler_driver_labels(rows: list[dict[str, Any]]) -> dict[int, str]:
    """Map each driver number to the label shown on the select.

    The short serial is the label. A missing, repeated, or reserved label
    uses the driver number, then ``number-2``, ``number-3``, and so on.
    """
    labels: dict[int, str] = {}
    used: set[str] = set()
    for row in rows:
        number = _driver_number(row.get("number"))
        if number is None:
            continue
        short = row.get("driverShortSerialNo")
        preferred = str(short).strip() if short else ""
        label = _free_driver_label(preferred, number, used)
        used.add(label.casefold())
        used.add(label.lower())
        labels[number] = label
    return labels


def _assigned_driver_number(payload: dict[str, Any]) -> int | None:
    """Driver number on a zone control payload, or None when unassigned."""
    return _driver_number(payload.get("heatingCircuit"))


class PollTask:
    """Represents a single unit of work in a polling cycle."""

    def __init__(self, cost: int, coroutine: Any) -> None:
        """Initialize the poll task."""
        self.cost = cost
        self.coroutine = coroutine


class TadoDataManager:
    """Handles fast/slow polling tracks and metadata caching."""

    def __init__(
        self,
        coordinator: TadoDataUpdateCoordinator,
        client: Tado,
        slow_poll_seconds: int,
        offset_poll_seconds: int = 0,
        presence_poll_seconds: int = DEFAULT_PRESENCE_POLL_INTERVAL,
        provider: UnifiedDataProvider | None = None,
    ) -> None:
        """Initialize Tado data manager."""
        self.coordinator = coordinator
        self._tado = client
        self.provider = provider
        self._slow_poll_seconds = slow_poll_seconds
        self._offset_poll_seconds = offset_poll_seconds
        self._presence_poll_seconds = presence_poll_seconds

        # Bridge wiring state (authKey source, opt-in, Classic only).
        # None until devices are known; False after a credential rejection or
        # when the home has no IB bridge. Kept even on transient errors: the
        # last wiring state survives a failed fetch like the flow-temp cache.
        self.wiring_client: TadoBridgeWiringApi | None = None
        self.wiring_state: BridgeWiringState | None = None
        self._wiring_last_poll: float = 0.0
        self._wiring_init = False
        self._wiring_disabled = False

        self.zones_meta: dict[int, Any] = {}
        self.devices_meta: dict[str, Any] = {}
        self.capabilities_cache: dict[int, Any] = {}
        self.offsets_cache: dict[str, TemperatureOffset] = {}
        self.away_cache: dict[int, float] = {}
        self.early_start_cache: dict[int, bool] = {}
        self.boiler_drivers: dict[int, str] = {}
        self.zone_circuit_cache: dict[int, int | None] = {}
        self._zone_circuits_loaded = False
        self.timetable_cache: dict[int, dict[str, Any]] = {}
        self.schedule_blocks_cache: dict[int, dict[str, Any]] = {}
        self._capability_locks: dict[int, asyncio.Lock] = {}
        self._capability_retry_after: dict[int, float] = {}
        self._last_slow_poll: float = 0
        self._last_offset_poll: float = 0
        self._last_away_poll: float = 0
        self._last_early_start_poll: float = 0
        self._last_timetable_poll: float = 0
        self._last_schedule_poll: float = 0
        self._last_presence_poll: float = 0
        self._last_zones_poll: float = 0
        self._zones_fetched_at: float = 0
        # Per-zone freshness bookkeeping for the cloud room mode. A zone's
        # entry means "the last uninterrupted, un-protected zone poll that
        # confirmed this room's cloud mode"; monotonic for age math, wall
        # clock for the zone_mode sensor attribute. The revision counter
        # guards fetches racing local-control invalidations.
        self._zone_fetched_at: dict[str, float] = {}
        self._zone_fetched_wall: dict[str, datetime] = {}
        self._zone_mode_revision: dict[str, int] = {}
        self._last_capabilities_poll: float = 0
        self._offset_invalidated_at: float = 0
        self._capabilities_invalidated_at: float = 0
        self._capabilities_fetched_at: float = 0
        self._last_capabilities_refresh_count: int = 0
        self._last_early_start_refresh_count: int = 0
        self._away_invalidated_at: float = 0
        self._early_start_invalidated_at: float = 0
        self._timetable_invalidated_at: float = 0
        self._schedule_invalidated_at: float = 0
        self._presence_invalidated_at: float = 0
        self._zones_invalidated_at: float = 0

        self._metadata_init = False
        self._early_start_init = False
        self._zones_init = False
        self._presence_init = False

    @property
    def client(self) -> TadoHijackClient:
        """Return the client cast to TadoHijackClient."""
        return cast("TadoHijackClient", self._tado)

    def _should_run_task(self, elapsed: float, interval: float) -> bool:
        """Determine if a task should run, considering timing jitter.

        Long intervals (e.g. 1800s) are given more absolute tolerance than
        short ones, but we cap it to prevent overlapping high-frequency polls.
        """
        if interval <= 0:
            return False

        tolerance = min(interval * _JITTER_TOLERANCE_FACTOR, _MAX_JITTER_TOLERANCE_S)
        return elapsed >= (interval - tolerance)

    def _build_poll_plan(self, current_time: float) -> list[PollTask]:
        """Construct the execution plan for the current poll cycle."""
        plan: list[PollTask] = []
        self._add_fast_track_to_plan(plan, current_time)
        self._add_presence_track_to_plan(plan, current_time)
        self._add_slow_track_to_plan(plan, current_time)
        self._add_early_start_track_to_plan(plan)
        self._add_medium_track_to_plan(plan, current_time)
        self._add_away_track_to_plan(plan, current_time)
        self._add_timetable_track_to_plan(plan)
        self._add_schedule_track_to_plan(plan)
        self._add_capabilities_track_to_plan(plan)
        return plan

    def _add_fast_track_to_plan(self, plan: list[PollTask], now: float) -> None:
        """Add zone states polling (fast track)."""
        interval = (
            self.coordinator.update_interval.total_seconds()
            if self.coordinator.update_interval
            else 0
        )

        elapsed = now - self._last_zones_poll
        if not self._zones_init or (
            self._zones_invalidated_at > self._last_zones_poll
            or self._should_run_task(elapsed, interval)
        ):
            plan.append(PollTask(1, self._fetch_zones))
        else:
            _LOGGER.debug(
                "DataManager: Skipping fast track (elapsed: %.1fs, interval: %.1fs)",
                elapsed,
                interval,
            )

    def _add_presence_track_to_plan(self, plan: list[PollTask], now: float) -> None:
        """Add presence/home state polling."""
        elapsed = now - self._last_presence_poll
        interval = float(self._presence_poll_seconds)
        if not self._presence_init or (
            self._presence_invalidated_at > self._last_presence_poll
            or self._should_run_task(elapsed, interval)
        ):
            plan.append(PollTask(1, self._fetch_presence))
        else:
            _LOGGER.debug(
                "DataManager: Skipping presence track (elapsed: %.1fs, interval: %.1fs)",
                elapsed,
                interval,
            )

    def _add_slow_track_to_plan(self, plan: list[PollTask], now: float) -> None:
        """Add metadata polling (slow track)."""
        elapsed = now - self._last_slow_poll
        interval = float(self._slow_poll_seconds)

        if not self._metadata_init or self._should_run_task(elapsed, interval):
            plan.append(PollTask(1, self._fetch_metadata))
        self._add_bridge_wiring_track_to_plan(plan, now)

    def _add_bridge_wiring_track_to_plan(
        self, plan: list[PollTask], now: float
    ) -> None:
        """Add the authKey wiring-state poll (Classic, opt-in, zero quota cost)."""
        if self.coordinator.generation == GEN_X or self._wiring_disabled:
            return
        if not self._wiring_feature_enabled():
            return
        # The bridge serial comes from the device metadata; nothing to poll
        # before the first slow track ran.
        if not self._wiring_init:
            return
        if self._should_run_task(
            now - self._wiring_last_poll, float(BRIDGE_WIRING_MIN_POLL_S)
        ):
            plan.append(PollTask(0, self._fetch_bridge_wiring))

    def _wiring_feature_enabled(self) -> bool:
        """Return whether the opt-in bridge flow-temp feature is on."""
        data = self.coordinator.config_entry.data
        return bool(
            data.get(CONF_FEATURE_BRIDGE_FLOW_TEMP, DEFAULT_FEATURE_BRIDGE_FLOW_TEMP)
            and data.get(CONF_BRIDGE_AUTH_KEY)
        )

    def _add_early_start_track_to_plan(self, plan: list[PollTask]) -> None:
        """GET early start only for zones whose switch state is unknown."""
        if self.coordinator.generation == GEN_X:
            return
        slow_running = any(task.coroutine == self._fetch_metadata for task in plan)
        invalidated = self._early_start_invalidated_at > self._last_early_start_poll
        if not self._early_start_init or slow_running or invalidated:
            plan.append(PollTask(1, self._fetch_early_start))

    def _add_medium_track_to_plan(self, plan: list[PollTask], now: float) -> None:
        if self.coordinator.generation == GEN_X:
            return

        # Skip during initial poll if fetch_extended_data is disabled
        from ..const import CONF_INITIAL_POLL_DONE

        is_initial_poll = not self.coordinator.config_entry.data.get(
            CONF_INITIAL_POLL_DONE, False
        )
        if is_initial_poll and not self.coordinator.fetch_extended_data:
            return

        elapsed = now - self._last_offset_poll
        interval = float(self._offset_poll_seconds)

        if (self._offset_invalidated_at > self._last_offset_poll) or (
            self._should_run_task(elapsed, interval)
        ):
            plan.append(PollTask(1, self._fetch_offsets))

    def _add_away_track_to_plan(self, plan: list[PollTask], now: float) -> None:
        # Tado X: away config not supported via API
        if self.coordinator.generation == GEN_X:
            return

        # Skip during initial poll if fetch_extended_data is disabled
        from ..const import CONF_INITIAL_POLL_DONE

        is_initial_poll = not self.coordinator.config_entry.data.get(
            CONF_INITIAL_POLL_DONE, False
        )
        if is_initial_poll and not self.coordinator.fetch_extended_data:
            return

        if self._away_invalidated_at > self._last_away_poll:
            plan.append(PollTask(1, self._fetch_away_config))

    def _add_timetable_track_to_plan(self, plan: list[PollTask]) -> None:
        """Fetch active timetable types only when a full/timetable poll invalidates."""
        if self._timetable_invalidated_at > self._last_timetable_poll:
            plan.append(PollTask(1, self._fetch_timetables))

    def _add_capabilities_track_to_plan(self, plan: list[PollTask]) -> None:
        """Refetch caps on button/full poll, or with hardware sync when due."""
        if self.coordinator.generation == GEN_X:
            return
        invalidated = self._capabilities_invalidated_at > self._last_capabilities_poll
        slow_running = any(task.coroutine == self._fetch_metadata for task in plan)
        if invalidated or (slow_running and self._capabilities_due()):
            plan.append(PollTask(1, self._refresh_capabilities))

    def _capabilities_missing_zone_ids(self) -> list[int]:
        """Classic zones whose capabilities still have to be fetched."""
        return [
            zone_id
            for zone_id in self._capability_zone_ids()
            if self._capabilities_need_fetch(zone_id)
        ]

    def _capabilities_interval_s(self) -> float:
        """Seconds between full capabilities refetches. 0 fills gaps only."""
        entry = self.coordinator.config_entry
        data = entry.data if entry is not None else {}
        if CONF_CAPABILITIES_REFRESH_INTERVAL in data:
            return max(0.0, float(data[CONF_CAPABILITIES_REFRESH_INTERVAL]))
        return float(self._slow_poll_seconds)

    def _capabilities_refresh_due(self) -> bool:
        """True when the configured capabilities interval has elapsed."""
        interval = self._capabilities_interval_s()
        if interval <= 0:
            return False
        fetched = self._capabilities_fetched_at
        return True if fetched <= 0 else (time.time() - fetched) >= interval

    def _capabilities_due(self) -> bool:
        """True when the hardware sync should fetch capabilities."""
        if self._slow_poll_seconds <= 0:
            return self._capabilities_fetched_at <= 0
        if self._capabilities_missing_zone_ids():
            return True
        return self._capabilities_refresh_due()

    def _capability_zone_ids(self) -> list[int]:
        """Classic zones that have a capabilities endpoint (skip dummies)."""
        dummy = self.coordinator.dummy_handler
        return [
            int(zone.id)
            for zone in self.zones_meta.values()
            if not (dummy and dummy.is_dummy_zone(zone.id))
        ]

    def _early_start_zone_ids(self) -> list[int]:
        """Classic heating zones whose Early Start switch is enabled."""
        if self.coordinator.generation == GEN_X:
            return []
        from ..const import ZONE_TYPE_HEATING
        from .zone_utils import get_zone_type

        dummy = self.coordinator.dummy_handler
        entry_id = (
            self.coordinator.config_entry.entry_id
            if self.coordinator.config_entry
            else ""
        )
        return [
            int(z.id)
            for z in self.zones_meta.values()
            if get_zone_type(z, "") == ZONE_TYPE_HEATING
            and not (dummy and dummy.is_dummy_zone(z.id))
            and not self._is_entity_disabled("switch", f"{entry_id}_early_{z.id}")
        ]

    def _add_schedule_track_to_plan(self, plan: list[PollTask]) -> None:
        """Fetch weekly plans only when a full/schedule poll invalidates."""
        if self._schedule_invalidated_at > self._last_schedule_poll:
            plan.append(PollTask(1, self._fetch_zone_plans))

    def _measure_presence_poll_cost(self) -> int:
        """Measure cost of home_state poll."""
        return 1

    def _measure_zones_poll_cost(self) -> int:
        """Measure cost of zone_states poll."""
        return 1

    def _count_special_zones_tadox(self) -> int:
        """Count Tado X zones with special polling needs (none)."""
        return 0

    def estimate_daily_reserved_cost(self) -> tuple[int, dict[str, int]]:
        """Estimate API calls reserved for scheduled updates."""
        sec_day = SLOW_POLL_CYCLE_S
        p_cost = 1

        if self.coordinator.generation == GEN_X:
            s_cost = 2 + self._count_special_zones_tadox()
            cap_cost = 0
        else:
            s_cost = 2
            cap_cost = len(self._capability_zone_ids())
        entry_id = (
            self.coordinator.config_entry.entry_id
            if self.coordinator.config_entry
            else ""
        )
        o_cost = sum(
            CAPABILITY_INSIDE_TEMP in (d.characteristics.capabilities or [])
            and not self._is_entity_disabled(
                "number", f"{entry_id}_temperature_offset_{d.serial_no}"
            )
            for d in self.devices_meta.values()
        )

        from .offset_calibrate import daily_offset_cal_puts

        slow_s = float(self._slow_poll_seconds)
        cap_s = self._capabilities_interval_s()
        breakdown = {
            "presence_poll_total": int(p_cost * (sec_day / self._presence_poll_seconds))
            if self._presence_poll_seconds > 0
            else 0,
            "slow_poll_total": int(s_cost * (sec_day / slow_s)) if slow_s > 0 else 0,
            "capabilities_total": int(cap_cost * sec_day / cap_s)
            if slow_s > 0 and cap_s > 0
            else 0,
            "offset_poll_total": int(o_cost * (sec_day / self._offset_poll_seconds))
            if self._offset_poll_seconds > 0
            else 0,
            "offset_cal_total": daily_offset_cal_puts(self.coordinator),
            "zones_poll_cost": 1,
        }
        from .schedule import plan_refresh_get_count

        breakdown["plan_refresh_total"] = plan_refresh_get_count(self.coordinator)
        total = (
            breakdown["presence_poll_total"]
            + breakdown["slow_poll_total"]
            + breakdown["capabilities_total"]
            + breakdown["offset_poll_total"]
            + breakdown["offset_cal_total"]
            + breakdown["plan_refresh_total"]
        )
        return total, breakdown

    def _stamp_attr_after(self, coro: Any) -> str | None:
        """Return the poll-stamp attribute to refresh once this task ran."""
        stamps: dict[Any, str] = {
            self._fetch_early_start: "_last_early_start_poll",
            self._fetch_away_config: "_last_away_poll",
            self._fetch_offsets: "_last_offset_poll",
            self._fetch_timetables: "_last_timetable_poll",
            self._fetch_zone_plans: "_last_schedule_poll",
            self._refresh_capabilities: "_last_capabilities_poll",
        }
        return stamps.get(coro)

    async def fetch_full_update(self) -> TadoData | UnifiedTadoData:
        """Execute a data fetch based on the built plan."""
        now = time.monotonic()
        plan = self._build_poll_plan(now)

        is_init = self.coordinator.data is None
        home_state = getattr(self.coordinator.data, "home_state", None)
        zone_states = getattr(self.coordinator.data, "zone_states", {})

        for task in plan:
            coro = task.coroutine
            if coro == self._fetch_zones:
                zone_states = await coro(now)
            elif coro == self._fetch_presence:
                home_state = await coro(now)
            else:
                # _fetch_metadata takes the timestamp, the rest take none;
                # every task stores its own bookkeeping.
                if coro == self._fetch_metadata:
                    await coro(now)
                else:
                    await coro()
                if (stamp := self._stamp_attr_after(coro)) is not None:
                    setattr(self, stamp, now)

        await self._load_zone_circuits_once()

        if self.coordinator.generation != GEN_X:
            return TadoData(
                home_state=home_state
                if is_init
                else getattr(self.coordinator.data, "home_state", home_state),
                zone_states=zone_states
                if is_init
                else getattr(self.coordinator.data, "zone_states", zone_states),
                zones=self.zones_meta,
                devices=self.devices_meta,
                capabilities=self.capabilities_cache,
                offsets=self.offsets_cache,
                away_config=self.away_cache,
                boiler_wiring=self.wiring_state,
            )
        from .models_unified import UnifiedTadoData

        # Preserve full HomeState object to keep presence_locked field intact
        provider_flow_temp = getattr(self.provider, "get_flow_temp_cached", None)
        return UnifiedTadoData(
            home_state=home_state,
            api_status="online",
            zones=self.zones_meta,
            zone_states=(
                zone_states
                if is_init
                else getattr(self.coordinator.data, "zone_states", zone_states)
            ),
            devices=self.devices_meta,
            capabilities=self.capabilities_cache,
            flow_temp=provider_flow_temp() if callable(provider_flow_temp) else None,
            limit=0,
            remaining=0,
            generation=GEN_X,
        )

    async def _fetch_presence(self, now: float) -> Any:
        """Fetch presence state."""
        if not self.provider:
            return None

        state = await self.provider.async_fetch_home_state()
        self._last_presence_poll = now
        self._presence_init = True
        if self.coordinator.data and state is not None:
            from .api_manager import TadoApiManager

            pending_keys = self.coordinator.api_manager.pending_keys
            if "presence" not in pending_keys:
                self.coordinator.data.home_state = state
            elif existing_state := self.coordinator.data.home_state:
                protected = TadoApiManager.get_protected_fields_for_key("presence")
                for field in vars(state):
                    if field not in protected and not field.startswith("_"):
                        setattr(existing_state, field, getattr(state, field))
            else:
                self.coordinator.data.home_state = state
        return state

    def _merge_zone_states(self, states: dict[str, Any]) -> None:
        """Merge new zone states into coordinator data with pending-command protection."""
        if not (
            self.coordinator.data and hasattr(self.coordinator.data, "zone_states")
        ):
            return

        from .api_manager import TadoApiManager

        pending_keys = self.coordinator.api_manager.pending_keys
        for zone_id, new_state in states.items():
            zone_key = zone_queue_key(zone_id)
            if zone_key not in pending_keys:
                self.coordinator.data.zone_states[zone_id] = new_state
            elif existing_state := self.coordinator.data.zone_states.get(zone_id):
                protected = TadoApiManager.get_protected_fields_for_key(zone_key)
                for field in vars(new_state):
                    if field not in protected and not field.startswith("_"):
                        setattr(existing_state, field, getattr(new_state, field))
            else:
                self.coordinator.data.zone_states[zone_id] = new_state

    def zone_states_age(self, zone_id: int | None = None) -> float | None:
        """Seconds since room states last arrived. None before the first.

        With zone_id: age of the last fetch that may confirm this room's
        cloud mode (None while unconfirmed), not the raw zones-poll age.
        """
        fetched_at = (
            self._zone_fetched_at.get(str(zone_id), 0)
            if zone_id is not None
            else self._zones_fetched_at
        )
        return None if fetched_at <= 0 else time.monotonic() - fetched_at

    def zone_mode_fetched_at(self, zone_id: int) -> datetime | None:
        """Wall-clock time of the last fetch that may confirm the zone mode."""
        return self._zone_fetched_wall.get(str(zone_id))

    def invalidate_zone_mode(self, zone_id: int) -> None:
        """Drop the zone-mode confirmation until the next clean zone poll.

        Called whenever the cloud reading may no longer speak for the
        room: a local control change, a queued command, a device remap
        or a reconnect. The fetch racing this is handled by revision.
        """
        key = str(zone_id)
        self._zone_mode_revision[key] = self._zone_mode_revision.get(key, 0) + 1
        self._zone_fetched_at.pop(key, None)
        self._zone_fetched_wall.pop(key, None)
        self.coordinator.async_update_listeners()

    async def _fetch_zones(self, now: float) -> dict[str, Any]:
        """Fetch zone states (Unified)."""
        if not self.provider:
            return {}

        # Snapshot the mode revisions and pending zone commands before the
        # await: a fetch whose zone was invalidated or commanded mid-flight
        # must not confirm that zone's mode (local change may be uploading).
        started = time.monotonic()
        started_wall = dt_util.utcnow()
        revisions = dict(self._zone_mode_revision)
        pending_before = self.coordinator.api_manager.pending_keys
        states = await self.provider.async_fetch_zones()

        # [DUMMY_HOOK]
        if h := self.coordinator.dummy_handler:
            h.inject_states(states)

        self._last_zones_poll = now
        if states:
            # A Tado X fetch error returns no states and keeps the old ones.
            self._zones_fetched_at = now
            pending_after = self.coordinator.api_manager.pending_keys
            for zid in states:
                key = str(zid)
                if (
                    zone_queue_key(key) not in pending_before
                    and zone_queue_key(key) not in pending_after
                    and revisions.get(key, 0) == self._zone_mode_revision.get(key, 0)
                ):
                    self._zone_fetched_at[key] = started
                    self._zone_fetched_wall[key] = started_wall
        self._zones_init = True
        self._merge_zone_states(states)
        self.coordinator.note_zone_poll(states)
        return states

    async def _fetch_metadata(self, now: float) -> None:
        """Fetch metadata (Unified)."""
        if not self.provider:
            return

        zones, devices = await self.provider.async_fetch_metadata()

        # Sync with optimistic manager to prevent UI jumps (Open Window)
        for zid, z in zones.items():
            self._sync_optimistic_owd(zid, z)
            self._stamp_early_start(zid, z)

        self.zones_meta = zones
        self.devices_meta = devices

        # [DUMMY_HOOK]
        if h := self.coordinator.dummy_handler:
            h.inject_metadata(
                self.zones_meta, self.devices_meta, self.capabilities_cache
            )

        self._metadata_init = True

        # Update bridges for discovery
        from .discovery import get_bridges

        self.coordinator.bridges = get_bridges(
            self.devices_meta, self.coordinator.generation
        )

        self._init_bridge_wiring_client()
        self._last_slow_poll = now

    def _init_bridge_wiring_client(self) -> None:
        """Bind the wiring-state client to this home's Internet Bridge.

        Runs after metadata made the bridge serial known. Idempotent: a
        reload with a changed authKey rebuilds the client, a rejected
        credential latches the whole track off until the key changes.
        """
        if not self._wiring_feature_enabled():
            self._wiring_init = False
            return

        from ..const import INTERNET_BRIDGE_DEVICE_TYPES

        bridges = [
            b
            for b in self.coordinator.bridges
            if getattr(b, "device_type", "") in INTERNET_BRIDGE_DEVICE_TYPES
        ]
        if not bridges:
            _LOGGER.debug("Bridge wiring state: no Internet Bridge in device metadata")
            self._wiring_disabled = True
            return

        data = self.coordinator.config_entry.data
        auth_key = str(data.get(CONF_BRIDGE_AUTH_KEY) or "")
        serial = str(bridges[0].serial_no)
        if self.wiring_client is None or not self.wiring_client.matches(
            serial, auth_key
        ):
            from homeassistant.helpers.aiohttp_client import async_get_clientsession

            self.wiring_client = TadoBridgeWiringApi(
                async_get_clientsession(self.coordinator.hass), serial, auth_key
            )
            self._wiring_disabled = False
            _LOGGER.debug(
                "Bridge wiring state: client ready for bridge %s",
                partial_serial(serial),
            )
        self._wiring_init = True

    async def _fetch_bridge_wiring(self) -> None:
        """Fetch the wiring state and keep the last value on transient errors."""
        if self.wiring_client is None:
            return
        try:
            state = await self.wiring_client.async_get_wiring_state()
            self.wiring_state = state
            if (interface := state.therm_interface_type) is not None:
                warn_unknown_enum(
                    _LOGGER,
                    "thermInterfaceType",
                    interface,
                    KNOWN_THERM_INTERFACE_TYPES,
                )
        except TadoCredentialError as err:
            # Wrong or stale authKey/serial: retrying cannot succeed. Latch
            # off with a visible warning; the user must fix the key.
            if not self._wiring_disabled:
                _LOGGER.warning("%s; disabling the bridge wiring poll", err)
            self._wiring_disabled = True
            return
        except TadoCommunicationError as err:
            _LOGGER.debug("Bridge wiring state unavailable (transient): %s", err)
        finally:
            self._wiring_last_poll = time.monotonic()

    def _real_heating_zone_ids(self) -> list[int]:
        """Classic heating zones, without the dummy rooms."""
        dummy = self.coordinator.dummy_handler
        found: list[int] = []
        for zone_id, zone in self.zones_meta.items():
            if get_zone_type(zone) != ZONE_TYPE_HEATING:
                continue
            if dummy is not None and dummy.is_dummy_zone(zone_id):
                continue
            found.append(zone_id)
        return found

    def _zone_circuits_enabled(self) -> bool:
        """True when a classic home asked for the room-to-driver select."""
        if self.coordinator.generation != GEN_CLASSIC:
            return False
        entry = self.coordinator.config_entry
        if entry is None:
            return False
        return bool(
            entry.data.get(CONF_FEATURE_ZONE_CIRCUIT, DEFAULT_FEATURE_ZONE_CIRCUIT)
        )

    async def _load_zone_circuits_once(self) -> None:
        """Read boiler drivers once, after zones exist. Not a poll.

        The option defaults off. Only a classic home is read. One list
        when it is on. Per-room reads run only when the home has more
        than one driver. A failure is logged and not retried until the
        entry is set up again.
        """
        if self._zone_circuits_loaded:
            return
        if not self._metadata_init or not self._zone_circuits_enabled():
            return
        self._zone_circuits_loaded = True
        heating = self._real_heating_zone_ids()
        if not heating:
            return
        try:
            rows = await self.client.list_boiler_drivers()
        except Exception as err:
            _LOGGER.warning("Boiler drivers were not loaded: %s", err)
            return
        self.boiler_drivers = _boiler_driver_labels(rows)
        if len(self.boiler_drivers) < MIN_BOILER_DRIVERS_FOR_SELECT:
            _LOGGER.info(
                "DataManager: %d boiler driver(s). Zone circuit select stays off.",
                len(self.boiler_drivers),
            )
            self.boiler_drivers = {}
            return
        _LOGGER.info(
            "DataManager: %d boiler drivers, reading %d zone assignments",
            len(self.boiler_drivers),
            len(heating),
        )
        pending = self.coordinator.api_manager.pending_keys
        prefix = CommandType.SET_ZONE_CIRCUIT.value
        for zone_id in heating:
            if f"{prefix}_{zone_id}" in pending:
                continue
            try:
                payload = await self.client.read_zone_control(zone_id)
            except Exception as err:
                _LOGGER.warning(
                    "Zone %s boiler assignment was not loaded: %s", zone_id, err
                )
                continue
            self.zone_circuit_cache[zone_id] = _assigned_driver_number(payload)

    def zone_circuit_options(self) -> list[str]:
        """Select options: no driver, then each boiler driver."""
        return [CIRCUIT_UNASSIGNED, *self.boiler_drivers.values()]

    def circuit_number_for_option(self, option: str) -> int | None:
        """Driver number for a select label. The unassigned token is None."""
        folded = option.casefold()
        if folded == CIRCUIT_UNASSIGNED:
            return None
        return next(
            (
                number
                for number, label in self.boiler_drivers.items()
                if label.casefold() == folded
            ),
            None,
        )

    def _label_for_driver(self, circuit: object) -> str:
        if circuit is None or circuit == CIRCUIT_UNASSIGNED:
            return CIRCUIT_UNASSIGNED
        number = _driver_number(circuit)
        if number is None:
            return CIRCUIT_UNASSIGNED
        return self.boiler_drivers.get(number, str(number))

    def zone_circuit_option(self, zone_id: int) -> str | None:
        """Label for the select. Optimistic, then a held write, then cache."""
        opt = self.coordinator.optimistic.get_zone_circuit(zone_id)
        if isinstance(opt, str):
            return opt
        if isinstance(opt, int) and not isinstance(opt, bool):
            return self._label_for_driver(opt)
        queued = self.coordinator.api_manager.queued_command(
            f"{CommandType.SET_ZONE_CIRCUIT.value}_{zone_id}"
        )
        if queued is not None and queued.data and "circuit" in queued.data:
            return self._label_for_driver(queued.data.get("circuit"))
        if zone_id not in self.zone_circuit_cache:
            return None
        return self._label_for_driver(self.zone_circuit_cache[zone_id])

    def remember_zone_circuit(self, zone_id: int, circuit: int | None) -> None:
        """Keep the assignment that was queued or accepted."""
        self.zone_circuit_cache[zone_id] = circuit

    def known_early_start(self, zone_id: int) -> bool | None:
        """Local early start: optimistic, cache, Zone attribute, then the switch."""
        opt = self.coordinator.optimistic.get_early_start(zone_id)
        if opt is not None:
            return bool(opt)
        if zone_id in self.early_start_cache:
            return self.early_start_cache[zone_id]
        zone = self.zones_meta.get(zone_id)
        if zone is not None and "early_start_enabled" in getattr(zone, "__dict__", {}):
            return bool(zone.early_start_enabled)
        return self._early_start_switch_state(zone_id)

    def _early_start_switch_state(self, zone_id: int) -> bool | None:
        """On/off of the Early Start switch. Unknown is not off."""
        from homeassistant.helpers import entity_registry as er

        from ..const import DOMAIN

        if self.coordinator.config_entry is None:
            return None
        unique_id = f"{self.coordinator.config_entry.entry_id}_early_{zone_id}"
        reg = er.async_get(self.coordinator.hass)
        entity_id = reg.async_get_entity_id("switch", DOMAIN, unique_id)
        if entity_id is None:
            return None
        state = self.coordinator.hass.states.get(entity_id)
        if state is None or state.state in {"unknown", "unavailable"}:
            return None
        if state.state == "on":
            return True
        return False if state.state == "off" else None

    def _stamp_early_start(self, zid: int, zone: Any) -> None:
        """Copy a known early start onto a freshly fetched Zone."""
        if (known := self.known_early_start(zid)) is None:
            return
        cast(Any, zone).early_start_enabled = known
        self.early_start_cache[zid] = known

    def _apply_early_start(self, zone_id: int, enabled: bool) -> None:
        """Remember early start and keep it on the live Zone object."""
        self.early_start_cache[zone_id] = enabled
        if zone := self.zones_meta.get(zone_id):
            cast(Any, zone).early_start_enabled = enabled

    def _sync_optimistic_owd(self, zid: int, new_zone: Any) -> None:
        """Sync OWD state from optimistic manager."""
        opt_timeout = self.coordinator.optimistic.get_open_window(zid)
        if (
            opt_timeout is not None
            and hasattr(new_zone, "open_window_detection")
            and new_zone.open_window_detection
        ):
            new_zone.open_window_detection.enabled = opt_timeout > 0
            new_zone.open_window_detection.timeout_in_seconds = opt_timeout

    async def _fetch_capabilities(self, zone_id: int, *, persist: bool = True) -> None:
        """Fetch and cache capabilities for a zone."""
        if not self.provider:
            return

        try:
            caps = await self.provider.async_fetch_capabilities(zone_id)
            if caps:
                self.capabilities_cache[zone_id] = caps
                self._capability_retry_after.pop(zone_id, None)
                if persist:
                    self.coordinator._save_capabilities_cache()
        except Exception as e:
            _LOGGER.warning(
                "Capabilities unavailable for zone %d (%s) — skipping",
                zone_id,
                type(e).__name__,
            )
            self.capabilities_cache[zone_id] = None
            if isinstance(
                e,
                (
                    TadoConnectionError,
                    TadoServerError,
                    TadoCommunicationError,
                    TadoRateLimitError,
                    TimeoutError,
                ),
            ):
                delay = max(_CAPABILITIES_RETRY_DELAY_S, getattr(e, "retry_after", 0))
                self._capability_retry_after[zone_id] = time.monotonic() + delay
            else:
                self._capability_retry_after.pop(zone_id, None)

    async def _refresh_capabilities(self) -> None:
        """GET missing capabilities, or every zone once the configured interval elapsed."""
        full = (
            self._capabilities_invalidated_at > self._last_capabilities_poll
            or self._capabilities_refresh_due()
        )
        if full:
            zone_ids = self._capability_zone_ids()
            for zone_id in zone_ids:
                self.capabilities_cache.pop(zone_id, None)
        else:
            zone_ids = self._capabilities_missing_zone_ids()
        if not zone_ids:
            return
        _LOGGER.info(
            "DataManager: Refreshing capabilities for %d zone(s)", len(zone_ids)
        )
        self._last_capabilities_refresh_count = 0
        for zone_id in zone_ids:
            await self._fetch_capabilities(zone_id, persist=False)
            self._last_capabilities_refresh_count += 1
        if full or self._capabilities_fetched_at <= 0:
            self._capabilities_fetched_at = time.time()
        self.coordinator._save_capabilities_cache()

    def take_capabilities_refresh_count(self) -> int:
        """Return GETs from the last capabilities refresh and clear the counter."""
        count = self._last_capabilities_refresh_count
        self._last_capabilities_refresh_count = 0
        return count

    def take_early_start_refresh_count(self) -> int:
        """Return GETs from the last early-start refresh and clear the counter."""
        count = self._last_early_start_refresh_count
        self._last_early_start_refresh_count = 0
        return count

    async def async_get_capabilities(self, zone_id: int) -> Any:
        """Get capabilities (thread-safe, cached)."""
        # [TADO_X] Capabilities not supported via API
        if self.coordinator.generation == GEN_X:
            return None

        if self._capabilities_need_fetch(zone_id):
            if zone_id not in self._capability_locks:
                self._capability_locks[zone_id] = asyncio.Lock()
            async with self._capability_locks[zone_id]:
                if self._capabilities_need_fetch(zone_id):
                    await self._fetch_capabilities(zone_id)

        return self.capabilities_cache.get(zone_id)

    def _capabilities_need_fetch(self, zone_id: int) -> bool:
        """True when the zone has no capabilities and no retry cooldown runs."""
        if (retry_at := self._capability_retry_after.get(zone_id)) is not None:
            return time.monotonic() >= retry_at
        return zone_id not in self.capabilities_cache

    def export_capabilities_cache(self) -> dict[str, Any]:
        """JSON-safe capabilities for storage (skip dummies and failed lookups)."""
        dumped: dict[str, Any] = {}
        dummy = self.coordinator.dummy_handler
        for zone_id, caps in self.capabilities_cache.items():
            if caps is None:
                continue
            if dummy and dummy.is_dummy_zone(zone_id):
                continue
            if not callable(getattr(caps, "to_dict", None)):
                continue
            dumped[str(zone_id)] = dump_classic_capabilities(caps)
        return {
            "fetched_at": self._capabilities_fetched_at,
            "zones": dumped,
        }

    def restore_capabilities_cache(self, raw: dict[str, Any]) -> int:
        """Load persisted capabilities. Returns how many zones were restored."""
        fetched = raw.get("fetched_at")
        zones = raw.get("zones")
        if isinstance(zones, dict):
            if isinstance(fetched, int | float) and fetched > 0:
                self._capabilities_fetched_at = float(fetched)
            raw = zones
        count = 0
        for key, payload in raw.items():
            if not isinstance(payload, dict):
                continue
            if classic_cache_needs_refresh(payload):
                # Pre swing-capability record: missing swing is ambiguous.
                continue
            try:
                caps = load_classic_capabilities(payload)
            except TypeError, ValueError, KeyError, AttributeError:
                _LOGGER.debug("Skipping stored capabilities for zone %s", key)
                continue
            self.capabilities_cache[int(key)] = caps
            count += 1
        return count

    def invalidate_cache(self, refresh_type: str = "all") -> None:
        """Force specific cache refresh."""
        now = time.monotonic()
        if refresh_type in {"all", "metadata"}:
            self._metadata_init = False
        if refresh_type in {"all", "offsets"}:
            self._offset_invalidated_at = now
        if refresh_type in {"all", "away"}:
            self._away_invalidated_at = now
        if refresh_type in {"all", "early_start"}:
            self._early_start_invalidated_at = now
        if refresh_type in {"all", "timetable"}:
            self._timetable_invalidated_at = now
        if refresh_type in {"all", "schedule"}:
            self._schedule_invalidated_at = now
        if refresh_type in {"all", "capabilities"}:
            self._capabilities_invalidated_at = now
        if refresh_type in {"all", "presence"}:
            self._presence_invalidated_at = now
            self._presence_init = False
        if refresh_type in {"all", "zone"}:
            self._zones_invalidated_at = now
            self._zones_init = False

    def _is_entity_disabled(self, platform: str, unique_id: str) -> bool:
        """Check if an entity is disabled."""
        from .entity_registry_utils import is_entity_disabled

        return is_entity_disabled(self.coordinator.hass, platform, unique_id)

    async def _fetch_offsets(self) -> None:
        """Fetch temperature offsets (V3 only)."""
        if not self.provider or self.coordinator.generation == GEN_X:
            return

        entry_id = (
            self.coordinator.config_entry.entry_id
            if self.coordinator.config_entry
            else ""
        )
        active = [
            d
            for d in self.devices_meta.values()
            if CAPABILITY_INSIDE_TEMP in (d.characteristics.capabilities or [])
            and not self._is_entity_disabled(
                "number", f"{entry_id}_temperature_offset_{d.serial_no}"
            )
        ]
        if not active:
            return

        _LOGGER.info("DataManager: Fetching offsets for %d devices", len(active))

        for d in active:
            await self._fetch_offset_for(d.serial_no)

    async def _fetch_offset_for(self, serial: str) -> None:
        """Fetch temperature offset for a single device (V3 only)."""
        if not self.provider or self.coordinator.generation == GEN_X:
            return

        opt_val = self.coordinator.optimistic.get_offset(serial)
        if opt_val is not None:
            from tadoasync.models import TemperatureOffset

            self.offsets_cache[serial] = TemperatureOffset(
                celsius=float(opt_val), fahrenheit=0.0
            )
            _LOGGER.debug("Synced offset from optimistic for %s", serial)
            return

        from .tadov3.mapper import TadoV3Mapper

        mapper = cast(TadoV3Mapper, self.provider)
        try:
            off = await mapper.async_fetch_device_offset(serial)
            self.offsets_cache[serial] = off
        except TadoConnectionError as e:
            _LOGGER.warning("Offset fail for %s: %s", serial, e)
        except ValueError as e:
            _LOGGER.warning("Offset parse fail for %s: %s", serial, e)

    async def _fetch_away_config(self) -> None:
        """Fetch away configuration (V3 only)."""
        if not self.provider or self.coordinator.generation == GEN_X:
            return

        from ..const import ZONE_TYPE_HEATING
        from .zone_utils import get_zone_type

        entry_id = (
            self.coordinator.config_entry.entry_id
            if self.coordinator.config_entry
            else ""
        )
        active = [
            z
            for z in self.zones_meta.values()
            if get_zone_type(z, "") == ZONE_TYPE_HEATING
            and not self._is_entity_disabled(
                "number", f"{entry_id}_away_temperature_{z.id}"
            )
        ]
        if not active:
            return

        _LOGGER.info("DataManager: Fetching away config for %d zones", len(active))

        for z in active:
            await self._fetch_away_config_for(z.id)

    async def _fetch_timetables(self) -> None:
        """Fetch active timetable types for every compatible zone."""
        from .timetable import compatible_zone_ids

        zone_ids = compatible_zone_ids(self.coordinator)
        if not zone_ids:
            return

        _LOGGER.info(
            "DataManager: Fetching timetables for %d zone(s)",
            len(zone_ids),
        )
        await self.coordinator._execute_timetable_refreshes(zone_ids, notify=False)

    async def _fetch_zone_plans(self) -> None:
        """Fetch weekly heating plans for every capable zone."""
        from .schedule import schedule_capable_zone_ids

        zone_ids = schedule_capable_zone_ids(self.coordinator)
        if not zone_ids:
            return

        _LOGGER.info(
            "DataManager: Fetching weekly plans for %d zone(s)",
            len(zone_ids),
        )
        await self.coordinator._execute_zone_plan_refreshes(zone_ids, notify=False)

    async def _fetch_away_config_for(self, zone_id: int) -> None:
        """Fetch away configuration for a single zone (V3 only)."""
        if not self.provider or self.coordinator.generation == GEN_X:
            return

        # Don't overwrite cache while a SET_AWAY_TEMP command is pending —
        # the API GET may race with the pending POST and return a stale value.

        if f"set_away_temp_{zone_id}" in self.coordinator.api_manager.pending_keys:
            return

        opt_val = self.coordinator.optimistic.get_away_temp(zone_id)
        if opt_val is not None:
            self.away_cache[zone_id] = float(opt_val)
            return

        try:
            val = await self.provider.async_fetch_away_config(zone_id)
            if val is not None:
                self.away_cache[zone_id] = val
        except Exception as e:
            _LOGGER.warning("Away config fail for zone %d: %s", zone_id, e)

    async def _fetch_early_start(self) -> None:
        """Fetch early start only where the switch state is unknown."""
        self._last_early_start_refresh_count = 0
        if not self.provider or self.coordinator.generation == GEN_X:
            self._early_start_init = True
            return

        zone_ids = self._early_start_zone_ids()
        if not zone_ids:
            self._early_start_init = True
            return

        force = self._early_start_invalidated_at > self._last_early_start_poll
        if pending := [
            zone_id
            for zone_id in zone_ids
            if force or self.known_early_start(zone_id) is None
        ]:
            _LOGGER.info("DataManager: Fetching early start for %d zones", len(pending))
        for zone_id in zone_ids:
            await self._fetch_early_start_for(zone_id, force=force)
        self._early_start_init = True

    async def _fetch_early_start_for(
        self, zone_id: int, *, force: bool = False
    ) -> None:
        """Fetch early start for one zone when no local state is known."""
        if not self.provider or self.coordinator.generation == GEN_X:
            return
        if f"early_start_{zone_id}" in self.coordinator.api_manager.pending_keys:
            return

        if not force and (known := self.known_early_start(zone_id)) is not None:
            self._apply_early_start(zone_id, known)
            return

        opt_val = self.coordinator.optimistic.get_early_start(zone_id)
        if opt_val is not None:
            self._apply_early_start(zone_id, bool(opt_val))
            return

        try:
            val = await self.provider.async_fetch_early_start(zone_id)
        except Exception as e:
            _LOGGER.warning("Early start fail for zone %d: %s", zone_id, e)
            return
        self._last_early_start_refresh_count += 1
        if val is not None:
            self._apply_early_start(zone_id, val)

    async def async_targeted_fetch(self, refresh_type: str, entity_id: str) -> bool:
        """Fetch data for a specific entity without a full coordinator refresh.

        Returns True if the fetch was targeted (no full refresh needed),
        False if it fell back to cache invalidation (caller must trigger async_refresh).
        """
        if refresh_type == "offsets":
            if serial := self.coordinator.entity_resolver.get_serial_from_entity(
                entity_id
            ):
                await self._fetch_offset_for(serial)
                return True
            _LOGGER.warning(
                "Targeted offset fetch: could not resolve serial for %s, falling back",
                entity_id,
            )
            self.invalidate_cache("offsets")
            return False

        if refresh_type == "away":
            zone_id = self.coordinator.get_zone_id_from_entity(entity_id)
            if zone_id is not None:
                await self._fetch_away_config_for(zone_id)
                return True
            _LOGGER.warning(
                "Targeted away fetch: could not resolve zone for %s, falling back",
                entity_id,
            )
            self.invalidate_cache("away")
            return False

        if refresh_type == "capabilities":
            zone_id = self.coordinator.get_zone_id_from_entity(entity_id)
            if zone_id is not None:
                self.capabilities_cache.pop(zone_id, None)
                await self.async_get_capabilities(zone_id)
                return True
            _LOGGER.warning(
                "Targeted capabilities fetch: could not resolve zone for %s, falling back",
                entity_id,
            )
            self.capabilities_cache.clear()
            return False

        if refresh_type == "timetable":
            zone_id = self.coordinator.get_zone_id_from_entity(entity_id)
            if zone_id is not None:
                await self.coordinator._execute_timetable_refresh(zone_id)
                return True
            _LOGGER.warning(
                "Targeted timetable fetch: could not resolve zone for %s, falling back",
                entity_id,
            )
            self.invalidate_cache("timetable")
            return False

        if refresh_type == "schedule":
            zone_id = self.coordinator.get_zone_id_from_entity(entity_id)
            if zone_id is not None:
                await self.coordinator._fetch_zone_plan(zone_id)
                self.coordinator.async_update_listeners()
                return True
            _LOGGER.warning(
                "Targeted schedule fetch: could not resolve zone for %s, falling back",
                entity_id,
            )
            self.invalidate_cache("schedule")
            return False

        # Bulk-only types (zone, metadata, presence, all): invalidate and signal full refresh
        self.invalidate_cache(refresh_type)
        return False
