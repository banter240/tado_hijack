"""Constants for Tado Hijack."""

import os
from typing import Final

DOMAIN: Final = "tado_hijack"

# Library Specifics
TADO_VERSION_PATCH: Final = "0.2.2"
TADO_USER_AGENT: Final = f"HomeAssistant/{TADO_VERSION_PATCH}"

# Configuration Keys
CONF_GENERATION: Final = "generation"
CONF_FULL_CLOUD_MODE: Final = "full_cloud_mode"
CONF_LINK_LOCAL_DEVICES: Final = "link_local_devices"
CONF_PROXY_LOCAL_ENTITIES: Final = "proxy_local_entities"
CONF_FETCH_EXTENDED_DATA: Final = "fetch_extended_data"
CONF_REFRESH_TOKEN: Final = "refresh_token"
CONF_HOME_ID: Final = "home_id"
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_PRESENCE_POLL_INTERVAL: Final = "presence_poll_interval"
CONF_SLOW_POLL_INTERVAL: Final = "slow_poll_interval"
CONF_CAPABILITIES_REFRESH_INTERVAL: Final = "capabilities_refresh_interval"
CONF_PLAN_REFRESH_MAX_AGE_S: Final = "plan_refresh_max_age_s"
CONF_OFFSET_POLL_INTERVAL: Final = "offset_poll_interval"
CONF_THROTTLE_THRESHOLD: Final = "throttle_threshold"
CONF_DISABLE_POLLING_WHEN_THROTTLED: Final = "disable_polling_when_throttled"
CONF_LOG_LEVEL: Final = "log_level"
CONF_LOG_VERSION_PREFIX: Final = "log_version_prefix"
CONF_DEBOUNCE_TIME: Final = "debounce_time"
CONF_API_PROXY_URL: Final = "api_proxy_url"
CONF_PROXY_TOKEN: Final = "proxy_token"
PROXY_DOWN_MARKER: Final = "[tado-api-proxy-down]"
CONF_AUTO_API_QUOTA_PERCENT: Final = "auto_api_quota_percent"
CONF_REFRESH_AFTER_RESUME: Final = "refresh_after_resume"
CONF_REFRESH_PLANS_AFTER_RESET: Final = "refresh_plans_after_reset"
CONF_REDUCED_POLLING_ACTIVE: Final = "reduced_polling_active"
CONF_REDUCED_POLLING_START: Final = "reduced_polling_start"
CONF_REDUCED_POLLING_END: Final = "reduced_polling_end"
CONF_REDUCED_POLLING_INTERVAL: Final = "reduced_polling_interval"
CONF_CALL_JITTER_ENABLED: Final = "call_jitter_enabled"
CONF_JITTER_PERCENT: Final = "jitter_percent"
CONF_MIN_AUTO_QUOTA_INTERVAL_S: Final = "min_auto_quota_interval_s"
CONF_QUOTA_SAFETY_RESERVE: Final = "quota_safety_reserve"
CONF_SUPPRESS_REDUNDANT_CALLS: Final = "suppress_redundant_calls"
CONF_SUPPRESS_REDUNDANT_BUTTONS: Final = "suppress_redundant_buttons"
CONF_RECOVERY_CLOUD_REPLAY: Final = "recovery_cloud_replay"
CONF_INITIAL_POLL_DONE: Final = "initial_poll_done"
CONF_SIMULATED_DAILY_LIMIT: Final = "simulated_daily_limit"

# Feature Flags
CONF_FEATURE_DEW_POINT: Final = "feature_dew_point"
CONF_FEATURE_FLOW_TEMP: Final = "feature_flow_temperature_optimization"
CONF_FEATURE_ZONE_CIRCUIT: Final = "feature_zone_circuit"
CONF_FEATURE_MOLD_DETECTION: Final = "feature_mold_detection"
CONF_FEATURE_BRIDGE_FLOW_TEMP: Final = "feature_bridge_flow_temp"
CONF_BRIDGE_AUTH_KEY: Final = "bridge_auth_key"
CONF_OUTDOOR_WEATHER_ENTITY: Final = "outdoor_weather_entity"
CONF_OUTDOOR_TEMP_ENTITY: Final = "outdoor_sensor_temp"
CONF_OUTDOOR_HUMIDITY_ENTITY: Final = "outdoor_sensor_humidity"
CONF_VENTILATION_AH_THRESHOLD: Final = "ventilation_ah_threshold"
CONF_ZONE_TEMP_ENTITIES: Final = "zone_temp_entities"
CONF_ZONE_HUMIDITY_ENTITIES: Final = "zone_humidity_entities"
CONF_ZONE_WINDOW_ENTITIES: Final = "zone_window_entities"
CONF_ZONE_WINDOW_MODES: Final = "zone_window_modes"
CONF_ZONE_WINDOW_OPEN_DELAY_S: Final = "zone_window_open_delay_s"
CONF_ZONE_WINDOW_CLOSE_DELAY_S: Final = "zone_window_close_delay_s"
CONF_ZONE_WINDOW_RESUME_SCHEDULE: Final = "zone_window_resume_schedule"

# Sentinel values for the window-contact select. Neither is a stored entity.
WINDOW_SENSOR_NONE: Final = "none"
WINDOW_SENSOR_MULTIPLE: Final = "multiple"
WINDOW_SENSOR_SENTINELS: Final = frozenset({WINDOW_SENSOR_NONE, WINDOW_SENSOR_MULTIPLE})
# on means open. A lock's on means unlocked, so it is not a contact.
WINDOW_CONTACT_DEVICE_CLASSES: Final[frozenset[str]] = frozenset(
    {"door", "window", "opening"}
)

# Window handler modes (select options, persisted per zone)
WINDOW_MODE_DIRECT: Final = "direct"
WINDOW_MODE_TIMEOUT: Final = "timeout"  # Was: timeout_on_open (renamed for clarity)
# Note: timeout_on_close was removed (never upstreamed, deprecated).
WINDOW_MODES: Final = {
    WINDOW_MODE_DIRECT,
    WINDOW_MODE_TIMEOUT,
}
# Display order for the mode select entity.
WINDOW_MODE_OPTIONS: Final[list[str]] = [
    WINDOW_MODE_DIRECT,
    WINDOW_MODE_TIMEOUT,
]
CONF_WINDOW_RESUME_BATCH: Final = "window_resume_batch"
CONF_WINDOW_RESUME_BATCH_S: Final = "window_resume_batch_s"
DEFAULT_WINDOW_RESUME_BATCH: Final = True
DEFAULT_WINDOW_RESUME_BATCH_S: Final = 120
MIN_WINDOW_RESUME_BATCH_S: Final = 0
MAX_WINDOW_RESUME_BATCH_S: Final = 3600
DEFAULT_WINDOW_DELAY_S: Final = 0
DEFAULT_ZONE_WINDOW_RESUME_SCHEDULE: Final = True
MAX_WINDOW_DELAY_S: Final = 3600
# The bridge uploads the local setpoint about two minutes later.
CONF_LINKED_RESUME_DELAY_S: Final = "linked_resume_delay_s"
DEFAULT_LINKED_RESUME_DELAY_S: Final = 120
MAX_LINKED_RESUME_DELAY_S: Final = 3600
MAX_WINDOW_CONTACTS: Final = 8
WINDOW_CONTACTS: Final = "window_contacts"
CONF_CLOUD_OPEN_WINDOW_TIMEOUT_MIN: Final = "cloud_open_window_timeout_min"
DEFAULT_CLOUD_OPEN_WINDOW_TIMEOUT_MIN: Final = 15
MIN_CLOUD_OPEN_WINDOW_TIMEOUT_MIN: Final = 0
MAX_CLOUD_OPEN_WINDOW_TIMEOUT_MIN: Final = 1440
CONF_OFFSET_CAL_INTERVAL: Final = "offset_cal_interval"
CONF_OFFSET_CAL_SPREAD_THRESHOLD: Final = "offset_cal_spread_threshold"
CONF_ZONE_OFFSET_CAL_INTERVALS: Final = "zone_offset_cal_intervals"
CONF_ZONE_OFFSET_CAL_THRESHOLDS: Final = "zone_offset_cal_thresholds"
CONF_OFFSET_CAL_SEND_COOLDOWN_S: Final = "offset_cal_send_cooldown_s"
CONF_OFFSET_CAL_WINDOW_SETTLE_S: Final = "offset_cal_window_settle_s"

# Offset auto-calibration defaults
DEFAULT_OFFSET_CAL_SPREAD_THRESHOLD: Final = 0.5  # deg C min deviation before write
DEFAULT_OFFSET_CAL_SEND_COOLDOWN_S: Final = 300
DEFAULT_OFFSET_CAL_WINDOW_SETTLE_S: Final = 300
MIN_OFFSET_CAL_COOLDOWN_S: Final = 0
MAX_OFFSET_CAL_COOLDOWN_S: Final = 3600

# Logging Levels
LOG_LEVELS: Final[list[str]] = ["DEBUG", "INFO", "WARNING", "ERROR"]
DEFAULT_LOG_LEVEL: Final = "INFO"
DEFAULT_LOG_VERSION_PREFIX: Final = True

# [DUMMY_HOOK]
# Enable dummy zones for development/testing via environment variable
# Set TADO_ENABLE_DUMMIES=true before starting Home Assistant
CONF_ENABLE_DUMMY_ZONES: Final = (
    os.getenv("TADO_ENABLE_DUMMIES", "false").lower() == "true"
)

# API Limits & Thresholds
API_QUOTA_STANDARD: Final = 1000
API_QUOTA_PROXY: Final = 3000

# HTTP Status Codes
HTTP_BAD_REQUEST: Final = 400
HTTP_UNAUTHORIZED: Final = 401
HTTP_FORBIDDEN: Final = 403
HTTP_NOT_FOUND: Final = 404
HTTP_UNPROCESSABLE_ENTITY: Final = 422
HTTP_TOO_MANY_REQUESTS: Final = 429

# Hardware Generations
GEN_CLASSIC: Final = "classic"  # V2/V3 (GW/IB01/GW01) - Classic API
GEN_X: Final = "x"  # Tado X (IB02) - Hops API

# Device registry identifier field counts.
IDENTIFIER_NS_VALUE: Final = 2  # HA (namespace, value)
IDENTIFIER_DOMAIN_KIND_VALUE: Final = (
    3  # HomeKit Controller legacy (domain, kind, value)
)

# A cloud sample older than this is not the live room. The stamp belongs to
# the sample, so a slow poll does not age a fresh reading. No stamp stays
# visible: the age cannot be shown.
ZONE_SAMPLE_MAX_AGE_S: Final = 4 * 60 * 60

# Room states older than two zone polls are not the live room. The floor
# keeps a short, jittered interval from flapping.
ZONE_STATES_STALE_FLOOR_S: Final = 300

# Select token. This heating zone does not call a boiler driver.
CIRCUIT_UNASSIGNED: Final = "none"

# One driver is the normal home. The room select and the per-room reads
# exist only when a zone can call more than one.
MIN_BOILER_DRIVERS_FOR_SELECT: Final = 2

# Default Intervals
DEFAULT_SCAN_INTERVAL: Final = 1800  # 30 minutes (Zone States)
DEFAULT_PRESENCE_POLL_INTERVAL: Final = 43200  # 12 hours
DEFAULT_SLOW_POLL_INTERVAL: Final = 86400  # 24 hours (Hardware Metadata)
# Absent key follows the hardware sync. 0 refetches only a zone with no copy.
DEFAULT_CAPABILITIES_REFRESH_INTERVAL: Final = DEFAULT_SLOW_POLL_INTERVAL
# 0 fetches every zone on each quota reset while that switch is on.
DEFAULT_PLAN_REFRESH_MAX_AGE_S: Final = 0
DEFAULT_OFFSET_POLL_INTERVAL: Final = 0  # Disabled by default
DEFAULT_OFFSET_CAL_INTERVAL: Final = "off"
DEFAULT_AUTO_API_QUOTA_PERCENT: Final = 80  # Use 80% of daily quota by default
DEFAULT_DEBOUNCE_TIME: Final = 5  # Seconds
DEFAULT_THROTTLE_THRESHOLD: Final = 20  # Reserve last 20 calls for external use
DEFAULT_REFRESH_AFTER_RESUME: Final = True  # Refresh state after resume schedule
DEFAULT_REFRESH_PLANS_AFTER_RESET: Final = False
DEFAULT_REDUCED_POLLING_START: Final = "22:00"
DEFAULT_REDUCED_POLLING_END: Final = "07:00"
DEFAULT_REDUCED_POLLING_INTERVAL: Final = 3600  # 1 hour
DEFAULT_JITTER_PERCENT: Final = 10.0  # 10% variation (+/- 10%)
DEFAULT_MIN_AUTO_QUOTA_INTERVAL_S: Final = 20  # Default minimum interval for auto quota
DEFAULT_QUOTA_SAFETY_RESERVE: Final = 2  # API calls reserved for reset window (12-13h)
DEFAULT_SIMULATED_DAILY_LIMIT: Final = 0  # Experimental quota mock, 0 = off
DEFAULT_SUPPRESS_REDUNDANT_CALLS: Final = False  # Opt-in redundancy suppression
DEFAULT_RECOVERY_CLOUD_REPLAY: Final = (
    True  # Replay cloud-only features via cloud on recovery
)
DEFAULT_SUPPRESS_REDUNDANT_BUTTONS: Final = (
    False  # Opt-in button redundancy suppression
)

# Feature Flag Defaults (on unless noted — zero cost when unused).
# Reverse linking is the default: the climate stays created in HomeKit
# Device (V3) or Matter (Tado X), and those entities are copied here.
DEFAULT_LINK_LOCAL_DEVICES: Final = False
DEFAULT_PROXY_LOCAL_ENTITIES: Final = True
DEFAULT_FEATURE_DEW_POINT: Final = True
DEFAULT_FEATURE_FLOW_TEMP: Final = False
DEFAULT_FEATURE_ZONE_CIRCUIT: Final = False
DEFAULT_FEATURE_MOLD_DETECTION: Final = True
DEFAULT_FEATURE_BRIDGE_FLOW_TEMP: Final = False
# Floor for the authKey bridge poll. The call is outside the OAuth quota,
# but a misconfigured key must not turn into a tight retry loop.
BRIDGE_WIRING_MIN_POLL_S: Final = 300
DEFAULT_VENTILATION_AH_THRESHOLD: Final = 1.0  # g/m³

# Quota Safety Reserve Limits
MIN_QUOTA_SAFETY_RESERVE: Final = 0  # 0 = disabled (not recommended)
MAX_QUOTA_SAFETY_RESERVE: Final = 50

# Minimums (0 = no periodic poll / disabled)
MIN_SCAN_INTERVAL: Final = 0
MIN_SLOW_POLL_INTERVAL: Final = 0
MIN_OFFSET_POLL_INTERVAL: Final = 0
MIN_DEBOUNCE_TIME: Final = 1
MIN_AUTO_QUOTA_INTERVAL_S: Final = 5  # Absolute minimum for dynamic polling (standard)
MIN_PROXY_INTERVAL_S: Final = 120  # Minimum for proxy usage
MAX_AUTO_QUOTA_INTERVAL_S: Final = 43200  # Maximum 12 hours (in seconds)
MAX_API_QUOTA: Final = 5000  # Default Tado daily limit

# Timing & Logic
SECONDS_PER_HOUR: Final = 3600
SECONDS_PER_DAY: Final = 86400
API_RESET_MIDPOINT_MINUTE: Final = 30  # Normalized minute stored in UTC reset history
RATELIMIT_SMOOTHING_ALPHA: Final = 0.3  # Exponential moving average factor
OPTIMISTIC_GRACE_PERIOD_S: Final = 30
PROTECTION_MODE_TEMP: Final = 5.0  # Minimum safe temperature for manual override
BOOST_MODE_TEMP: Final = 25.0  # Temperature for Boost All
BATCH_LINGER_S: Final = 1.0  # Time to wait for more commands in batch
RECOVERY_BATCH_DEBOUNCE_S: Final = (
    0.2  # Debounce window for simultaneous TRV recoveries
)
RESUME_REFRESH_DELAY_S: Final = (
    1.0  # Grace period to collect multiple resumes before refresh
)
INITIAL_RATE_LIMIT_GUESS: Final = 100  # Pessimistic initial guess
MIN_OWD_TIMEOUT_MIN: Final = 5  # Minimum open window detection timeout in minutes
MIN_OWD_TIMEOUT_S: Final = MIN_OWD_TIMEOUT_MIN * 60  # 300 seconds
TEMP_TOLERANCE: Final = 0.1  # Tolerance for temperature float comparisons (degrees)
TEMP_STRICT_TOLERANCE: Final = 0.01  # Strict tolerance for offset/away-temp checks
HOME_ID_MIN_DIGITS: Final = 6  # Home IDs are 6+ digit integers
SERIAL_SHORT_LENGTH: Final = 6  # Short serial number uses last 6 characters
SLOW_POLL_CYCLE_S: Final = 86400  # 24 Hours in seconds

# Zone Types
ZONE_TYPE_HEATING: Final = "HEATING"
ZONE_TYPE_HOT_WATER: Final = "HOT_WATER"
ZONE_TYPE_AIR_CONDITIONING: Final = "AIR_CONDITIONING"

# AC modes: AUTO, DRY and FAN run without a target temperature, COOL and HEAT need one.
AC_MODES: Final = ("AUTO", "COOL", "DRY", "FAN", "HEAT")
AC_MODES_NO_TEMP: Final = frozenset({"AUTO", "DRY", "FAN"})
AC_MODES_NEED_TEMP: Final = frozenset(AC_MODES) - AC_MODES_NO_TEMP

# Classic v2 active timetable (GET/PUT zones/{id}/schedule/activeTimetable).
# Per zone, classic only. Tado X has no switch; the week is seven weekdays.
TIMETABLE_ONE_DAY: Final = "ONE_DAY"
TIMETABLE_THREE_DAY: Final = "THREE_DAY"
TIMETABLE_SEVEN_DAY: Final = "SEVEN_DAY"
TIMETABLE_TYPE_TO_ID: Final[dict[str, int]] = {
    TIMETABLE_ONE_DAY: 0,
    TIMETABLE_THREE_DAY: 1,
    TIMETABLE_SEVEN_DAY: 2,
}
TIMETABLE_ID_TO_TYPE: Final[dict[int, str]] = {
    value: key for key, value in TIMETABLE_TYPE_TO_ID.items()
}
TIMETABLE_SELECT_OPTIONS: Final[list[str]] = [
    key.lower() for key in TIMETABLE_TYPE_TO_ID
]
# Not an API timetable. The home select shows it when cached zones disagree.
TIMETABLE_SELECT_MIXED: Final = "mixed"
TIMETABLE_HOME_SELECT_OPTIONS: Final[list[str]] = [
    *TIMETABLE_SELECT_OPTIONS,
    TIMETABLE_SELECT_MIXED,
]
TIMETABLE_ZONE_TYPES: Final[set[str]] = {ZONE_TYPE_HEATING, ZONE_TYPE_HOT_WATER}

# Reserved IDs for things that aren't normal Tado rooms/zones.
#
# Tado X synthetic IDs (real hardware, just not exposed as zones by the API):
#   9000-9099  single-instance features (hot water programmer etc.)
#   9100-9199  multi-instance features (future ACs etc. if the API ever supports it)
TADOX_VIRTUAL_HOT_WATER_ZONE_ID: Final = 9001

# Pure test dummies. No real hardware.
DUMMY_HOME_ID: Final = "DUMMY_HOME"
DUMMY_ZONE_ID_HOT_WATER: Final = 9999
DUMMY_ZONE_ID_AC: Final = 9998
DUMMY_ZONE_ID_TADOX_HOT_WATER: Final = (
    9997  # Dedicated test dummy for Tado X hot water (Hops behavior)
)

# Zone Mode States
ZONE_MODE_SCHEDULE: Final = "schedule"
ZONE_MODE_OFF: Final = "off"
ZONE_MODE_BOOST: Final = "boost"
ZONE_MODE_MANUAL: Final = "manual"
ZONE_MODE_MIXED: Final = "mixed"

# Power States
POWER_ON: Final = "ON"
POWER_OFF: Final = "OFF"

# Magic Values
OFF_MAGIC_TEMP: Final = (
    -1.0
)  # Magic temperature value to signal OFF mode in merged overlays

# Temperature Limits
TEMP_MAX_HEATING: Final = 25.0  # classic TRV limit
TEMP_MAX_HEATING_X: Final = 30.0
TEMP_MIN_HOT_WATER: Final = 30.0
TEMP_MAX_HOT_WATER: Final = 65.0
TEMP_MAX_HOT_WATER_OVERRIDE: Final = 70.0  # Absolute limit for HW sliders
TEMP_MIN_AC: Final = 16.0
TEMP_MAX_AC: Final = 30.0
TEMP_MIN_PROXY: Final = 5.0
TEMP_MAX_PROXY: Final = 30.0
TEMP_DEFAULT_HEATING: Final = 21.0
TEMP_DEFAULT_HOT_WATER: Final = 30.0
TEMP_DEFAULT_AC: Final = 22.0

# Temperature Steps
TEMP_STEP_HEATING: Final = 0.5
TEMP_STEP_HOT_WATER: Final = 1.0
TEMP_STEP_AC: Final = 1.0
DEFAULT_OVERLAY_DURATION_S: Final = 1800  # Timer length when duration is omitted

# Overlay/Termination Types
OVERLAY_MANUAL: Final = "manual"
OVERLAY_TIMER: Final = "timer"
OVERLAY_AUTO: Final = "auto"
OVERLAY_NEXT_BLOCK: Final = "next_block"
OVERLAY_PRESENCE: Final = "presence"
OVERLAY_ROOM: Final = "room"
TERMINATION_MANUAL: Final = "MANUAL"
TERMINATION_TIMER: Final = "TIMER"
TERMINATION_TADO_MODE: Final = "TADO_MODE"
TERMINATION_NEXT_TIME_BLOCK: Final = "NEXT_TIME_BLOCK"

# Enum vocabularies the integration understands. Anything else triggers a
# one-time warning at the parse boundary so API drift surfaces in the log
# instead of silently degrading to a fallback.
KNOWN_PRESENCE_STATES: Final[frozenset[str]] = frozenset({"HOME", "AWAY"})
KNOWN_CONNECTION_STATES: Final[frozenset[str]] = frozenset(
    {"CONNECTED", "DISCONNECTED"}
)
KNOWN_POWER_STATES: Final[frozenset[str]] = frozenset({POWER_ON, POWER_OFF})
KNOWN_TERMINATION_TYPES: Final[frozenset[str]] = frozenset(
    {
        TERMINATION_MANUAL,
        TERMINATION_TIMER,
        TERMINATION_TADO_MODE,
        TERMINATION_NEXT_TIME_BLOCK,
    }
)

# Service vocabulary for the Classic device-override default. The service
# speaks in modes (manual / next_block / timer); the API in termination
# types. One map, both directions — the reader and the writer must never
# drift apart. TADO_MODE and NEXT_TIME_BLOCK both mean "until the next
# schedule block" (the API sends whichever spelling the account prefers).
DEVICE_OVERRIDE_MODES: Final[dict[str, str]] = {
    "manual": TERMINATION_MANUAL,
    "next_block": TERMINATION_TADO_MODE,
    "timer": TERMINATION_TIMER,
}
DEVICE_OVERRIDE_MODE_BY_TERMINATION: Final[dict[str, str]] = {
    TERMINATION_MANUAL: "manual",
    TERMINATION_TADO_MODE: "next_block",
    TERMINATION_NEXT_TIME_BLOCK: "next_block",
    TERMINATION_TIMER: "timer",
}

# Auto API Quota
API_RESET_DEFAULT_UTC_HOUR: Final = 11  # Default reset hour in UTC
API_RESET_MIN_PERCENT: Final = (
    0.80  # Minimum % to consider valid reset (guards against throttled 0→1 edge case)
)
API_RESET_MIN_PLANNING_HOURS: Final = 20  # Minimum hours to plan ahead (conservative)
API_RESET_PATTERN_THRESHOLD: Final = 2  # Consecutive resets needed to learn pattern
API_RESET_HISTORY_SIZE: Final = 5  # Number of resets to keep in history
THROTTLE_RECOVERY_INTERVAL_S: Final = 900  # 15 minutes (Recovery check when throttled)
# Exponential backoff after a transient fetch error: 300 s doubling per
# consecutive failure, capped at TRANSIENT_BACKOFF_MAX_FACTOR.
TRANSIENT_BACKOFF_START_S: Final = 300
TRANSIENT_BACKOFF_MAX_FACTOR: Final = 8
RETRY_AFTER_MIN_S: Final = 30
RETRY_AFTER_MAX_S: Final = 86400  # 24h
RETRY_AFTER_DEFAULT_S: Final = THROTTLE_RECOVERY_INTERVAL_S

# Service Names
SERVICE_MANUAL_POLL = "manual_poll"
SERVICE_RESUME_ALL_SCHEDULES = "resume_all_schedules"
SERVICE_TURN_OFF_ALL_ZONES = "turn_off_all_zones"
SERVICE_BOOST_ALL_ZONES = "boost_all_zones"
SERVICE_SET_MODE = "set_mode"
SERVICE_SET_DEFAULT_MANUAL_DURATION = "set_default_manual_duration"
SERVICE_SET_DEVICE_OVERRIDE_DEFAULT = "set_device_override_default"
SERVICE_GET_DEVICE_OVERRIDE_DEFAULT = "get_device_override_default"
SERVICE_SET_MODE_ALL = "set_mode_all_zones"
SERVICE_SET_WATER_HEATER_MODE = "set_water_heater_mode"
SERVICE_ADD_METER_READING = "add_meter_reading"
SERVICE_SET_SCHEDULE = "set_schedule"


# Device Capabilities
CAPABILITY_INSIDE_TEMP: Final = "INSIDE_TEMPERATURE_MEASUREMENT"
TEMP_OFFSET_ATTR: Final = "temperatureOffset"

DEVICE_TYPE_MAP: Final[dict[str, str]] = {
    "GW": "Gateway (V2)",
    "IB01": "Internet Bridge",
    "IB02": "Bridge X",
    "GW01": "Internet Bridge (Gateway)",
    "VA01": "Smart Radiator Thermostat",
    "VA02": "Smart Radiator Thermostat",
    "VA04": "Smart Radiator Thermostat X",
    "RU01": "Smart Thermostat",
    "RU02": "Smart Thermostat",
    "RU04": "Smart Thermostat X",
    "WR02": "Wireless Receiver",
    "TR04": "Wireless Receiver X",
    "PR04": "Wireless Receiver X",
    "BU01": "Smart Radiator Thermostat (Vertical)",
    "SU04": "Temperature Sensor X",
    "SU05": "Temperature Sensor X",
}


# Helper to extract device type keys from map (validates existence)
def _get_device_type(code: str) -> str:
    """Get device type code from map (validates it exists)."""
    if code not in DEVICE_TYPE_MAP:
        raise ValueError(f"Device type {code} not in DEVICE_TYPE_MAP")
    return code


# Commonly used device type codes (derived from map keys, no duplication)
DEVICE_TYPE_GW: Final = _get_device_type("GW")
DEVICE_TYPE_IB01: Final = _get_device_type("IB01")
DEVICE_TYPE_IB02: Final = _get_device_type("IB02")
DEVICE_TYPE_PR04: Final = _get_device_type("PR04")
DEVICE_TYPE_GW01: Final = _get_device_type("GW01")
DEVICE_TYPE_VA01: Final = _get_device_type("VA01")
DEVICE_TYPE_RU01: Final = _get_device_type("RU01")

# Device type patterns
# Tado X devices end with 04 (VA04, RU04, TR04, SU04, PR04).
# Second-generation hardware ends with 05 (SU05).
DEVICE_SUFFIXES_TADO_X: Final[tuple[str, ...]] = ("04", "05")
DEVICE_PREFIX_BRIDGE: Final = "IB"  # Bridge devices start with IB (IB01, IB02)

CLASSIC_BRIDGE_DEVICE_TYPES: Final[frozenset[str]] = frozenset(
    {DEVICE_TYPE_GW, DEVICE_TYPE_IB01, DEVICE_TYPE_GW01}
)
TADOX_BRIDGE_DEVICE_TYPES: Final[frozenset[str]] = frozenset(
    {DEVICE_TYPE_IB02, DEVICE_TYPE_PR04}
)
INTERNET_BRIDGE_DEVICE_TYPES: Final[frozenset[str]] = frozenset(
    {DEVICE_TYPE_GW, DEVICE_TYPE_IB01, DEVICE_TYPE_IB02, DEVICE_TYPE_GW01}
)


def bridge_model_name(device_type: str | None) -> str | None:
    """Friendly model for a bridge-scoped device."""
    return DEVICE_TYPE_MAP.get(device_type, device_type) if device_type else None


def bridge_display_name(device_type: str | None, short_serial: str) -> str:
    """HA device name. Internet Bridges keep their existing name."""
    if device_type in INTERNET_BRIDGE_DEVICE_TYPES:
        return f"tado Internet Bridge {short_serial}"
    model = bridge_model_name(device_type) or "Bridge"
    return f"tado {model} {short_serial}"


# Diagnostics Redaction
# Visible serial form is the first 2 characters, "...", and the last 5.
SERIAL_REDACT_HEAD: Final = 2
SERIAL_REDACT_TAIL: Final = 5
SERIAL_REDACT_MARK: Final = "..."
DIAGNOSTICS_REDACTED_PLACEHOLDER: Final = "**REDACTED**"
DIAGNOSTICS_TO_REDACT_CONFIG_KEYS: Final = {
    CONF_REFRESH_TOKEN,
    CONF_BRIDGE_AUTH_KEY,
    "user_code",
    "home_id",
}
DIAGNOSTICS_TO_REDACT_DATA_KEYS: Final = {
    "email",
    "username",
    "password",
    "refresh_token",
    "access_token",
    "homeId",
    "userId",
    "shortSerialNo",
    "macAddress",
    "latitude",
    "longitude",
}
