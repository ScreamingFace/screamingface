"""Where the sweep of prepared root GETs runs, and what a failing pass does (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. The pass itself is pinned on PostgreSQL by
`test_prepared_get_sweep.py`; this drives the loop around it and the App's wiring of it.
INVARIANT: the sweep runs wherever stops are decided, and nowhere else; it is withdrawn and
cancelled with the other prepared parts.
INVARIANT: a failing pass never ends the loop, and its log names the error's type only.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from types import SimpleNamespace
from typing import cast

import pytest
from _fakes import RecordingJobRunner

from screamingface_engine.runs import prepared_get_sweep
from screamingface_engine.runs.prepared_get_sweep import PreparedGetSweeper, SweepPass
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_stops import PreparedStops
from screamingface_engine.runs.prepared_terminal_rows import Due, Position
from screamingface_engine.runs.prepared_terminals import PreparedTerminals
from screamingface_engine.runs.prepared_wiring import (
    PREPARED_TASKS,
    PreparedParts,
    clear_prepared,
    start_prepared_tasks,
)

pytestmark = pytest.mark.asyncio


class _Terminals(PreparedTerminals):
    """A decision store with no rows, or one whose every read fails; it counts the passes."""

    def __init__(self, *, down: bool = False) -> None:
        store = cast(PreparedInputStore, object())
        super().__init__(store, lost_after=timedelta(hours=48))
        self._down = down
        self.passes = 0
        self.swept = asyncio.Event()

    def _answer(self) -> None:
        if self._down:
            raise ConnectionError("database down for alice@example.com")

    async def lost(self, limit: int, after: Position | None = None) -> list[Due]:
        self.passes += 1
        self._answer()
        return []

    async def settled_within(
        self, after: timedelta, window: timedelta, limit: int, since: Position | None = None
    ) -> list[Due]:
        self._answer()
        return []

    async def pending_stops(self, limit: int, after: Position | None = None) -> list[Due]:
        self._answer()
        return []

    async def delete_spent_markers(self, limit: int) -> int:
        self._answer()
        self.swept.set()
        return 0


def _stops(terminals: _Terminals) -> PreparedStops:
    return PreparedStops(terminals, RecordingJobRunner())


async def test_the_sweep_starts_where_stops_are_decided_and_is_cancelled_with_them() -> None:
    state, terminals = SimpleNamespace(), _Terminals()
    parts = PreparedParts(None, None, _stops(terminals))

    start_prepared_tasks(state, parts, None, local=True, loop=asyncio.get_running_loop())

    task = state.prepared_get_sweep_task
    async with asyncio.timeout(5):
        await terminals.swept.wait()
    assert "prepared_get_sweep_task" in PREPARED_TASKS
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    clear_prepared(state)
    assert state.prepared_get_sweep_task is None


async def test_no_sweep_runs_where_no_stop_is_decided() -> None:
    state = SimpleNamespace()

    start_prepared_tasks(
        state, PreparedParts(None, None, None), None, local=False, loop=asyncio.get_running_loop()
    )

    assert getattr(state, "prepared_get_sweep_task", None) is None


async def test_a_failing_pass_is_logged_by_type_and_the_cadence_kept(
    caplog: pytest.LogCaptureFixture,
) -> None:
    terminals = _Terminals(down=True)
    sweeper = PreparedGetSweeper(_stops(terminals))

    with caplog.at_level(logging.WARNING):
        assert await sweeper.sweep_once() == SweepPass(failed=4)
        task = asyncio.create_task(sweeper.run(interval_s=0.01))
        async with asyncio.timeout(5):
            while terminals.passes < 4:
                await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert "prepared GET sweep: lost not listed (ConnectionError)" in caplog.text
    assert "prepared GET sweep: markers failed (ConnectionError)" in caplog.text
    assert "alice@example.com" not in caplog.text


async def test_the_provisional_values() -> None:
    assert prepared_get_sweep.PASS_INTERVAL_S == 10.0
    assert prepared_get_sweep.REPAIR_AFTER == timedelta(seconds=90)
    assert prepared_get_sweep.REPAIR_WINDOW == timedelta(seconds=1400)
    assert prepared_get_sweep.BATCH == 500
