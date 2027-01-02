"""Helper to merge Tado commands."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..models import CommandType, TadoCommand
from .schedule import refresh_schedule_zone_ids_from_command, schedule_slot_key
from .timetable import refresh_zone_ids_from_command

if TYPE_CHECKING:
    from tadoasync.models import Zone

# Merger control fields: not sent to execute_batch as work items.
_MERGED_CONTROL_KEYS = frozenset(
    {
        "old_presence",
        "old_locked",
        "manual_poll",
        "capability_zone_ids",
        "targeted_polls",
        "capabilities_all",
    }
)


def executor_payload(merged: dict[str, Any]) -> dict[str, Any]:
    """Return merger keys the executor consumes (no rollbacks or control)."""
    return {
        key: value
        for key, value in merged.items()
        if not key.startswith("rollback_") and key not in _MERGED_CONTROL_KEYS
    }


def merged_has_executor_work(merged: dict[str, Any]) -> bool:
    """True if the merged batch still has work for execute_batch."""
    return any(executor_payload(merged).values())


def manual_poll_includes(poll: Any, *kinds: str) -> bool:
    """True if this batch's manual_poll covers any of the given types."""
    if poll is None:
        return False
    if poll == "all" or poll in kinds:
        return True
    if isinstance(poll, list | tuple | set | frozenset):
        return "all" in poll or bool(set(poll) & set(kinds))
    return False


def format_executor_payload(merged: dict[str, Any]) -> str:
    """Readable key=value line for every executor payload field."""
    return ", ".join(
        f"{key}={value!s}" for key, value in executor_payload(merged).items()
    )


class CommandMerger:
    """Merges a list of commands into a consolidated state."""

    def __init__(self, zones_meta: dict[int, Zone]) -> None:
        """Initialize the merger."""
        self.zones_meta = zones_meta
        self.zones: dict[int, dict[str, Any] | None] = {}
        self.linked_resumes: dict[int, TadoCommand] = {}
        self.child_locks: dict[str, bool] = {}
        self.offsets: dict[str, float] = {}
        self.away_temps: dict[int, float | None] = {}
        self.dazzle_modes: dict[int, bool] = {}
        self.early_starts: dict[int, bool] = {}
        self.zone_circuits: dict[int, int | None] = {}
        self.open_windows: dict[int, Any] = {}
        self.timetables: dict[int, int] = {}
        self.refresh_timetables: set[int] = set()
        self.refresh_schedules: set[int] = set()
        self.schedules: dict[str, dict[str, Any]] = {}
        self.identifies: set[str] = set()
        self.presence: str | None = None
        self.old_presence: str | None = None
        self.old_locked: bool | None = None
        self.manual_poll_types: set[str] = set()
        self.capability_zone_ids: set[int] = set()
        self.capabilities_all: bool = False
        self.targeted_polls: list[tuple[str, str]] = []
        self.quick_action: str | None = None
        self.flow_temp: dict[str, Any] = {}
        self.rollback_flow_temp: dict[str, Any] = {}
        self.rollback_zones: dict[int, Any] = {}
        self.rollback_child_locks: dict[str, bool] = {}
        self.rollback_offsets: dict[str, float] = {}
        self.rollback_away_temps: dict[int, float] = {}
        self.rollback_dazzle_modes: dict[int, bool] = {}
        self.rollback_early_starts: dict[int, bool] = {}
        self.rollback_zone_circuits: dict[int, Any] = {}
        self.rollback_open_windows: dict[int, bool] = {}
        self.rollback_timetables: dict[int, Any] = {}

    def add(self, cmd: TadoCommand) -> None:
        """Add a command to the merger."""
        handlers = {
            CommandType.MANUAL_POLL: self._merge_manual_poll,
            CommandType.SET_OVERLAY: self._merge_overlay,
            CommandType.SET_CHILD_LOCK: self._merge_child_lock,
            CommandType.SET_OFFSET: self._merge_offset,
            CommandType.SET_AWAY_TEMP: self._merge_away_temp,
            CommandType.SET_DAZZLE: self._merge_dazzle,
            CommandType.SET_EARLY_START: self._merge_early_start,
            CommandType.SET_ZONE_CIRCUIT: self._merge_zone_circuit,
            CommandType.SET_OPEN_WINDOW: self._merge_open_window,
            CommandType.SET_TIMETABLE: self._merge_timetable,
            CommandType.SET_SCHEDULE: self._merge_schedule,
            CommandType.REFRESH_TIMETABLE: self._merge_refresh_timetable,
            CommandType.REFRESH_SCHEDULE: self._merge_refresh_schedule,
            CommandType.IDENTIFY: self._merge_identify,
            CommandType.SET_PRESENCE: self._merge_presence,
            CommandType.RESUME_SCHEDULE: self._merge_resume,
            CommandType.QUICK_ACTION: self._merge_quick_action,
            CommandType.SET_FLOW_TEMP: self._merge_flow_temp,
        }
        if handler := handlers.get(cmd.cmd_type):
            handler(cmd)

    def _merge_manual_poll(self, cmd: TadoCommand) -> None:
        data = cmd.data or {}
        new_type = str(data.get("type", "all"))
        if entity_id := data.get("entity_id"):
            self.targeted_polls.append((new_type, str(entity_id)))
            return
        zid = cmd.zone_id if cmd.zone_id is not None else data.get("zone_id")
        if new_type == "capabilities" and zid is not None:
            self.capability_zone_ids.add(int(zid))
            return
        self.manual_poll_types.add(new_type)
        if new_type in {"all", "capabilities"}:
            self.capabilities_all = True

    def _merge_flow_temp(self, cmd: TadoCommand) -> None:
        """One PATCH. Per field, the later value wins and the first rollback sticks."""
        if not cmd.data:
            return
        for key, value in cmd.data.items():
            if key.startswith("rollback_"):
                continue
            self.flow_temp[key] = value
        if not isinstance(cmd.rollback_context, dict):
            return
        context = self.rollback_flow_temp.setdefault("context", {})
        if not isinstance(context, dict):
            return
        for key, value in cmd.rollback_context.items():
            context.setdefault(key, value)

    def _merge_quick_action(self, cmd: TadoCommand) -> None:
        """Last queued house-wide Tado X quick action wins."""
        if cmd.data and cmd.data.get("action"):
            self.quick_action = str(cmd.data["action"])

    def _resolved_manual_poll(self) -> str | tuple[str, ...] | None:
        """One type, several types, or all — never upgrade a mix to a full poll."""
        if not self.manual_poll_types:
            return None
        if "all" in self.manual_poll_types:
            return "all"
        ordered = tuple(sorted(self.manual_poll_types))
        return ordered[0] if len(ordered) == 1 else ordered

    def _merge_keyed(
        self,
        cmd: TadoCommand,
        key_field: str,
        value_field: str,
        target: dict[Any, Any],
        rollback: dict[Any, Any],
        converter: Any = None,
        store_full_data: bool = False,
    ) -> None:
        if not (cmd.data and key_field in cmd.data and value_field in cmd.data):
            return
        key = cmd.data[key_field]
        key = int(key) if key_field == "zone_id" else key
        raw = cmd.data[value_field]
        target[key] = (
            cmd.data if store_full_data else (converter(raw) if converter else raw)
        )
        if cmd.rollback_context is not None and key not in rollback:
            rollback[key] = cmd.rollback_context

    def _merge_child_lock(self, cmd: TadoCommand) -> None:
        self._merge_keyed(
            cmd, "serial", "enabled", self.child_locks, self.rollback_child_locks, bool
        )

    def _merge_offset(self, cmd: TadoCommand) -> None:
        self._merge_keyed(
            cmd, "serial", "offset", self.offsets, self.rollback_offsets, float
        )

    def _merge_away_temp(self, cmd: TadoCommand) -> None:
        if not (cmd.data and "zone_id" in cmd.data and "temp" in cmd.data):
            return
        zid = int(cmd.data["zone_id"])
        raw = cmd.data["temp"]
        self.away_temps[zid] = float(raw) if raw is not None else None
        if cmd.rollback_context is not None and zid not in self.rollback_away_temps:
            self.rollback_away_temps[zid] = cmd.rollback_context

    def _merge_dazzle(self, cmd: TadoCommand) -> None:
        self._merge_keyed(
            cmd,
            "zone_id",
            "enabled",
            self.dazzle_modes,
            self.rollback_dazzle_modes,
            bool,
        )

    def _merge_early_start(self, cmd: TadoCommand) -> None:
        self._merge_keyed(
            cmd,
            "zone_id",
            "enabled",
            self.early_starts,
            self.rollback_early_starts,
            bool,
        )

    def _merge_zone_circuit(self, cmd: TadoCommand) -> None:
        """Last assignment wins. None clears the driver and must be kept."""
        if not cmd.data or "zone_id" not in cmd.data or "circuit" not in cmd.data:
            return
        zone_id = int(cmd.data["zone_id"])
        raw = cmd.data["circuit"]
        self.zone_circuits[zone_id] = None if raw is None else int(raw)
        if isinstance(cmd.rollback_context, dict):
            self.rollback_zone_circuits.setdefault(zone_id, cmd.rollback_context)

    def _merge_open_window(self, cmd: TadoCommand) -> None:
        self._merge_keyed(
            cmd,
            "zone_id",
            "enabled",
            self.open_windows,
            self.rollback_open_windows,
            store_full_data=True,
        )

    def _merge_timetable(self, cmd: TadoCommand) -> None:
        """Last write wins per zone; executor gets the integer id."""
        self._merge_keyed(
            cmd,
            "zone_id",
            "timetable_id",
            self.timetables,
            self.rollback_timetables,
            int,
        )

    def _merge_refresh_timetable(self, cmd: TadoCommand) -> None:
        """Union zone ids from per-zone and refresh-all commands."""
        self.refresh_timetables.update(refresh_zone_ids_from_command(cmd))

    def _merge_refresh_schedule(self, cmd: TadoCommand) -> None:
        """Union zone ids from per-zone and fetch-all weekly plan commands."""
        self.refresh_schedules.update(refresh_schedule_zone_ids_from_command(cmd))

    def _merge_schedule(self, cmd: TadoCommand) -> None:
        """Last write wins per zone + timetable + dayType."""
        if not cmd.data:
            return
        key = schedule_slot_key(
            int(cmd.data["zone_id"]),
            int(cmd.data["timetable_id"]),
            str(cmd.data["day_type"]),
        )
        self.schedules[key] = cmd.data

    def _merge_identify(self, cmd: TadoCommand) -> None:
        if cmd.data and "serial" in cmd.data:
            self.identifies.add(str(cmd.data["serial"]))

    def _merge_presence(self, cmd: TadoCommand) -> None:
        if cmd.data and "presence" in cmd.data:
            self.presence = str(cmd.data["presence"])
            if self.old_presence is None and "old_presence" in cmd.data:
                self.old_presence = cmd.data["old_presence"]
            if "old_locked" in cmd.data and cmd.data["old_locked"] is not None:
                self.old_locked = cmd.data["old_locked"]

    def _merge_resume(self, cmd: TadoCommand) -> None:
        if cmd.zone_id is not None:
            self.zones[cmd.zone_id] = None
            if cmd.data and "hold_token" in cmd.data:
                self.linked_resumes[cmd.zone_id] = cmd
            else:
                self.linked_resumes.pop(cmd.zone_id, None)
            if cmd.rollback_context:
                self.rollback_zones.setdefault(cmd.zone_id, cmd.rollback_context)
        else:
            self.linked_resumes.clear()
            for zid in self.zones_meta:
                self.zones[zid] = None
                # Bulk resume doesn't support individual rollback context in this command structure
                # Logic handled in coordinator loop

    def _merge_overlay(self, cmd: TadoCommand) -> None:
        if not cmd.data:
            return

        if cmd.zone_id is not None:
            self._apply_overlay(cmd.zone_id, cmd.data)
            if cmd.rollback_context:
                self.rollback_zones.setdefault(cmd.zone_id, cmd.rollback_context)
        else:
            # Bulk operation for all heating zones
            from ..const import ZONE_TYPE_HEATING
            from .zone_utils import get_zone_type

            for zid, zone in self.zones_meta.items():
                if get_zone_type(zone) == ZONE_TYPE_HEATING:
                    self._apply_overlay(zid, cmd.data)
                    # Bulk overlay rollback handled in coordinator

    def _apply_overlay(self, zone_id: int, data: dict[str, Any]) -> None:
        """Deep merge overlay settings for a zone."""
        self.linked_resumes.pop(zone_id, None)
        current = self.zones.get(zone_id)
        if current is None:
            self.zones[zone_id] = data
            return

        self.zones[zone_id] = {
            **current,
            **data,
            "setting": {**current.get("setting", {}), **data.get("setting", {})},
        }

    @property
    def result(self) -> dict[str, Any]:
        """Return the merged result."""
        return {
            "zones": self.zones,
            "child_lock": self.child_locks,
            "offsets": self.offsets,
            "away_temps": self.away_temps,
            "dazzle_modes": self.dazzle_modes,
            "early_starts": self.early_starts,
            "zone_circuits": self.zone_circuits,
            "open_windows": self.open_windows,
            "timetables": self.timetables,
            "refresh_timetables": self.refresh_timetables,
            "refresh_schedules": self.refresh_schedules,
            "schedules": self.schedules,
            "identifies": self.identifies,
            "presence": self.presence,
            "flow_temp": self.flow_temp,
            "rollback_flow_temp": self.rollback_flow_temp,
            "old_presence": self.old_presence,
            "old_locked": self.old_locked,
            "manual_poll": self._resolved_manual_poll(),
            "capability_zone_ids": self.capability_zone_ids,
            "capabilities_all": self.capabilities_all,
            "targeted_polls": self.targeted_polls,
            "quick_action": self.quick_action,
            "rollback_zones": self.rollback_zones,
            "rollback_child_locks": self.rollback_child_locks,
            "rollback_offsets": self.rollback_offsets,
            "rollback_away_temps": self.rollback_away_temps,
            "rollback_dazzle_modes": self.rollback_dazzle_modes,
            "rollback_early_starts": self.rollback_early_starts,
            "rollback_zone_circuits": self.rollback_zone_circuits,
            "rollback_open_windows": self.rollback_open_windows,
            "rollback_timetables": self.rollback_timetables,
        }
