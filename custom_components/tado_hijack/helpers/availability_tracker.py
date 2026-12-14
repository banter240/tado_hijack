"""Track local climate entity (HomeKit / Matter) availability per TRV serial."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from homeassistant.const import ATTR_TEMPERATURE, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, State, callback
from homeassistant.helpers.entity_registry import (
    EVENT_ENTITY_REGISTRY_UPDATED,
    EventEntityRegistryUpdatedData,
)
from homeassistant.helpers.event import async_track_state_change_event

from .device_linker import get_climate_entity_id, invalidate_cache
from .logging_utils import get_redacted_logger
from .zone_utils import trv_serials, zone_id_for_serial

if TYPE_CHECKING:
    from ..coordinator import TadoDataUpdateCoordinator

_LOGGER = get_redacted_logger(__name__)

_UNAVAILABLE = {STATE_UNAVAILABLE, STATE_UNKNOWN}


def _control_state(state: State | None) -> tuple[object, ...] | None:
    """The control-relevant projection of a climate state, or None.

    Only mode and setpoint changes can invalidate a confirmed cloud
    room mode; a mere current-temperature update cannot. Unavailable
    states carry no vote.
    """
    if state is None or state.state in _UNAVAILABLE:
        return None
    return (
        state.state,
        state.attributes.get(ATTR_TEMPERATURE),
        state.attributes.get("target_temp_low"),
        state.attributes.get("target_temp_high"),
    )


class AvailabilityTracker:
    """Map TRV serials to local climate entities and track whether they are reachable.

    HomeKit and Matter entities often appear after the first Tado poll, and a
    device can already be unavailable when tracking starts. Both cases have to
    be visible or the recovery queue never records an intent.
    """

    def __init__(self, coordinator: TadoDataUpdateCoordinator) -> None:
        """Initialize tracker with coordinator reference."""
        self._coordinator = coordinator
        self._hass = coordinator.hass
        self._generation = coordinator.generation
        self._entity_by_serial: dict[str, str] = {}
        self._zone_by_serial: dict[str, int] = {}
        self._serial_by_entity: dict[str, str] = {}
        self._available: dict[str, bool] = {}
        self._initial_scan_complete = False
        self._on_available_callbacks: list[Callable[[str], None]] = []
        self._on_state_callbacks: list[Callable[[str], None]] = []
        self._on_map_callbacks: list[Callable[[], None]] = []
        self._unsub: Callable[[], None] | None = None
        self._registry_unsub: Callable[[], None] | None = None

    async def async_start(self) -> None:
        """Map current entities and watch the registry for ones that show up later."""
        if self._registry_unsub is None:
            self._registry_unsub = self._hass.bus.async_listen(
                EVENT_ENTITY_REGISTRY_UPDATED, self._on_registry_update
            )
        self.refresh()

    def refresh(self, *, invalidate: bool = False) -> None:
        """Rebuild the serial map. Safe to call on later polls."""
        if not self._coordinator.zones_meta:
            return
        serials = trv_serials(self._coordinator.zones_meta)
        if invalidate or any(
            serial not in self._entity_by_serial for serial in serials
        ):
            invalidate_cache()

        desired: dict[str, str] = {}
        for serial in serials:
            if entity_id := get_climate_entity_id(self._hass, serial, self._generation):
                desired[serial] = entity_id

        # Zones move rarely, but a moved TRV must retire both rooms'
        # mode confirmations, so track serial -> zone alongside entities.
        desired_zones = {
            serial: zone_id
            for serial in desired
            if (zone_id := zone_id_for_serial(self._coordinator.zones_meta, serial))
            is not None
        }

        if desired == self._entity_by_serial and desired_zones == self._zone_by_serial:
            if not self._initial_scan_complete:
                # The first scan says whether any local climate exists at
                # all; before it, cloud confirmations must not stand.
                self._initial_scan_complete = True
                self._coordinator.async_update_listeners()
            return

        changed_serials = {
            serial
            for serial in self._zone_by_serial.keys()
            | desired_zones.keys()
            | self._entity_by_serial.keys()
            | desired.keys()
            if self._entity_by_serial.get(serial) != desired.get(serial)
            or self._zone_by_serial.get(serial) != desired_zones.get(serial)
        }
        for serial in set(self._entity_by_serial) - set(desired):
            self._available.pop(serial, None)

        for serial, entity_id in desired.items():
            if self._entity_by_serial.get(serial) != entity_id:
                self._available[serial] = self._entity_is_available(entity_id)
                _LOGGER.debug("Mapped serial=%s to entity=%s", serial, entity_id)

        self._entity_by_serial = desired
        self._serial_by_entity = {eid: serial for serial, eid in desired.items()}
        self._initial_scan_complete = True
        changed_zones = {
            zone_id
            for serial in changed_serials
            for zone_id in (self._zone_by_serial.get(serial), desired_zones.get(serial))
            if zone_id is not None
        }
        self._zone_by_serial = desired_zones
        for zone_id in changed_zones:
            self._coordinator.data_manager.invalidate_zone_mode(zone_id)
        self._resubscribe()
        if desired:
            _LOGGER.info(
                "AvailabilityTracker tracking %d local climate entities", len(desired)
            )
        self._notify_map()

    @callback
    def _on_registry_update(self, event: Event[EventEntityRegistryUpdatedData]) -> None:
        """Pick up climate entities created after startup."""
        entity_id = str(event.data.get("entity_id") or "")
        old_entity_id = str(event.data.get("old_entity_id") or "")
        if entity_id.startswith("climate.") or old_entity_id.startswith("climate."):
            self.refresh(invalidate=True)

    def _entity_is_available(self, entity_id: str) -> bool:
        """False when the entity is missing or not currently reporting a state."""
        state = self._hass.states.get(entity_id)
        return False if state is None else state.state not in _UNAVAILABLE

    def _resubscribe(self) -> None:
        """Point the state listener at the current entity set."""
        if self._unsub:
            self._unsub()
            self._unsub = None
        if not self._entity_by_serial:
            return
        self._unsub = async_track_state_change_event(
            self._hass,
            list(self._entity_by_serial.values()),
            self._async_on_state_change,
        )

    @callback
    def _async_on_state_change(self, event: Event[EventStateChangedData]) -> None:
        """Handle state change of a tracked climate entity."""
        entity_id = event.data.get("entity_id")
        if not entity_id or entity_id not in self._serial_by_entity:
            return

        serial = self._serial_by_entity[entity_id]
        old_state = event.data.get("old_state")
        new_state = event.data.get("new_state")

        # A local mode/setpoint change invalidates the zone's confirmed
        # cloud mode; mere temperature readings and transitions through
        # unavailable do too (reconnects need a fresh poll to reconfirm).
        if _control_state(old_state) != _control_state(new_state):
            zone_id = zone_id_for_serial(self._coordinator.zones_meta, serial)
            if zone_id is not None:
                self._coordinator.data_manager.invalidate_zone_mode(zone_id)

        if new_state:
            self._notify_state(str(entity_id))

        is_available = new_state is not None and new_state.state not in _UNAVAILABLE
        was_available = self._available.get(serial, False)
        if is_available == was_available:
            return

        self._available[serial] = is_available
        _LOGGER.debug(
            "Serial=%s availability changed: %s -> %s",
            serial,
            was_available,
            is_available,
        )
        if is_available:
            self._fire_on_available(serial)

    def _fire_on_available(self, serial: str) -> None:
        """Fire all registered callbacks for a recovered serial."""
        for cb in self._on_available_callbacks:
            try:
                cb(serial)
            except Exception:
                _LOGGER.exception("Recovery callback failed for serial=%s", serial)

    def is_available(self, serial: str) -> bool:
        """True when no local entity is mapped, or the mapped one is reachable.

        Unmapped serials fail open: there is no local device to replay onto.
        """
        if serial not in self._entity_by_serial:
            return True
        return self._available.get(serial, False)

    @property
    def initial_scan_complete(self) -> bool:
        """True after the local-device registry has been checked once.

        Until then, a linked setup cannot prove any cloud mode, because
        an unknown local climate could be mid-change.
        """
        return self._initial_scan_complete

    def get_available_serials(self) -> set[str]:
        """Return all serials whose local entities are currently available."""
        return {serial for serial, available in self._available.items() if available}

    def get_entity_id(self, serial: str) -> str | None:
        """Get the local climate entity ID for a serial, or None."""
        return self._entity_by_serial.get(serial)

    def serial_for_entity(self, entity_id: str) -> str | None:
        """Serial for a tracked climate, or None."""
        return self._serial_by_entity.get(entity_id)

    def register_on_available(self, callback: Callable[[str], None]) -> None:
        """Register a callback fired when a tracked device becomes reachable."""
        if callback not in self._on_available_callbacks:
            self._on_available_callbacks.append(callback)

    def unregister_on_available(self, callback: Callable[[str], None]) -> None:
        """Unregister a recovery callback."""
        if callback in self._on_available_callbacks:
            self._on_available_callbacks.remove(callback)

    def register_on_state(self, callback: Callable[[str], None]) -> None:
        """Register a callback fired on every tracked climate state change."""
        if callback not in self._on_state_callbacks:
            self._on_state_callbacks.append(callback)

    def unregister_on_state(self, callback: Callable[[str], None]) -> None:
        """Unregister a climate state callback."""
        if callback in self._on_state_callbacks:
            self._on_state_callbacks.remove(callback)

    def _notify_state(self, entity_id: str) -> None:
        for cb in self._on_state_callbacks:
            try:
                cb(entity_id)
            except Exception:
                _LOGGER.exception("Climate state callback failed for %s", entity_id)

    def register_on_map(self, callback: Callable[[], None]) -> None:
        """Register a callback fired when the serial-to-climate map changes."""
        if callback not in self._on_map_callbacks:
            self._on_map_callbacks.append(callback)

    def unregister_on_map(self, callback: Callable[[], None]) -> None:
        """Unregister a map-change callback."""
        if callback in self._on_map_callbacks:
            self._on_map_callbacks.remove(callback)

    def _notify_map(self) -> None:
        for cb in self._on_map_callbacks:
            try:
                cb()
            except Exception:
                _LOGGER.exception("Climate map callback failed")

    def shutdown(self) -> None:
        """Stop tracking and cleanup subscriptions."""
        if self._unsub:
            self._unsub()
            self._unsub = None
        if self._registry_unsub:
            self._registry_unsub()
            self._registry_unsub = None
        self._on_available_callbacks.clear()
        self._on_state_callbacks.clear()
        self._on_map_callbacks.clear()
        self._entity_by_serial.clear()
        self._zone_by_serial.clear()
        self._serial_by_entity.clear()
        self._initial_scan_complete = False
        self._available.clear()
