"""Pydantic models for Tado X aligned with original v3 parser structures."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field, model_validator

from ..const import CAPABILITY_INSIDE_TEMP, SERIAL_SHORT_LENGTH
from ..helpers.utils import field_value

# --- Helper for nested activityDataPoints (v3 compatibility) ---


class HopsHeatingPower(BaseModel):
    """Heating power percentage."""

    percentage: int


# --- Helper for nested characteristics (v3 compatibility) ---


class HopsCharacteristics(BaseModel):
    """Simulates v3 characteristics structure."""

    capabilities: list[str] = []


# --- Hops Internal Components ---


class TadoXAutoAdaptation(BaseModel):
    """Auto adaptation settings for flow temperature optimization."""

    enabled: bool = False
    max_flow_temperature: float | None = Field(default=None, alias="maxFlowTemperature")


class TadoXFlowTempConstraints(BaseModel):
    """Valid range for the max flow temperature."""

    min: float = 20
    max: float = 75


class TadoXFlowTempSettings(BaseModel):
    """Flow temperature optimization settings (requires OpenTherm device)."""

    max_flow_temperature: float | None = Field(default=None, alias="maxFlowTemperature")
    max_flow_temperature_constraints: TadoXFlowTempConstraints = Field(
        default_factory=TadoXFlowTempConstraints,
        alias="maxFlowTemperatureConstraints",
    )
    open_therm_device_serial_number: str | None = Field(
        default=None, alias="openThermDeviceSerialNumber"
    )
    has_multiple_boiler_control_devices: bool = Field(
        default=False, alias="hasMultipleBoilerControlDevices"
    )
    auto_adaptation: TadoXAutoAdaptation = Field(
        default_factory=TadoXAutoAdaptation, alias="autoAdaptation"
    )


class HopsConnection(BaseModel):
    """Model for device connection state."""

    state: str  # "CONNECTED" or "DISCONNECTED"
    # Future: Add timestamp or other fields if API provides them


class HopsTemperature(BaseModel):
    """Model for temperature values."""

    value: float

    @property
    def celsius(self) -> float:
        """Compatibility property for v3 code that expects .celsius attribute."""
        return self.value


class HopsHumidity(BaseModel):
    """Model for humidity values."""

    percentage: float


class HopsSensorData(BaseModel):
    """Model for room sensor data points."""

    inside_temperature: HopsTemperature = Field(alias="insideTemperature")
    humidity: HopsHumidity


class HopsSetting(BaseModel):
    """Model for room settings."""

    power: str
    temperature: HopsTemperature | None = None
    mode: str | None = None  # AC mode if present (COOL, HEAT, DRY, FAN, AUTO)
    type: str | None = None  # Setting type (HEATING, AIR_CONDITIONING)
    fan_level: str | None = Field(None, alias="fanLevel")
    fan_speed: str | None = Field(None, alias="fanSpeed")
    vertical_swing: str | None = Field(None, alias="verticalSwing")
    horizontal_swing: str | None = Field(None, alias="horizontalSwing")


class NextTimeBlock(BaseModel):
    """Model for next time block in schedule."""

    start: str  # ISO datetime format


class NextScheduleChangeSetting(BaseModel):
    """Model for next schedule change setting."""

    power: str | None = None
    temperature: HopsTemperature | None = None


class NextScheduleChange(BaseModel):
    """Model for next schedule change."""

    start: str  # ISO datetime format
    setting: NextScheduleChangeSetting


class ManualControlTermination(BaseModel):
    """Model for manual control termination (boost mode, overlay)."""

    type: str
    remaining_time_in_seconds: int | None = Field(None, alias="remainingTimeInSeconds")
    projected_expiry: str | None = Field(None, alias="projectedExpiry")  # ISO datetime


# --- Implementation for Rooms (Operational) ---


# expiryInSeconds carries a Unix epoch despite its name.
_UNIX_EPOCH_FLOOR = 1_000_000_000


def _parse_expiry(value: Any) -> datetime | None:
    """Expiry as UTC. An ISO stamp without zone is taken as UTC."""
    if isinstance(value, int | float) and value > _UNIX_EPOCH_FLOOR:
        return datetime.fromtimestamp(value, UTC)
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _open_window_active(ow: Any) -> bool:
    """Open while activated, or while the projected expiry is still ahead.

    A room reports openWindow with activated=False while a detection is
    projected to end in the future; the expiry is what says it is open (#232).
    """
    if field_value(ow, "activated"):
        return True
    now = datetime.now(UTC)
    return any(
        (expiry := _parse_expiry(field_value(ow, key))) is not None and expiry > now
        for key in ("projectedExpiry", "expiryInSeconds")
    )


class TadoXZoneState(BaseModel):
    """Standardized Tado X Zone State matching v3 naming and structure."""

    room_id: int = Field(alias="id")
    name: str
    sensor_data_points: HopsSensorData | None = Field(None, alias="sensorDataPoints")
    setting: HopsSetting
    heating_power: HopsHeatingPower | None = Field(None, alias="heatingPower")
    connection: HopsConnection | None = None
    open_window: Any | None = Field(None, alias="openWindow")
    manual_control_termination: ManualControlTermination | None = Field(
        None, alias="manualControlTermination"
    )
    next_time_block: NextTimeBlock | None = Field(None, alias="nextTimeBlock")
    next_schedule_change: NextScheduleChange | None = Field(
        None, alias="nextScheduleChange"
    )
    boost_mode: ManualControlTermination | None = Field(None, alias="boostMode")
    balance_control: str | None = Field(None, alias="balanceControl")

    # Duck-Typing Properties for original v3 sensors
    @property
    def current_temp(self) -> float | None:
        """Return current temperature."""
        if not self.sensor_data_points:
            return None
        return self.sensor_data_points.inside_temperature.value

    @property
    def current_humidity(self) -> float | None:
        """Return current humidity."""
        if not self.sensor_data_points:
            return None
        return self.sensor_data_points.humidity.percentage

    @property
    def power(self) -> str:
        """Return power state."""
        return self.setting.power

    @property
    def connection_state(self) -> str:
        """Return connection state."""
        return self.connection.state if self.connection else "UNKNOWN"

    @property
    def open_window_detected(self) -> bool:
        """Return whether an open window is detected (#232)."""
        return _open_window_active(ow) if (ow := self.open_window) else False

    @property
    def overlay_active(self) -> bool:
        """Return whether a manual overlay is active."""
        return self.manual_control_termination is not None

    @property
    def activity_data_points(self) -> Any:
        """V3 compatibility wrapper."""

        class ActivityDataPoints:
            def __init__(self, heating_power: HopsHeatingPower | None):
                self.heating_power = heating_power

        return ActivityDataPoints(self.heating_power)


# --- Implementation for Devices (Metadata) ---


class TadoXDevice(BaseModel):
    """Standardized Tado X Device matching v3 naming."""

    serial_no: str = Field(alias="serialNumber")
    device_type: str = Field(alias="type")
    current_fw_version: str = Field(alias="firmwareVersion")
    connection: HopsConnection
    battery_state: str | None = Field(None, alias="batteryState")
    child_lock_enabled: bool | None = Field(None, alias="childLockEnabled")
    characteristics: HopsCharacteristics = Field(default_factory=HopsCharacteristics)
    temperature_offset: float | None = Field(None, alias="temperatureOffset")
    # Plain string on X (e.g. "CALIBRATED"), unlike classic's
    # mountingStateWithError {value, timestamp} object.
    mounting_state: str | None = Field(None, alias="mountingState")

    @model_validator(mode="after")
    def _infer_capabilities(self) -> TadoXDevice:
        """Infer v3-style capabilities from available device data fields."""
        if self.temperature_offset is not None:
            caps = self.characteristics.capabilities
            if CAPABILITY_INSIDE_TEMP not in caps:
                self.characteristics.capabilities = [*caps, CAPABILITY_INSIDE_TEMP]
        return self

    @property
    def short_serial_no(self) -> str:
        """Return short serial number (last 6 characters) for device identification."""
        return (
            self.serial_no[-SERIAL_SHORT_LENGTH:]
            if len(self.serial_no) >= SERIAL_SHORT_LENGTH
            else self.serial_no
        )

    @property
    def connection_state(self) -> Any:
        """Match v3 Enum structure (obj.connection_state.value)."""
        return type("State", (), {"value": self.connection.state == "CONNECTED"})


class HopsRoomSnapshot(BaseModel):
    """Model for a room snapshot within roomsAndDevices."""

    room_id: int = Field(alias="roomId")
    room_name: str = Field(alias="roomName")
    devices: list[TadoXDevice]


class HopsRoomsAndDevicesResponse(BaseModel):
    """Model for full roomsAndDevices response."""

    rooms: list[HopsRoomSnapshot]
    other_devices: list[TadoXDevice] = Field(alias="otherDevices")


class _HotWaterSetting:
    def __init__(self, power: str) -> None:
        self.power = power


def is_hot_water_boost(raw_state: str) -> bool:
    """Active boost overlay: the tado app sends `BOOST`, own writes read back `BOOST_ON`."""
    normalized = (raw_state or "").strip().upper()
    return normalized.startswith("BOOST") and normalized != "BOOST_OFF"


def auto_adaptation_enabled(value: Any) -> bool | None:
    """Enabled flag from an autoAdaptation object. A bare bool must not be truthy-parsed."""
    if isinstance(value, dict):
        enabled = value.get("enabled")
        return None if enabled is None else bool(enabled)
    return value if isinstance(value, bool) else None


KNOWN_PROGRAMMER_STATES: frozenset[str] = frozenset(
    {"SCHEDULE_ON", "SCHEDULE_OFF", "BOOST", "BOOST_ON", "BOOST_OFF"}
)


def fold_written_flow_temp(
    settings: TadoXFlowTempSettings | None, payload: dict[str, Any]
) -> TadoXFlowTempSettings | None:
    """Fold written flow-temp fields into cached settings (SSOT for #215).

    The regular poll never re-reads the flow endpoint, so after the
    optimistic grace expires the entities would fall back to the
    pre-write cached value. Returns the folded settings, or ``None``
    when there is nothing to fold; callers assign the result to their
    cache or live-data slot. Never mutates the input object.

    A GET already in flight when the write lands can still overwrite
    the fold with its (older) server view; the next slow-track GET
    settles it. Known, accepted window (#215).
    """
    if settings is None:
        return None
    patch = payload or {}
    max_temp = patch.get("maxFlowTemperature")
    enabled = auto_adaptation_enabled(patch.get("autoAdaptation"))
    if max_temp is None and enabled is None:
        return settings
    replacements: dict[str, Any] = {}
    if max_temp is not None:
        replacements["max_flow_temperature"] = float(max_temp)
    if enabled is not None:
        adapted = (
            settings.auto_adaptation.max_flow_temperature
            if settings.auto_adaptation
            else None
        )
        replacements["auto_adaptation"] = TadoXAutoAdaptation.model_construct(
            enabled=bool(enabled), max_flow_temperature=adapted
        )
    return settings.model_copy(update=replacements)


class TadoXHotWaterState(BaseModel):
    """State for the Tado X domestic hot water programmer (Hops)."""

    state: str
    next_state_change: str | None = Field(None, alias="nextStateChange")
    setpoint: Any | None = None
    setpoint_constraints: Any | None = Field(None, alias="setpointConstraints")

    @property
    def is_controllable(self) -> bool:
        """True when state is a real programmer mode (not empty / NONE)."""
        return (self.state or "").strip().upper() not in ("", "NONE")

    @property
    def overlay_active(self) -> bool:
        return not self.state.startswith("SCHEDULE_")

    @property
    def schedule_on(self) -> bool:
        """True when the programmer is in a scheduled-on block."""
        return (self.state or "").strip().upper() == "SCHEDULE_ON"

    @property
    def is_boost(self) -> bool:
        return is_hot_water_boost(self.state)

    @property
    def setting(self) -> _HotWaterSetting:
        power = "OFF" if self.overlay_active else "ON"
        return _HotWaterSetting(power)
