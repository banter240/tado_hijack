"""Select platform for Tado Hijack."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final, cast

from homeassistant.components.select import SelectEntity
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import (
    async_track_state_added_domain,
    async_track_state_removed_domain,
)

from .const import (
    CONF_ZONE_HUMIDITY_ENTITIES,
    CONF_ZONE_TEMP_ENTITIES,
    GEN_CLASSIC,
    WINDOW_CONTACT_DEVICE_CLASSES,
    WINDOW_MODE_OPTIONS,
    WINDOW_SENSOR_MULTIPLE,
    WINDOW_SENSOR_NONE,
    ZONE_TYPE_AIR_CONDITIONING,
)
from .entity import TadoGenericEntityMixin, TadoHomeEntity, TadoZoneEntity
from .helpers.discovery import yield_zones
from .helpers.entity_setup import async_setup_generic_platform
from .helpers.logging_utils import get_redacted_logger
from .models import TadoEntityDefinition

if TYPE_CHECKING:
    from . import TadoConfigEntry
    from .coordinator import TadoDataUpdateCoordinator

_LOGGER = get_redacted_logger(__name__)

# No linked sensor. Translated via select state "device" (Device / Gerät).
_SOURCE_NONE: Final = "device"
_LEGACY_SOURCE_SENTINELS: Final = frozenset(
    {"automatic", "auto", "device", "gerät", "gerat"}
)


def entity_ids_with_device_class(
    hass: HomeAssistant,
    domain: str,
    device_classes: str | frozenset[str],
) -> list[str]:
    allowed = (
        frozenset({device_classes})
        if isinstance(device_classes, str)
        else device_classes
    )
    return sorted(
        entity_id
        for entity_id in hass.states.async_entity_ids(domain)
        if (state := hass.states.get(entity_id))
        and state.attributes.get("device_class") in allowed
    )


def migrate_legacy_source_sentinels(hass: Any, entry: TadoConfigEntry) -> None:
    """Drop stored Automatic/Device sentinels. Those mean 'use the device'."""
    data = dict(entry.data)
    changed = False
    for key in (CONF_ZONE_TEMP_ENTITIES, CONF_ZONE_HUMIDITY_ENTITIES):
        raw = data.get(key)
        if not isinstance(raw, dict):
            continue
        cleaned = {
            zone_id: entity_id
            for zone_id, entity_id in raw.items()
            if str(entity_id).strip().lower() not in _LEGACY_SOURCE_SENTINELS
        }
        if cleaned != raw:
            data[key] = cleaned
            changed = True
    if changed:
        hass.config_entries.async_update_entry(entry, data=data)


async def async_setup_entry(
    hass: Any,
    entry: TadoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Tado select entities based on a config entry."""
    await async_setup_generic_platform(
        hass,
        entry,
        async_add_entities,
        "select",
        {
            "home": TadoGenericHomeSelect,
            "zone": TadoGenericZoneSelect,
        },
    )

    # Setup source selects for all generations.
    coordinator: TadoDataUpdateCoordinator = entry.runtime_data
    source_entities: list[Any] = []
    for zone in yield_zones(coordinator):
        source_entities.extend(
            (
                TadoZoneTempSourceSelect(coordinator, zone.id, zone.name),
                TadoZoneHumiditySourceSelect(coordinator, zone.id, zone.name),
                TadoZoneWindowSensorSelect(coordinator, zone.id, zone.name),
                TadoZoneWindowSensorRemoveSelect(coordinator, zone.id, zone.name),
                TadoZoneWindowModeSelect(coordinator, zone.id, zone.name),
            )
        )
        dummy = coordinator.dummy_handler
        if (
            coordinator.generation == GEN_CLASSIC
            and zone.type == ZONE_TYPE_AIR_CONDITIONING
            and not (dummy is not None and dummy.is_dummy_zone(zone.id))
        ):
            source_entities.append(
                TadoAcPowerSourceSelect(coordinator, zone.id, zone.name)
            )
    if source_entities:
        async_add_entities(source_entities)
    coordinator.local_proxy.register("select", async_add_entities)


class TadoGenericHomeSelect(TadoHomeEntity, TadoGenericEntityMixin, SelectEntity):
    """Generic select for Home scope."""

    def __init__(
        self,
        coordinator: TadoDataUpdateCoordinator,
        definition: TadoEntityDefinition,
    ) -> None:
        """Initialize the generic home select."""
        TadoHomeEntity.__init__(
            self, coordinator, cast(str, definition["translation_key"])
        )
        TadoGenericEntityMixin.__init__(self, definition)
        self._set_entity_id("select", definition["key"])
        self._option_map: dict[str, str] = {}
        if options_fn := definition.get("options_fn"):
            raw_options: list[str] = options_fn(coordinator)
            self._option_map = {opt.lower(): opt for opt in raw_options}
            self._attr_options = [opt.lower() for opt in raw_options]
        else:
            self._attr_options = []

    @property
    def current_option(self) -> str | None:
        """Return the current selected option."""
        val = self._get_actual_value()
        if val is not None:
            val_lower = str(val).lower()
            if val_lower in self._attr_options:
                return val_lower
        return None

    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        api_value = self._option_map.get(option)
        if api_value is None:
            _LOGGER.error("Invalid option selected: %s", option)
            return
        await self._async_select_option(api_value)
        self.async_write_ha_state()


class TadoGenericZoneSelect(TadoZoneEntity, TadoGenericEntityMixin, SelectEntity):
    """Generic select for Zone scope."""

    def __init__(
        self,
        coordinator: TadoDataUpdateCoordinator,
        definition: TadoEntityDefinition,
        zone_id: int,
        zone_name: str,
    ) -> None:
        """Initialize the generic zone select."""
        TadoZoneEntity.__init__(
            self,
            coordinator,
            cast(str, definition["translation_key"]),
            zone_id,
            zone_name,
        )
        TadoGenericEntityMixin.__init__(self, definition)
        self._attr_options: list[str] = []
        self._option_map: dict[str, str] = {}
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{self._get_unique_id_suffix()}_{zone_id}"

    async def async_added_to_hass(self) -> None:
        """Fetch options on startup."""
        await super().async_added_to_hass()
        if options_fn := self._definition.get("options_fn"):
            # Ensure capabilities are loaded
            await self.coordinator.async_get_capabilities(self._zone_id)
            if source_options := options_fn(self.coordinator, self._zone_id):
                self._option_map = {opt.lower(): opt for opt in source_options}
                self._attr_options = sorted(self._option_map.keys())
                self.async_write_ha_state()

    @property
    def current_option(self) -> str | None:
        """Return the current selected option."""
        val = self._get_actual_value()
        if val is not None:
            val_lower = str(val).lower()
            if val_lower in self._attr_options:
                return val_lower
        return None

    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        api_value = self._option_map.get(option)
        if api_value is None:
            _LOGGER.error("Invalid option selected: %s", option)
            return

        await self._async_select_option(api_value)
        self.async_write_ha_state()


class TadoAcPowerSourceSelect(TadoZoneEntity, SelectEntity):
    """Choose the local power meter that observes a Classic AC zone."""

    _attr_icon = "mdi:flash"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self, coordinator: TadoDataUpdateCoordinator, zone_id: int, zone_name: str
    ) -> None:
        """Initialize the power sensor select."""
        super().__init__(coordinator, "ac_power_sensor", zone_id, zone_name)
        self._attr_unique_id = (
            f"{coordinator.config_entry.entry_id}_ac_power_sensor_{zone_id}"
        )

    async def async_added_to_hass(self) -> None:
        """Republish options when power sensors appear or disappear."""
        await super().async_added_to_hass()
        for track in (
            async_track_state_added_domain,
            async_track_state_removed_domain,
        ):
            self.async_on_remove(
                track(self.hass, "sensor", self._handle_sensor_registry_change)
            )

    @callback
    def _handle_sensor_registry_change(self, _event: Event[Any]) -> None:
        self.async_write_ha_state()

    @property
    def options(self) -> list[str]:
        """Power sensors that can drive feedback, plus the current selection."""
        return self.coordinator.ac_power_feedback.sensor_options(self._zone_id)

    @property
    def current_option(self) -> str:
        """Configured sensor, including one that is currently unavailable."""
        return self.coordinator.ac_power_feedback.settings(self._zone_id).sensor

    async def async_select_option(self, option: str) -> None:
        """Link or clear the meter for this zone."""
        await self.coordinator.ac_power_feedback.async_configure(
            self._zone_id, sensor=option
        )
        self.async_write_ha_state()


class TadoZoneSourceSelectBase(TadoZoneEntity, SelectEntity):
    """Base class for temperature/humidity source select entities."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: TadoDataUpdateCoordinator,
        translation_key: str,
        zone_id: int,
        zone_name: str,
        config_key: str,
        device_class_filter: str,
        unique_id_suffix: str,
    ) -> None:
        """Initialize the source select base."""
        super().__init__(coordinator, translation_key, zone_id, zone_name)
        self._config_key = config_key
        self._device_class_filter = device_class_filter
        self._attr_unique_id = (
            f"{coordinator.config_entry.entry_id}_zone_{zone_id}_{unique_id_suffix}"
        )

    @property
    def options(self) -> list[str]:
        """Return all selectable source entities."""
        sensors = entity_ids_with_device_class(
            self.hass, "sensor", self._device_class_filter
        )
        climate_entities = list(self.hass.states.async_entity_ids("climate"))
        return [_SOURCE_NONE, *sorted(sensors + climate_entities)]

    @property
    def current_option(self) -> str:
        """Return the currently linked entity ID, or the sentinel if none."""
        saved = self.coordinator.config_entry.data.get(self._config_key, {}).get(
            str(self._zone_id)
        )
        if saved and self.hass.states.get(str(saved)) is not None:
            return str(saved)
        return _SOURCE_NONE

    async def async_select_option(self, option: str) -> None:
        """Persist the selected source entity to config entry data (no reload)."""
        entry = self.coordinator.config_entry
        current_map: dict[str, str] = dict(entry.data.get(self._config_key, {}))
        if option == _SOURCE_NONE:
            current_map.pop(str(self._zone_id), None)
        else:
            current_map[str(self._zone_id)] = option
        self.hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, self._config_key: current_map},
        )
        if self._config_key == CONF_ZONE_TEMP_ENTITIES:
            self.coordinator.note_offset_sources_changed()
        self.async_write_ha_state()


class TadoZoneTempSourceSelect(TadoZoneSourceSelectBase):
    """Select entity to choose the temperature source for indoor climate sensors.

    Available for all hardware generations.  When set, the chosen entity
    (temperature sensor or climate entity) overrides the built-in zone state
    temperature used for dew point, mold risk and absolute humidity calculations.

    Default (both gens): cloud zone state sensor_data_points.inside_temperature
    """

    _attr_icon = "mdi:thermometer"

    def __init__(
        self,
        coordinator: TadoDataUpdateCoordinator,
        zone_id: int,
        zone_name: str,
    ) -> None:
        """Initialize the temperature source select."""
        super().__init__(
            coordinator,
            "zone_temp_source",
            zone_id,
            zone_name,
            CONF_ZONE_TEMP_ENTITIES,
            "temperature",
            "temp_source",
        )


class TadoZoneHumiditySourceSelect(TadoZoneSourceSelectBase):
    """Select entity to choose the humidity source for indoor climate sensors.

    Available for all hardware generations.  When set, the chosen entity
    overrides the built-in zone state humidity used for dew point, mold risk,
    absolute humidity and ventilation recommendation calculations.

    Accepts humidity sensors (reads entity state) and climate entities (reads
    the current_humidity attribute, which HomeKit/Matter climate entities expose).

    Default (both gens): cloud zone state sensor_data_points.humidity
    """

    _attr_icon = "mdi:water-percent"

    def __init__(
        self,
        coordinator: TadoDataUpdateCoordinator,
        zone_id: int,
        zone_name: str,
    ) -> None:
        """Initialize the humidity source select."""
        super().__init__(
            coordinator,
            "zone_humidity_source",
            zone_id,
            zone_name,
            CONF_ZONE_HUMIDITY_ENTITIES,
            "humidity",
            "humidity_source",
        )


class _ZoneWindowContactSelect(TadoZoneEntity, SelectEntity):
    """Shared lookup for the zone's linked window contacts."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: TadoDataUpdateCoordinator,
        zone_id: int,
        zone_name: str,
        translation_key: str,
        unique_suffix: str,
    ) -> None:
        super().__init__(coordinator, translation_key, zone_id, zone_name)
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_zone_{zone_id}_{unique_suffix}"

    def _contacts(self) -> list[str]:
        return self.tado_coordinator.window_controller.zone_window_contacts(
            self._zone_id
        )


class TadoZoneWindowSensorSelect(_ZoneWindowContactSelect):
    """Add a contact. One linked contact still shows here and ``none`` clears it."""

    _attr_icon = "mdi:window-open-variant"

    def __init__(
        self,
        coordinator: TadoDataUpdateCoordinator,
        zone_id: int,
        zone_name: str,
    ) -> None:
        super().__init__(
            coordinator,
            zone_id,
            zone_name,
            "zone_window_sensor",
            "window_sensor",
        )

    @property
    def options(self) -> list[str]:
        """Sensors that are not linked yet, plus the current single contact."""
        linked = set(self._contacts())
        current = self.current_option
        choices = [WINDOW_SENSOR_NONE]
        if len(linked) > 1:
            choices.append(WINDOW_SENSOR_MULTIPLE)
        sensors = entity_ids_with_device_class(
            self.hass, "binary_sensor", WINDOW_CONTACT_DEVICE_CLASSES
        )
        for entity_id in sensors:
            if entity_id not in linked or entity_id == current:
                choices.append(entity_id)
        if current not in choices:
            choices.append(current)
        return choices

    @property
    def current_option(self) -> str:
        """One contact shows that sensor. Several show ``multiple``. Empty is ``none``."""
        contacts = self._contacts()
        if len(contacts) > 1:
            return WINDOW_SENSOR_MULTIPLE
        if len(contacts) == 1 and self.hass.states.get(contacts[0]) is not None:
            return contacts[0]
        return WINDOW_SENSOR_NONE

    async def async_select_option(self, option: str) -> None:
        """Append a contact. ``none`` unlinks a zone that has exactly one."""
        controller = self.tado_coordinator.window_controller
        if option == WINDOW_SENSOR_MULTIPLE:
            return
        if option == WINDOW_SENSOR_NONE:
            contacts = self._contacts()
            if len(contacts) == 1:
                await controller.async_remove_zone_window_sensor(
                    self._zone_id, contacts[0]
                )
            return
        await controller.async_add_zone_window_sensor(self._zone_id, option)
        self.async_write_ha_state()


class TadoZoneWindowSensorRemoveSelect(_ZoneWindowContactSelect):
    """Remove one linked contact. Options are only the contacts on this zone."""

    _attr_icon = "mdi:window-closed"

    def __init__(
        self,
        coordinator: TadoDataUpdateCoordinator,
        zone_id: int,
        zone_name: str,
    ) -> None:
        super().__init__(
            coordinator,
            zone_id,
            zone_name,
            "zone_window_sensor_remove",
            "window_sensor_remove",
        )

    @property
    def options(self) -> list[str]:
        return [WINDOW_SENSOR_NONE, *self._contacts()]

    @property
    def current_option(self) -> str:
        return WINDOW_SENSOR_NONE

    async def async_select_option(self, option: str) -> None:
        if option == WINDOW_SENSOR_NONE:
            return
        await self.tado_coordinator.window_controller.async_remove_zone_window_sensor(
            self._zone_id, option
        )
        self.async_write_ha_state()


class TadoZoneWindowModeSelect(TadoZoneEntity, SelectEntity):
    """Select entity to configure the zone's external window reaction mode.

    Modes:
    - ``direct``: window open turns the zone off immediately, close resumes
      the schedule when it was running. The zone switch can keep the setpoint.
    - ``timeout``: like ``direct``, plus a self-healing resume — heating
      resumes after the open window detection timeout even while the
      window is still open (protection against a stuck sensor or a dead
      sensor battery); a new cycle only starts on the next close -> open
      transition.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:tune-vertical"

    def __init__(
        self,
        coordinator: TadoDataUpdateCoordinator,
        zone_id: int,
        zone_name: str,
    ) -> None:
        """Initialize the window mode select."""
        super().__init__(coordinator, "zone_window_mode", zone_id, zone_name)
        self._attr_unique_id = (
            f"{coordinator.config_entry.entry_id}_zone_{zone_id}_window_mode"
        )
        self._attr_options = list(WINDOW_MODE_OPTIONS)

    @property
    def current_option(self) -> str:
        """Return the persisted window mode (default: direct)."""
        return str(
            self.coordinator.window_controller.get_zone_window_mode(self._zone_id)
        )

    async def async_select_option(self, option: str) -> None:
        """Persist the chosen window mode without reload."""
        await self.coordinator.window_controller.async_set_zone_window_mode(
            self._zone_id, option
        )
        self.async_write_ha_state()
