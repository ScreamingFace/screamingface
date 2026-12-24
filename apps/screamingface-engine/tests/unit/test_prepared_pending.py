"""A prepared GET's pending response, decided by its committed kind (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. The decision table, and the wait that applies it: the
run's frames, the commit signal and a poll each wake it, and each wake reads the committed kind.
INVARIANT: ``stopped`` answers at once; ``succeeded`` once its result frame is read; ``failed``
once a failed or timed-out terminal frame is read. At the end, ``failed`` answers from the commit,
and no kind, or one that cannot be read, is a 202 after a confirmed start, else a 503.
INVARIANT: a committed ``stopped`` or ``failed`` read at the end is never a 202 or a 503.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Iterator
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from _chat_app import result_frame, terminated_frame

from screamingface_engine.rest.prepared_pending import (
    Answer,
    Pending,
    PendingGets,
    Signals,
    final,
    problem_for,
    ready,
)
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_terminal_rows import Kind
from url4.streaming.interfaces import EventConsumer

ASYNC = pytest.mark.asyncio
TOPIC = "pending-topic"
RESULT = result_frame(TOPIC, body='{"answer": 4}')
SUCCEEDED = terminated_frame(TOPIC)
FAILED = terminated_frame(TOPIC, "failed", code="provider_error", message="upstream said no")
TIMED_OUT = terminated_frame(TOPIC, "timed_out", code="deadline", message="too slow")
LONG_S = 30.0


class _Store:
    """The committed kind, read through ``transact``; ``down`` makes every read fail."""

    def __init__(self, kind: Kind | None = None) -> None:
        self.kind: Kind | None = kind
        self.down = False
        self.reads = 0
        self.on_read: list[Kind | None] = []

    async def transact(self, work: Any) -> Kind | None:
        self.reads += 1
        if self.on_read:
            self.kind = self.on_read.pop(0)
        if self.down:
            raise ConnectionResetError("password=hunter2")
        return self.kind


class _Stream:
    """The run's frames, from the start; ``fail`` breaks the subscription."""

    def __init__(self, *frames: Any, fail: bool = False) -> None:
        self.frames: asyncio.Queue[Any] = asyncio.Queue()
        for frame in frames:
            self.frames.put_nowait(frame)
        self.fail = fail
        self.subscribed = 0
        self.closed = False

    async def subscribe(self, topic: str, from_sequence: int | None = None) -> AsyncIterator[Any]:
        assert (topic, from_sequence) == (TOPIC, None)
        self.subscribed += 1
        try:
            if self.fail:
                raise ConnectionResetError("broker said no")
            while True:
                yield await self.frames.get()
        finally:
            self.closed = True


class _Signals:
    """The commit signals: records every waiter, and wakes one on demand."""

    def __init__(self) -> None:
        self.waiters: dict[UUID, set[asyncio.Event]] = {}

    @contextlib.contextmanager
    def waiting(self, admission_id: UUID, wake: asyncio.Event) -> Iterator[None]:
        self.waiters.setdefault(admission_id, set()).add(wake)
        try:
            yield
        finally:
            self.waiters[admission_id].discard(wake)

    def signal(self, admission_id: UUID) -> None:
        for wake in self.waiters.get(admission_id, ()):
            wake.set()


def _pending(
    store: _Store, signals: _Signals | None = None, *, poll_s: float = LONG_S
) -> PendingGets:
    return PendingGets(
        cast(PreparedInputStore, store), cast(Signals | None, signals), poll_s=poll_s
    )


def _stream(stream: _Stream) -> EventConsumer:
    return cast(EventConsumer, stream)


async def _turns(n: int = 20) -> None:
    for _ in range(n):
        await asyncio.sleep(0)


# --- the decision table --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "result", "terminal", "answer"),
    [
        pytest.param("stopped", None, None, Answer.STOPPED, id="stopped-at-once"),
        pytest.param("stopped", RESULT, SUCCEEDED, Answer.STOPPED, id="stopped-over-frames"),
        pytest.param("succeeded", RESULT, None, Answer.RESULT, id="succeeded-with-result"),
        pytest.param("succeeded", None, SUCCEEDED, None, id="succeeded-waits-for-result"),
        pytest.param("failed", None, FAILED, Answer.FRAME, id="failed-frame"),
        pytest.param("failed", None, TIMED_OUT, Answer.FRAME, id="timed-out-frame"),
        pytest.param("failed", None, SUCCEEDED, None, id="failed-waits-for-failed-frame"),
        pytest.param("failed", RESULT, None, None, id="failed-ignores-a-result"),
        pytest.param(None, RESULT, SUCCEEDED, None, id="unset-waits-whatever-the-frames"),
    ],
)
def test_before_the_end_only_a_committed_kind_with_its_frame_answers(
    kind: Kind | None, result: Any, terminal: Any, answer: Answer | None
) -> None:
    decided = ready(kind, result, terminal)

    assert (decided and decided.answer) == answer


@pytest.mark.parametrize(
    ("kind", "result", "terminal", "answer"),
    [
        pytest.param("stopped", None, None, Answer.STOPPED, id="stopped"),
        pytest.param("succeeded", RESULT, None, Answer.RESULT, id="succeeded-with-result"),
        pytest.param("succeeded", None, None, Answer.ACCEPTED, id="succeeded-without-result"),
        pytest.param("failed", None, FAILED, Answer.FRAME, id="failed-with-frame"),
        pytest.param("failed", None, None, Answer.FAILED, id="failed-from-the-commit"),
        pytest.param(None, RESULT, SUCCEEDED, Answer.UNSET, id="unset-whatever-the-frames"),
    ],
)
def test_at_the_end_every_kind_answers(
    kind: Kind | None, result: Any, terminal: Any, answer: Answer
) -> None:
    assert final(kind, result, terminal).answer is answer


@pytest.mark.parametrize("confirmed", [True, False])
def test_a_committed_stop_is_the_c14_409_cancelled_for_any_start(confirmed: bool) -> None:
    problem = problem_for(Pending(Answer.STOPPED), confirmed=confirmed)

    assert problem is not None
    body = problem.problem
    assert (body.status, body.code, body.detail) == (409, "cancelled", "the run was stopped")
    assert problem.headers == {"Cache-Control": "private, no-store", "Vary": "X-User-Email"}


@pytest.mark.parametrize("confirmed", [True, False])
def test_a_committed_failure_with_no_frame_is_a_502_from_the_commit(confirmed: bool) -> None:
    problem = problem_for(Pending(Answer.FAILED), confirmed=confirmed)

    assert problem is not None
    body = problem.problem
    assert (body.status, body.code) == (502, "internal_error")
    assert body.detail == "the run failed; it may have run and been billed"
    assert "Retry-After" not in (problem.headers or {})


def test_no_kind_is_a_202_after_a_confirmed_start_and_a_503_after_an_unconfirmed_one() -> None:
    assert problem_for(Pending(Answer.UNSET), confirmed=True) is None
    problem = problem_for(Pending(Answer.UNSET), confirmed=False)

    assert problem is not None
    body = problem.problem
    assert (body.status, body.code) == (503, "start_unconfirmed")
    assert "resend" not in (body.detail or "") and "Retry-After" not in (problem.headers or {})


@pytest.mark.parametrize("answer", [Answer.RESULT, Answer.FRAME, Answer.ACCEPTED])
@pytest.mark.parametrize("confirmed", [True, False])
def test_an_answer_with_a_body_is_no_problem(answer: Answer, confirmed: bool) -> None:
    assert problem_for(Pending(answer), confirmed=confirmed) is None


# --- respond-async: one read ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "answer"),
    [
        pytest.param("stopped", Answer.STOPPED, id="stopped"),
        pytest.param("failed", Answer.FAILED, id="failed"),
        pytest.param("succeeded", Answer.ACCEPTED, id="succeeded"),
        pytest.param(None, Answer.UNSET, id="unset"),
    ],
)
@ASYNC
async def test_a_respond_async_start_reads_its_kind_once_and_subscribes_nothing(
    kind: Kind | None, answer: Answer
) -> None:
    store, stream, signals = _Store(kind), _Stream(), _Signals()
    admission = uuid4()

    decided = await _pending(store, signals).wait(_stream(stream), TOPIC, admission, 0.0)

    assert decided.answer is answer
    assert (store.reads, stream.subscribed) == (1, 0)
    assert signals.waiters[admission] == set()


@ASYNC
async def test_a_kind_that_cannot_be_read_is_unset_and_names_nothing_of_the_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = _Store("stopped")
    store.down = True

    decided = await _pending(store).wait(_stream(_Stream()), TOPIC, uuid4(), 0.0)

    assert decided.answer is Answer.UNSET
    assert "ConnectionResetError" in caplog.text and "hunter2" not in caplog.text


# --- a synchronous wait --------------------------------------------------------------------------


@ASYNC
async def test_a_stop_signalled_during_the_wait_answers_before_the_next_poll() -> None:
    store, signals = _Store(), _Signals()
    admission = uuid4()
    waiting = asyncio.create_task(
        _pending(store, signals).wait(_stream(_Stream()), TOPIC, admission, LONG_S)
    )
    await _turns()
    assert not waiting.done() and store.reads == 1

    store.kind = "stopped"
    signals.signal(admission)

    async with asyncio.timeout(2):
        decided = await waiting
    assert decided.answer is Answer.STOPPED
    assert store.reads == 2


@ASYNC
async def test_a_signal_for_another_admission_wakes_nothing() -> None:
    store, signals = _Store(), _Signals()
    waiting = asyncio.create_task(
        _pending(store, signals).wait(_stream(_Stream()), TOPIC, uuid4(), LONG_S)
    )
    await _turns()
    signals.signal(uuid4())
    await _turns()

    assert not waiting.done() and store.reads == 1
    waiting.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await waiting


@ASYNC
async def test_a_lost_signal_costs_one_poll() -> None:
    store = _Store()
    store.on_read = [None, None, "stopped"]

    async with asyncio.timeout(2):
        decided = await _pending(store, poll_s=0.02).wait(
            _stream(_Stream()), TOPIC, uuid4(), LONG_S
        )

    assert decided.answer is Answer.STOPPED
    assert store.reads == 3


@ASYNC
async def test_a_result_frame_with_a_committed_success_answers_the_result() -> None:
    store, stream = _Store("succeeded"), _Stream()
    waiting = asyncio.create_task(_pending(store).wait(_stream(stream), TOPIC, uuid4(), LONG_S))
    await _turns()
    assert not waiting.done()

    stream.frames.put_nowait(RESULT)

    async with asyncio.timeout(2):
        decided = await waiting
    assert (decided.answer, decided.result) == (Answer.RESULT, RESULT)
    assert stream.closed


@pytest.mark.parametrize("frame", [FAILED, TIMED_OUT], ids=["failed", "timed-out"])
@ASYNC
async def test_a_failed_frame_with_a_committed_failure_answers_the_frame(frame: Any) -> None:
    store, stream = _Store("failed"), _Stream(frame)

    async with asyncio.timeout(2):
        decided = await _pending(store).wait(_stream(stream), TOPIC, uuid4(), LONG_S)

    assert (decided.answer, decided.terminal) == (Answer.FRAME, frame)


@ASYNC
async def test_frames_with_no_committed_kind_keep_the_wait_until_its_end() -> None:
    store, stream = _Store(), _Stream(RESULT, SUCCEEDED)

    decided = await _pending(store, poll_s=0.02).wait(_stream(stream), TOPIC, uuid4(), 0.1)

    assert decided.answer is Answer.UNSET
    assert stream.closed


@ASYNC
async def test_a_committed_failure_with_no_frame_answers_from_the_commit_at_the_end() -> None:
    store = _Store("failed")

    decided = await _pending(store, poll_s=0.02).wait(_stream(_Stream()), TOPIC, uuid4(), 0.1)

    assert (decided.answer, decided.terminal) == (Answer.FAILED, None)


@ASYNC
async def test_a_stop_committed_just_before_the_end_is_read_by_the_final_read() -> None:
    store = _Store()
    store.on_read = [None, "stopped"]

    decided = await _pending(store).wait(_stream(_Stream()), TOPIC, uuid4(), 0.05)

    assert decided.answer is Answer.STOPPED
    assert store.reads == 2


@ASYNC
async def test_a_broken_subscription_leaves_the_poll_to_decide(
    caplog: pytest.LogCaptureFixture,
) -> None:
    store, stream = _Store(), _Stream(fail=True)
    store.on_read = [None, None, "stopped"]

    async with asyncio.timeout(2):
        decided = await _pending(store, poll_s=0.02).wait(_stream(stream), TOPIC, uuid4(), LONG_S)

    assert decided.answer is Answer.STOPPED
    assert "ConnectionResetError" in caplog.text and "broker said no" not in caplog.text


@ASYNC
async def test_a_cancelled_wait_ends_its_subscription_and_its_waiter() -> None:
    store, stream, signals = _Store(), _Stream(), _Signals()
    admission = uuid4()
    waiting = asyncio.create_task(
        _pending(store, signals).wait(_stream(stream), TOPIC, admission, LONG_S)
    )
    await _turns()
    assert stream.subscribed == 1 and len(signals.waiters[admission]) == 1

    waiting.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await waiting

    assert stream.closed
    assert signals.waiters[admission] == set()
