"""Tado Hijack Integration."""

from __future__ import annotations

import inspect
import logging
from functools import partial
from typing import TYPE_CHECKING

from homeassistant.const import CONF_SCAN_INTERVAL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from tadoasync import TadoAuthenticationError

from .const import (
    API_QUOTA_STANDARD,
    CONF_API_PROXY_URL,
    CONF_HOME_ID,
    CONF_INITIAL_POLL_DONE,
    CONF_LOG_LEVEL,
    CONF_LOG_VERSION_PREFIX,
    CONF_PROXY_TOKEN,
    CONF_REFRESH_TOKEN,
    DEFAULT_LOG_LEVEL,
    DEFAULT_LOG_VERSION_PREFIX,
    DEFAULT_SCAN_INTERVAL,
    HTTP_BAD_REQUEST,
    HTTP_UNAUTHORIZED,
)
from .coordinator import TadoDataUpdateCoordinator
from .entity import sync_shared_room_device_names
from .helpers.auth_manager import persist_refresh_token
from .helpers.client import TadoHijackClient
from .helpers.device_link import home_device_key
from .helpers.device_linker import (
    detach_home_from_local_bridges,
    ensure_bridge_devices,
    release_foreign_devices,
    retire_empty_home_device,
)
from .helpers.logging_utils import (
    INTEGRATION_VERSION,
    TadoRedactionFilter,
    get_redacted_logger,
    log_secrets,
    redact,
    set_redacted_log_level,
    set_version_prefix_enabled,
)
from .helpers.timetable import remove_x_timetable_entities
from .lib.patches import apply_patches
from .select import migrate_legacy_source_sentinels
from .services import async_setup_services, async_unload_services

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

apply_patches()

logging.getLogger("tadoasync").addFilter(TadoRedactionFilter())
logging.getLogger("tadoasync.tadoasync").addFilter(TadoRedactionFilter())

_LOGGER = get_redacted_logger(__name__)


type TadoConfigEntry = ConfigEntry[TadoDataUpdateCoordinator]

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.CLIMATE,
    Platform.WATER_HEATER,
    Platform.CALENDAR,
]


async def async_migrate_entry(hass: HomeAssistant, entry: TadoConfigEntry) -> bool:
    """Migrate old entry."""
    from .helpers.migration import MIGRATION_STEPS

    _LOGGER.debug("Migrating from version %s", entry.version)

    for target_version, step in MIGRATION_STEPS:
        if entry.version < target_version:
            _LOGGER.info("Migrating to version %s", target_version)
            if inspect.iscoroutinefunction(step):
                await step(hass, entry)
            else:
                step(hass, entry)
            hass.config_entries.async_update_entry(entry, version=target_version)

    _LOGGER.info("Migration to version %s successful", entry.version)
    return True


def _entry_home_id(entry: TadoConfigEntry) -> int | None:
    """Home chosen at setup. Older entries store it only as the unique id."""
    raw = entry.data.get(CONF_HOME_ID, entry.unique_id)
    if isinstance(raw, int):
        return raw
    return int(raw) if isinstance(raw, str) and raw.isdigit() else None


async def _bind_account_home(client: TadoHijackClient, entry: TadoConfigEntry) -> None:
    """Point the client at this entry's home. tadoasync starts on the first one."""
    chosen = _entry_home_id(entry)
    if chosen is None:
        return
    me = await client.get_me()
    if all(home.id != chosen for home in me.homes):
        _LOGGER.error("Configured home is not on this Tado account")
        raise ConfigEntryAuthFailed("Configured home is not on this Tado account")
    client.use_home(chosen)


async def _async_connect_client(
    hass: HomeAssistant, entry: TadoConfigEntry
) -> TadoHijackClient:
    """Create the client for this entry and select its home."""
    proxy_url = entry.data.get(CONF_API_PROXY_URL)
    proxy_token = entry.data.get(CONF_PROXY_TOKEN)
    log_level = entry.options.get(CONF_LOG_LEVEL) or entry.data.get(
        CONF_LOG_LEVEL, DEFAULT_LOG_LEVEL
    )
    log_version_prefix = entry.options.get(
        CONF_LOG_VERSION_PREFIX,
        entry.data.get(CONF_LOG_VERSION_PREFIX, DEFAULT_LOG_VERSION_PREFIX),
    )
    set_redacted_log_level(log_level)
    set_version_prefix_enabled(bool(log_version_prefix))

    from .const import CONF_GENERATION, GEN_CLASSIC, PROXY_DOWN_MARKER

    _LOGGER.info(
        "Tado Hijack %s starting (Generation: %s)",
        INTEGRATION_VERSION,
        entry.data.get(CONF_GENERATION, GEN_CLASSIC),
    )
    if proxy_url:
        _LOGGER.info("Using Tado API Proxy at %s", proxy_url)

    client = TadoHijackClient(
        refresh_token=entry.data[CONF_REFRESH_TOKEN],
        session=async_get_clientsession(hass),
        debug=(log_level.upper() == "DEBUG"),
        proxy_url=proxy_url,
        proxy_token=proxy_token,
    )
    client.set_on_token_rotated(partial(persist_refresh_token, hass, entry))

    with log_secrets(proxy_token, entry.data.get(CONF_REFRESH_TOKEN)):
        try:
            await client.async_init()
            await _bind_account_home(client, entry)
            _LOGGER.debug(
                "Client initialized: home_id=%s, token_status=%s",
                getattr(client, "_home_id", None),
                "SET" if getattr(client, "_access_token", None) else "NOT SET",
            )
        except ConfigEntryAuthFailed:
            raise
        except TadoAuthenticationError as e:
            _LOGGER.error("Authentication failed during setup: %s", e)
            raise ConfigEntryAuthFailed(redact(str(e))) from None
        except Exception as e:
            if "timeout" in str(e).lower():
                _LOGGER.warning("Timeout connecting to Tado API, will retry: %s", e)
                raise ConfigEntryNotReady(redact(str(e))) from None

            if proxy_url and PROXY_DOWN_MARKER in str(e):
                _LOGGER.error(
                    "Failed to reach the Tado API proxy at %s. The proxy "
                    "service appears to be down — verify the container/host "
                    "running tado-api-proxy. Will retry.",
                    proxy_url,
                )
                raise ConfigEntryNotReady(redact(str(e))) from None

            _LOGGER.error("Failed to initialize Tado API: %s", e)
            error_str = str(e).lower()
            if (
                "bad request" in error_str
                or str(HTTP_BAD_REQUEST) in error_str
                or str(HTTP_UNAUTHORIZED) in error_str
                or "unauthorized" in error_str
                or ("invalid" in error_str and "token" in error_str)
            ):
                _LOGGER.warning(
                    "Token likely invalid (HTTP %s/%s or auth error), triggering reauth",
                    HTTP_BAD_REQUEST,
                    HTTP_UNAUTHORIZED,
                )
                raise ConfigEntryAuthFailed(redact(str(e))) from None
            raise ConfigEntryNotReady(redact(str(e))) from None
    return client


async def async_setup_entry(hass: HomeAssistant, entry: TadoConfigEntry) -> bool:
    """Set up Tado Hijack from a config entry."""

    if CONF_REFRESH_TOKEN not in entry.data:
        raise ConfigEntryAuthFailed

    _LOGGER.debug("Setting up Tado connection")

    from .const import GEN_X

    scan_interval = entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    client = await _async_connect_client(hass, entry)
    coordinator = TadoDataUpdateCoordinator(hass, entry, client, scan_interval)
    try:
        await coordinator.async_setup()
        await coordinator.async_config_entry_first_refresh()

        if (
            not entry.data.get(CONF_INITIAL_POLL_DONE)
            and coordinator.rate_limit.limit >= API_QUOTA_STANDARD
        ):
            _LOGGER.info(
                "Performing initial full poll (Limit: %d)", coordinator.rate_limit.limit
            )
            hass.async_create_task(coordinator.async_manual_poll(silent=True))

            new_data = {**entry.data, CONF_INITIAL_POLL_DONE: True}
            hass.config_entries.async_update_entry(entry, data=new_data)

        entry.runtime_data = coordinator
        if coordinator.generation == GEN_X:
            remove_x_timetable_entities(hass, entry.entry_id)
        migrate_legacy_source_sentinels(hass, entry)

        bridge_serials = [
            str(serial)
            for bridge in coordinator.bridges
            if (serial := getattr(bridge, "serial_no", None))
        ]
        home_key = home_device_key(entry.unique_id, entry.entry_id)
        detach_home_from_local_bridges(
            hass,
            entry_id=entry.entry_id,
            home_key=home_key,
            bridge_serials=bridge_serials,
            generation=coordinator.generation,
        )
        ensure_bridge_devices(
            hass,
            entry_id=entry.entry_id,
            bridges=list(coordinator.bridges),
        )

        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        sync_shared_room_device_names(hass)
        release_foreign_devices(
            hass,
            entry_id=entry.entry_id,
            bridge_serials=bridge_serials,
        )
        if bridge_serials:
            retire_empty_home_device(
                hass,
                entry_id=entry.entry_id,
                home_key=home_key,
            )

        await async_setup_services(hass)
        if coordinator.generation == GEN_X:
            await coordinator.hot_water_duration.async_restore()
    except Exception:
        coordinator.shutdown()
        await coordinator.cloud_open_window.async_flush()
        raise

    return True


async def async_unload_entry(hass: HomeAssistant, entry: TadoConfigEntry) -> bool:
    """Unload a config entry."""
    coordinator = entry.runtime_data
    coordinator.shutdown()
    await coordinator.cloud_open_window.async_flush()
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        object.__delattr__(entry, "runtime_data")
        await async_unload_services(hass)

    return unload_ok
