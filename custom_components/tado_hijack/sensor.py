"""Sensor platform for Tado Hijack."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from homeassistant.components.sensor import (
    SensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    GEN_X,
    WINDOW_CONTACTS,
    ZONE_TYPE_HOT_WATER,
)
from .definitions import home_mode_room_attributes
from .entity import (
    TadoDeviceEntity,
    TadoGenericEntityMixin,
    TadoHomeEntity,
    TadoZoneEntity,
)
from .helpers.entity_setup import async_setup_generic_platform
from .helpers.logging_utils import get_redacted_logger
from .helpers.state_patcher import override_timing_attributes
from .helpers.zone_utils import (
    cloud_zone_data_is_live,
    zone_queue_key,
    zone_states_max_age_s,
)
from .models import TadoEntityDefinition

if TYPE_CHECKING:
    from . import TadoConfigEntry
    from .coordinator import TadoDataUpdateCoordinator

_LOGGER = get_redacted_logger(__name__)


def _interval_seconds(coordinator: TadoDataUpdateCoordinator) -> float | None:
    """Poll interval in seconds, or None when not scheduled."""
    interval = coordinator.update_interval
    return interval.total_seconds() if interval else None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TadoConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Tado sensors based on a config entry."""
    await async_setup_generic_platform(
        hass,
        entry,
        async_add_entities,
        "sensor",
        {
            "home": TadoGenericHomeSensor,
            "zone": TadoGenericZoneSensor,
            "device": TadoGenericDeviceSensor,
        },
    )
    coordinator: TadoDataUpdateCoordinator = entry.runtime_data
    coordinator.local_proxy.register("sensor", async_add_entities)


class TadoGenericHomeSensor(TadoHomeEntity, TadoGenericEntityMixin, SensorEntity):
    """Generic sensor for Home scope."""

    def __init__(
        self,
        coordinator: TadoDataUpdateCoordinator,
        definition: TadoEntityDefinition,
    ) -> None:
        """Initialize the generic home sensor."""
        # TadoHomeEntity sets the entity_id based on the key
        TadoHomeEntity.__init__(
            self, coordinator, cast(str, definition["translation_key"])
        )
        TadoGenericEntityMixin.__init__(self, definition)
        self._set_entity_id("sensor", definition["key"])
        self._attr_unique_id = (
            f"{coordinator.config_entry.entry_id}_{self._get_unique_id_suffix()}"
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return entity specific state attributes."""
        attrs: dict[str, Any] = dict(super().extra_state_attributes or {})

        if self._definition["key"] == "quota_reset_next":
            attrs["learned"] = self.coordinator.reset_tracker.is_learned
        elif self._definition["key"] == "home_mode":
            attrs |= home_mode_room_attributes(self.coordinator)

        return attrs


class TadoGenericDeviceSensor(TadoDeviceEntity, TadoGenericEntityMixin, SensorEntity):
    """Generic sensor for Device scope."""

    def __init__(
        self,
        coordinator: TadoDataUpdateCoordinator,
        definition: TadoEntityDefinition,
        device: Any,
        zone_id: int,
    ) -> None:
        """Initialize the generic device sensor."""
        TadoDeviceEntity.__init__(
            self,
            coordinator,
            cast(str, definition["translation_key"]),
            device.serial_no,
            device.short_serial_no,
            device.device_type,
            zone_id,
            device.current_fw_version,
        )
        TadoGenericEntityMixin.__init__(self, definition)


class TadoGenericZoneSensor(TadoZoneEntity, TadoGenericEntityMixin, SensorEntity):
    """Generic sensor for Zone scope."""

    def __init__(
        self,
        coordinator: TadoDataUpdateCoordinator,
        definition: TadoEntityDefinition,
        zone_id: int,
        zone_name: str,
    ) -> None:
        """Initialize the generic zone sensor."""
        trans_key = cast(str, definition["translation_key"])

        # Special handling for heating_power label (v3 only)
        if definition["key"] == "heating_power" and coordinator.generation != GEN_X:
            zone = coordinator.zones_meta.get(zone_id)
            if zone and zone.type == ZONE_TYPE_HOT_WATER:
                trans_key = "hot_water_power"

        TadoZoneEntity.__init__(self, coordinator, trans_key, zone_id, zone_name)
        TadoGenericEntityMixin.__init__(self, definition)

    @property
    def native_value(self) -> Any:
        """Do not present a cached cloud mode as the current room mode."""
        if self._definition["key"] == "zone_mode" and not self._cloud_mode_usable:
            return None
        return super().native_value

    @property
    def _cloud_mode_usable(self) -> bool:
        """The zone's cloud mode is trustworthy right now."""
        return zone_queue_key(
            self._zone_id
        ) not in self.coordinator.api_manager.pending_keys and cloud_zone_data_is_live(
            self.coordinator, self._zone_id
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose linked window contacts or the active overlay timer."""
        attrs: dict[str, Any] = dict(super().extra_state_attributes or {})
        if self._definition["key"] == WINDOW_CONTACTS:
            attrs["contacts"] = self.coordinator.window_controller.zone_window_contacts(
                self._zone_id
            )
        elif self._definition["key"] == "zone_mode":
            fetched = self.coordinator.data_manager.zone_mode_fetched_at(self._zone_id)
            attrs["cloud_data_fetched_at"] = (
                fetched.isoformat() if fetched is not None else None
            )
            attrs["cloud_data_connected"] = self._cloud_mode_usable
            attrs["cloud_data_max_age_seconds"] = zone_states_max_age_s(
                _interval_seconds(self.coordinator)
            )
            if attrs["cloud_data_connected"]:
                zone = self.coordinator.data.zone_states.get(str(self._zone_id))
                attrs |= override_timing_attributes(zone)
        return attrs
