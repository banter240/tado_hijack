"""Executor for Tado X (Hops) batch commands."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any

from ...const import (
    BOOST_MODE_TEMP,
    POWER_OFF,
    POWER_ON,
    TEMP_TOLERANCE,
    TERMINATION_TIMER,
)
from ...lib.tadox_api import TadoXApi
from ...lib.tadox_models import auto_adaptation_enabled, fold_written_flow_temp
from ..executor_base import TadoExecutorBase
from ..logging_utils import get_redacted_logger
from ..optimistic_manager import ZoneOverlayFields
from ..overlay_power import resolve_overlay_power
from ..overlay_validator import validate_tadox_termination_type
from ..parsers import termination_kind

if TYPE_CHECKING:
    from ...coordinator import TadoDataUpdateCoordinator

_LOGGER = get_redacted_logger(__name__)


class TadoXExecutor(TadoExecutorBase):
    """Handles execution of merged commands targeting the Hops API."""

    def __init__(
        self, coordinator: TadoDataUpdateCoordinator, bridge: TadoXApi
    ) -> None:
        """Initialize the Tado X executor."""
        jitter_percent = 10.0
        if coordinator.config_entry and coordinator.config_entry.data:
            jitter_percent = float(
                coordinator.config_entry.data.get("jitter_percent", 10.0)
            )
        super().__init__(coordinator, jitter_percent)
        self.bridge = bridge

    async def execute_batch(self, merged: dict[str, Any]) -> None:
        """Process the entire merged batch using Tado X logic."""

        # 1. Presence
        if presence := merged["presence"]:
            await self._safe_execute(
                "presence",
                self.bridge.async_set_presence(presence),
                rollback_fn=self._create_presence_rollback(
                    merged.get("old_presence"), merged.get("old_locked")
                ),
                success_fn=lambda: self.coordinator.optimistic.set_presence(
                    presence, grace_period=2.0
                ),
            )

        # 1b. Flow Temperature Optimization (one combined PATCH per batch)
        if flow_temp := merged.get("flow_temp"):
            payload = dict(flow_temp)
            rollback_ctx = (merged.get("rollback_flow_temp") or {}).get("context")
            await self._safe_execute(
                "flow_temp",
                self.bridge.async_patch_flow_temperature_optimization(payload),
                rollback_fn=self._create_flow_temp_rollback(rollback_ctx),
                success_fn=lambda: self._on_flow_temp_success(payload),
                context={"payload": payload},
            )

        # 2. Device Properties (Child Lock, Offset) -> Unified into PATCH
        await self._execute_device_fusion(merged)

        # 3. Zone / house-wide actions (one bulk call when the endpoint covers it)
        await self._execute_zone_actions(merged)

        # 4. Open Window Detection
        rollback_open_windows = merged.get("rollback_open_windows", {})
        for zone_id, data in merged["open_windows"].items():
            if self._should_skip_zone(zone_id):  # [DUMMY_HOOK]
                continue

            enabled = data["enabled"]
            await self._safe_execute(
                f"open_window_{zone_id}",
                self.bridge.async_set_open_window_detection(zone_id, enabled),
                rollback_fn=self._create_open_window_rollback(
                    zone_id, rollback_open_windows.get(zone_id)
                ),
                success_fn=lambda zid=zone_id, e=enabled: (
                    self.coordinator.optimistic.set_open_window(
                        zid, 0, grace_period=2.0
                    )
                ),
                context={"zone_id": zone_id, "enabled": enabled},
            )

        # 5. Identify Actions
        for serial in merged["identifies"]:
            await self._safe_execute(
                f"identify_{serial}",
                self.bridge._request(
                    "POST", f"roomsAndDevices/devices/{serial}/identify"
                ),
            )

        # 6. Schedule blocks (Hops POST). Tado X has no activeTimetable.
        await self._execute_schedules(merged)

    def _on_flow_temp_success(self, payload: dict[str, Any]) -> None:
        """Apply optimistic state after a successful flow temp PATCH."""
        self._apply_flow_temp_optimistic(payload)
        self._fold_written_flow_temp(payload)

    def _apply_flow_temp_optimistic(self, payload: dict[str, Any]) -> None:
        """Show the written flow fields optimistically. Shared by success and rollback."""
        if (temp := payload.get("maxFlowTemperature")) is not None:
            self.coordinator.optimistic.set_max_flow_temp(float(temp), grace_period=2.0)
        if (
            enabled := auto_adaptation_enabled(payload.get("autoAdaptation"))
        ) is not None:
            self.coordinator.optimistic.set_flow_auto_adapt(enabled, grace_period=2.0)

    def _fold_written_flow_temp(self, payload: dict[str, Any]) -> None:
        """Persist the written fields into mapper cache and live data.

        The regular poll never re-reads the flow endpoint, so once the
        optimistic grace expires the entities defer to the cached settings.
        Without folding the write through, that cache still holds the
        pre-write GET and the entities revert to a stale value (#215). A
        slow-track GET already in flight when the write lands can still
        overwrite the fold with its older server view; the next GET
        settles it. Known, accepted window.
        """
        provider = getattr(self.coordinator.data_manager, "provider", None)
        if provider is None or not hasattr(provider, "note_written_flow_temp"):
            _LOGGER.debug("Provider has no flow temp cache; skipping write fold")
        else:
            provider.note_written_flow_temp(payload)
        live_data = self.coordinator.data
        live_flow = getattr(live_data, "flow_temp", None) if live_data else None
        folded = fold_written_flow_temp(live_flow, payload)
        if live_data is not None and folded is not live_flow:
            live_data.flow_temp = folded
            self.coordinator.async_update_listeners()

    def _create_flow_temp_rollback(
        self, context: Any
    ) -> Callable[[], Coroutine[Any, Any, None]]:
        """Restore previous flow temperature optimization settings on failure."""

        async def _rollback() -> None:
            if not context:
                return
            payload: dict[str, Any] = {}
            if (
                "maxFlowTemperature" in context
                and context["maxFlowTemperature"] is not None
            ):
                payload["maxFlowTemperature"] = context["maxFlowTemperature"]
            if "autoAdaptation" in context and context["autoAdaptation"] is not None:
                payload["autoAdaptation"] = context["autoAdaptation"]
            if not payload:
                return
            await self.bridge.async_patch_flow_temperature_optimization(payload)
            self._apply_flow_temp_optimistic(payload)

        return _rollback

    async def _execute_device_fusion(self, merged: dict[str, Any]) -> None:
        """Fuse multiple property changes for the same device into a single PATCH call."""
        device_changes: dict[str, dict[str, Any]] = {}

        # Collect Child Lock changes
        for serial, enabled in merged["child_lock"].items():
            device_changes.setdefault(serial, {})["childLockEnabled"] = enabled

        # Collect Offset changes
        for serial, offset in merged["offsets"].items():
            device_changes.setdefault(serial, {})["temperatureOffset"] = offset

        rollback_child_locks = merged.get("rollback_child_locks", {})
        rollback_offsets = merged.get("rollback_offsets", {})

        for serial, payload in device_changes.items():
            # Create combined rollback function for both properties
            rb_child = self._create_child_lock_rollback(
                serial, rollback_child_locks.get(serial)
            )
            rb_offset = self._create_offset_rollback(
                serial, rollback_offsets.get(serial)
            )

            async def _rollback_combined(
                rb_c: Callable[[], Coroutine[Any, Any, None]] = rb_child,
                rb_o: Callable[[], Coroutine[Any, Any, None]] = rb_offset,
            ) -> None:
                await rb_c()
                await rb_o()

            def _on_success(s: str = serial, p: dict[str, Any] = payload) -> None:
                if (val := p.get("childLockEnabled")) is not None:
                    self.coordinator.optimistic.set_child_lock(s, val, grace_period=2.0)
                if (val := p.get("temperatureOffset")) is not None:
                    self.coordinator.optimistic.set_offset(s, val, grace_period=2.0)

            await self._safe_execute(
                f"device_update_{serial}",
                self.bridge._request(
                    "PATCH", f"roomsAndDevices/devices/{serial}", json_data=payload
                ),
                rollback_fn=_rollback_combined,
                success_fn=_on_success,
                context={"serial": serial, "payload": payload},
            )

    def _zone_power_temp(
        self, data: dict[str, Any] | None
    ) -> tuple[str | None, float | None]:
        """Resume is (None, None); overlay is (power, temp)."""
        if data is None:
            return None, None
        temp, power = resolve_overlay_power(data.get("setting"))
        return power, temp

    def _covered_by_quick_action(
        self, data: dict[str, Any] | None, action: str
    ) -> bool:
        """True if this room is already implied by a house-wide quick action."""
        power, temp = self._zone_power_temp(data)
        if action == "resume_all":
            return data is None
        if action == "all_off":
            return data is not None and power == POWER_OFF
        if action == "boost_all":
            return (
                data is not None
                and power == POWER_ON
                and temp is not None
                and abs(float(temp) - BOOST_MODE_TEMP) <= TEMP_TOLERANCE
            )
        return False

    def _infer_quick_action(
        self,
        real_zones: dict[int, dict[str, Any] | None],
        all_heating: list[int],
    ) -> str | None:
        """Use one house-wide call when every heating room wants the same action."""
        if not all_heating or set(real_zones) != set(all_heating):
            return None
        if all(data is None for data in real_zones.values()):
            return "resume_all"
        if any(data is None for data in real_zones.values()):
            return None
        # Client-set boosts (issue #218) must go through per-room manualControl:
        # quickActions/boost has its own termination semantics and would
        # silently replace the requested TIMER/MANUAL termination.
        if any(
            isinstance(data, dict) and data.get("setting", {}).get("isBoost")
            for data in real_zones.values()
        ):
            return None
        if all(
            self._covered_by_quick_action(data, "all_off")
            for data in real_zones.values()
        ):
            return "all_off"
        if all(
            self._covered_by_quick_action(data, "boost_all")
            for data in real_zones.values()
        ):
            # A house boost carries no room ID and no duration: for one room it
            # saves no call and silently drops the requested timer.
            if len(real_zones) == 1 and all(
                termination_kind((data or {}).get("termination")) == TERMINATION_TIMER
                for data in real_zones.values()
            ):
                return None
            return "boost_all"
        return None

    async def _run_quick_action(
        self, action: str, merged: dict[str, Any], zone_ids: list[int]
    ) -> bool | None:
        """Only a skipped quick action can be split into room requests."""
        if self.bridge is None:
            return False
        if action == "resume_all":
            # An explicit house action is independent of any room hold.
            guard = (
                None
                if merged.get("quick_action")
                else self._resume_guard(merged, zone_ids)
            )
            coro = self.bridge.async_resume_all_schedules(before_send=guard)
        elif action == "boost_all":
            coro = self.bridge.async_boost_all()
        elif action == "all_off":
            coro = self.bridge.async_turn_off_all_zones()
        else:
            _LOGGER.warning("Unknown Tado X quick action '%s'", action)
            return False

        def _on_success() -> None:
            if action == "resume_all":
                for zone_id in zone_ids:
                    self.coordinator.optimistic.clear_zone(zone_id)
            self.coordinator.async_update_listeners()

        _LOGGER.info("Tado X: house-wide quick action '%s' (1 call)", action)
        return await self._safe_execute(
            f"quick_action_{action}",
            coro,
            rollback_fn=self._create_zones_rollback(
                zone_ids, merged.get("rollback_zones", {})
            )
            if zone_ids
            else None,
            success_fn=_on_success,
            context={"action": action},
        )

    async def _execute_zone_actions(self, merged: dict[str, Any]) -> None:
        """House-wide bulk when possible; only extra rooms that differ from it."""
        zones = merged.get("zones") or {}
        real_zones = {
            zone_id: data
            for zone_id, data in zones.items()
            if not self._intercept_zone_command(zone_id, data)
        }
        rollback_zones = merged.get("rollback_zones", {})
        all_heating = self.coordinator.get_active_zones(include_heating=True)
        action = merged.get("quick_action") or self._infer_quick_action(
            real_zones, all_heating
        )
        # Split only a cancelled inference. A failed request may have landed.
        if (
            action
            and await self._run_quick_action(action, merged, all_heating) is not None
        ):
            real_zones = {
                zone_id: data
                for zone_id, data in real_zones.items()
                if not self._covered_by_quick_action(data, action)
            }
            if real_zones:
                _LOGGER.info(
                    "Tado X: %d room(s) differ from '%s', extra manualControl",
                    len(real_zones),
                    action,
                )

        if not real_zones:
            return

        # Remaining rooms: no house-wide endpoint covers this mix
        for zone_id, data in real_zones.items():
            if data is None:
                if self.coordinator.offline_fallback.active:
                    break
                await self._safe_execute(
                    f"resume_{zone_id}",
                    self.bridge.async_resume_schedule(
                        zone_id, before_send=self._resume_guard(merged, [zone_id])
                    ),
                    rollback_fn=self._create_zones_rollback([zone_id], rollback_zones),
                    success_fn=lambda zid=zone_id: (
                        self.coordinator.optimistic.clear_zone(zid)
                    ),
                    context={"zone_id": zone_id},
                )
            else:
                temp, power = resolve_overlay_power(data.get("setting"))

                is_boost = bool((data.get("setting") or {}).get("isBoost"))

                termination = data.get("termination") or {}
                termination_type = termination_kind(termination) or "MANUAL"
                if not validate_tadox_termination_type(termination_type)[0]:
                    _LOGGER.warning(
                        "Tado X: termination type %s rejected by manualControl, falling back to MANUAL",
                        termination_type,
                    )
                    termination_type = "MANUAL"
                duration_seconds = termination.get("durationInSeconds")

                # A boost read-back should show boostMode; painting the zone
                # as a plain manual overlay would flicker "Manual" -> "Boost"
                # on the next poll, so the success paint is skipped entirely.
                on_success = None
                if not is_boost:

                    def _on_success(
                        zid: int = zone_id, pwr: str = power, t: float | None = temp
                    ) -> None:
                        self.coordinator.optimistic.apply_zone_state(
                            zid,
                            overlay=True,
                            fields=ZoneOverlayFields(power=pwr, temperature=t),
                            grace_period=2.0,
                        )

                    on_success = _on_success

                await self._safe_execute(
                    f"overlay_{zone_id}",
                    self.bridge.async_set_manual_control(
                        zone_id,
                        temp,
                        power=power,
                        termination_type=termination_type,
                        duration_seconds=duration_seconds,
                        is_boost=is_boost,
                    ),
                    rollback_fn=self._create_zones_rollback([zone_id], rollback_zones),
                    success_fn=on_success,
                    context={"zone_id": zone_id, "temp": temp, "power": power},
                )
