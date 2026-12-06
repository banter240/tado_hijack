"""Classic-only hold for cloud open-window detections (#230).

Without Auto-Assist, Classic reports openWindowDetected=true with no
openWindow session attached. The flag lingers until the next cloud
observation flips it, so binary_sensor.cloud_open_window stays on
indefinitely. This tracker mirrors that flag only for a configured
number of minutes and then clears locally, suppressing the stale cloud
flag until a fresh poll reports false. Tado X is untouched: its
detections always carry an openWindow session.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.event import async_call_later

from ..const import (
    CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
    DEFAULT_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
    GEN_CLASSIC,
    MAX_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
    MIN_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
)
from .logging_utils import get_redacted_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from ..coordinator import TadoDataUpdateCoordinator

_LOGGER = get_redacted_logger(__name__)

_STORAGE_KEY = "cloud_open_window_episodes"
# A hold is armed (missing), running (start time), or suppressed (None)
# while waiting for the cloud flag to flip back to false.


def _clamp_minutes(value: float) -> int:
    return max(
        MIN_CLOUD_OPEN_WINDOW_TIMEOUT_MIN,
        min(MAX_CLOUD_OPEN_WINDOW_TIMEOUT_MIN, round(value)),
    )


class CloudOpenWindowTracker:
    """Hold detection-only flags, then clear and suppress them locally."""

    def __init__(
        self,
        coordinator: TadoDataUpdateCoordinator,
        *,
        clock: Callable[[], float] | None = None,
        scheduler: Callable[[float, Callable[[object], None]], Callable[[], None]]
        | None = None,
    ) -> None:
        self._coordinator = coordinator
        # Session time for deadlines; wall time for persisted start stamps.
        self._clock = clock or time.monotonic
        self._wall_offset = time.time() - time.monotonic()
        self._scheduler = scheduler or self._default_scheduler
        self._timers: dict[int, Callable[[], None]] = {}
        self._holds: dict[int, float | None] = {}
        self._raw_detected: dict[int, bool] = {}
        self._stopped = False

    def _default_scheduler(
        self, delay_s: float, fired: Callable[[object], None]
    ) -> Callable[[], None]:
        return async_call_later(self._coordinator.hass, delay_s, fired)

    @property
    def _classic(self) -> bool:
        generation = str(self._coordinator.generation)
        return generation == GEN_CLASSIC

    def timeout_minutes(self) -> int:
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
        return _clamp_minutes(minutes)

    async def async_set_timeout_minutes(self, minutes: float) -> None:
        try:
            stored = _clamp_minutes(minutes)
        except (TypeError, ValueError, OverflowError) as err:
            raise ServiceValidationError(
                "Cloud open-window timeout must be numeric"
            ) from err
        previous = self.timeout_minutes()
        if previous == stored:
            return
        self._store_timeout(stored)
        if previous == 0 and stored > 0 and (data := self._coordinator.data):
            self.note_zone_poll(data.zone_states)
        else:
            self._reconcile(stored)
        self._coordinator.async_update_listeners()

    def _store_timeout(self, minutes: int) -> None:
        entry = self._coordinator.config_entry
        self._coordinator.hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN: minutes},
        )

    async def async_restore(self) -> None:
        """Reload held episodes before the first poll after a restart."""
        if not self._classic:
            return
        raw = await self._coordinator.storage.async_get(_STORAGE_KEY, {})
        if not isinstance(raw, dict):
            return
        now_wall = self._wall_offset + self._clock()
        for key, started_at in raw.items():
            try:
                zone_id = int(key)
            except TypeError, ValueError:
                continue
            if started_at is None:
                self._holds[zone_id] = None
            elif isinstance(started_at, (int, float)) and 0 < started_at:
                # Clock skew guard: never start in the future.
                self._holds[zone_id] = min(started_at, now_wall)
        self._reconcile(self.timeout_minutes())

    def note_zone_poll(self, zone_states: dict[str, Any]) -> None:
        """Update holds from a fresh zone-state observation."""
        if self._stopped or not self._classic:
            return
        timeout_min = self.timeout_minutes()
        if timeout_min <= 0:
            return
        before = dict(self._holds)
        for zone_key, state in zone_states.items():
            try:
                zone_id = int(zone_key)
            except TypeError, ValueError:
                continue
            if state is None:
                continue
            detected = bool(getattr(state, "open_window_detected", False))
            self._raw_detected[zone_id] = detected
            if getattr(state, "open_window_attr", None) is not None:
                # A real cloud session drives the sensor on its own.
                self._cancel_timer(zone_id)
                self._holds.pop(zone_id, None)
                continue
            if not detected:
                if zone_id in self._holds and self._holds[zone_id] is None:
                    self._holds.pop(zone_id, None)
                continue
            if zone_id not in self._holds:
                self._start_hold(zone_id, timeout_min)
        if self._holds != before:
            self._persist()

    def is_open(self, zone_id: int, state: Any) -> bool:
        """Sensor value for one zone."""
        if state is None:
            return False
        if getattr(state, "open_window_attr", None) is not None:
            return True
        if not self._classic or self.timeout_minutes() == 0:
            return bool(getattr(state, "open_window_detected", False))
        return not self._stopped and self._holds.get(zone_id) is not None

    def _start_hold(self, zone_id: int, timeout_min: int) -> None:
        started = self._wall_offset + self._clock()
        self._holds[zone_id] = started
        self._arm_timer(zone_id, timeout_min * 60)
        _LOGGER.debug(
            "Cloud open window hold started for zone %s (%d min)",
            zone_id,
            timeout_min,
        )

    def _reconcile(self, timeout_min: int) -> None:
        """Apply a timeout change to running holds."""
        before = dict(self._holds)
        if timeout_min <= 0:
            for zone_id in list(self._timers):
                self._cancel_timer(zone_id)
            self._holds.clear()
            self._raw_detected.clear()
        else:
            now_wall = self._wall_offset + self._clock()
            for zone_id in list(self._holds):
                started = self._holds[zone_id]
                if started is None:
                    continue
                remaining = timeout_min * 60 - (now_wall - started)
                if remaining <= 0:
                    self._expire(zone_id)
                else:
                    self._arm_timer(zone_id, remaining)
        if self._holds != before:
            self._persist()

    def _expire(self, zone_id: int) -> None:
        self._cancel_timer(zone_id)
        if self._raw_detected.get(zone_id, True):
            self._holds[zone_id] = None
        else:
            self._holds.pop(zone_id, None)
        _LOGGER.debug("Cloud open window hold expired for zone %s", zone_id)

    def _persist(self) -> None:
        snapshot = {str(zone_id): started for zone_id, started in self._holds.items()}
        self._coordinator.hass.async_create_task(
            self._coordinator.storage.async_update(_STORAGE_KEY, snapshot)
        )

    def _cancel_timer(self, zone_id: int) -> None:
        if unsub := self._timers.pop(zone_id, None):
            unsub()

    def _arm_timer(self, zone_id: int, delay_s: float) -> None:
        self._cancel_timer(zone_id)

        @callback
        def _fired(_now: object) -> None:
            self._timers.pop(zone_id, None)
            if self._stopped or self._holds.get(zone_id) is None:
                return
            self._expire(zone_id)
            self._persist()
            self._coordinator.async_update_listeners()

        self._timers[zone_id] = self._scheduler(delay_s, _fired)

    def shutdown(self) -> None:
        """Cancel timers; persisted holds survive the restart."""
        self._stopped = True
        for zone_id in list(self._timers):
            self._cancel_timer(zone_id)
