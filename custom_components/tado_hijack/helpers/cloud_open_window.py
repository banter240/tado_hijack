"""Auto-clear timeout and backoff tracker for cloud open-window detections."""

from __future__ import annotations

import time
from collections.abc import Callable
from math import isfinite
from typing import TYPE_CHECKING, Any

from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store

from ..const import (
    CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
    DEFAULT_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
    DOMAIN,
    GEN_CLASSIC,
    MAX_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
    MIN_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
)
from .logging_utils import get_redacted_logger

if TYPE_CHECKING:
    from ..coordinator import TadoDataUpdateCoordinator

_LOGGER = get_redacted_logger(__name__)


def _clamp_timeout_minutes(value: float) -> int:
    """Round and clamp a timeout value to [MIN, MAX] minutes."""
    return max(
        MIN_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
        min(MAX_CLOUD_OPEN_WINDOW_TIMEOUT_MIN, round(value)),
    )


class CloudOpenWindowTracker:
    """Track detection-only Classic holds and suppress lingering cloud flags."""

    def __init__(
        self,
        coordinator: TadoDataUpdateCoordinator,
        *,
        clock: Callable[[], float] | None = None,
        scheduler: Callable[[float, Callable[[object], None]], Callable[[], None]]
        | None = None,
    ) -> None:
        """Initialize the tracker with optional clock/scheduler overrides."""
        self._coordinator = coordinator
        # Use an epoch timestamp for persistence, with monotonic elapsed time
        # within this session so system clock adjustments cannot move a deadline.
        epoch_offset = time.time() - time.monotonic()
        self._clock = clock or (lambda: epoch_offset + time.monotonic())
        self._scheduler = scheduler or self._default_scheduler
        self._timers: dict[int, Callable[[], None]] = {}
        self._timer_tokens: dict[int, object] = {}
        # Missing = armed; a start time = holding; None = waiting for cloud reset.
        self._episodes: dict[int, float | None] = {}
        self._last_raw_detected: dict[int, bool] = {}
        self._store: Store[dict[str, float | None]] | None = None
        self._changed = False
        self._stopped = False

    def _default_scheduler(
        self, delay_s: float, callback_fn: Callable[[object], None]
    ) -> Callable[[], None]:
        return async_call_later(self._coordinator.hass, delay_s, callback_fn)

    def timeout_minutes(self) -> int:
        """Configured auto-clear timeout in minutes (0 disables backoff)."""
        raw = self._coordinator.config_entry.data.get(
            CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
            DEFAULT_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
        )
        if raw is None or isinstance(raw, bool):
            return DEFAULT_CLOUD_OPEN_WINDOW_TIMEOUT_MIN
        try:
            minutes = float(raw)
        except TypeError, ValueError, OverflowError:
            return DEFAULT_CLOUD_OPEN_WINDOW_TIMEOUT_MIN
        if not isfinite(minutes):
            return DEFAULT_CLOUD_OPEN_WINDOW_TIMEOUT_MIN
        return _clamp_timeout_minutes(minutes)

    async def async_set_timeout_minutes(self, minutes: float) -> None:
        """Persist auto-clear timeout (0 = disabled) and reconcile active holds."""
        if not isfinite(minutes):
            raise ServiceValidationError("Cloud open-window timeout must be finite")
        stored = _clamp_timeout_minutes(minutes)
        previous = self.timeout_minutes()
        if previous == stored:
            return
        entry = self._coordinator.config_entry
        self._coordinator.hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN: stored},
        )
        if previous == 0 and stored > 0:
            # Start a hold for any detection currently mirrored as ON so
            # enabling the timer does not create a spurious OFF/ON transition.
            if data := self._coordinator.data:
                self.note_zone_poll(data.zone_states)
        else:
            self._reconcile_timeout(stored)
        self._coordinator.async_update_listeners()

    async def async_restore(self) -> None:
        """Load Classic episodes before the first cloud poll."""
        if self._coordinator.generation != GEN_CLASSIC:
            return
        entry_id = self._coordinator.config_entry.entry_id
        self._store = Store(
            self._coordinator.hass,
            1,
            f"{DOMAIN}_{entry_id}_cloud_open_window",
            serialize_in_event_loop=True,
        )
        data = await self._store.async_load()
        if not isinstance(data, dict):
            return
        now = self._clock()
        for key, started_at in data.items():
            try:
                zone_id = int(key)
            except TypeError, ValueError:
                continue
            if started_at is None:
                self._episodes[zone_id] = None
            elif (
                type(started_at) in (int, float)
                and 0 < started_at
                and isfinite(started_at)
            ):
                self._episodes[zone_id] = min(started_at, now)
        self._reconcile_timeout(self.timeout_minutes())

    async def async_flush(self) -> None:
        """Finish saving changes before an integration reload."""
        if self._store is not None and self._changed:
            try:
                await self._store.async_save(self._snapshot())
            except Exception as err:
                _LOGGER.warning("Failed to persist cloud open-window state: %s", err)
                return
            self._changed = False

    def note_zone_poll(self, zone_states: dict[str, Any]) -> None:
        """Update Classic episodes only from fresh zone state observations."""
        if self._stopped or self._coordinator.generation != GEN_CLASSIC:
            return
        timeout_min = self.timeout_minutes()
        if timeout_min <= 0:
            return
        before = self._episodes.copy()
        now = self._clock()

        for zone_key, state in zone_states.items():
            try:
                zone_id = int(zone_key)
            except TypeError, ValueError:
                continue
            if state is None:
                continue

            raw_detected = bool(getattr(state, "open_window_detected", False))
            has_open_window_attr = getattr(state, "open_window_attr", None) is not None

            self._last_raw_detected[zone_id] = raw_detected
            if has_open_window_attr:
                # Active cloud Open Window session manages its own timer.
                # Suppress a lingering openWindowDetected from the same episode.
                self._cancel_timer(zone_id)
                if raw_detected:
                    self._episodes[zone_id] = None
                else:
                    self._episodes.pop(zone_id, None)
                continue

            if not raw_detected:
                if self._episodes.get(zone_id) is None:
                    self._episodes.pop(zone_id, None)
                continue

            if zone_id in self._episodes:
                continue

            self._episodes[zone_id] = now
            self._arm_timer(zone_id, timeout_min * 60)
            _LOGGER.debug(
                "Cloud open window hold started for zone %s (%d min)",
                zone_id,
                timeout_min,
            )

        if self._episodes != before:
            self._schedule_save()

    def is_open(self, zone_id: int, state: Any | None) -> bool:
        """Return whether cloud_open_window should report ON for this zone."""
        if state is None:
            return False
        if getattr(state, "open_window_attr", None) is not None:
            return True
        if self._coordinator.generation != GEN_CLASSIC or self.timeout_minutes() == 0:
            return bool(getattr(state, "open_window_detected", False))
        return not self._stopped and self._episodes.get(zone_id) is not None

    def shutdown(self) -> None:
        """Cancel timers and retain the last snapshot for persistence."""
        self._stopped = True
        for zone_id in list(self._timers):
            self._cancel_timer(zone_id)

    def _reconcile_timeout(self, timeout_min: int) -> None:
        before = self._episodes.copy()
        if timeout_min <= 0:
            for zone_id in list(self._timers):
                self._cancel_timer(zone_id)
            self._episodes.clear()
            self._last_raw_detected.clear()
        else:
            now = self._clock()
            for zone_id, started_at in before.items():
                if started_at is None:
                    continue
                remaining = timeout_min * 60 - (now - started_at)
                if remaining <= 0:
                    self._expire_zone(zone_id)
                else:
                    self._arm_timer(zone_id, remaining)
        if self._episodes != before:
            self._schedule_save()

    def _snapshot(self) -> dict[str, float | None]:
        return {str(zone_id): value for zone_id, value in self._episodes.items()}

    def _schedule_save(self) -> None:
        if self._store is not None:
            self._changed = True
            self._store.async_delay_save(self._snapshot)

    def _cancel_timer(self, zone_id: int) -> None:
        self._timer_tokens.pop(zone_id, None)
        if unsub := self._timers.pop(zone_id, None):
            unsub()

    def _arm_timer(self, zone_id: int, delay_s: float) -> None:
        self._cancel_timer(zone_id)
        token = object()
        self._timer_tokens[zone_id] = token

        @callback
        def _fired(_now: object) -> None:
            if self._timer_tokens.get(zone_id) is not token:
                return
            self._timer_tokens.pop(zone_id, None)
            self._timers.pop(zone_id, None)
            if not self._stopped and self._episodes.get(zone_id) is not None:
                self._expire_zone(zone_id)
                self._schedule_save()
                self._coordinator.async_update_listeners()

        self._timers[zone_id] = self._scheduler(delay_s, _fired)

    def _expire_zone(self, zone_id: int) -> None:
        self._cancel_timer(zone_id)
        # With no fresh observation after a restart, treat an expired episode
        # as handled until a poll explicitly tells us the cloud flag is false.
        if self._last_raw_detected.get(zone_id, True):
            self._episodes[zone_id] = None
        else:
            self._episodes.pop(zone_id, None)
        _LOGGER.debug(
            "Cloud open window hold expired for zone %s (suppressed=%s)",
            zone_id,
            zone_id in self._episodes,
        )
