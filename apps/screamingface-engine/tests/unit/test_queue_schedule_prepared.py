"""The queue's start of a prepared run: an admitted root GET, or a Run's marked Candidate (Unit 6,
C14), which carries the driver's start keys as `schedule` does.

FEATURE: Unit 6 prepared Router inputs. The admission (`admit`) decides first and reserves the
caller's capacity through the start's `reserve`, after its own refusals and before its commit; the
run is queued after the commit. A full queue never masks a refusal, a capacity refusal commits
nothing, and nothing is queued without a committed admission.
INVARIANT (order): the admission's refusals, then capacity, then the commit, then the publish of a
run marked with the admission id. A refusal before the reserve reserves nothing.
INVARIANT: a start that queued nothing frees its reservation, whatever the commit did: an
admission that may stand is settled by Runs, never by a held queue slot.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import nats.errors
import pytest
from test_queue_schedule_unknown_publish import CALLER, SHORT_S, _Clock, _Queue, _runner

from screamingface_engine import job_env
from screamingface_engine.adapters.queue_runner import QueueJobRunner
from screamingface_engine.ports import (
    IdentityAwareJobRunner,
    PreparedStartUnsupported,
    Reserve,
    StoppedBeforeSchedule,
)
from screamingface_engine.runner_queue import (
    PublishOutcomeUnknown,
    RunQueueUnavailable,
    decode_message,
)
from url4.streaming.interfaces import JobRunnerAtCapacity, job_name

pytestmark = pytest.mark.asyncio

ADMISSION = UUID("6a1f0c2e-3b4d-4c5e-8f60-718293a4b5c6")


class _Admit:
    """The admission a prepared start makes: it may refuse before it reserves, then commits.
    Records each step against the queue's publishes."""

    def __init__(
        self,
        queue: _Queue,
        *,
        refuses: BaseException | None = None,
        fails: BaseException | None = None,
        reserves: bool = True,
    ) -> None:
        self.queue = queue
        self.refuses = refuses
        self.fails = fails
        self.reserves = reserves
        self.calls = 0
        self.commits = 0
        self.publishes_before: int | None = None
        self.on_reserve: list[Any] = []
        self.on_commit: list[Any] = []

    async def __call__(self, reserve: Reserve) -> UUID:
        self.calls += 1
        if self.refuses is not None:
            raise self.refuses
        for step in self.on_reserve:
            await step()
        if self.reserves:
            await reserve()
        self.publishes_before = self.queue.calls
        for step in self.on_commit:
            await step()
        if self.fails is not None:
            raise self.fails
        self.commits += 1
        return ADMISSION


async def _prepared(
    runner: QueueJobRunner, admit: _Admit, topic: str = "t1", identity: Mapping[str, str] = CALLER
) -> str:
    return await runner.schedule_prepared(
        topic, "'question'", SHORT_S, admit=admit, identity=identity
    )


async def _slot_is_free(runner: QueueJobRunner, topic: str = "t-next") -> bool:
    """Whether the caller (cap 1) can start another run: the public read of a freed reservation."""
    try:
        await runner.schedule(topic, "'hi'", SHORT_S, identity=CALLER)
    except JobRunnerAtCapacity:
        return False
    return True


async def test_the_commit_runs_after_capacity_and_before_the_publish_of_a_marked_run() -> None:
    queue = _Queue()
    runner = _runner(queue)
    admit = _Admit(queue)

    name = await _prepared(runner, admit)

    assert (admit.calls, admit.commits) == (1, 1)
    assert admit.publishes_before == 0
    assert len(queue.published) == 1
    env = decode_message(queue.published[0])
    assert env[job_env.PREPARED_ADMISSION] == str(ADMISSION)
    assert env[job_env.TOPIC] == "t1"
    assert env[job_env.EXPRESSION] == "'question'"
    assert name == job_name("t1")
    assert await runner.status("t1") == "scheduled"


async def test_a_capacity_refusal_never_commits() -> None:
    queue = _Queue()
    runner = _runner(queue)
    await runner.schedule("t0", "'hi'", SHORT_S, identity=CALLER)
    admit = _Admit(queue)

    with pytest.raises(JobRunnerAtCapacity):
        await _prepared(runner, admit)

    assert (admit.calls, admit.commits) == (1, 0)
    assert len(queue.published) == 1


class _Unreadable(_Queue):
    async def depth(self) -> int:
        raise nats.errors.TimeoutError


async def test_an_unreadable_queue_at_capacity_never_commits() -> None:
    queue = _Unreadable()
    admit = _Admit(queue)

    with pytest.raises(RunQueueUnavailable):
        await _prepared(_runner(queue), admit)

    assert (admit.calls, admit.commits) == (1, 0)
    assert queue.calls == 0


class _Refused(Exception):
    """A definite refusal of the admission: nothing committed."""


@pytest.mark.parametrize("queue_type", [_Queue, _Unreadable], ids=["full", "unreadable"])
async def test_a_refusal_is_answered_before_the_capacity_and_reserves_nothing(
    queue_type: type[_Queue],
) -> None:
    queue = queue_type()
    runner = _runner(queue)
    if queue_type is _Queue:
        await runner.schedule("t0", "'hi'", SHORT_S, identity=CALLER)
    admit = _Admit(queue, refuses=_Refused("duplicate"))

    # INVARIANT: neither a full nor an unreadable queue masks the admission's own refusal.
    with pytest.raises(_Refused):
        await _prepared(runner, admit)

    assert admit.commits == 0
    assert queue.calls == (1 if queue_type is _Queue else 0)


async def test_a_refusal_with_room_leaves_the_slot_free() -> None:
    queue = _Queue()
    runner = _runner(queue)

    with pytest.raises(_Refused):
        await _prepared(runner, _Admit(queue, refuses=_Refused("input")))

    assert queue.calls == 0
    assert await _slot_is_free(runner)


async def test_a_stop_while_the_admission_decides_refuses_at_the_reserve() -> None:
    queue = _Queue()
    runner = _runner(queue)
    admit = _Admit(queue)
    admit.on_reserve.append(lambda: runner.stop_bound("t1"))

    with pytest.raises(StoppedBeforeSchedule):
        await _prepared(runner, admit)

    assert (admit.calls, admit.commits) == (1, 0)
    assert queue.calls == 0
    assert await _slot_is_free(runner)


async def test_an_admission_that_never_reserved_queues_nothing() -> None:
    queue = _Queue()
    runner = _runner(queue)

    # WHY refused even though it committed: a run queued without its reservation escapes the
    # caller's cap; the admission that stands is Runs' to settle.
    with pytest.raises(RuntimeError):
        await _prepared(runner, _Admit(queue, reserves=False))

    assert queue.calls == 0
    assert await _slot_is_free(runner)


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(_Refused("duplicate"), id="refused"),
        pytest.param(ConnectionResetError("lost after the commit"), id="commit-outcome-lost"),
        pytest.param(asyncio.CancelledError(), id="cancelled"),
    ],
)
async def test_a_commit_that_raises_queues_nothing_and_frees_the_slot(
    error: BaseException,
) -> None:
    queue = _Queue()
    runner = _runner(queue)
    admit = _Admit(queue, fails=error)

    with pytest.raises(type(error)):
        await _prepared(runner, admit)

    assert queue.calls == 0
    assert await _slot_is_free(runner)


async def test_a_stop_before_the_start_never_commits() -> None:
    queue = _Queue()
    runner = _runner(queue)
    await runner.stop_bound("t1")
    admit = _Admit(queue)

    with pytest.raises(StoppedBeforeSchedule):
        await _prepared(runner, admit)

    assert admit.calls == 0
    assert queue.calls == 0


async def test_a_stop_during_the_commit_queues_nothing_and_frees_the_slot() -> None:
    queue = _Queue()
    runner = _runner(queue)
    admit = _Admit(queue)
    admit.on_commit.append(lambda: runner.stop_bound("t1"))

    with pytest.raises(StoppedBeforeSchedule):
        await _prepared(runner, admit)

    assert admit.calls == 1
    assert queue.calls == 0
    assert await _slot_is_free(runner)


async def test_a_stop_during_the_publish_frees_the_slot_and_records_no_schedule() -> None:
    queue = _Queue()
    runner = _runner(queue)
    gate = queue.gate(0)
    start = asyncio.create_task(_prepared(runner, _Admit(queue)))
    await queue.publishing(1)
    await runner.stop_bound("t1")
    gate.set()

    with pytest.raises(StoppedBeforeSchedule):
        await start

    assert await _slot_is_free(runner)
    assert await runner.status("t1") != "scheduled"


async def test_an_unknown_publish_outcome_after_the_commit_keeps_the_slot() -> None:
    queue = _Queue()
    queue.fail_next(PublishOutcomeUnknown())
    runner = _runner(queue)

    with pytest.raises(RunQueueUnavailable):
        await _prepared(runner, _Admit(queue))

    assert not await _slot_is_free(runner)


async def test_a_definite_publish_failure_after_the_commit_frees_the_slot() -> None:
    queue = _Queue()
    queue.fail_next(nats.errors.NoServersError())
    runner = _runner(queue)

    with pytest.raises(RunQueueUnavailable):
        await _prepared(runner, _Admit(queue))

    assert await _slot_is_free(runner)


async def test_a_substrate_without_prepared_starts_refuses_before_any_commit() -> None:
    class _Plain(IdentityAwareJobRunner):
        async def schedule(self, topic: str, url4: str, deadline_s: int, **_: Any) -> str:
            raise AssertionError("a prepared start never falls back to an ordinary one")

        async def stop(self, topic: str) -> None:
            raise AssertionError("not reached")

        async def status(self, topic: str) -> Any:
            raise AssertionError("not reached")

        async def exists(self, topic: str) -> bool:
            raise AssertionError("not reached")

    queue = _Queue()
    admit = _Admit(queue)

    with pytest.raises(PreparedStartUnsupported):
        await _Plain().schedule_prepared("t1", "'question'", SHORT_S, admit=admit)

    assert admit.calls == 0


async def test_a_runs_marked_candidate_carries_the_drivers_start_keys_as_schedule_does() -> None:
    queue = _Queue()
    runner = _runner(queue, caller_inflight_cap=2)
    deadline_at = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    keys = {"result_prefix": "runs/r1/1", "exclusive": True, "deadline_at": deadline_at}

    await runner.schedule_prepared(
        "t1", "'question'", SHORT_S, admit=_Admit(queue), identity=CALLER, **keys
    )
    await runner.schedule("t2", "'question'", SHORT_S, identity=CALLER, **keys)

    prepared, ordinary = (decode_message(message) for message in queue.published)
    assert job_env.result_prefix_from_env(prepared) == "runs/r1/1"
    assert job_env.exclusive_from_env(prepared) is True
    assert job_env.deadline_at_from_env(prepared) == deadline_at
    shared = set(prepared) & set(ordinary)
    differing = {key for key in shared if prepared[key] != ordinary[key]}
    assert differing == {job_env.TOPIC, job_env.TRACEPARENT}
    assert set(prepared) - set(ordinary) == {job_env.PREPARED_ADMISSION}


# The read of a stop after the publish could not tell; the start's own GET later confirms it
# (`settle_prepared_stop`). INVARIANT: only that start is freed, and only once.


async def _unread(admission_id: UUID) -> bool:
    raise ConnectionResetError


async def _not_stopped(admission_id: UUID) -> bool:
    return False


async def _start(runner: QueueJobRunner, queue: _Queue, stopped: Any = _unread) -> None:
    await runner.schedule_prepared(
        "t1", "'question'", SHORT_S, admit=_Admit(queue), identity=CALLER, stopped=stopped
    )


async def test_a_confirmed_stop_after_an_unread_decision_frees_the_record_and_the_slot() -> None:
    queue = _Queue()
    runner = _runner(queue)
    await _start(runner, queue)
    assert "t1" in runner.accepted_ages()
    assert not await _slot_is_free(runner)

    await runner.settle_prepared_stop("t1", ADMISSION)

    assert "t1" not in runner.accepted_ages()
    assert await _slot_is_free(runner)


@pytest.mark.parametrize(
    ("topic", "admission"),
    [
        pytest.param("t1", UUID(int=7), id="another-admission"),
        pytest.param("t-other", ADMISSION, id="another-topic"),
    ],
)
async def test_a_confirmation_of_another_start_frees_nothing(topic: str, admission: UUID) -> None:
    queue = _Queue()
    runner = _runner(queue)
    await _start(runner, queue)

    await runner.settle_prepared_stop(topic, admission)

    assert "t1" in runner.accepted_ages()
    assert not await _slot_is_free(runner)
    # The start's own confirmation still frees it: the other one consumed nothing.
    await runner.settle_prepared_stop("t1", ADMISSION)
    assert await _slot_is_free(runner)


async def test_a_start_whose_read_answered_is_never_settled() -> None:
    queue = _Queue()
    runner = _runner(queue)
    await _start(runner, queue, _not_stopped)

    await runner.settle_prepared_stop("t1", ADMISSION)

    assert "t1" in runner.accepted_ages()
    assert not await _slot_is_free(runner)


async def test_a_later_start_of_the_topic_keeps_its_record_and_its_own_slot() -> None:
    queue = _Queue()
    runner = _runner(queue, caller_inflight_cap=2)
    await _start(runner, queue)
    await _start(runner, queue, _not_stopped)
    assert not await _slot_is_free(runner)

    await runner.settle_prepared_stop("t1", ADMISSION)

    assert "t1" in runner.accepted_ages()
    assert await _slot_is_free(runner)
    assert not await _slot_is_free(runner, "t-last")


async def test_a_pruned_start_is_forgotten_with_its_record() -> None:
    queue, clock = _Queue(), _Clock()
    runner = _runner(queue, clock=clock)
    await _start(runner, queue)
    clock.now += timedelta(seconds=58_800)

    assert await _slot_is_free(runner)

    assert runner._unread_stops == {}
