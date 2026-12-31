"""Regression tests for issue #252.

A window opening while an arrival resume is still queued or held for the
linked climates must capture schedule, not the stale manual overlay the
cloud still reports, so the later close queues a resume instead of
restoring a manual setpoint.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.tado_hijack.const import POWER_ON
from custom_components.tado_hijack.helpers.window_controller import (
    WindowController,
)
from custom_components.tado_hijack.models import CommandType, TadoCommand


def _controller(
    *, command: TadoCommand | None = None, held: bool = False
) -> WindowController:
    coord = MagicMock()
    coord.config_entry.data = {}
    coord.storage.async_get = NotImplemented  # unused in these tests
    coord.linked_resume.holds.return_value = held
    coord.api_manager.pending_command.return_value = command
    coord.data = SimpleNamespace(
        zone_states={
            "36": SimpleNamespace(
                overlay_active=True,
                setting=SimpleNamespace(
                    power=POWER_ON,
                    temperature=SimpleNamespace(celsius=19.0),
                ),
            )
        }
    )
    coord.optimistic.get_zone_overlay.return_value = None
    coord.optimistic.get_zone_temperature.return_value = None
    coord.optimistic.get_zone_power.return_value = None
    controller = WindowController(coord)
    controller._local_entity_ids = lambda zone_id: ["climate.trv"]  # type: ignore[method-assign]
    controller._schedule_persist = lambda: None  # type: ignore[method-assign]
    controller._arm_batch = lambda: None  # type: ignore[method-assign]
    return controller


def test_stale_manual_becomes_schedule_while_resume_held() -> None:
    """The linked-resume hold marks the pending arrival resume as schedule."""
    wc = _controller(held=True)
    snap = wc._capture_pre_state(36, assume_schedule=False)
    assert snap.schedule_active is True
    assert snap.temperature == 19.0


def test_stale_manual_becomes_schedule_while_resume_queued() -> None:
    """A queued RESUME_SCHEDULE command also counts as schedule."""
    wc = _controller(command=TadoCommand(CommandType.RESUME_SCHEDULE, zone_id=36))
    snap = wc._capture_pre_state(36, assume_schedule=False)
    assert snap.schedule_active is True


def test_stale_manual_stays_manual_without_resume() -> None:
    """A genuinely manual room is still captured as manual."""
    wc = _controller(held=False)
    snap = wc._capture_pre_state(36, assume_schedule=False)
    assert snap.schedule_active is False


@pytest.mark.parametrize(
    "state",
    ["pending_held", "pending_command"],
)
def test_close_after_open_during_resume_queues_resume(state: str) -> None:
    """Open during the arrival resume then close: resume is queued, no manual restore."""
    if state == "pending_held":
        wc = _controller(held=True)
    else:
        wc = _controller(command=TadoCommand(CommandType.RESUME_SCHEDULE, zone_id=36))
    queued: list[str] = []
    wc._queue_cloud_intent = (  # type: ignore[method-assign]
        lambda zone_id, snap, kind: queued.append(kind)
    )

    async def _run() -> None:
        await wc._async_ensure_off(36, assume_schedule=False)
        await wc._async_resume(36, still_open=False)

    asyncio.run(_run())
    assert queued == ["resume"]
