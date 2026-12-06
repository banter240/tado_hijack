"""Regression tests for issue #229.

Open -> close (local-only restore) -> re-open before the next cloud poll.
The re-open must not capture our own window-off from the stale poll as the
pre-state, so a later close still restores heat instead of OFF.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.tado_hijack.const import (
    CONF_WINDOW_RESUME_BATCH,
    DEFAULT_WINDOW_RESUME_BATCH,
    POWER_OFF,
    POWER_ON,
)
from custom_components.tado_hijack.helpers.window_controller import (
    WindowController,
    _WindowPreState,
)


def _controller(*, batch: bool = DEFAULT_WINDOW_RESUME_BATCH) -> WindowController:
    coord = MagicMock()
    coord.config_entry.data = {CONF_WINDOW_RESUME_BATCH: batch}
    coord.storage.async_get = NotImplemented  # unused in these tests
    # Zone with a linked local climate => local path, cloud poll stale OFF.
    coord.data = SimpleNamespace(
        zone_states={
            "1": SimpleNamespace(
                setting=SimpleNamespace(power=POWER_OFF, temperature=None)
            )
        }
    )
    coord.optimistic.get_zone_temperature.return_value = None
    coord.optimistic.get_zone_power.return_value = None
    controller = WindowController(coord)
    controller._local_entity_ids = lambda zone_id: ["climate.trv"]  # type: ignore[method-assign]
    return controller


def test_reopen_reuses_restored_snapshot() -> None:
    """Close then quick re-open: the original pre-state is reused (#229)."""
    wc = _controller()
    wc._snaps[1] = _WindowPreState(
        schedule_active=False, temperature=22.0, power=POWER_ON
    )

    async def _run() -> None:
        # Close -> local restore marks the snapshot restored instead of
        # dropping it.
        await wc._async_resume(1, still_open=False)
        snap = wc._snaps.get(1)
        assert snap is not None
        assert snap.restored is True

        # Quick re-open before the next cloud poll.
        await wc._async_handle_open(1, startup=False)
        snap = wc._snaps.get(1)
        assert snap is not None
        assert snap.restored is False
        assert snap.temperature == 22.0
        assert snap.power == POWER_ON

    asyncio.run(_run())


def test_close_after_reopen_restores_heat_not_off() -> None:
    """The close after the guarded re-open must restore heat, not OFF."""
    wc = _controller()
    wc._snaps[1] = _WindowPreState(
        schedule_active=False, temperature=22.0, power=POWER_ON
    )
    restores: list[float | None] = []

    async def _spy_restore(zone_id: int, snap: _WindowPreState) -> None:
        restores.append(snap.temperature)

    wc.__dict__["_async_restore_local"] = _spy_restore

    async def _run() -> None:
        await wc._async_resume(1, still_open=False)
        await wc._async_handle_open(1, startup=False)
        await wc._async_resume(1, still_open=False)

    asyncio.run(_run())
    assert restores == [22.0, 22.0]


def test_fresh_poll_drops_restored_snapshot() -> None:
    """A fresh cloud poll clears the kept snapshot (#229)."""
    wc = _controller()
    wc._snaps[1] = _WindowPreState(
        schedule_active=False, temperature=22.0, power=POWER_ON, restored=True
    )
    wc.note_fresh_cloud_data()
    assert 1 not in wc._snaps


def test_fresh_poll_keeps_snapshot_while_open() -> None:
    """An episode re-opened after the restore keeps its snapshot."""
    wc = _controller()
    wc._snaps[1] = _WindowPreState(
        schedule_active=False, temperature=22.0, power=POWER_ON, restored=False
    )
    wc._off_active.add(1)
    wc.note_fresh_cloud_data()
    assert 1 in wc._snaps


def test_capture_never_takes_own_window_off() -> None:
    """Guard: our own window-off must not become the pre-state."""
    wc = _controller()
    wc._off_active.add(1)
    snap = wc._capture_pre_state_guarded(1, assume_schedule=False)
    assert snap.power is None


def test_capture_accepts_genuine_off() -> None:
    """Without an active episode, a real cloud OFF stays untouched."""
    wc = _controller()
    snap = wc._capture_pre_state_guarded(1, assume_schedule=False)
    assert snap.power == POWER_OFF


def test_restored_flag_survives_restart_roundtrip() -> None:
    """to_dict/from_dict keeps the restored flag (HA restart mid-episode)."""
    snap = _WindowPreState(
        schedule_active=False, temperature=22.0, power=POWER_ON, restored=True
    )
    revived = _WindowPreState.from_dict(snap.to_dict())
    assert revived.restored is True
    revived.restored = False
    assert _WindowPreState.from_dict(revived.to_dict()).restored is False


@pytest.mark.parametrize("batch", [True, False])
def test_reopen_reuses_restored_snapshot_legacy_path(batch: bool) -> None:
    """Legacy (batching off) open path also reuses the kept snapshot."""
    wc = _controller(batch=batch)
    wc._snaps[1] = _WindowPreState(
        schedule_active=False, temperature=22.0, power=POWER_ON, restored=True
    )
    offs: list[int] = []

    async def _spy_off(zone_id: int) -> None:
        offs.append(zone_id)

    wc.__dict__["_async_local_off"] = _spy_off

    async def _run() -> None:
        await wc._async_handle_open(1, startup=False)

    asyncio.run(_run())
    snap = wc._snaps.get(1)
    assert snap is not None
    assert snap.restored is False
    assert snap.temperature == 22.0
    assert offs == [1]
