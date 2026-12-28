"""Climate entities for Tado Hijack."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature

from .const import (
    DUMMY_ZONE_ID_AC,
    DUMMY_ZONE_ID_HOT_WATER,
    GEN_X,
    OVERLAY_ROOM,
    POWER_OFF,
    POWER_ON,
    PROTECTION_MODE_TEMP,
    TEMP_DEFAULT_AC,
    TEMP_DEFAULT_HEATING,
    TEMP_MAX_AC,
    TEMP_MAX_HEATING,
    TEMP_MAX_PROXY,
    TEMP_MIN_AC,
    TEMP_MIN_PROXY,
    TEMP_STEP_AC,
    TEMP_STEP_HEATING,
)
from .entity import TadoOptimisticMixin, TadoStateMemoryMixin, TadoZoneEntity
from .helpers.ac_overlay import (
    ac_mode_capabilities,
    build_swing_fields,
    pick_cap_value,
    resolve_ac_attr,
    swing_capabilities,
)
from .helpers.legacy_shim import NativeLegacyShimMixin
from .helpers.logging_utils import get_redacted_logger
from .helpers.parsers import (
    get_ac_capabilities,
    parse_heating_power_pct,
    parse_schedule_temperature,
)
from .helpers.zone_utils import cloud_reading_is_live, zone_follows_cloud_schedule

if TYPE_CHECKING:
    from .coordinator import TadoDataUpdateCoordinator

_LOGGER = get_redacted_logger(__name__)

_AC_MODE_MAP: dict[str, HVACMode] = {
    "cool": HVACMode.COOL,
    "heat": HVACMode.HEAT,
    "dry": HVACMode.DRY,
    "fan": HVACMode.FAN_ONLY,
}


def _ac_mode_to_hvac(mode_str: str) -> HVACMode | None:
    """Convert a Tado AC mode string to an HVACMode (None if unrecognised)."""
    return _AC_MODE_MAP.get(mode_str.lower())


class TadoClimateEntity(
    NativeLegacyShimMixin,
    TadoStateMemoryMixin,
    TadoZoneEntity,
    TadoOptimisticMixin,
    ClimateEntity,
):
    """Base class for Tado climate entities (Hot Water / AC)."""

    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_optimistic_key = "power"
    _attr_optimistic_scope = "zone"

    def __init__(
        self,
        coordinator: TadoDataUpdateCoordinator,
        translation_key: str,
        zone_id: int,
        zone_name: str,
        default_temp: float,
        min_temp: float,
    ) -> None:
        """Initialize climate entity."""
        super().__init__(coordinator, translation_key, zone_id, zone_name)
        self._default_temp = default_temp
        self._min_temp_limit = min_temp
        self._store_last_state("target_temperature", None)

    async def async_added_to_hass(self) -> None:
        """Handle entity being added to Home Assistant."""
        await super().async_added_to_hass()
        await self._async_update_capabilities()

    async def _async_update_capabilities(self) -> None:
        """Fetch and refresh capabilities."""
        if self.tado_coordinator.generation == GEN_X:
            self._attr_min_temp = TEMP_MIN_PROXY
            self._attr_max_temp = TEMP_MAX_PROXY
            self._attr_target_temperature_step = TEMP_STEP_HEATING
            self.async_write_ha_state()
            return

        # v3 Classic (API Fetch)
        if not (
            capabilities := await self.tado_coordinator.async_get_capabilities(
                self._zone_id
            )
        ):
            return

        if capabilities.temperatures:
            new_min = float(capabilities.temperatures.celsius.min)
            new_max = float(capabilities.temperatures.celsius.max)
            new_step = float(capabilities.temperatures.celsius.step)

            if new_min < new_max and new_step > 0:
                self._attr_min_temp = new_min
                self._attr_max_temp = new_max
                self._attr_target_temperature_step = new_step

        if isinstance(self, TadoAirConditioning):
            modes = [HVACMode.OFF, HVACMode.AUTO]
            if getattr(capabilities, "cool", None):
                modes.append(HVACMode.COOL)
            if getattr(capabilities, "heat", None):
                modes.append(HVACMode.HEAT)
            if getattr(capabilities, "dry", None):
                modes.append(HVACMode.DRY)
            if getattr(capabilities, "fan", None):
                modes.append(HVACMode.FAN_ONLY)
            self._attr_hvac_modes = modes

        self.async_write_ha_state()

    @property
    def current_humidity(self) -> int | None:
        """Return current humidity."""
        state = self._current_state
        humidity = (
            getattr(state.sensor_data_points, "humidity", None)
            if state is not None and getattr(state, "sensor_data_points", None)
            else None
        )
        if humidity is not None and cloud_reading_is_live(humidity):
            percentage = getattr(humidity, "percentage", None)
            if percentage is not None:
                return int(percentage)
        return None

    @property
    def hvac_mode(self) -> HVACMode:
        """Return current operation mode."""
        if zone_follows_cloud_schedule(self.tado_coordinator, self._zone_id):
            return HVACMode.AUTO

        resolved_state = self._resolve_state()
        power = (
            resolved_state.get("power")
            if isinstance(resolved_state, dict)
            else str(resolved_state)
        )
        return HVACMode.OFF if power == POWER_OFF else self._get_active_hvac_mode()

    @property
    def _current_state(self) -> Any:
        """Return actual state from coordinator data."""
        return self.tado_coordinator.data.zone_states.get(str(self._zone_id))

    def _get_active_hvac_mode(self) -> HVACMode:
        """Return the HVAC mode to show when power is ON. Subclasses must implement."""
        raise NotImplementedError

    @property
    def hvac_action(self) -> HVACAction:
        """Return current activity."""
        state = self._current_state
        # Use resolved state (Optimistic > Actual) for the basic ON/OFF check
        resolved_state = self._resolve_state()
        power = (
            resolved_state.get("power")
            if isinstance(resolved_state, dict)
            else str(resolved_state)
        )

        if state is None or power == POWER_OFF:
            return HVACAction.OFF

        return (
            self._get_active_hvac_action()
            if self._is_active(state)
            else HVACAction.IDLE
        )

    def _is_active(self, state: Any) -> bool:
        """Check if the device is currently active (heating/cooling). Subclasses must implement."""
        raise NotImplementedError

    def _get_active_hvac_action(self) -> HVACAction:
        """Return the action to show when active. Subclasses must implement."""
        raise NotImplementedError

    @property
    def native_current_temperature(self) -> float | None:
        """Return current temperature."""
        state = self._current_state
        if state and state.sensor_data_points:
            temp_obj = getattr(state.sensor_data_points, "inside_temperature", None)
            if temp_obj is not None and cloud_reading_is_live(temp_obj):
                temp = getattr(temp_obj, "celsius", getattr(temp_obj, "value", None))
                if temp is not None:
                    result = float(temp)
                    # Only log for real zones, skip dummy zones
                    if self._zone_id not in (DUMMY_ZONE_ID_AC, DUMMY_ZONE_ID_HOT_WATER):
                        _LOGGER.debug(
                            "Zone %d current_temperature: %s (from inside_temperature)",
                            self._zone_id,
                            result,
                        )
                    return result

        if self._zone_id not in (DUMMY_ZONE_ID_AC, DUMMY_ZONE_ID_HOT_WATER):
            _LOGGER.debug("Zone %d current_temperature: None", self._zone_id)
        return None

    @property
    def native_target_temperature(self) -> float | None:
        """Return target temperature."""
        if self.hvac_mode in (HVACMode.OFF, HVACMode.FAN_ONLY):
            return None

        if (
            opt_temp := self.tado_coordinator.optimistic.get_zone_temperature(
                self._zone_id
            )
        ) is not None:
            return float(opt_temp)

        state = self._current_state
        if state and state.setting and state.setting.temperature:
            if temp := getattr(state.setting.temperature, "celsius", None):
                result = float(temp)
                # Only log for real zones, skip dummy zones
                if self._zone_id not in (DUMMY_ZONE_ID_AC, DUMMY_ZONE_ID_HOT_WATER):
                    _LOGGER.debug(
                        "Zone %d target_temperature: %s (min=%s, max=%s, step=%s)",
                        self._zone_id,
                        result,
                        self._attr_min_temp,
                        self._attr_max_temp,
                        self._attr_target_temperature_step,
                    )
                return result

        if state is not None and getattr(state, "boost_mode", None) is not None:
            return float(self._attr_max_temp)

        if (last_temp := self._get_last_state("target_temperature")) is not None:
            return float(last_temp)

        default = self._default_temp if self.hvac_mode == HVACMode.AUTO else None
        if self._zone_id not in (DUMMY_ZONE_ID_AC, DUMMY_ZONE_ID_HOT_WATER):
            _LOGGER.debug(
                "Zone %d target_temperature: %s (default/fallback)",
                self._zone_id,
                default,
            )
        return default

    def _get_actual_value(self) -> str:
        """Return actual power value from coordinator data."""
        state = self._current_state
        if state and state.setting:
            return str(getattr(state.setting, "power", POWER_OFF))
        return POWER_OFF

    async def async_turn_on(self) -> None:
        """Turn on entity."""
        await self.async_set_hvac_mode(self._get_active_hvac_mode())

    async def async_turn_off(self) -> None:
        """Turn off entity."""
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set operation mode."""
        # Handle turning OFF (Store last target temp for restoration)
        if hvac_mode == HVACMode.OFF:
            if current := self.native_target_temperature:
                if current > self._min_temp_limit:
                    self._store_last_state("target_temperature", current)

        # Special handling for FAN mode - requires fanLevel field
        if isinstance(self, TadoAirConditioning) and hvac_mode == HVACMode.FAN_ONLY:
            await self._async_set_fan_only_mode()
            return

        use_temp: float | None = None
        ac_mode: str | None = None

        if hvac_mode not in (HVACMode.OFF, HVACMode.AUTO):
            # Temperature is only required for HEAT, COOL, and DRY modes
            # FAN mode does NOT need temperature
            if hvac_mode in (HVACMode.HEAT, HVACMode.COOL, HVACMode.DRY):
                use_temp = (
                    self._get_last_state("target_temperature")
                    or self.native_target_temperature
                    or self._default_temp
                )
            # For AIR_CONDITIONING zones, always set explicit mode
            # For HEATING zones, mode is optional (defaults to HEAT)
            if isinstance(self, TadoAirConditioning):
                ac_mode = str(hvac_mode).upper()
        await self.tado_coordinator.async_set_zone_hvac_mode(
            zone_id=self._zone_id,
            hvac_mode=hvac_mode,
            temperature=use_temp,
            overlay_mode=OVERLAY_ROOM,
            ac_mode=ac_mode,
        )

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set target temperature."""
        if (temperature := kwargs.get(ATTR_TEMPERATURE)) is None:
            return

        step = self.target_temperature_step or 1.0
        rounded_temp = round(float(temperature) / step) * step
        self._store_last_state("target_temperature", float(rounded_temp))

        # For AC zones, we must pass the current mode to avoid validation errors
        ac_mode: str | None = None
        if isinstance(self, TadoAirConditioning):
            ac_mode = self._get_active_hvac_mode().value.upper()
            if ac_mode == "FAN_ONLY":
                ac_mode = "FAN"

        await self.tado_coordinator.async_set_multiple_zone_overlays(
            zone_ids=[self._zone_id],
            power=POWER_ON,
            temperature=rounded_temp,
            overlay_mode=OVERLAY_ROOM,
            ac_mode=ac_mode,
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return entity specific state attributes including memory."""
        attrs = super().extra_state_attributes

        if self.hvac_mode == HVACMode.AUTO:
            state = self._current_state
            temp = parse_schedule_temperature(state)
            attrs["auto_target_temperature"] = float(temp) if temp is not None else None

        return attrs


class TadoAirConditioning(TadoClimateEntity):
    """Climate entity for Air Conditioning control."""

    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.SWING_MODE
    )
    _attr_min_temp = TEMP_MIN_AC
    _attr_max_temp = TEMP_MAX_AC
    _attr_target_temperature_step = TEMP_STEP_AC

    def __init__(
        self, coordinator: TadoDataUpdateCoordinator, zone_id: int, zone_name: str
    ) -> None:
        """Initialize air conditioning climate entity."""
        default_temp, min_temp = TEMP_DEFAULT_AC, TEMP_MIN_AC
        self._attr_hvac_modes = [HVACMode.OFF, HVACMode.COOL, HVACMode.AUTO]

        super().__init__(
            coordinator,
            "air_conditioning",
            zone_id,
            zone_name,
            default_temp,
            min_temp,
        )
        self._attr_unique_id = (
            f"{coordinator.config_entry.entry_id}_climate_ac_{zone_id}"
        )
        self._store_last_state("vertical_swing", "OFF")
        self._store_last_state("horizontal_swing", "OFF")

    @property
    def _observed_power(self) -> bool | None:
        """Metered AC power state, None when no meter is linked."""
        return self.tado_coordinator.ac_power_feedback.observed(self._zone_id)

    @property
    def _pending_request(self) -> tuple[bool, str | None] | None:
        """Requested power direction while a write is queued or in flight."""
        return self.tado_coordinator.ac_power_feedback.pending_request(self._zone_id)

    @property
    def hvac_mode(self) -> HVACMode:
        """Show a pending selection, then the settled meter state."""
        if (pending := self._pending_request) is not None:
            target, ac_mode = pending
            if not target:
                return HVACMode.OFF
            return _ac_mode_to_hvac(ac_mode or "") or self._get_active_hvac_mode()
        observed = self._observed_power
        if observed is False:
            return HVACMode.OFF
        reported = super().hvac_mode
        if observed is True and reported == HVACMode.OFF:
            return self._get_active_hvac_mode()
        return reported

    @property
    def hvac_action(self) -> HVACAction:
        """Idle until a pending start is measured; treat metered-on as idle."""
        pending = self._pending_request
        observed = self._observed_power
        if pending is not None:
            if not pending[0]:
                return HVACAction.OFF
            if observed is not True:
                return HVACAction.IDLE
        elif observed is False:
            return HVACAction.OFF
        reported = super().hvac_action
        if observed is True and reported == HVACAction.OFF:
            return HVACAction.IDLE
        return reported

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose power feedback next to the cloud state."""
        return {
            **super().extra_state_attributes,
            **self.tado_coordinator.ac_power_feedback.attributes(self._zone_id),
        }

    def _get_active_hvac_mode(self) -> HVACMode:
        """Return hvac mode when power is ON based on current state."""
        if (
            opt_mode := self.tado_coordinator.optimistic.get_zone_ac_mode(self._zone_id)
        ) is not None:
            if hvac_mode := _ac_mode_to_hvac(opt_mode):
                return hvac_mode

        state = self._current_state
        if state and state.setting:
            if hvac_mode := _ac_mode_to_hvac(str(state.setting.mode)):
                return hvac_mode

        return HVACMode.COOL

    def _is_active(self, state: Any) -> bool:
        """Check if the device is currently active (heating/cooling)."""
        resolved_state = self._resolve_state()
        power = (
            resolved_state.get("power")
            if isinstance(resolved_state, dict)
            else str(resolved_state)
        )

        if state is None or power == POWER_OFF:
            return False

        current_temp = self.native_current_temperature
        target_temp = self.native_target_temperature
        mode = self.hvac_mode

        opt = self.tado_coordinator.optimistic
        is_optimistic = (
            opt.get_zone_temperature(self._zone_id) is not None
            or opt.get_zone_overlay(self._zone_id) is not None
        )

        if is_optimistic and current_temp is not None and target_temp is not None:
            if mode == HVACMode.HEAT:
                return current_temp < target_temp
            if mode in (HVACMode.COOL, HVACMode.DRY):
                return current_temp > target_temp

        # Check activity data points if available (safe for both v3 and Tado X)
        if hasattr(state, "activity_data_points") and state.activity_data_points:
            # AC power check (primarily for v3 AC zones)
            if ac_p := getattr(state.activity_data_points, "ac_power", None):
                if hasattr(ac_p, "value"):
                    return str(ac_p.value) == POWER_ON
            # Heating power check (both v3 and Tado X)
            if (pct := parse_heating_power_pct(state)) is not None:
                return pct > 0

        if current_temp is None or target_temp is None:
            return False

        if mode == HVACMode.AUTO:
            mode = self._physical_mode()

        if mode == HVACMode.HEAT:
            return current_temp < target_temp
        return current_temp > target_temp if mode == HVACMode.COOL else True

    def _physical_mode(self) -> HVACMode:
        """Return the active mode when the reported mode is auto."""
        mode = self.hvac_mode
        return self._get_active_hvac_mode() if mode == HVACMode.AUTO else mode

    def _get_active_hvac_action(self) -> HVACAction:
        """Return the action based on current mode."""
        mode = self._physical_mode()
        if mode == HVACMode.HEAT:
            return HVACAction.HEATING
        if mode == HVACMode.COOL:
            return HVACAction.COOLING
        if mode == HVACMode.DRY:
            return HVACAction.DRYING
        return HVACAction.FAN if mode == HVACMode.FAN_ONLY else HVACAction.IDLE

    @property
    def fan_mode(self) -> str | None:
        """Return current fan mode."""
        state = self._current_state
        if state and state.setting:
            return getattr(state.setting, "fan_level", None) or getattr(
                state.setting, "fan_speed", None
            )
        return None

    @property
    def fan_modes(self) -> list[str] | None:
        """Return supported fan modes (cached)."""
        capabilities = self.tado_coordinator.data.capabilities.get(self._zone_id)
        if not capabilities:
            self.hass.async_create_task(self._async_update_capabilities())
            return None

        modes = get_ac_capabilities(capabilities)["fan_speeds"]
        return sorted(modes) if modes else None

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Set new fan mode."""
        await self.tado_coordinator.async_set_ac_setting(
            self._zone_id, "fan_speed", fan_mode
        )

    async def _async_set_fan_only_mode(self) -> None:
        """Set FAN mode with required fan settings."""
        state = self._current_state
        capabilities = await self.tado_coordinator.async_get_capabilities(self._zone_id)

        if not capabilities or not (
            fan_mode_caps := getattr(capabilities, "fan", None)
        ):
            _LOGGER.error(
                "Cannot set FAN mode for zone %d: No FAN capabilities", self._zone_id
            )
            return

        additional_fields: dict[str, Any] = {}
        setting = getattr(state, "setting", None) if state else None
        optimistic = self.tado_coordinator.optimistic
        zone_id = self._zone_id

        if fan_speeds := getattr(fan_mode_caps, "fan_speeds", None):
            additional_fields["fanSpeed"] = pick_cap_value(
                resolve_ac_attr(optimistic, zone_id, setting, "fan_speed"),
                fan_speeds,
            )

        if fan_levels := getattr(fan_mode_caps, "fan_level", None):
            additional_fields["fanLevel"] = pick_cap_value(
                resolve_ac_attr(optimistic, zone_id, setting, "fan_level"),
                fan_levels,
            )

        additional_fields |= build_swing_fields(
            fan_mode_caps,
            optimistic=optimistic,
            zone_id=zone_id,
            setting=setting,
        )

        if light_caps := getattr(fan_mode_caps, "light", None):
            additional_fields["light"] = pick_cap_value(
                getattr(setting, "light", None) if setting else None,
                light_caps,
                prefer_off=True,
            )

        await self.tado_coordinator.async_set_zone_overlay(
            zone_id=self._zone_id,
            power=POWER_ON,
            temperature=None,
            overlay_mode=OVERLAY_ROOM,
            ac_mode="FAN",
            additional_setting_fields=additional_fields,
        )

    def _mode_swing_capabilities(self, capabilities: Any) -> dict[str, list[str]]:
        """Swing fields the AC mode currently running on the zone declares."""
        mode = self._physical_mode()
        mode_key = "fan_only" if mode == HVACMode.FAN_ONLY else mode.value
        mode_caps = ac_mode_capabilities(capabilities, mode_key)
        return swing_capabilities(mode_caps)

    @property
    def swing_mode(self) -> str | None:
        """Return current swing mode."""
        capabilities = self.tado_coordinator.data.capabilities.get(self._zone_id)
        if capabilities and "swing" in self._mode_swing_capabilities(capabilities):
            optimistic = self.tado_coordinator.optimistic
            current = (
                optimistic.get_swing(self._zone_id)
                or optimistic.get_vertical_swing(self._zone_id)
                or getattr(getattr(self._current_state, "setting", None), "swing", None)
            )
            return str(current).upper() if current else None

        v_swing = self.tado_coordinator.optimistic.get_vertical_swing(self._zone_id)
        h_swing = self.tado_coordinator.optimistic.get_horizontal_swing(self._zone_id)

        if v_swing and v_swing != "OFF":
            self._store_last_state("vertical_swing", v_swing)
        if h_swing and h_swing != "OFF":
            self._store_last_state("horizontal_swing", h_swing)

        if v_swing is not None:
            return v_swing
        if h_swing is not None:
            return h_swing

        state = self._current_state
        if state and state.setting:
            v_val = getattr(state.setting, "vertical_swing", "OFF")
            h_val = getattr(state.setting, "horizontal_swing", "OFF")

            if v_val != "OFF":
                self._store_last_state("vertical_swing", v_val)
            if h_val != "OFF":
                self._store_last_state("horizontal_swing", h_val)

            return v_val if v_val != "OFF" else h_val
        return None

    @property
    def swing_modes(self) -> list[str] | None:
        """Return supported swing modes (cached)."""
        capabilities = self.tado_coordinator.data.capabilities.get(self._zone_id)
        if not capabilities:
            self.hass.async_create_task(self._async_update_capabilities())
            return None

        caps = self._mode_swing_capabilities(capabilities)
        modes = (
            caps.get("swing")
            or caps.get("vertical_swing")
            or caps.get("horizontal_swing")
        )
        return sorted(modes) if modes else None

    async def async_set_swing_mode(self, swing_mode: str) -> None:
        """Set new swing mode."""
        capabilities = await self.tado_coordinator.async_get_capabilities(self._zone_id)
        if not capabilities:
            await self.tado_coordinator.async_set_ac_setting(
                self._zone_id, "vertical_swing", swing_mode
            )
            return

        ac_caps = self._mode_swing_capabilities(capabilities)
        if "swing" in ac_caps:
            await self.tado_coordinator.async_set_ac_setting(
                self._zone_id, "swing", swing_mode
            )
            return

        tasks = []

        if swing_mode == "OFF":
            state = self._current_state
            if state and state.setting:
                self._store_last_state(
                    "vertical_swing",
                    self.tado_coordinator.optimistic.get_vertical_swing(self._zone_id)
                    or getattr(state.setting, "vertical_swing", "OFF"),
                )
                self._store_last_state(
                    "horizontal_swing",
                    self.tado_coordinator.optimistic.get_horizontal_swing(self._zone_id)
                    or getattr(state.setting, "horizontal_swing", "OFF"),
                )

            if "vertical_swing" in ac_caps:
                tasks.append(
                    self.tado_coordinator.async_set_ac_setting(
                        self._zone_id, "vertical_swing", "OFF"
                    )
                )
            if "horizontal_swing" in ac_caps:
                tasks.append(
                    self.tado_coordinator.async_set_ac_setting(
                        self._zone_id, "horizontal_swing", "OFF"
                    )
                )
        else:
            # Turning ON: Restore last known configuration
            # Default to ON if no last state recorded
            v_target = self._get_last_state("vertical_swing", "OFF")
            h_target = self._get_last_state("horizontal_swing", "OFF")

            if v_target == "OFF" and h_target == "OFF":
                v_target = "ON"  # Default fallback

            if "vertical_swing" in ac_caps:
                tasks.append(
                    self.tado_coordinator.async_set_ac_setting(
                        self._zone_id, "vertical_swing", v_target
                    )
                )
            if "horizontal_swing" in ac_caps:
                tasks.append(
                    self.tado_coordinator.async_set_ac_setting(
                        self._zone_id, "horizontal_swing", h_target
                    )
                )

        if tasks:
            await asyncio.gather(*tasks)


class TadoHeating(TadoClimateEntity):
    """Climate entity for Heating zones (V2 - cloud polling)."""

    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _attr_min_temp = PROTECTION_MODE_TEMP
    _attr_max_temp = TEMP_MAX_HEATING
    _attr_target_temperature_step = TEMP_STEP_HEATING

    def __init__(
        self, coordinator: TadoDataUpdateCoordinator, zone_id: int, zone_name: str
    ) -> None:
        """Initialize heating climate entity."""
        super().__init__(
            coordinator,
            "heating",
            zone_id,
            zone_name,
            default_temp=TEMP_DEFAULT_HEATING,
            min_temp=PROTECTION_MODE_TEMP,
        )
        self._attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]
        self._attr_unique_id = (
            f"{coordinator.config_entry.entry_id}_climate_heating_{zone_id}"
        )

    def _get_active_hvac_mode(self) -> HVACMode:
        """Return HVAC mode when power is ON."""
        return HVACMode.HEAT

    def _is_active(self, state: Any) -> bool:
        """Check if heating is active."""
        resolved_state = self._resolve_state()
        power = (
            resolved_state.get("power")
            if isinstance(resolved_state, dict)
            else str(resolved_state)
        )

        if state is None or power == POWER_OFF:
            return False

        current_temp = self.native_current_temperature
        target_temp = self.native_target_temperature

        # Optimistic state
        opt = self.tado_coordinator.optimistic
        is_optimistic = (
            opt.get_zone_temperature(self._zone_id) is not None
            or opt.get_zone_overlay(self._zone_id) is not None
        )

        if is_optimistic and current_temp is not None and target_temp is not None:
            return current_temp < target_temp

        # Heating power from API
        if hasattr(state, "activity_data_points") and state.activity_data_points:
            if (pct := parse_heating_power_pct(state)) is not None:
                return pct > 0

        if current_temp is None or target_temp is None:
            return False

        return current_temp < target_temp

    def _get_active_hvac_action(self) -> HVACAction:
        """Return current action."""
        return HVACAction.HEATING
