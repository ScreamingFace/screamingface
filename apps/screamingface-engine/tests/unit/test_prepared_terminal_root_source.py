"""The source of every terminal the App appends for a prepared root GET, offline (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. A prepared GET's worker writes no terminal: the App
commits the winning kind and appends the run's one terminal. A client ends a run only on a
`Terminated` from the run's root node (OME-1607), the source its `started` frame bound, so that
terminal must come from the root, as the worker's own terminals of a started run do.
STORY: as a client attached to a prepared Router run, I see the run end when the App ends it,
whichever App writer ended it.

INVARIANT: every App writer of a prepared terminal (the outcome writer, a client stop, the orphan
reaper, the queue failure writer, the lost settlement and the repair) appends a frame whose
source is `source_for(topic, RUN_ROOT_NODE)`; its type, subject, time, data and unset sequence
are unchanged.
WHY a real `QueueJobRunner` under each writer: the frame is built there, once, and each writer
reaches it through `PreparedStops.append`; a recording appender keeps what it was handed.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, cast
from uuid import UUID

import pytest
from test_prepared_stops import (
    ADMISSION,
    STOPPER,
    T0,
    TOPIC,
    Log,
    _Control,
    _Publisher,
    _queue_runner,
)
from test_prepared_stops import _Terminals as _Decided

from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.ports import AppendOutcome, TerminalStatus
from screamingface_engine.runs.prepared_get_sweep import PreparedGetSweeper
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_outcomes import PreparedOutcomes
from screamingface_engine.runs.prepared_stops import PreparedStops, StopAnswer
from screamingface_engine.runs.prepared_terminal_rows import (
    Committed,
    Decision,
    Due,
    Kind,
    Position,
)
from screamingface_engine.runs.prepared_terminals import PreparedTerminals
from screamingface_engine.subjects import RUN_ROOT_NODE
from url4.streaming.protocol import ErrorInfo, TerminatedEvent, source_for

pytestmark = pytest.mark.asyncio

ROOT = source_for(TOPIC, RUN_ROOT_NODE)
HELD = Decision(ADMISSION, None, None)
DUE = Due(ADMISSION, TOPIC, T0, None, (T0, ADMISSION))


class _Written(_Publisher):
    """A conditional appender that writes every frame it is handed, and keeps it."""

    async def append_next(
        self, topic: str, event: Any, *, writer: str | None = None
    ) -> AppendOutcome:
        self.appended.append((topic, event))
        return AppendOutcome.WRITTEN


class _Swept(PreparedTerminals):
    """The decision store a sweep pass reads: fixed lost and settled rows, nothing else due."""

    def __init__(
        self,
        *,
        lost: list[Due] | None = None,
        settled: list[Due] | None = None,
        standing: Committed | None = None,
    ) -> None:
        super().__init__(cast(PreparedInputStore, object()), lost_after=timedelta(hours=48))
        self._lost = lost or []
        self._settled = settled or []
        self._standing = standing

    async def lost(self, limit: int, after: Position | None = None) -> list[Due]:
        return self._lost

    async def newest_lost(self) -> Position | None:
        return None

    async def settled_within(
        self, after: timedelta, window: timedelta, limit: int, since: Position | None = None
    ) -> list[Due]:
        return self._settled

    async def newest_settled(self, after: timedelta, window: timedelta) -> Position | None:
        return None

    async def pending_stops(self, limit: int, after: Position | None = None) -> list[Due]:
        return []

    async def newest_pending_stop(self) -> Position | None:
        return None

    async def commit(self, admission_id: UUID, kind: Kind) -> Committed | None:
        return self._standing

    async def delete_spent_markers(self, limit: int) -> int:
        return 0


def _runner() -> tuple[_Written, Any]:
    publisher = _Written()
    return publisher, _queue_runner(publisher, _Control(None))


def _root_frame(publisher: _Written, status: TerminalStatus, code: str | None) -> ErrorInfo | None:
    """The one frame appended: the run's own root frame of ``status`` and ``code``."""
    ((topic, event),) = publisher.appended
    assert topic == TOPIC
    assert isinstance(event, TerminatedEvent)
    assert (event.source, event.type, event.subject, event.time, event.sequence) == (
        ROOT,
        "ai.url4.terminated",
        TOPIC,
        T0,
        None,
    )
    assert event.data.status == status
    assert (event.data.error.code if event.data.error else None) == code
    assert publisher.published == [], "nothing but the conditional append"
    return event.data.error


async def test_the_outcome_writer_appends_the_winners_terminal_from_the_root() -> None:
    publisher, runner = _runner()
    stops = PreparedStops(
        _Decided([], found=HELD, standing=Committed(ADMISSION, won=True, kind="failed")), runner
    )
    proposal = CandidateOutcome("failed", "provider_error", admission_id=ADMISSION)

    assert await PreparedOutcomes(stops).settle(TOPIC, proposal) is True
    _root_frame(publisher, "failed", "provider_error")


async def test_a_client_stop_appends_the_stopped_terminal_from_the_root() -> None:
    publisher, runner = _runner()
    log: Log = []
    stops = PreparedStops(
        _Decided(log, standing=Committed(ADMISSION, won=True, kind="stopped")), runner
    )

    assert await stops.stop(TOPIC, STOPPER) is StopAnswer.STOPPED
    _root_frame(publisher, "stopped", "cancelled")


async def test_the_orphan_reaper_appends_the_stopped_terminal_from_the_root() -> None:
    publisher, runner = _runner()
    stops = PreparedStops(
        _Decided([], found=HELD, standing=Committed(ADMISSION, won=True, kind="stopped")), runner
    )

    assert await stops.reap(TOPIC) is StopAnswer.STOPPED
    _root_frame(publisher, "stopped", "cancelled")


@pytest.mark.parametrize("won", [True, False], ids=["its own failure", "the standing kind"])
async def test_the_queue_failure_writer_appends_from_the_root(won: bool) -> None:
    publisher, runner = _runner()
    standing = Committed(ADMISSION, won=won, kind="failed" if won else "succeeded")
    stops = PreparedStops(_Decided([], found=HELD, standing=standing), runner)

    assert await stops.fail(TOPIC, "worker_lost", "the worker was lost") is won
    if won:
        error = _root_frame(publisher, "failed", "worker_lost")
        assert error is not None and error.message == "the worker was lost"
    else:
        _root_frame(publisher, "succeeded", None)


async def test_the_lost_settlement_appends_the_failed_terminal_from_the_root() -> None:
    publisher, runner = _runner()
    swept = _Swept(lost=[DUE], standing=Committed(ADMISSION, won=True, kind="failed"))

    done = await PreparedGetSweeper(PreparedStops(swept, runner)).sweep_once()

    assert (done.settled, done.failed) == (1, 0)
    _root_frame(publisher, "failed", "internal_error")


@pytest.mark.parametrize(
    ("kind", "code"),
    [("succeeded", None), ("failed", "internal_error"), ("stopped", "cancelled")],
)
async def test_the_repair_appends_the_committed_terminal_from_the_root(
    kind: Kind, code: str | None
) -> None:
    publisher, runner = _runner()
    swept = _Swept(settled=[Due(ADMISSION, TOPIC, T0, kind, (T0, ADMISSION))])

    done = await PreparedGetSweeper(PreparedStops(swept, runner)).sweep_once()

    assert done.failed == 0
    _root_frame(publisher, kind, code)
