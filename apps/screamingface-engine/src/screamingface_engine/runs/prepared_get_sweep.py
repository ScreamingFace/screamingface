"""The sweep of prepared root GETs' terminals and stops, on every App replica (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. One pass, then another `PASS_INTERVAL_S` after it ends:
1. lost settlement: each GET that no terminal settled by ``t0`` plus the lost threshold commits
   ``failed`` through the compare-and-set, and the kind that stands is appended;
2. delivery repair: each GET whose terminal committed between `REPAIR_AFTER` and `REPAIR_WINDOW`
   ago, on this App's clock, has its committed kind appended unless its subject ends in a
   terminal, again on every pass while it is that old;
3. stop sweep: each pending stop gets its bound stop; once that was sent, the stop completes on
   proof that no input was released, else by the time release at ``t0`` plus the lost threshold;
4. the stop markers no GET can pass any more are deleted.

INVARIANT: every append is a committed kind with its fixed code (`committed_frame`), through the
conditional append, which reads the subject's tail itself. The lost settlement's frame is fixed
even when it wins: a lost GET has no code of its own.
INVARIANT: the lost settlement completes no stop. A stop completes only in a pass whose own bound
stop was sent; an unsent one stays pending, past the lost threshold too, and is sent again.
INVARIANT: each step and each row stands alone: a failure is logged by its type only (a driver's
text could carry an owner) and the rest of the pass runs; the next pass tries again.
WHY every replica: each step decides through the compare-and-set or the frozen completion, and each
append is conditional, so replicas sweeping one row still make one decision and one terminal.
WHY these values: provisional until C14 fixes them. The grace leaves the committing writer's own
append its turn; the window bounds the rows a pass reads, and with it how long an evicted
terminal is appended again. A step reads at most `BATCH` rows a pass, oldest first.
INVARIANT (progress): a step reads in cycles, oldest first, a batch a pass. A cycle whose
first batch is full ends at the newest row that was due then; each later pass starts after the
last row it read, and the cycle ends at a short batch or at that row, and the next starts again
from the oldest. So a row acted on that stays due (a repaired terminal, a kept stop, a
settlement that failed) never hides the rows after it, and is acted on again within one cycle
however many later rows arrive: those wait for the next cycle.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Final, Literal

from screamingface_engine.runs.prepared_stops import PreparedStops, committed_frame
from screamingface_engine.runs.prepared_terminal_rows import Due, Position

_logger = logging.getLogger(__name__)

BATCH: Final = 500
PASS_INTERVAL_S: Final = 10.0
REPAIR_AFTER: Final = timedelta(seconds=90)
REPAIR_WINDOW: Final = timedelta(seconds=1400)

type _Done = Literal["settled", "kept", "completed", "released", "unsent"]
type _Cycle = tuple[Position | None, Position | None]
"""Where a step's next pass starts after (None: the oldest row), and the row its cycle ends at
(None: no cycle is open)."""
_NEW_CYCLE: Final[_Cycle] = (None, None)


@dataclass(frozen=True, slots=True)
class SweepPass:
    """What one pass did."""

    settled: int = 0
    """GETs whose lost settlement won the decision."""
    kept: int = 0
    """Stops sent and still pending: an input was released, and the lost threshold is ahead."""
    completed: int = 0
    """Stops completed on proof that no input was released."""
    released: int = 0
    """Stops released by time: a policy, not proof that the worker stopped."""
    unsent: int = 0
    """Stops whose bound stop could not be sent: still pending."""
    markers: int = 0
    """Spent stop markers deleted."""
    failed: int = 0
    """Steps or rows that raised; the next pass tries them again."""


class PreparedGetSweeper:
    """Sweeps the decisions of prepared root GETs through ``stops``."""

    def __init__(
        self,
        stops: PreparedStops,
        *,
        batch: int = BATCH,
        repair_after: timedelta = REPAIR_AFTER,
        repair_window: timedelta = REPAIR_WINDOW,
    ) -> None:
        self._stops = stops
        self._terminals = stops.terminals
        self._batch = batch
        self._repair_after = repair_after
        self._repair_window = repair_window
        self._cycles: dict[str, _Cycle] = {}

    async def sweep_once(self) -> SweepPass:
        """One pass; never raises but a cancellation."""
        tally: Counter[str] = Counter()
        terminals, batch = self._terminals, self._batch
        after, window = self._repair_after, self._repair_window
        await self._step(
            tally, "lost", lambda at: terminals.lost(batch, at), terminals.newest_lost, self._settle
        )
        await self._step(
            tally,
            "repair",
            lambda at: terminals.settled_within(after, window, batch, at),
            lambda: terminals.newest_settled(after, window),
            self._repair,
        )
        await self._step(
            tally,
            "stop",
            lambda at: terminals.pending_stops(batch, at),
            terminals.newest_pending_stop,
            self._stop,
        )
        try:
            tally["markers"] += await self._markers()
        except Exception as exc:
            tally["failed"] += 1
            _logger.warning("prepared GET sweep: markers failed (%s)", type(exc).__name__)
        done = SweepPass(**tally)
        if done != SweepPass():
            _logger.info("prepared GET sweep: %s", done)
        return done

    async def run(self, *, interval_s: float = PASS_INTERVAL_S) -> None:
        """Sweep now, then again `interval_s` after each pass ends, until cancelled."""
        while True:
            await self.sweep_once()
            await asyncio.sleep(interval_s)

    async def _step(
        self,
        tally: Counter[str],
        step: str,
        listing: Callable[[Position | None], Awaitable[list[Due]]],
        newest: Callable[[], Awaitable[Position | None]],
        act: Callable[[Due], Awaitable[_Done | None]],
    ) -> None:
        try:
            rows, self._cycles[step] = await self._page(
                self._cycles.get(step, _NEW_CYCLE), listing, newest
            )
        except Exception as exc:
            tally["failed"] += 1
            _logger.warning("prepared GET sweep: %s not listed (%s)", step, type(exc).__name__)
            return
        for due in rows:
            try:
                done = await act(due)
            except Exception as exc:
                tally["failed"] += 1
                _logger.warning(
                    "prepared GET sweep: %s failed admission=%s (%s)",
                    step,
                    due.admission_id,
                    type(exc).__name__,
                )
                continue
            if done is not None:
                tally[done] += 1

    async def _page(
        self,
        cycle: _Cycle,
        listing: Callable[[Position | None], Awaitable[list[Due]]],
        newest: Callable[[], Awaitable[Position | None]],
    ) -> tuple[list[Due], _Cycle]:
        """The rows a pass of ``cycle`` acts on, and the cycle its next pass reads."""
        after, until = cycle
        rows = await listing(after)
        if len(rows) < self._batch:
            return rows, _NEW_CYCLE
        if until is None:
            # INVARIANT (progress): the cycle ends at the newest row due as it begins, so rows
            # that keep arriving never hold it open. WHY the fallback: rows settled since.
            until = await newest() or rows[-1].position
        onward = rows[-1].position < until
        return rows, (rows[-1].position, until) if onward else _NEW_CYCLE

    async def _settle(self, due: Due) -> _Done | None:
        committed = await self._terminals.commit(due.admission_id, "failed")
        if committed is None:
            return None
        await self._stops.append(due.topic, *committed_frame(committed.kind))
        return "settled" if committed.won else None

    async def _repair(self, due: Due) -> _Done | None:
        if due.kind is not None:
            await self._stops.append(due.topic, *committed_frame(due.kind))
        return None

    async def _stop(self, due: Due) -> _Done:
        # INVARIANT: the send first, so a completion always follows a bound stop of this pass.
        if not await self._stops.bound_stop(due.topic):
            return "unsent"
        if await self._terminals.complete_unreleased(due.admission_id):
            return "completed"
        return "released" if await self._terminals.release_by_time(due.admission_id) else "kept"

    async def _markers(self) -> int:
        deleted = count = await self._terminals.delete_spent_markers(self._batch)
        while count == self._batch:
            count = await self._terminals.delete_spent_markers(self._batch)
            deleted += count
        return deleted


__all__ = [
    "BATCH",
    "PASS_INTERVAL_S",
    "REPAIR_AFTER",
    "REPAIR_WINDOW",
    "PreparedGetSweeper",
    "SweepPass",
]
