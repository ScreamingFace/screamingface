"""A prepared proposal's settlement in bounded steps, and its retry (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. STORY: as a researcher, my prepared GET ends once, with its
own outcome or the committed kind, and a queue that never answers holds no other outcome back.
INVARIANT: each call to the queue ends in `STOP_CALL_S`; no limit covers the whole settlement, so
steps that each end in time are never cut short.
INVARIANT: a proposal is acked only once it settled. A step that failed after the commit comes
again, and then appends the committed kind with its fixed text.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import cast
from uuid import UUID, uuid4

import pytest
from _fakes import RecordingJobRunner

from screamingface_engine.adapters.memory import InMemoryCandidateOutcomeStream
from screamingface_engine.candidate_outcomes import CandidateOutcome, EndReport, OutcomeStatus
from screamingface_engine.ports import AppendOutcome, TerminalStatus
from screamingface_engine.runs import prepared_outcomes
from screamingface_engine.runs.consumer import OutcomeWriter
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_outcomes import PreparedOutcomes
from screamingface_engine.runs.prepared_stops import PreparedStops
from screamingface_engine.runs.prepared_terminal_rows import Committed, Decision, Kind
from screamingface_engine.runs.prepared_terminals import PreparedTerminals
from url4.streaming.protocol import ErrorInfo

pytestmark = pytest.mark.asyncio

TOPIC = "prepared-topic"
ADMISSION = uuid4()
BOUND = 0.1
FIXED = "the run failed; it may have run and been billed"


class _Runner(RecordingJobRunner):
    """Each queue call hangs, or fails, as many times as scripted, then answers."""

    def __init__(self, *, hangs: tuple[str, ...] = (), fails: tuple[str, ...] = ()) -> None:
        super().__init__()
        self.hangs = list(hangs)
        self.fails = list(fails)
        self.frames: list[tuple[TerminalStatus, ErrorInfo | None]] = []
        self.bound_stops = 0

    async def _answer(self, step: str) -> None:
        if step in self.hangs:
            self.hangs.remove(step)
            await asyncio.sleep(3600)
        if step in self.fails:
            self.fails.remove(step)
            raise ConnectionError("the broker is gone")

    async def stop_prepared(self, topic: str) -> None:
        await self._answer("stop")
        self.bound_stops += 1

    async def append_prepared_terminal(
        self, topic: str, status: TerminalStatus, error: ErrorInfo | None
    ) -> AppendOutcome:
        await self._answer("append")
        self.frames.append((status, error))
        return AppendOutcome.WRITTEN


class _Terminals(PreparedTerminals):
    """The decision store: the first commit wins, and every later one reads its kind."""

    def __init__(self, *, step_s: float = 0, down: int = 0) -> None:
        super().__init__(cast(PreparedInputStore, object()), lost_after=timedelta(hours=48))
        self.step_s = step_s
        self.down = down
        self.standing: Kind | None = None
        self.completed = 0

    async def decision(self, topic: str) -> Decision | None:
        await asyncio.sleep(self.step_s)
        return Decision(ADMISSION, None, None)

    async def commit(self, admission_id: UUID, kind: Kind) -> Committed | None:
        await asyncio.sleep(self.step_s)
        if self.down:
            self.down -= 1
            raise TimeoutError("the commit was not acknowledged")
        won = self.standing is None
        self.standing = self.standing or kind
        return Committed(admission_id, won, self.standing)

    async def stop_pending(self, admission_id: UUID) -> bool:
        return not self.completed

    async def complete_ended(self, admission_id: UUID, claim_id: UUID, epoch: int) -> bool:
        self.completed += 1
        return True


class _Registry:
    def __init__(self) -> None:
        self.topics: list[str] = []

    async def settle(self, topic: str, outcome: CandidateOutcome) -> bool:
        self.topics.append(topic)
        return True


@pytest.fixture(autouse=True)
def short_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prepared_outcomes, "STOP_CALL_S", BOUND, raising=False)


def _proposal(
    status: OutcomeStatus = "failed", code: str | None = "provider_error", *, report: bool = False
) -> CandidateOutcome:
    ended = EndReport(uuid4(), 3) if report else None
    return CandidateOutcome(status, code, admission_id=ADMISSION, end_report=ended)


def _prepared(terminals: _Terminals, runner: _Runner) -> PreparedOutcomes:
    return PreparedOutcomes(PreparedStops(terminals, runner))


@asynccontextmanager
async def _writing(
    prepared: PreparedOutcomes, registry: _Registry
) -> AsyncIterator[InMemoryCandidateOutcomeStream]:
    stream = InMemoryCandidateOutcomeStream()
    writer = OutcomeWriter(stream, registry, retry_s=0.02, prepared=prepared)
    task = asyncio.create_task(writer.run())
    try:
        yield stream
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def _until(condition: Callable[[], object]) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.005)


@pytest.mark.parametrize("step", ["append", "stop"])
async def test_a_queue_call_that_never_answers_ends_in_its_bound(step: str) -> None:
    prepared = _prepared(_Terminals(), _Runner(hangs=(step,)))
    task = asyncio.create_task(prepared.settle(TOPIC, _proposal("stopped", report=True)))

    ended, _ = await asyncio.wait({task}, timeout=20 * BOUND)
    if not ended:
        task.cancel()
        pytest.fail("the settlement outlasted the bound of its queue call")

    assert isinstance(task.exception(), TimeoutError)


async def test_steps_that_each_end_in_time_are_never_cut_short() -> None:
    """The whole settlement takes several times the bound of one queue call."""
    runner = _Runner()

    settled = await _prepared(_Terminals(step_s=3 * BOUND), runner).settle(TOPIC, _proposal())

    assert settled is True
    assert [(status, error and error.code) for status, error in runner.frames] == [
        ("failed", "provider_error")
    ]


@pytest.mark.parametrize("failure", ["hangs", "fails"])
async def test_an_append_lost_after_the_commit_comes_again_with_the_fixed_text(
    failure: str,
) -> None:
    runner, registry = _Runner(), _Registry()
    getattr(runner, failure).append("append")
    async with _writing(_prepared(_Terminals(), runner), registry) as stream:
        await stream.publish(TOPIC, _proposal())
        await _until(lambda: runner.frames)
        await _until(lambda: not stream.flow.held)

    ((status, error),) = runner.frames
    # The store keeps the kind alone, so the second try no longer has the proposal's own code.
    assert status == "failed" and error is not None
    assert (error.message, error.permanent) == (FIXED, False) and error.code != "provider_error"
    assert registry.topics == []


async def test_a_writer_stopped_after_the_commit_leaves_the_proposal_to_the_next_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The App shuts down between the commit and the append: the kind stands, nothing is acked,
    and the next App appends it, with the fixed text."""
    monkeypatch.setattr(prepared_outcomes, "STOP_CALL_S", 60)
    runner, terminals, registry = _Runner(hangs=("append",)), _Terminals(), _Registry()
    prepared = _prepared(terminals, runner)
    stream = InMemoryCandidateOutcomeStream(ack_wait_s=0.2)
    await stream.publish(TOPIC, _proposal())
    stopped = asyncio.create_task(OutcomeWriter(stream, registry, prepared=prepared).run())
    await _until(lambda: not runner.hangs)
    assert terminals.standing == "failed"
    stopped.cancel()
    await asyncio.gather(stopped, return_exceptions=True)
    assert (runner.frames, stream.flow.held) == ([], 0)

    following = asyncio.create_task(OutcomeWriter(stream, registry, prepared=prepared).run())
    await _until(lambda: runner.frames and not stream.flow.held)
    following.cancel()
    await asyncio.gather(following, return_exceptions=True)

    ((status, error),) = runner.frames
    assert status == "failed" and error is not None
    assert error.message == FIXED and error.code != "provider_error"
    assert registry.topics == []


async def test_a_commit_that_timed_out_appends_nothing_until_it_is_tried_again() -> None:
    runner, terminals = _Runner(), _Terminals(down=1)
    async with _writing(_prepared(terminals, runner), _Registry()) as stream:
        await stream.publish(TOPIC, _proposal())
        await _until(lambda: not terminals.down)
        assert (runner.frames, stream.flow.held) == ([], 1)
        await _until(lambda: not stream.flow.held)

    ((_, error),) = runner.frames
    assert error is not None and error.code == "provider_error"


async def test_a_bound_stop_that_was_not_sent_keeps_the_proposal_until_it_is() -> None:
    runner, terminals = _Runner(fails=("stop",)), _Terminals()
    async with _writing(_prepared(terminals, runner), _Registry()) as stream:
        await stream.publish(TOPIC, _proposal("stopped", None, report=True))
        await _until(lambda: not runner.fails)
        assert (terminals.completed, stream.flow.held) == (0, 1)
        await _until(lambda: not stream.flow.held)

    assert (runner.bound_stops, terminals.completed) == (1, 1)
