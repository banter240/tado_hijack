"""Observe Classic AC power from a local Home Assistant power meter.

Readings settle for a few seconds on one side of a hysteresis band before they
update the climate's physical on/off state. An accepted Tado overlay is only
confirmed by a meter report newer than the API acceptance. No power command
is ever derived from the meter.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from math import isfinite
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import ATTR_DEVICE_CLASS, ATTR_UNIT_OF_MEASUREMENT, UnitOfPower
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_state_report_event,
)
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import PowerConverter

from ..const import POWER_OFF, POWER_ON, ZONE_TYPE_AIR_CONDITIONING
from ..models import CommandType
from .overlay_power import resolve_overlay_power

if TYPE_CHECKING:
    from ..coordinator import TadoDataUpdateCoordinator

CONFIG_KEY = "ac_power_feedback"
NO_SENSOR = "none"
STABLE_SECONDS = 5.0
MIN_TIMEOUT_S = 15.0
MAX_TIMEOUT_S = 600.0
MAX_POWER_WATTS = 10000.0

_STATUS_PENDING = "pending"
_STATUS_CONFIRMED = "confirmed"
_STATUS_UNCONFIRMED = "unconfirmed"
_STATUS_API_ERROR = "api_error"


@dataclass(frozen=True)
class AcPowerSettings:
    """Per-zone sensor, hysteresis thresholds and confirmation timeout."""

    sensor: str = NO_SENSOR
    off_watts: float = 8.0
    on_watts: float = 18.0
    timeout: float = 120.0


@dataclass
class _Attempt:
    target: bool
    ac_mode: str | None
    accepted_at: datetime | None = None


def _power_request(data: dict[str, Any] | None) -> tuple[bool, str | None] | None:
    setting = (data or {}).get("setting")
    if (
        not isinstance(setting, dict)
        or setting.get("type") != ZONE_TYPE_AIR_CONDITIONING
    ):
        return None
    if setting.get("power") not in (POWER_ON, POWER_OFF):
        return None
    _, power = resolve_overlay_power(setting)
    mode = setting.get("mode")
    return power == POWER_ON, mode if isinstance(mode, str) else None


def _watts(state: State | None) -> float | None:
    if state is None:
        return None
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    if unit not in PowerConverter.VALID_UNITS:
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    if not isfinite(value) or value < 0:
        return None
    return PowerConverter.convert(value, unit, UnitOfPower.WATT)


def _has_power_unit(state: State) -> bool:
    return state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) in PowerConverter.VALID_UNITS


def power_sensor_options(hass: HomeAssistant) -> set[str]:
    """Power-class sensors that report in a unit conversion understands."""
    return {
        state.entity_id
        for state in hass.states.async_all("sensor")
        if state.attributes.get(ATTR_DEVICE_CLASS) == SensorDeviceClass.POWER
        and _has_power_unit(state)
    }


def _as_power(value: bool | None) -> str | None:
    if value is None:
        return None
    return "on" if value else "off"


class _ZoneFeedback:
    """Track settled meter readings and the latest outgoing power attempt."""

    def __init__(
        self,
        hass: HomeAssistant,
        settings: AcPowerSettings,
        notify: Callable[[], None],
    ) -> None:
        self._hass = hass
        self._settings = settings
        self._notify = notify
        self._attempt: _Attempt | None = None
        self._cancel_timeout: Callable[[], None] | None = None
        self._cancel_candidate: Callable[[], None] | None = None
        self._candidate: bool | None = None
        self._unsubscribers: list[Callable[[], None]] = []
        self.target: bool | None = None
        self.status: str | None = None
        self.observed: bool | None = None
        self._subscribe()
        self._observe()

    def _subscribe(self) -> None:
        sensor = self._settings.sensor
        self._unsubscribers = [
            async_track_state_change_event(self._hass, sensor, self._sample),
            async_track_state_report_event(self._hass, sensor, self._sample),
        ]

    def _unsubscribe(self) -> None:
        for unsubscribe in self._unsubscribers:
            unsubscribe()
        self._unsubscribers = []

    def _classify(self, watts: float | None) -> bool | None:
        if watts is None:
            return None
        if watts <= self._settings.off_watts:
            return False
        return True if watts >= self._settings.on_watts else None

    def _observe(self) -> None:
        """Classify the current reading as a candidate that must hold stable."""
        state = self._hass.states.get(self._settings.sensor)
        watts = _watts(state)
        power = self._classify(watts)
        if watts is None:
            self._clear_candidate()
            if self.observed is not None:
                self.observed = None
                self._notify()
        elif power is None or power is self.observed:
            self._clear_candidate()
            self._confirm_from(state)
        elif power is not self._candidate:
            self._clear_candidate()
            self._candidate = power
            self._cancel_candidate = async_call_later(
                self._hass, STABLE_SECONDS, self._settle
            )

    @callback
    def _sample(self, _event: Any) -> None:
        self._observe()

    @callback
    def _settle(self, _now: datetime) -> None:
        state = self._hass.states.get(self._settings.sensor)
        power = self._candidate
        self._candidate = None
        self._cancel_candidate = None
        if power is not None and self._classify(_watts(state)) is power:
            self.observed = power
            if not self._confirm_from(state):
                self._notify()

    def _clear_candidate(self) -> None:
        if self._cancel_candidate is not None:
            self._cancel_candidate()
            self._cancel_candidate = None
        self._candidate = None

    def needs_confirmation(self, target: bool) -> bool:
        """Check whether a write changes measured or in-flight power."""
        return self.observed is not target or (
            self._attempt is not None and self._attempt.target is not target
        )

    def pending_request(self) -> tuple[bool, str | None] | None:
        """Return the direction and mode of a dispatched write."""
        if self._attempt is None:
            return None
        return self._attempt.target, self._attempt.ac_mode

    def begin(self, target: bool, ac_mode: str | None) -> _Attempt | None:
        """Start a power attempt unless the meter already shows that direction."""
        if not self.needs_confirmation(target):
            return None
        self._clear_attempt()
        self._attempt = attempt = _Attempt(target, ac_mode)
        self.target = target
        self.status = _STATUS_PENDING
        self._notify()
        return attempt

    def finish(self, attempt: _Attempt, *, accepted: bool) -> None:
        if self._attempt is not attempt:
            return
        if not accepted:
            self._complete(_STATUS_API_ERROR)
            return
        attempt.accepted_at = dt_util.utcnow()
        if not self._confirm_from(self._hass.states.get(self._settings.sensor)):
            self._cancel_timeout = async_call_later(
                self._hass, self._settings.timeout, self._expire
            )

    def _confirm_from(self, state: State | None) -> bool:
        attempt = self._attempt
        if (
            attempt is None
            or attempt.accepted_at is None
            or state is None
            or state.last_reported <= attempt.accepted_at
            or self.observed is not attempt.target
            or self._classify(_watts(state)) is not attempt.target
        ):
            return False
        self._complete(_STATUS_CONFIRMED)
        return True

    @callback
    def _expire(self, _now: datetime) -> None:
        self._cancel_timeout = None
        self._complete(_STATUS_UNCONFIRMED)

    def _complete(self, status: str) -> None:
        self._clear_attempt()
        self.status = status
        self._notify()

    def _clear_attempt(self) -> None:
        if self._cancel_timeout is not None:
            self._cancel_timeout()
            self._cancel_timeout = None
        self._attempt = None

    def reconfigure(self, settings: AcPowerSettings) -> None:
        """Apply new settings while an in-flight attempt keeps its confirmation."""
        if settings.sensor != self._settings.sensor:
            self._unsubscribe()
            self._settings = settings
            self._subscribe()
        else:
            self._settings = settings
        self._clear_candidate()
        self.observed = None
        self._observe()

    def close(self) -> None:
        self._clear_candidate()
        self._clear_attempt()
        self._unsubscribe()


def _settings_from(raw: Any) -> AcPowerSettings:
    """Build settings from stored data, ignoring unknown or invalid entries."""
    if not isinstance(raw, dict):
        return AcPowerSettings()
    defaults = AcPowerSettings()

    def _text(key: str, default: str) -> str:
        value = raw.get(key)
        return value if isinstance(value, str) and value else default

    def _number(key: str, default: float) -> float:
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, int | float):
            return default
        return float(value)

    return AcPowerSettings(
        sensor=_text("sensor", defaults.sensor),
        off_watts=max(0.0, _number("off_watts", defaults.off_watts)),
        on_watts=max(0.0, _number("on_watts", defaults.on_watts)),
        timeout=max(
            MIN_TIMEOUT_S, min(MAX_TIMEOUT_S, _number("timeout", defaults.timeout))
        ),
    )


class AcPowerFeedback:
    """Manage opt-in Classic AC feedback without dispatching any commands."""

    def __init__(self, coordinator: TadoDataUpdateCoordinator) -> None:
        self._coordinator = coordinator
        self._hass = coordinator.hass
        self._zones: dict[int, _ZoneFeedback] = {}

    def start(self) -> None:
        """Subscribe sensors already configured for this home."""
        for key in self._stored():
            try:
                zone_id = int(key)
            except TypeError, ValueError:
                continue
            self._watch(zone_id, self.settings(zone_id))

    def shutdown(self) -> None:
        """Remove all listeners and pending confirmations."""
        for zone in self._zones.values():
            zone.close()
        self._zones.clear()

    def _stored(self) -> dict[str, Any]:
        zones = self._coordinator.config_entry.data.get(CONFIG_KEY, {})
        return zones if isinstance(zones, dict) else {}

    def settings(self, zone_id: int) -> AcPowerSettings:
        """Read the saved options or their defaults."""
        return _settings_from(self._stored().get(str(zone_id)))

    def sensor_options(self, zone_id: int) -> list[str]:
        """Offer usable power sensors, keeping an already selected one visible."""
        sensors = power_sensor_options(self._hass)
        current = self.settings(zone_id).sensor
        if current != NO_SENSOR:
            sensors.add(current)
        return [NO_SENSOR, *sorted(sensors - {NO_SENSOR})]

    async def async_configure(self, zone_id: int, **changes: Any) -> None:
        """Validate and persist feedback settings for a single zone."""
        settings = replace(self.settings(zone_id), **changes)
        if not 0 <= settings.off_watts <= MAX_POWER_WATTS:
            raise ServiceValidationError("AC standby threshold is out of range")
        if not 0 < settings.on_watts <= MAX_POWER_WATTS:
            raise ServiceValidationError("AC running threshold is out of range")
        if settings.off_watts >= settings.on_watts:
            raise ServiceValidationError(
                "AC standby threshold must be below the running threshold"
            )
        if not MIN_TIMEOUT_S <= settings.timeout <= MAX_TIMEOUT_S:
            raise ServiceValidationError(
                "AC power confirmation timeout is out of range"
            )
        if "sensor" in changes and settings.sensor not in self.sensor_options(zone_id):
            raise ServiceValidationError("Select a Home Assistant power sensor")
        entry = self._coordinator.config_entry
        zones = {**self._stored(), str(zone_id): asdict(settings)}
        self._hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONFIG_KEY: zones}
        )
        self._watch(zone_id, settings)
        self._coordinator.async_update_listeners()

    def _watch(self, zone_id: int, settings: AcPowerSettings) -> None:
        existing = self._zones.get(zone_id)
        if settings.sensor == NO_SENSOR:
            if existing is not None:
                existing.close()
                self._zones.pop(zone_id, None)
            return
        if existing is not None:
            existing.reconfigure(settings)
            return
        self._zones[zone_id] = _ZoneFeedback(
            self._hass, settings, self._coordinator.async_update_listeners
        )

    def observed(self, zone_id: int) -> bool | None:
        """Return the metered power state, or None when it is unknown."""
        zone = self._zones.get(zone_id)
        return zone.observed if zone else None

    def monitors(self, zone_id: int) -> bool:
        """Return whether the zone has an external power source."""
        return zone_id in self._zones

    def pending_request(self, zone_id: int) -> tuple[bool, str | None] | None:
        """Prefer the latest queued power intent over an older meter check."""
        if not (zone := self._zones.get(zone_id)):
            return None
        command = self._coordinator.api_manager.pending_command(f"zone_{zone_id}")
        if (
            command is not None
            and command.cmd_type == CommandType.SET_OVERLAY
            and (request := _power_request(command.data)) is not None
            and zone.needs_confirmation(request[0])
        ):
            return request
        return zone.pending_request()

    def attributes(self, zone_id: int) -> dict[str, str | None]:
        """Expose measured power and confirmation for opted-in zones."""
        if not (zone := self._zones.get(zone_id)):
            return {}
        pending = self.pending_request(zone_id)
        return {
            "observed_power": _as_power(zone.observed),
            "power_command_target": _as_power(pending[0] if pending else zone.target),
            "power_command_confirmation": _STATUS_PENDING if pending else zone.status,
        }

    def begin_overlays(self, overlays: list[dict[str, Any]]) -> dict[int, _Attempt]:
        """Record the start of each relevant Classic overlay write."""
        attempts: dict[int, _Attempt] = {}
        if not self._zones:
            return attempts
        for overlay in overlays:
            zone_id = overlay["room"]
            if not (zone := self._zones.get(zone_id)):
                continue
            if (request := _power_request(overlay["overlay"])) is not None and (
                attempt := zone.begin(*request)
            ):
                attempts[zone_id] = attempt
        return attempts

    def finish_overlays(self, attempts: dict[int, _Attempt], *, accepted: bool) -> None:
        """Start confirmation after API acceptance, or record rejection."""
        for zone_id, attempt in attempts.items():
            if zone := self._zones.get(zone_id):
                zone.finish(attempt, accepted=accepted)
