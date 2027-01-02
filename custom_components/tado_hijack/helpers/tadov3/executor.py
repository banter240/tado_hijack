"""Executor for Tado Classic (v3) batch commands using tadoasync."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ...const import CIRCUIT_UNASSIGNED, POWER_OFF
from ..executor_base import TadoExecutorBase
from ..logging_utils import get_redacted_logger
from ..overlay_power import resolve_overlay_power

if TYPE_CHECKING:
    from ...coordinator import TadoDataUpdateCoordinator
    from ..client import TadoHijackClient

_LOGGER = get_redacted_logger(__name__)


class TadoV3Executor(TadoExecutorBase):
    """Handles execution of merged commands targeting the v2 API."""

    def __init__(
        self, coordinator: TadoDataUpdateCoordinator, client: TadoHijackClient
    ) -> None:
        """Initialize the Tado v3 executor."""
        jitter_percent = 10.0
        if coordinator.config_entry and coordinator.config_entry.data:
            jitter_percent = float(
                coordinator.config_entry.data.get("jitter_percent", 10.0)
            )
        super().__init__(coordinator, jitter_percent)
        self.client = client

    async def execute_batch(self, merged: dict[str, Any]) -> None:
        """Process the entire merged batch using Classic v3 logic."""

        # 1. Presence
        if presence := merged["presence"]:
            await self._safe_execute(
                "presence",
                self.client.set_presence(presence),
                rollback_fn=self._create_presence_rollback(
                    merged.get("old_presence"), merged.get("old_locked")
                ),
                success_fn=lambda: self.coordinator.optimistic.set_presence(
                    presence, grace_period=2.0
                ),
                context={"presence": presence},
            )

        # 2. Device Properties (Child Lock, Offset)
        rollback_child_locks = merged.get("rollback_child_locks", {})
        for serial, enabled in merged["child_lock"].items():
            await self._safe_execute(
                f"child_lock_{serial}",
                self.client.set_child_lock(serial, child_lock=enabled),
                rollback_fn=self._create_child_lock_rollback(
                    serial, rollback_child_locks.get(serial)
                ),
                success_fn=lambda s=serial, e=enabled: (
                    self.coordinator.optimistic.set_child_lock(s, e, grace_period=2.0)
                ),
                context={"serial": serial, "enabled": enabled},
            )

        rollback_offsets = merged.get("rollback_offsets", {})
        for serial, offset in merged["offsets"].items():
            await self._safe_execute(
                f"offset_{serial}",
                self.client.set_temperature_offset(serial, offset),
                rollback_fn=self._create_offset_rollback(
                    serial, rollback_offsets.get(serial)
                ),
                success_fn=lambda s=serial, o=offset: (
                    self.coordinator.optimistic.set_offset(s, o, grace_period=2.0)
                ),
                context={"serial": serial, "offset": offset},
            )

        # 3. Zone Properties
        await self._execute_zone_properties(merged)

        # 4. Identify Actions
        for serial in merged["identifies"]:
            await self._safe_execute(
                f"identify_{serial}",
                self.client.identify_device(serial),
                context={"serial": serial},
            )

        # 5. Zone Actions (Overlays & Resumes)
        await self._execute_zone_actions(merged)

    async def _execute_zone_properties(self, merged: dict[str, Any]) -> None:
        """Execute v3-specific zone property updates."""
        rollback_away_temps = merged.get("rollback_away_temps", {})
        for zid, temp in merged["away_temps"].items():
            if self._should_skip_zone(zid):  # [DUMMY_HOOK]
                continue

            await self._safe_execute(
                f"away_temp_{zid}",
                self.client.set_away_configuration(zid, temp),
                rollback_fn=self._create_away_temp_rollback(
                    zid, rollback_away_temps.get(zid)
                ),
                success_fn=lambda zid=zid, t=temp: (
                    self.coordinator.optimistic.set_away_temp(zid, t, grace_period=2.0)
                ),
                context={"zone_id": zid, "temp": temp},
            )

        rollback_dazzle_modes = merged.get("rollback_dazzle_modes", {})
        for zid, enabled in merged["dazzle_modes"].items():
            if self._should_skip_zone(zid):  # [DUMMY_HOOK]
                continue

            await self._safe_execute(
                f"dazzle_{zid}",
                self.client.set_dazzle_mode(zid, enabled),
                rollback_fn=self._create_dazzle_rollback(
                    zid, rollback_dazzle_modes.get(zid)
                ),
                success_fn=lambda zid=zid, e=enabled: (
                    self.coordinator.optimistic.set_dazzle(zid, e, grace_period=2.0)
                ),
                context={"zone_id": zid, "enabled": enabled},
            )

        rollback_early_starts = merged.get("rollback_early_starts", {})
        for zid, enabled in merged["early_starts"].items():
            if self._should_skip_zone(zid):  # [DUMMY_HOOK]
                continue

            await self._safe_execute(
                f"early_start_{zid}",
                self.client.set_early_start(zid, enabled),
                rollback_fn=self._create_early_start_rollback(
                    zid, rollback_early_starts.get(zid)
                ),
                success_fn=lambda zid=zid, e=enabled: (
                    self.coordinator.optimistic.set_early_start(
                        zid, e, grace_period=2.0
                    )
                ),
                context={"zone_id": zid, "enabled": enabled},
            )

        rollback_zone_circuits = merged.get("rollback_zone_circuits", {})
        for zid, circuit in merged["zone_circuits"].items():
            if self._should_skip_zone(zid):  # [DUMMY_HOOK]
                continue
            await self._safe_execute(
                f"zone_circuit_{zid}",
                self.client.assign_zone_circuit(zid, circuit),
                rollback_fn=self._create_zone_circuit_rollback(
                    zid, rollback_zone_circuits.get(zid)
                ),
                success_fn=lambda zid=zid, c=circuit: self._confirm_zone_circuit(
                    zid, c
                ),
                context={"zone_id": zid, "circuit": circuit},
            )

        rollback_open_windows = merged.get("rollback_open_windows", {})
        for zid, data in merged["open_windows"].items():
            if self._should_skip_zone(zid):  # [DUMMY_HOOK]
                continue

            # Capture timeout for the lambda closure
            timeout = data.get("timeout_seconds") or 0
            enabled = data["enabled"]

            await self._safe_execute(
                f"open_window_{zid}",
                self.client.set_open_window_detection(zid, enabled, timeout),
                rollback_fn=self._create_open_window_rollback(
                    zid, rollback_open_windows.get(zid)
                ),
                success_fn=lambda zid=zid, t=timeout, e=enabled: (
                    self.coordinator.optimistic.set_open_window(
                        zid, t if e else 0, grace_period=2.0
                    )
                ),
                context={
                    "zone_id": zid,
                    "enabled": enabled,
                    "timeout_seconds": timeout,
                },
            )

        await self._execute_schedules(merged)
        await self._execute_timetables(merged)

    def _confirm_zone_circuit(self, zone_id: int, circuit: int | None) -> None:
        """Store the assignment Tado accepted and keep the select on it."""
        self.coordinator.data_manager.remember_zone_circuit(zone_id, circuit)
        shown: int | str = CIRCUIT_UNASSIGNED if circuit is None else circuit
        self.coordinator.optimistic.set_zone_circuit(zone_id, shown, grace_period=2.0)

    async def _execute_zone_actions(self, merged: dict[str, Any]) -> None:
        """Execute overlays and resumes using v3 bulk endpoints."""
        zones = merged["zones"]
        if not zones:
            return

        rollback_zones = merged.get("rollback_zones", {})

        # Overlays (heating, AC, hot water) share POST /overlay.
        # Bulk DELETE resume must not include HOT_WATER (v2 API).
        heating_resumes, overlays, hw_resumes = self._group_zone_actions(zones)

        if heating_resumes:
            if real_resumes := self._filter_real_zones(heating_resumes):

                def _on_success_bulk(zid_list: list[int] = real_resumes) -> None:
                    for zid in zid_list:
                        self.coordinator.optimistic.clear_zone(zid)

                await self._safe_execute(
                    "bulk_resume",
                    self.client.reset_all_zones_overlay(
                        real_resumes,
                        before_send=self._resume_guard(
                            merged, real_resumes, allow_partial=True
                        ),
                    ),
                    rollback_fn=self._create_zones_rollback(
                        real_resumes, rollback_zones
                    ),
                    success_fn=_on_success_bulk,
                    context={"zones": real_resumes},
                )

        if overlays:
            if real_overlays := self._filter_real_overlays(overlays):
                overlay_zone_ids = [ov["room"] for ov in real_overlays]
                await self._safe_execute(
                    "bulk_overlay",
                    self._send_overlays(real_overlays),
                    rollback_fn=self._create_zones_rollback(
                        overlay_zone_ids, rollback_zones
                    ),
                    context={"overlays": real_overlays},
                )

        if hw_resumes:
            await self._execute_hw_resumes(hw_resumes, rollback_zones)

    async def _send_overlays(self, overlays: list[dict[str, Any]]) -> None:
        """Track a Classic AC power change from dispatch to API acceptance."""
        feedback = self.coordinator.ac_power_feedback
        attempts = feedback.begin_overlays(overlays)
        try:
            await self.client.set_all_zones_overlay(overlays)
        except BaseException:
            # Cancellation included: the attempt must not stay pending forever.
            feedback.finish_overlays(attempts, accepted=False)
            raise
        feedback.finish_overlays(attempts, accepted=True)

    def _group_zone_actions(
        self, zones: dict[int, dict[str, Any] | None]
    ) -> tuple[list[int], list[dict[str, Any]], dict[int, dict[str, Any] | None]]:
        """Split resumes vs overlays. HW overlay goes in the same POST as rooms."""
        resumes: list[int] = []
        overlays: list[dict[str, Any]] = []
        hw_resumes: dict[int, dict[str, Any] | None] = {}
        for zid, data in zones.items():
            z = self.coordinator.zones_meta.get(zid)
            if z and z.type == "HOT_WATER" and data is None:
                hw_resumes[zid] = data
            elif data is None:
                resumes.append(zid)
            else:
                setting = data.get("setting") or {}
                _temp, power = resolve_overlay_power(setting)
                overlay_data = data
                if power == POWER_OFF:
                    setting = {
                        key: value
                        for key, value in setting.items()
                        if key != "temperature"
                    }
                    setting["power"] = POWER_OFF
                    overlay_data = {**data, "setting": setting}

                overlays.append({"room": zid, "overlay": overlay_data})
        return resumes, overlays, hw_resumes

    async def _execute_hw_resumes(
        self, actions: dict[int, dict[str, Any] | None], rollback_zones: dict[int, Any]
    ) -> None:
        """Hot water resume is per-zone DELETE (bulk DELETE forbids HOT_WATER ids)."""
        for zid, data in actions.items():
            if self._intercept_zone_command(zid, data):
                continue
            await self._safe_execute(
                f"hot_water_resume_{zid}",
                self.client.reset_hot_water_zone_overlay(zid),
                rollback_fn=self._create_zones_rollback([zid], rollback_zones),
                success_fn=lambda zone_id=zid: self.coordinator.optimistic.clear_zone(
                    zone_id
                ),
                context={"zone_id": zid},
            )
