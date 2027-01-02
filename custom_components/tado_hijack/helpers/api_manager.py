"""Manages prioritized and debounced API access for Tado Hijack."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later

from ..const import (
    BATCH_LINGER_S,
    CONF_API_PROXY_URL,
    CONF_CALL_JITTER_ENABLED,
    CONF_JITTER_PERCENT,
    DEFAULT_JITTER_PERCENT,
)
from ..exceptions import TadoOfflineError
from ..models import CommandType, TadoCommand
from .command_merger import (
    CommandMerger,
    format_executor_payload,
    merged_has_executor_work,
)
from .executor_unified import TadoUnifiedExecutor
from .logging_utils import get_redacted_logger
from .utils import apply_jitter
from .zone_utils import ZONE_QUEUE_PREFIX

if TYPE_CHECKING:
    from ..coordinator import TadoDataUpdateCoordinator

_LOGGER = get_redacted_logger(__name__)
_HELD_KEY = "held_commands"
_READ_COMMANDS = frozenset(
    {
        CommandType.MANUAL_POLL,
        CommandType.REFRESH_TIMETABLE,
        CommandType.REFRESH_SCHEDULE,
    }
)

# Commands that can replace a zone's overlay or plan-derived mode.
# Everything else touching a zone (offset, child lock, early start,
# identify...) changes device settings, not which mode the room reports;
# invalidating on those would blank the zone_mode sensor for a poll
# cycle with nothing to gain.
_ZONE_MODE_COMMANDS = frozenset(
    {
        CommandType.SET_OVERLAY,
        CommandType.RESUME_SCHEDULE,
        CommandType.QUICK_ACTION,
        CommandType.SET_OPEN_WINDOW,
        CommandType.SET_SCHEDULE,
        CommandType.SET_TIMETABLE,
    }
)


def _persisted_data(cmd: TadoCommand) -> dict[str, Any] | None:
    """Command payload for the held-commands store, without transient fields."""
    if not isinstance(cmd.data, dict):
        return None
    data = {key: value for key, value in cmd.data.items() if key != "hold_token"}
    return data or None


def _merge_pending_flow_temp(existing: TadoCommand, incoming: TadoCommand) -> None:
    """Keep both flow-temp fields. Rollback stays the first server value per field."""
    data = dict(existing.data or {})
    data |= incoming.data or {}
    incoming.data = data

    rollback = (
        dict(existing.rollback_context)
        if isinstance(existing.rollback_context, dict)
        else {}
    )
    incoming_rollback = (
        incoming.rollback_context if isinstance(incoming.rollback_context, dict) else {}
    )
    for key, value in incoming_rollback.items():
        rollback.setdefault(key, value)
    incoming.rollback_context = rollback or None


class TadoApiManager:
    """Handles queuing, debouncing and sequential execution of API commands."""

    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: TadoDataUpdateCoordinator,
        debounce_time: int,
    ) -> None:
        """Initialize Tado API manager."""
        self.hass = hass
        self.coordinator = coordinator
        self._debounce_time = debounce_time
        self._api_queue: asyncio.Queue[tuple[str, TadoCommand]] = asyncio.Queue()
        self._action_queue: dict[str, TadoCommand] = {}
        self._pending_timers: dict[str, CALLBACK_TYPE] = {}
        self._worker_task: asyncio.Task[Any] | None = None
        self._pending_commands: dict[str, TadoCommand] = {}
        self._collecting = 0
        self._announce_offline = False

        # Modular Executor Gateway
        self._executor = TadoUnifiedExecutor(coordinator)

    def start(self, entry: ConfigEntry) -> None:
        """Start background worker task."""
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = entry.async_create_background_task(
                self.hass, self._worker_loop(), name="tado_api_manager_worker"
            )
            _LOGGER.debug("TadoApiManager background worker started")

    def shutdown(self) -> None:
        """Stop worker task and cancel all pending timers."""
        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()
        for cancel_fn in self._pending_timers.values():
            cancel_fn()
        self._pending_timers.clear()
        self._action_queue.clear()
        self._pending_commands.clear()

    def _describe_command(self, command: TadoCommand) -> str:
        """Return a human-readable description of the command action."""
        data = command.data or {}
        if command.cmd_type == CommandType.SET_OVERLAY:
            return self._describe_overlay(command, data)
        if command.cmd_type in (CommandType.SET_CHILD_LOCK, CommandType.SET_OFFSET):
            field = (
                "child_lock"
                if command.cmd_type == CommandType.SET_CHILD_LOCK
                else "offset"
            )
            return f"(serial={data.get('serial', '?')}, value={data.get(field, '?')})"
        if command.cmd_type in (
            CommandType.REFRESH_TIMETABLE,
            CommandType.REFRESH_SCHEDULE,
        ):
            if command.zone_id is not None:
                return f"(zone={command.zone_id})"
            return f"(zones={data.get('zone_ids', [])})"

        descriptions = {
            CommandType.RESUME_SCHEDULE: f"(zone={command.zone_id})",
            CommandType.SET_PRESENCE: f"(presence={data.get('presence', '?')})",
            CommandType.IDENTIFY: f"(serial={data.get('serial', '?')})",
            CommandType.MANUAL_POLL: f"(type={data.get('type', 'all')})",
            CommandType.SET_TIMETABLE: (
                f"(zone={command.zone_id}, timetable_id={data.get('timetable_id', '?')})"
            ),
            CommandType.SET_SCHEDULE: (
                f"(zone={command.zone_id}, day={data.get('day_type', '?')}, "
                f"timetable_id={data.get('timetable_id', '?')})"
            ),
            CommandType.SET_ZONE_CIRCUIT: (
                f"(zone={command.zone_id}, circuit={data.get('circuit', '?')})"
            ),
            CommandType.QUICK_ACTION: f"(action={data.get('action', '?')})",
            CommandType.SET_FLOW_TEMP: f"(flow_temp={data})",
        }
        if command.cmd_type in descriptions:
            return descriptions[command.cmd_type]
        return f"(zone={command.zone_id})" if command.zone_id else ""

    @staticmethod
    def _describe_overlay(command: TadoCommand, data: dict[str, Any]) -> str:
        """Describe a SET_OVERLAY command."""
        if command.zone_id and data:
            setting = data.get("setting", {})
            power = setting.get("power", "?")
            temp = setting.get("temperature", {}).get("celsius", "?")
            return f"(zone={command.zone_id}, power={power}, temp={temp}°C)"
        return f"(zone={command.zone_id})"

    @property
    def pending_keys(self) -> set[str]:
        """Return set of currently pending command keys."""
        return set(self._pending_commands)

    def queued_command(self, key: str) -> TadoCommand | None:
        """Command still waiting on this key, if any."""
        return self._action_queue.get(key)

    def pending_command(self, key: str) -> TadoCommand | None:
        """Latest write waiting or in flight for this key, held ones included."""
        return self._pending_commands.get(key)

    @property
    def _suppress_calls(self) -> bool:
        return getattr(self.coordinator, "_suppress_redundant_calls", False)

    @property
    def _suppress_buttons(self) -> bool:
        return getattr(self.coordinator, "_suppress_redundant_buttons", False)

    @staticmethod
    def get_protected_fields_for_key(key: str) -> set[str]:
        """Return which state fields should be protected for a given command key.

        Args:
            key: Command key (e.g., "zone_12", "presence", "set_offset_ABC123")

        Returns:
            Set of field names that should not be overwritten by polls while
            this command is pending.

        Examples:
            "zone_12" → {"overlay", "overlay_active", "setting",
                         "manual_control_termination"}
            "presence" → {"presence"}
            "set_offset_ABC123" → set() (device-level, no zone state protection)

        """
        # Zone overlay/resume commands protect overlay state. Tado X keeps
        # the overlay timer on manual_control_termination, not overlay.
        if key.startswith(ZONE_QUEUE_PREFIX):
            return {
                "overlay",
                "overlay_active",
                "setting",
                "manual_control_termination",
            }

        # Presence commands protect home state presence/lock fields
        if key == "presence":
            return {"presence", "presence_locked"}

        # Flow temperature commands protect the flow temp settings
        if key == "flow_temp":
            return {"max_flow_temperature", "flow_auto_adaptation"}

        return set()

    def queue_command(self, key: str, command: TadoCommand) -> None:
        """Add command to debounce queue."""
        self._invalidate_zone_mode(command)
        was_replaced = False
        if cancel_fn := self._pending_timers.pop(key, None):
            cancel_fn()
            was_replaced = True

        if was_replaced and (existing := self._action_queue.get(key)):
            if (
                existing.cmd_type == CommandType.SET_FLOW_TEMP
                and command.cmd_type == CommandType.SET_FLOW_TEMP
            ):
                # Same queue key, two fields. Fold them or the second write
                # drops the first inside the debounce window.
                _merge_pending_flow_temp(existing, command)
            elif self._suppress_calls:
                from .redundancy_checker import preserve_rollback_state

                preserve_rollback_state(existing, command)

        self._action_queue[key] = command
        self._pending_commands[key] = command
        self._persist_held()
        if self._affects_ac_power_display(command):
            self.coordinator.async_update_listeners()

        action_desc = self._describe_command(command)
        if self._holding():
            _LOGGER.error("Tado is offline. Holding %s until it answers.", key)
            if command.cmd_type in _READ_COMMANDS:
                return
            if self._collecting:
                self._announce_offline = True
                return
            raise TadoOfflineError()

        status = "replaced pending" if was_replaced else "queued"
        _LOGGER.debug(
            "Command %s: %s [key=%s, debounce=%ds] %s",
            status,
            command.cmd_type.value,
            key,
            self._debounce_time,
            action_desc,
        )
        self._rearm_pending_debounce()

    def _holding(self) -> bool:
        """True while cloud calls wait."""
        fallback = getattr(self.coordinator, "offline_fallback", None)
        return bool(fallback and fallback.active)

    @contextmanager
    def collecting(self) -> Iterator[None]:
        """Queue every write in the block, then raise once if any was held."""
        self._collecting += 1
        try:
            yield
        finally:
            self._collecting -= 1
            if self._collecting == 0 and self._announce_offline:
                self._announce_offline = False
                raise TadoOfflineError()

    def held_zone_ids(self) -> set[int]:
        """Zones whose last overlay or resume is still waiting."""
        return {
            int(cmd.zone_id)
            for key, cmd in self._action_queue.items()
            if key.startswith(ZONE_QUEUE_PREFIX) and cmd.zone_id is not None
        }

    def hold_commands(self, batch: list[tuple[str, TadoCommand]]) -> None:
        """Put these calls back. A newer write for the same key stays."""
        for key, command in batch:
            if self._pending_commands.get(key) is command:
                self._action_queue[key] = command
        self._persist_held()
        _LOGGER.error(
            "Tado is offline. Holding %d command(s) until it answers.",
            len(self._action_queue),
        )

    def release_held(self) -> None:
        """Send the waiting calls once Tado can be called."""
        if self._holding() or not self._action_queue:
            return
        self._rearm_pending_debounce()

    def restore_held(self, raw: Any) -> None:
        """Load calls that were still waiting at the last shutdown."""
        if not isinstance(raw, list):
            return
        for item in raw:
            if not isinstance(item, dict):
                continue
            cmd_type = item.get("cmd_type")
            key = item.get("key")
            if not isinstance(cmd_type, str) or not isinstance(key, str):
                continue
            try:
                parsed = CommandType(cmd_type)
            except ValueError:
                continue
            zone = item.get("zone_id")
            data = item.get("data")
            self._action_queue[key] = TadoCommand(
                parsed,
                zone_id=int(zone) if isinstance(zone, int) else None,
                data=data if isinstance(data, dict) else None,
            )
            self._pending_commands[key] = self._action_queue[key]
        if self._action_queue:
            _LOGGER.error(
                "Restored %d held command(s). They go out when Tado answers.",
                len(self._action_queue),
            )

    def _persist_held(self) -> None:
        storage = getattr(self.coordinator, "storage", None)
        if storage is None:
            return
        payload = [
            {
                "key": key,
                "cmd_type": cmd.cmd_type.value,
                "zone_id": cmd.zone_id,
                "data": _persisted_data(cmd),
            }
            for key, cmd in self._action_queue.items()
        ]
        self.hass.async_create_task(storage.async_update(_HELD_KEY, payload))

    def _arm_key_timer(self, key: str) -> None:
        """Start or reset the debounce timer that flushes this queue key."""
        if cancel_fn := self._pending_timers.pop(key, None):
            cancel_fn()

        @callback
        def _move_to_worker(_now: Any = None, target_key: str = key) -> None:
            self._pending_timers.pop(target_key, None)
            if cmd := self._action_queue.pop(target_key, None):
                self._api_queue.put_nowait((target_key, cmd))
                self._persist_held()

        self._pending_timers[key] = async_call_later(
            self.hass,
            float(self._debounce_time),
            HassJob(_move_to_worker, cancel_on_shutdown=True),
        )

    def _rearm_pending_debounce(self) -> None:
        """Hold every pending command until debounce after the last queue."""
        keys = list(self._action_queue)
        for key in keys:
            self._arm_key_timer(key)
        if len(keys) > 1:
            _LOGGER.debug(
                "Rearmed shared debounce for %d command(s): %s",
                len(keys),
                keys,
            )

    async def _worker_loop(self) -> None:
        """Sequential background processing loop."""
        batch: list[tuple[str, TadoCommand]] = []
        while True:
            try:
                batch.append(await self._api_queue.get())
                self._api_queue.task_done()

                await asyncio.sleep(BATCH_LINGER_S)
                while not self._api_queue.empty():
                    batch.append(self._api_queue.get_nowait())
                    self._api_queue.task_done()

                if batch:
                    await self._process_batch(batch)
                    batch.clear()
            except asyncio.CancelledError:
                break
            except Exception:
                _LOGGER.exception("Unexpected error in worker loop")
                self._finish_batch(batch)
                batch.clear()
                await asyncio.sleep(float(self._debounce_time))

    def _finish_batch(self, batch: list[tuple[str, TadoCommand]]) -> None:
        """Clear finished keys while keeping any newer commands pending."""
        refresh_power = False
        for key, command in batch:
            if self._pending_commands.get(key) is command:
                del self._pending_commands[key]
                self._invalidate_zone_mode(command)
                refresh_power |= self._affects_ac_power_display(command)
        if refresh_power:
            self.coordinator.async_update_listeners()

    def _affects_ac_power_display(self, command: TadoCommand) -> bool:
        """Whether this write changes a monitored Classic AC climate."""
        feedback = getattr(self.coordinator, "ac_power_feedback", None)
        return bool(feedback and feedback.affects_display(command))

    def _invalidate_zone_mode(self, command: TadoCommand) -> None:
        """Require a fresh cloud read after a zone-mode command was involved.

        Queuing and finishing both drop the zone's mode confirmation, so
        a poll between the two (or during the upload) cannot confirm a
        mode that the command is about to replace. The zone and the verdict
        come from the command object itself, not from parsing the queue key.

        Only commands that can replace the zone's overlay or plan-derived
        mode qualify (see _ZONE_MODE_COMMANDS): an offset or child-lock
        write changes device settings, not which mode the room reports,
        and blanking zone_mode for a poll cycle would buy nothing.
        """
        if command.cmd_type not in _ZONE_MODE_COMMANDS:
            return
        zone_id = getattr(command, "zone_id", None)
        if zone_id is None:
            return
        manager = getattr(self.coordinator, "data_manager", None)
        invalidate = getattr(manager, "invalidate_zone_mode", None)
        if callable(invalidate):
            invalidate(int(zone_id))

    def _hold_revoked(self, command: TadoCommand) -> bool:
        """True when a resume was queued for a linked-resume hold that is gone."""
        data = command.data
        if not isinstance(data, dict) or "hold_token" not in data:
            return False
        token = data.get("hold_token")
        zone_id = command.zone_id
        if not isinstance(token, int) or zone_id is None:
            return False
        tracker = getattr(self.coordinator, "linked_resume", None)
        check = getattr(tracker, "token_active", None)
        return callable(check) and not check(zone_id, token)

    async def _process_batch(self, batch: list[tuple[str, TadoCommand]]) -> None:
        """Merge and execute a batch of commands."""
        if self._holding():
            self.hold_commands(batch)
            return

        if revoked := [(key, cmd) for key, cmd in batch if self._hold_revoked(cmd)]:
            _LOGGER.info(
                "Skipping %d resume(s) whose linked-resume hold was revoked",
                len(revoked),
            )
            self._finish_batch(revoked)
            dropped = {id(cmd) for _, cmd in revoked}
            batch = [(key, cmd) for key, cmd in batch if id(cmd) not in dropped]
            if not batch:
                return

        # Initial jitter to break temporal correlation with triggers (1.0s base)
        await self._maybe_apply_call_jitter(base_delay=1.0)

        commands = [command for _, command in batch]

        # Log batch composition
        _LOGGER.debug(
            "Processing batch of %d commands: %s",
            len(commands),
            [cmd.cmd_type.value for cmd in commands],
        )

        merger = CommandMerger(self.coordinator.zones_meta)
        for cmd in commands:
            merger.add(cmd)
        merged = merger.result
        has_manual_poll = bool(
            merged["manual_poll"]
            or merged.get("capability_zone_ids")
            or merged.get("targeted_polls")
        )

        # Named fields, generated from merger payload keys so a new command
        # type cannot drop out of the debug line.
        _LOGGER.debug("Merged batch payloads: %s", format_executor_payload(merged))

        # Filter redundant operations BEFORE sending (Toggle 1 - State Changes)
        from .redundancy_checker import filter_redundant_merged_data

        if suppress_enabled := self._suppress_calls:
            # Use pre-patch states from rollback_context: zone_states in coordinator.data
            # are already mutated by state_patcher before queuing, so they reflect the
            # target — not the device state we should compare against.
            pre_patch_states = {
                str(zone_id): state for zone_id, state in merger.rollback_zones.items()
            }
            merged = filter_redundant_merged_data(
                merged,
                pre_patch_states,
                suppress_enabled,
                self._suppress_buttons,
            )

            # Check if payload is empty after filtering - if so, skip sending
            if not has_manual_poll and not merged_has_executor_work(merged):
                _LOGGER.info(
                    "Skipping API call: all %d command(s) redundant after filtering (%s)",
                    len(commands),
                    [cmd.cmd_type.value for cmd in commands],
                )
                self._finish_batch(batch)
                self.coordinator.async_update_listeners()
                return
            _LOGGER.debug(
                "Merged batch payloads after redundancy filter: %s",
                format_executor_payload(merged),
            )

        # A window can reopen during jitter, auth or another room's request.
        # Only the last action for a room can still own a linked resume.
        skipped: set[int] = set()

        def resume_current(zone_id: int) -> bool:
            cmd = merger.linked_resumes.get(zone_id)
            if cmd is None or not self._hold_revoked(cmd):
                return True
            skipped.add(id(cmd))
            return False

        if merger.linked_resumes:
            merged["resume_current"] = resume_current
        await self._executor.execute_batch(merged)
        if skipped:
            self._finish_batch([(k, c) for k, c in batch if id(c) in skipped])
            batch = [(k, c) for k, c in batch if id(c) not in skipped]
            if not batch:
                return
        if self._holding():
            self.hold_commands(batch)
            return

        self._finish_batch(batch)

        self.coordinator.update_rate_limit_local(silent=False)
        if has_manual_poll:
            await self._maybe_apply_call_jitter()
            await self.coordinator._execute_manual_poll(
                merged["manual_poll"],
                capability_zone_ids=merged.get("capability_zone_ids") or (),
                targeted_polls=merged.get("targeted_polls") or (),
            )
        elif self.coordinator.rate_limit.is_throttled:
            self.coordinator.rate_limit.decrement(len(batch))

    async def _maybe_apply_call_jitter(self, base_delay: float = 0.5) -> None:
        """Apply a random jitter delay before an API call (Proxy only)."""
        if not self.coordinator.config_entry.data.get(CONF_API_PROXY_URL):
            return

        if not self.coordinator.config_entry.data.get(CONF_CALL_JITTER_ENABLED):
            return

        jitter_percent = float(
            self.coordinator.config_entry.data.get(
                CONF_JITTER_PERCENT, DEFAULT_JITTER_PERCENT
            )
        )
        # Apply jitter to the base delay
        delay = apply_jitter(base_delay, jitter_percent)
        if delay > 0:
            _LOGGER.debug("Applying call jitter delay: %.3fs", delay)
            await asyncio.sleep(delay)
