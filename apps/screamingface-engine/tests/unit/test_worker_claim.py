"""The worker's claim and supervision logic (OME-1089), against fakes.

The worker's contract is mostly about what it does with a claimed message: dedupe,
spawn, heartbeat, classify, ack. The broker behavior (redelivery, ack_wait, the
durable consumer) is pinned by the integration suite; here the queue, the publisher,
and the child process are fakes, so each decision is observable in isolation.
"""

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import nats
import nats.errors
import pytest

from screamingface_engine import job_env
from screamingface_engine.adapters.jetstream import QueueReadError
from screamingface_engine.runner_queue import encode_message
from screamingface_engine.worker.loop import Worker
from screamingface_engine.worker.supervisor import (
    CANCELLED,
    CHILD_EXITED,
    DEADLINE_EXCEEDED,
    KILLED,
    OOM_KILLED,
    QUEUE_EXPIRED,
    WORKER_DRAINING,
    WORKER_LOST,
)
from url4.streaming.protocol import TerminatedData, TerminatedEvent, source_for

pytestmark = pytest.mark.asyncio


class _FakeMsg:
    """A claimed queue message: records acks and in-progress heartbeats."""

    def __init__(
        self,
        data: bytes,
        *,
        published_at: datetime | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.data = data
        self.metadata = SimpleNamespace(timestamp=published_at or datetime.now(UTC))
        self.headers = headers
        self.acked = False
        self.in_progress_calls = 0

    async def ack(self) -> None:
        self.acked = True

    async def in_progress(self) -> None:
        self.in_progress_calls += 1


class _FakePublisher:
    """The slice of `JetStreamPublisher` the supervisor uses, recording every call."""

    def __init__(self, last_frame: TerminatedEvent | None = None) -> None:
        self._last_frame = last_frame
        self.published: list[Any] = []
        self.ensured: list[str] = []

    async def last_frame(self, topic: str) -> TerminatedEvent | None:
        return self._last_frame

    async def ensure_stream(self, topic: str) -> None:
        self.ensured.append(topic)

    async def publish(self, topic: str, event: Any) -> None:
        self.published.append(event)

    async def flush(self) -> None:
        pass


class _FakeProcess:
    """A controllable child: `wait()` blocks until released, or exits immediately."""

    def __init__(
        self, exit_code: int = 0, *, hang: bool = False, ignores_sigterm: bool = False
    ) -> None:
        self._exit_code = exit_code
        self._hang = hang
        self._ignores_sigterm = ignores_sigterm
        self._released = asyncio.Event()
        self.returncode: int | None = None
        self.stdout = None
        self.stderr = None
        self.terminate_calls = 0
        self.kill_calls = 0

    async def wait(self) -> int:
        if self._hang:
            await self._released.wait()
        self.returncode = self._exit_code
        return self.returncode

    def release(self, code: int | None = None) -> None:
        if code is not None:
            self._exit_code = code
        self._released.set()

    def terminate(self) -> None:
        self.terminate_calls += 1
        if self._ignores_sigterm:
            return
        self.release(-15)

    def kill(self) -> None:
        self.kill_calls += 1
        self.release(-9)


class _FakeQueue:
    """A queue that serves scripted batches, then returns empty after each timeout (an
    empty queue)."""

    def __init__(self, batches: list[list[_FakeMsg]] | None = None) -> None:
        self._batches = list(batches or [])
        self.pull_calls: list[tuple[int, float]] = []

    async def release_held(self) -> int:
        return 0

    async def pull(self, batch: int, timeout_s: float) -> list[_FakeMsg]:
        self.pull_calls.append((batch, timeout_s))
        if self._batches:
            return self._batches.pop(0)
        await asyncio.sleep(timeout_s)
        return []


def _worker(
    queue: _FakeQueue,
    publisher: _FakePublisher,
    *,
    slots: int = 2,
    spawn: Any = None,
    **kwargs: Any,
) -> Worker:
    return Worker(
        queue=queue,
        publisher=publisher,
        slots=slots,
        drain_grace_s=kwargs.pop("drain_grace_s", 0.1),
        io_capacity=kwargs.pop("io_capacity", 4),
        memory_budget_bytes=kwargs.pop("memory_budget_bytes", 1024**3),
        spawn=spawn,
        pull_timeout_s=kwargs.pop("pull_timeout_s", 0.1),
        heartbeat_interval_s=kwargs.pop("heartbeat_interval_s", 20.0),
        deadline_margin_s=kwargs.pop("deadline_margin_s", 30.0),
        kill_grace_s=kwargs.pop("kill_grace_s", 0.05),
        control=kwargs.pop("control", None),
    )


def _async_proc(proc: _FakeProcess) -> Any:
    """A spawn callable that returns a fixed fake process."""

    async def _spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        return proc

    return _spawn


async def _wait_until(predicate: Any, timeout_s: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


def _message(topic: str, deadline_s: int = 60, grace_s: float = 60.0) -> bytes:
    """A queue message body with a controllable deadline and stream grace, so the hard-wall
    tests do not have to wait out the production defaults."""
    return json.dumps(
        {
            job_env.TOPIC: topic,
            job_env.EXPRESSION: "'hi'",
            job_env.JOB_DEADLINE_S: str(deadline_s),
            job_env.STREAM_GRACE_S: str(grace_s),
        }
    ).encode()


def _terminal(topic: str, status: str = "succeeded") -> TerminatedEvent:
    return TerminatedEvent(
        id="already-there",
        source=source_for(topic),
        subject=topic,
        data=TerminatedData(status=status),  # type: ignore[arg-type]
    )


# --- 1. dedupe: a terminal frame already on the stream means ack and skip ------------------


async def test_a_terminal_frame_already_on_the_stream_acks_without_spawning() -> None:
    """Redelivery, cancel-before-claim, and stale messages are one check: a terminal frame
    on the run's stream means the run is over, so the message is acked and no child is
    ever spawned."""
    topic = "t-dedupe"
    publisher = _FakePublisher(last_frame=_terminal(topic))
    msg = _FakeMsg(encode_message(topic, "'hi'", 60))
    spawned: list[Any] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        spawned.append(args)
        return _FakeProcess()

    worker = _worker(_FakeQueue(), publisher, spawn=fake_spawn)
    await worker._supervisor.supervise(msg)

    assert msg.acked
    assert not spawned
    assert not publisher.published


# --- 8. queue-time expiry ------------------------------------------------------------------


async def test_an_expired_capability_is_acked_with_a_queue_expired_frame() -> None:
    """A message whose run's deadline has already elapsed while queued is dropped with a
    named `queue_expired` terminal frame — never executed late."""
    topic = "t-expired"
    publisher = _FakePublisher()
    msg = _FakeMsg(
        encode_message(topic, "'hi'", 60),
        published_at=datetime.now(UTC) - timedelta(seconds=100),
    )
    spawned: list[Any] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        spawned.append(args)
        return _FakeProcess()

    worker = _worker(_FakeQueue(), publisher, spawn=fake_spawn)
    await worker._supervisor.supervise(msg)

    assert msg.acked
    assert not spawned
    assert len(publisher.published) == 1
    frame = publisher.published[0]
    assert frame.data.status == "failed"
    assert frame.data.error is not None and frame.data.error.code == QUEUE_EXPIRED
    assert frame.source == source_for(topic)


async def test_a_fresh_message_is_not_expired() -> None:
    """The expiry check must not drop a message that still has time: the safe direction is
    to execute."""
    topic = "t-fresh"
    publisher = _FakePublisher()
    msg = _FakeMsg(encode_message(topic, "'hi'", 60))  # published now
    worker = _worker(_FakeQueue(), publisher, spawn=_async_proc(_FakeProcess()))
    await worker._supervisor.supervise(msg)

    assert not publisher.published
    assert msg.acked


# --- 3. exit classification ----------------------------------------------------------------


async def test_a_clean_exit_adds_nothing_when_the_child_published_its_terminal_frame() -> None:
    """Exit 0 with the child's own terminal frame on the stream: the worker adds nothing —
    a second terminal frame would be a duplicate."""
    topic = "t-clean"
    publisher = _FakePublisher(last_frame=_terminal(topic))
    msg = _FakeMsg(encode_message(topic, "'hi'", 60))
    worker = _worker(_FakeQueue(), publisher, spawn=_async_proc(_FakeProcess(0)))
    await worker._supervisor.supervise(msg)

    assert msg.acked
    assert not publisher.published


async def test_a_clean_exit_adds_nothing_even_when_the_stream_is_gone() -> None:
    """Exit 0 with no terminal frame visible: the child's own teardown reclaimed the stream
    only AFTER publishing its terminal frame, so the worker still adds nothing."""
    topic = "t-clean-reclaimed"
    publisher = _FakePublisher()  # no stream at all
    msg = _FakeMsg(encode_message(topic, "'hi'", 60))
    worker = _worker(_FakeQueue(), publisher, spawn=_async_proc(_FakeProcess(0)))
    await worker._supervisor.supervise(msg)

    assert msg.acked
    assert not publisher.published


async def test_a_nonzero_exit_publishes_a_named_failure() -> None:
    topic = "t-exit3"
    publisher = _FakePublisher()
    msg = _FakeMsg(encode_message(topic, "'hi'", 60))
    worker = _worker(_FakeQueue(), publisher, spawn=_async_proc(_FakeProcess(3)))
    await worker._supervisor.supervise(msg)

    assert msg.acked
    assert len(publisher.published) == 1
    frame = publisher.published[0]
    assert frame.data.status == "failed"
    assert frame.data.error is not None and frame.data.error.code == CHILD_EXITED
    assert "3" in (frame.data.error.message or "")


async def test_a_signal_death_publishes_a_named_failure() -> None:
    topic = "t-signal"
    publisher = _FakePublisher()
    msg = _FakeMsg(encode_message(topic, "'hi'", 60))
    worker = _worker(_FakeQueue(), publisher, spawn=_async_proc(_FakeProcess(-11)))
    await worker._supervisor.supervise(msg)

    assert msg.acked
    frame = publisher.published[0]
    assert frame.data.status == "failed"
    assert frame.data.error is not None and frame.data.error.code == KILLED
    assert "11" in (frame.data.error.message or "")


async def test_exit_137_publishes_an_oom_failure() -> None:
    """137 is the OOMKilled exit: the OS killed the run for its memory, and the client
    must see that name rather than a generic failure."""
    topic = "t-oom"
    publisher = _FakePublisher()
    msg = _FakeMsg(encode_message(topic, "'hi'", 60))
    worker = _worker(_FakeQueue(), publisher, spawn=_async_proc(_FakeProcess(137)))
    await worker._supervisor.supervise(msg)

    assert msg.acked
    frame = publisher.published[0]
    assert frame.data.status == "failed"
    assert frame.data.error is not None and frame.data.error.code == OOM_KILLED


# --- 4. the hard wall ----------------------------------------------------------------------


async def test_a_hung_child_is_sigterm_then_sigkill_and_publishes_a_deadline_frame() -> None:
    """A child hung past `deadline_s + STREAM_GRACE_S + margin` gets SIGTERM, then SIGKILL
    when it ignores that, and the run ends in a named `timed_out` frame."""
    topic = "t-hung"
    publisher = _FakePublisher()
    msg = _FakeMsg(_message(topic, deadline_s=1, grace_s=0))
    proc = _FakeProcess(hang=True, ignores_sigterm=True)
    worker = _worker(
        _FakeQueue(),
        publisher,
        spawn=_async_proc(proc),
        deadline_margin_s=0.05,  # hard wall = 1 + 0 + 0.05
        kill_grace_s=0.05,
    )
    await worker._supervisor.supervise(msg)

    assert proc.terminate_calls == 1
    assert proc.kill_calls == 1
    assert msg.acked
    frame = publisher.published[0]
    assert frame.data.status == "timed_out"
    assert frame.data.error is not None and frame.data.error.code == DEADLINE_EXCEEDED


async def test_a_child_that_dies_on_sigterm_is_not_sigkilled() -> None:
    """The SIGKILL is the backstop, not the norm: a child that honors SIGTERM is killed
    once."""
    topic = "t-hung-obedient"
    publisher = _FakePublisher()
    msg = _FakeMsg(_message(topic, deadline_s=1, grace_s=0))
    proc = _FakeProcess(hang=True)  # honors SIGTERM
    worker = _worker(
        _FakeQueue(),
        publisher,
        spawn=_async_proc(proc),
        deadline_margin_s=0.05,
        kill_grace_s=0.05,
    )
    await worker._supervisor.supervise(msg)

    assert proc.terminate_calls == 1
    assert proc.kill_calls == 0
    assert msg.acked
    assert publisher.published[0].data.status == "timed_out"


# --- 5. heartbeats -------------------------------------------------------------------------


async def test_heartbeats_keep_a_long_childs_message_unacked() -> None:
    """While a child runs, the supervisor extends the message's ack_wait with
    `in_progress()` heartbeats, and the message is not acked until the child exits."""
    topic = "t-long"
    publisher = _FakePublisher()
    msg = _FakeMsg(encode_message(topic, "'hi'", 60))
    proc = _FakeProcess(hang=True)
    worker = _worker(
        _FakeQueue(),
        publisher,
        spawn=_async_proc(proc),
        heartbeat_interval_s=0.01,
    )
    supervise = asyncio.create_task(worker._supervisor.supervise(msg))

    await _wait_until(lambda: msg.in_progress_calls >= 2)
    assert not msg.acked, "a live run must not be acked"

    proc.release(0)
    await supervise
    assert msg.acked


# --- 2. slot accounting --------------------------------------------------------------------


async def test_the_fetch_batch_equals_free_slots_and_never_exceeds_them() -> None:
    """The loop computes the fetch batch from FREE slots: it claims exactly `worker_slots`
    at first, then exactly one per freed slot — never more than the pool can hold, so a
    sibling pull consumer is never starved."""
    queue = _FakeQueue(
        [
            [
                _FakeMsg(encode_message("t1", "'hi'", 60)),
                _FakeMsg(encode_message("t2", "'hi'", 60)),
            ],
            [_FakeMsg(encode_message("t3", "'hi'", 60))],
        ]
    )
    procs: list[_FakeProcess] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        proc = _FakeProcess(hang=True)
        procs.append(proc)
        return proc

    worker = _worker(queue, _FakePublisher(), slots=2, spawn=fake_spawn)
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))

        await _wait_until(lambda: len(procs) == 2)
        assert queue.pull_calls[0][0] == 2, "the first fetch must claim the whole pool"
        assert len(worker._active) == 2

        procs[0].release(0)  # one run finishes -> one slot frees
        await _wait_until(lambda: len(procs) == 3)
        assert queue.pull_calls[1][0] == 1, "the next fetch must claim exactly the freed slot"
        assert len(worker._active) == 2, "the pool must never exceed worker_slots"

        for proc in procs:
            proc.release(0)
        claim.cancel()


# --- 7. drain ------------------------------------------------------------------------------


async def test_drain_stops_pulling_and_terminates_children_with_a_worker_draining_reason() -> None:
    """On the drain signal the worker stops pulling; in-flight children survive to
    `drain_grace_s`; then they are SIGTERM'd and each run ends in
    `Terminated(stopped)` with a `worker_draining` reason."""
    queue = _FakeQueue([[_FakeMsg(encode_message("t1", "'hi'", 60))]])
    procs: list[_FakeProcess] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        proc = _FakeProcess(hang=True)
        procs.append(proc)
        return proc

    publisher = _FakePublisher()
    worker = _worker(queue, publisher, slots=1, spawn=fake_spawn, drain_grace_s=0.2)
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))

        await _wait_until(lambda: len(procs) == 1)
        assert len(queue.pull_calls) == 1

        worker._draining.set()
        await asyncio.sleep(0.1)  # inside the drain grace
        assert procs[0].terminate_calls == 0, "a child must survive to the drain grace"
        assert len(queue.pull_calls) == 1, "the worker must stop pulling on the drain signal"

        await _wait_until(lambda: procs[0].terminate_calls == 1)
        await _wait_until(
            lambda: bool(publisher.published) and publisher.published[-1].data.status == "stopped"
        )
        frame = publisher.published[-1]
        assert frame.data.error is not None and frame.data.error.code == WORKER_DRAINING

        await claim
        assert len(queue.pull_calls) == 1


async def test_a_drain_child_that_ignores_sigterm_is_still_acked_not_cancelled() -> None:
    """The drain kill's backstop must reap on a FRESH wait. `wait_for` CANCELS the
    original wait task when it times out, and awaiting the cancelled task re-raises
    `CancelledError` — which would abort `supervise` before the terminal frame and the
    ack, so the run would redeliver and execute twice instead of ending in
    `Terminated(stopped, worker_draining)`."""
    queue = _FakeQueue([[_FakeMsg(encode_message("t-stubborn", "'hi'", 60))]])
    procs: list[_FakeProcess] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        proc = _FakeProcess(hang=True, ignores_sigterm=True)
        procs.append(proc)
        return proc

    publisher = _FakePublisher()
    worker = _worker(
        queue, publisher, slots=1, spawn=fake_spawn, drain_grace_s=0.1, kill_grace_s=0.05
    )
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))

        await _wait_until(lambda: len(procs) == 1)
        worker._draining.set()
        await _wait_until(lambda: procs[0].terminate_calls == 1)
        await _wait_until(lambda: procs[0].kill_calls == 1, timeout_s=5.0)
        await _wait_until(
            lambda: bool(publisher.published) and publisher.published[-1].data.status == "stopped"
        )
        frame = publisher.published[-1]
        assert frame.data.error is not None and frame.data.error.code == WORKER_DRAINING
        assert procs[0].returncode == -9, "the fresh wait must reap the SIGKILL exit"

        await claim


# --- heartbeat resilience (review follow-up) ------------------------------------------------


class _FlakyMsg(_FakeMsg):
    """A claimed message whose `in_progress()` fails the first N times — a broker blip."""

    def __init__(self, data: bytes, *, failures: int) -> None:
        super().__init__(data)
        self._failures = failures
        self.attempts = 0

    async def in_progress(self) -> None:
        self.attempts += 1
        if self.attempts <= self._failures:
            raise ConnectionError("broker reset")
        await super().in_progress()


async def test_a_transient_heartbeat_failure_does_not_stop_the_heartbeats() -> None:
    """`in_progress()` is a broker RPC; one transient failure (a connection blip) must
    not kill the heartbeat task — a dead heartbeat means the ack_wait runs out and the
    message is redelivered mid-run to a second worker: the exact double-run the
    heartbeat exists to prevent. The loop logs and keeps extending."""
    topic = "t-blip"
    msg = _FlakyMsg(encode_message(topic, "'hi'", 60), failures=1)
    proc = _FakeProcess(hang=True)
    worker = _worker(
        _FakeQueue(), _FakePublisher(), spawn=_async_proc(proc), heartbeat_interval_s=0.01
    )
    supervise = asyncio.create_task(worker._supervisor.supervise(msg))

    await _wait_until(lambda: msg.in_progress_calls >= 3)  # failed once, kept going
    assert not msg.acked, "a live run must not be acked"

    proc.release(0)
    await supervise
    assert msg.acked


async def test_a_dead_heartbeat_task_does_not_break_the_runs_cleanup() -> None:
    """The heartbeat task can FAIL outright (every extension raises). `cancel()` is a
    no-op on an already-finished task, and the cleanup awaited it FIRST — the task's
    own exception blew the finally block open, so every line after it was skipped: the
    child stayed in `_children` forever and a live child was never killed. The reaping
    must be unraisable; the child is released regardless."""
    topic = "t-dead-hb"
    msg = _FlakyMsg(encode_message(topic, "'hi'", 60), failures=10**9)  # always fails
    proc = _FakeProcess(hang=True)
    worker = _worker(
        _FakeQueue(), _FakePublisher(), spawn=_async_proc(proc), heartbeat_interval_s=0.01
    )
    supervise = asyncio.create_task(worker._supervisor.supervise(msg))

    await _wait_until(lambda: msg.attempts >= 1)  # the heartbeat has failed and died
    proc.release(0)
    await supervise  # must NOT re-raise the heartbeat's ConnectionError
    assert msg.acked
    assert proc not in worker._supervisor._children, "a finished run must release its child"


# --- review follow-ups: classification, expiry stamp, blast radius, duplicates ------------


def test_an_unrelated_failure_during_drain_is_not_relabeled_a_drain_stop() -> None:
    """The drain flag is GLOBAL; a child that OOMs or crashes for its OWN reasons during
    the grace window used to be relabeled `stopped/worker_draining`, masking real failures
    during rolling deploys. Only a child the drain actually terminated (`outcome ==
    "draining"`) classifies as a drain-stop."""
    worker = _worker(_FakeQueue(), _FakePublisher())
    worker._draining.set()
    classify = worker._supervisor._classify

    oom = classify("finished", 137, "topic-oom")
    assert oom is not None and oom[0] == "failed" and oom[1] == OOM_KILLED

    crash = classify("finished", 1, "topic-crash")
    assert crash is not None and crash[0] == "failed" and crash[1] == CHILD_EXITED

    drain_kill = classify("draining", None, "topic-drain")
    assert drain_kill is not None
    assert drain_kill[0] == "stopped" and drain_kill[1] == WORKER_DRAINING


async def test_a_child_exit_racing_the_drain_signal_reads_as_draining() -> None:
    """When the drain fires and the child exits in the same scheduling batch, BOTH wait
    tasks complete — and the exit is the drain's doing. Reading that race as a natural
    "finished" hands the classifier a drain kill (rc -15) as the child's own failure."""
    proc = _FakeProcess(exit_code=-15)
    proc.release(-15)  # already gone by the time the drain fires
    worker = _worker(_FakeQueue(), _FakePublisher())
    worker._terminating.set()

    outcome = await worker._supervisor._wait_for_child(proc, hard_wall_s=None)

    assert outcome == "draining"


async def test_a_backlogged_run_expires_from_its_enqueue_stamp_not_its_delivery() -> None:
    """`msg.metadata.timestamp` is the DELIVERY moment (~now at claim time), so a run that
    sat backlogged past its deadline read as age ~0 and the expiry drop never fired. The
    publisher stamps the enqueue wall-clock; the claim gate must measure from THAT."""
    from screamingface_engine.subjects import ENQUEUED_AT_HEADER

    body = _message("topic-backlogged", deadline_s=60)
    msg = _FakeMsg(
        body,
        # Delivery is fresh (the pull just happened); the enqueue stamp is 120s old.
        published_at=datetime.now(UTC),
        headers={ENQUEUED_AT_HEADER: (datetime.now(UTC) - timedelta(seconds=120)).isoformat()},
    )
    publisher = _FakePublisher()
    worker = _worker(_FakeQueue(), publisher, spawn=_async_proc(_FakeProcess()))

    await worker._supervisor.supervise(msg)

    assert msg.acked, "an expired run is acked away, not redelivered"
    assert worker._supervisor._topics_in_flight == set()
    assert all(
        getattr(e.data, "error", None) is not None and e.data.error.code == "queue_expired"
        for e in publisher.published
    ), f"expected a queue_expired frame, got {publisher.published}"
    # And it never forked a child for an expired run.
    assert not worker._supervisor._children


async def test_one_unreadable_dedupe_read_kills_no_runs_and_leaves_the_claim() -> None:
    """The supervisors share one TaskGroup: an error escaping a claim's dedupe read — a
    momentary NATS blip, not a JetStream verdict — cancelled EVERY co-located run. A
    transient read now skips THAT claim only (no ack: the queue redelivers), and the
    healthy sibling runs to completion untouched."""

    from screamingface_engine.adapters.jetstream import QueueReadError

    class _BlipPublisher(_FakePublisher):
        def __init__(self) -> None:
            super().__init__()
            self.blips = 0

        async def last_frame(self, topic: str) -> Any:
            if topic == "topic-blip":
                self.blips += 1
                raise QueueReadError("stream tail unreadable for topic-blip")
            return await super().last_frame(topic)

    publisher = _BlipPublisher()
    healthy = _async_proc(_FakeProcess(exit_code=0, hang=True))
    worker = _worker(_FakeQueue(), publisher, spawn=healthy)
    blip_msg = _FakeMsg(_message("topic-blip"))
    healthy_msg = _FakeMsg(_message("topic-healthy"))

    async with asyncio.TaskGroup() as tg:
        tg.create_task(worker._supervisor.supervise(blip_msg))
        tg.create_task(worker._supervisor.supervise(healthy_msg))
        await _wait_until(lambda: publisher.blips >= 1)
        await _wait_until(lambda: worker._supervisor._children)
        for proc in tuple(worker._supervisor._children):
            # `_children` is typed to the `_ChildProcess` Protocol; `release` belongs to the
            # fake this test injected, so the cast is what tells pyright which one it is.
            cast(_FakeProcess, proc).release(0)

    assert not blip_msg.acked, "an unreadable tail is not 'no terminal frame' — redeliver it"
    assert healthy_msg.acked


async def test_a_duplicate_claim_of_a_running_topic_is_acked_away_without_a_second_child():
    """Redelivery can race an in-flight original (an `ack_wait` shorter than a supervision
    gap). The duplicate used to fork a SECOND child for one topic, racing its sibling to
    the terminal frame. It is now acked away — the original owns the outcome."""
    proc = _FakeProcess(hang=True)
    spawns: list[Any] = []

    async def _spawn(*args: Any, **kwargs: Any) -> Any:
        spawns.append(args)
        return proc

    worker = _worker(_FakeQueue(), _FakePublisher(), spawn=_spawn)
    body = _message("topic-dup")
    original = asyncio.ensure_future(worker._supervisor.supervise(_FakeMsg(body)))

    await _wait_until(lambda: len(spawns) == 1)  # the original is mid-run

    duplicate = _FakeMsg(body)
    await worker._supervisor.supervise(duplicate)

    assert duplicate.acked, "the duplicate is done — acked, not left to redeliver in a loop"
    assert len(spawns) == 1, "no second child for one topic"

    proc.release(0)
    await original
    assert original.done() and not original.cancelled()


def test_the_heartbeat_is_derived_from_the_ack_wait() -> None:
    """The heartbeat must stay at `ack_wait / 3` (capped at the 20s constant) for EVERY
    configuration: slower, and JetStream redelivers a still-running run to a second
    worker — the double execution the heartbeat exists to prevent."""
    from screamingface_engine.worker.supervisor import derived_heartbeat_interval_s

    assert derived_heartbeat_interval_s(60.0) == 20.0
    assert derived_heartbeat_interval_s(30.0) == 10.0
    assert derived_heartbeat_interval_s(15.0) == 5.0
    assert derived_heartbeat_interval_s(3.0) == 1.0
    for ack_wait in (3.0, 9.5, 60.0, 600.0):
        assert derived_heartbeat_interval_s(ack_wait) <= ack_wait / 3.0 + 1e-9


def test_settings_refuse_an_ack_wait_the_heartbeat_cannot_survive(monkeypatch: Any) -> None:
    """Below 3s the derived heartbeat collapses under 1s; refused at startup rather than
    as a mid-flight double execution."""
    from pydantic import ValidationError

    from screamingface_engine.config import Settings

    monkeypatch.setenv("URL4_CLOUD_RUN_QUEUE_ACK_WAIT_S", "2")
    with pytest.raises(ValidationError, match="run_queue_ack_wait_s"):
        Settings()


# --- 8. the review pass-2 cascade and drain cluster (P2-1, N-3, P2-6, N-2) ---------------


async def test_a_supervisors_post_exit_read_failing_does_not_kill_a_siblings_live_child() -> None:
    """P2-1: `_publish_if_needed`'s terminal-frame read runs AFTER the child exited, in a
    supervisor that still has to ack. An unguarded `QueueReadError` escaped into the
    shared TaskGroup and cancelled every co-located supervisor — each sibling's cleanup
    SIGKILLs its live child, so one momentary broker blip at one run's exit killed every
    healthy run on the pod. The read is now guarded: the classified frame is published
    anyway (an unreadable tail is not 'no frame'), the ack still runs, and the sibling
    is untouched."""
    raise_msg = _FakeMsg(encode_message("t-raise", "'hi'", 60))
    sib_msg = _FakeMsg(encode_message("t-sib", "'hi'", 60))
    sib = _FakeProcess(hang=True)

    class _RaisingOnSecondReadPublisher(_FakePublisher):
        """`last_frame` returns None on the first read of a topic and raises on the second
        — the claim-time gate is the first read, the post-exit read is the second, which
        is exactly the failing point P2-1 guards."""

        def __init__(self) -> None:
            super().__init__()
            self._reads: dict[str, int] = {}

        async def last_frame(self, topic: str) -> TerminatedEvent | None:
            n = self._reads.get(topic, 0) + 1
            self._reads[topic] = n
            if n >= 2:
                raise QueueReadError("stream tail unreadable")
            return None

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        env = kwargs["env"]
        if env[job_env.TOPIC] == "t-raise":
            return _FakeProcess(exit_code=1)  # exits non-zero; its post-exit read raises
        return sib

    publisher = _RaisingOnSecondReadPublisher()
    queue = _FakeQueue([[raise_msg, sib_msg]])
    worker = _worker(queue, publisher, slots=2, spawn=fake_spawn, drain_grace_s=0.1)
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))  # noqa: SLF001
        # The raising run's classified frame is still published (the fix publishes on an
        # unreadable tail rather than losing the run's only account of its death).
        await _wait_until(lambda: bool(publisher.published))
        await asyncio.sleep(0.05)  # a moment for a (wrong) cascade cancellation to land
        assert sib.kill_calls == 0, "a sibling's live child must not be SIGKILLed"
        assert sib.terminate_calls == 0, "a sibling's live child must not be touched at all"
        worker._draining.set()  # noqa: SLF001
        sib.release(0)
        await claim
    assert raise_msg.acked, "the raising run's message must still be acked"
    assert publisher.published[0].data.status == "failed"


async def test_a_broker_error_from_pull_does_not_cancel_in_flight_supervisors() -> None:
    """N-3: a transient broker error from `pull` (including the `ensure_stream` it wraps)
    used to escape the claim loop into the shared TaskGroup, cancelling every co-located
    supervisor and SIGKILLing its live children — the same cascade as P2-1, reached from
    the claim side. The loop now catches it, logs, backs off, and retries."""
    sib_msg = _FakeMsg(encode_message("t-sib", "'hi'", 60))
    sib = _FakeProcess(hang=True)

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        return sib

    class _ErroringQueue(_FakeQueue):
        """Serves the scripted batch FIRST, then raises on the next pull — the blip
        lands with the sibling's supervisor LIVE and its child running (V-9: erroring
        on the first pull, before any supervisor existed, left the blast-radius
        assertion nothing to blast)."""

        def __init__(self) -> None:
            super().__init__([[sib_msg]])
            self.pull_count = 0

        async def pull(self, batch: int, timeout_s: float) -> list[_FakeMsg]:
            self.pull_calls.append((batch, timeout_s))
            self.pull_count += 1
            if self.pull_count == 2:
                raise nats.errors.Error("transient broker blip")
            if self._batches:
                return self._batches.pop(0)
            await asyncio.sleep(timeout_s)
            return []

    queue = _ErroringQueue()
    worker = _worker(queue, _FakePublisher(), slots=2, spawn=fake_spawn, drain_grace_s=0.1)
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))  # noqa: SLF001
        # Pull 2 is the blip; pull 3 existing at all is the proof the loop SURVIVED it
        # with the sibling still in flight — on unfixed code the exception kills the
        # loop task here and no third pull ever happens.
        await _wait_until(lambda: queue.pull_count >= 3, timeout_s=5.0)
        assert sib.kill_calls == 0, "a live sibling must survive the claim-side blip"
        worker._draining.set()  # noqa: SLF001
        await _wait_until(lambda: sib.terminate_calls == 1 or sib.kill_calls == 1, timeout_s=5.0)
        assert sib.kill_calls == 0, "the sibling must not be caught in any cascade"
        assert sib.terminate_calls == 1, "the run must be drained, not killed"
        await claim


async def test_a_run_mid_spawn_when_the_signal_lands_still_gets_the_drain_grace() -> None:
    """P2-6: a run whose child is still spawning when the drain signal lands used to find
    `_children` empty, consume ZERO grace — `_terminating` was set immediately and the
    run was SIGKILL'd `kill_grace` after spawn with no chance to finish naturally. The
    drain waits on the ACTIVE tasks (registered at claim time), so a mid-spawn run gets
    the full grace window and then a clean SIGTERM."""
    queue = _FakeQueue([[_FakeMsg(encode_message("t-midspawn", "'hi'", 60))]])
    spawn_started = asyncio.Event()
    release_spawn = asyncio.Event()
    procs: list[_FakeProcess] = []

    async def delayed_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        spawn_started.set()
        await release_spawn.wait()
        proc = _FakeProcess(hang=True)
        procs.append(proc)
        return proc

    worker = _worker(
        queue, _FakePublisher(), slots=1, spawn=delayed_spawn, drain_grace_s=0.2, kill_grace_s=0.05
    )
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))  # noqa: SLF001
        await _wait_until(spawn_started.is_set)
        t0 = time.monotonic()
        worker._draining.set()  # noqa: SLF001 — the signal lands mid-spawn
        await asyncio.sleep(0.05)
        release_spawn.set()  # the child registers during the drain
        await _wait_until(
            lambda: bool(procs) and (procs[0].terminate_calls == 1 or procs[0].kill_calls == 1),
            timeout_s=5.0,
        )
        assert procs[0].terminate_calls == 1, "a mid-spawn run must get a clean SIGTERM"
        assert procs[0].kill_calls == 0, "it must never reach the bare-SIGKILL path"
        assert time.monotonic() - t0 >= 0.15, "the drain must honor the grace window"
        await claim


async def test_a_child_registered_after_the_drain_passes_still_gets_sigterm_before_sigkill() -> (
    None
):
    """N-2: a child that spawns AFTER the drain's grace has expired used to miss the
    one-shot SIGTERM pass — its supervisor found `_terminating` already set and
    hard-killed it `kill_grace` after spawn, never SIGTERM'd, with no chance to publish
    its frames. The drain now terminates children as they appear until the pool empties,
    so the late child still receives SIGTERM before any SIGKILL."""
    queue = _FakeQueue([[_FakeMsg(encode_message("t-late", "'hi'", 60))]])
    release_spawn = asyncio.Event()
    procs: list[_FakeProcess] = []

    async def delayed_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        await release_spawn.wait()
        proc = _FakeProcess(hang=True)
        procs.append(proc)
        return proc

    worker = _worker(
        queue, _FakePublisher(), slots=1, spawn=delayed_spawn, drain_grace_s=0.05, kill_grace_s=0.2
    )
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))  # noqa: SLF001
        await asyncio.sleep(0.05)  # let the claim land and the spawn begin blocking
        worker._draining.set()  # noqa: SLF001
        # Let the drain pass its grace AND (old code) its one-shot terminate pass.
        await _wait_until(lambda: worker._terminating.is_set())  # noqa: SLF001
        release_spawn.set()  # the child registers AFTER the pass
        await _wait_until(
            lambda: bool(procs) and (procs[0].terminate_calls == 1 or procs[0].kill_calls == 1),
            timeout_s=5.0,
        )
        assert procs[0].terminate_calls == 1, "a late child must receive SIGTERM"
        assert procs[0].kill_calls == 0, "it must receive SIGTERM BEFORE any SIGKILL"
        await claim


async def test_a_child_vanished_under_the_drains_terminate_does_not_kill_the_worker() -> None:
    """V-1: `_release_child` removes a finished child only AFTER its publish and ack
    round trips, so an exited child is routinely still in `_children` when the drain's
    re-polling terminate pass lands — and `terminate()` on one is NOT harmless. A real
    transport raises `ProcessLookupError` (an `OSError`) from `_check_proc` once the
    process is reaped; unsuppressed, that escaped `_drain()` into the shared TaskGroup
    and SIGKILLed every remaining draining child before they could publish or ack — the
    P2-1 cascade, reintroduced by the drain itself, exercised on every drain."""
    queue = _FakeQueue([[_FakeMsg(encode_message("t-gone", "'hi'", 60))]])

    class _VanishedProcess(_FakeProcess):
        """A child reaped under the worker: `terminate()` finds no process, exactly
        like asyncio's `BaseSubprocessTransport._check_proc` window."""

        def terminate(self) -> None:  # type: ignore[override]
            raise ProcessLookupError("process attached to the transport no longer exists")

    proc = _VanishedProcess(hang=True)

    async def spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        return proc

    worker = _worker(
        queue, _FakePublisher(), slots=1, spawn=spawn, drain_grace_s=0.05, kill_grace_s=0.2
    )
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))  # noqa: SLF001
        await asyncio.sleep(0.05)  # the claim lands; the child hangs in `wait()`
        worker._draining.set()  # noqa: SLF001
        await claim
    # The worker survived the vanished child; the kill path eventually reaped it.
    assert proc.kill_calls == 1, "a vanished child is eventually killed, never resurrected"


async def test_a_publish_failure_after_exit_does_not_cancel_a_siblings_live_child() -> None:
    """V-7(a): the P2-1 handler publishes the classified terminal frame "anyway" on an
    unreadable tail — but the publish is a broker call made DURING the same blip, and it
    was unguarded. Its failure escaped into the shared TaskGroup, cancelling every
    co-located supervisor — each sibling's cleanup SIGKILLs its live child — and the
    failed run's message never acked, so the FINISHED run redelivered and was executed a
    second time. The run HAS ended: a publish failure is logged, the ack still runs, and
    no sibling dies."""
    fail_msg = _FakeMsg(encode_message("t-fail", "'hi'", 60))
    sib_msg = _FakeMsg(encode_message("t-sib", "'hi'", 60))
    sib = _FakeProcess(hang=True)

    class _BlipPublisher(_FakePublisher):
        """The terminal publish for ONE topic fails; everything else is healthy."""

        async def publish(self, topic: str, event: Any) -> None:
            if topic == "t-fail" and isinstance(event, TerminatedEvent):
                raise nats.errors.Error("publish failed during the same blip")
            self.published.append(event)

    procs: list[_FakeProcess] = [_FakeProcess(exit_code=0), sib]

    async def spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        return procs.pop(0)

    worker = _worker(
        _FakeQueue([[fail_msg], [sib_msg]]),
        _BlipPublisher(),
        slots=2,
        spawn=spawn,
        drain_grace_s=0.05,
    )
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))  # noqa: SLF001
        # The failed publish must not cancel anything: the sibling gets claimed, its
        # child runs, and the finished run still acks (no redelivery, no re-execution).
        await _wait_until(lambda: fail_msg.acked and sib in worker._children, timeout_s=5.0)
        assert sib.kill_calls == 0, "a live sibling must survive the publish-side blip"
        worker._draining.set()  # noqa: SLF001
        await claim
    assert fail_msg.acked, "the finished run must ack despite its lost terminal frame"
    assert sib.kill_calls == 0 and sib.terminate_calls == 1


# --- 9. an undecodable BODY is data, not a code bug ----------------------------------------


def _undecodable() -> bytes:
    """A queue body this worker cannot decode: not JSON at all."""
    return b"{not json at all"


async def test_an_undecodable_message_does_not_cancel_a_siblings_live_child() -> None:
    """`topic_of_message` JSON-decodes the body, and every call to it sits OUTSIDE a guard.
    One body this worker cannot decode — a foreign publisher, a stray `nats pub`, a codec
    skew across a rolling deploy — escaped its supervisor into the shared TaskGroup,
    cancelling every co-located supervisor; each one's cleanup SIGKILLs its live child. One
    poison message killed every healthy run on the pod, and because it was never acked it
    redelivered and did it again until `max_deliver`.

    INVARIANT: a message body is DATA, and data is contained per message — a body can only
    ever spoil the one message carrying it, so it is settled and logged while every sibling
    run continues. A defect in the worker's own code is a different case and stays loud."""
    sib_msg = _FakeMsg(encode_message("t-sib", "'hi'", 60))
    poison_msg = _FakeMsg(_undecodable())
    sib = _FakeProcess(hang=True)
    spawned = asyncio.Event()

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        spawned.set()
        return sib

    class _PoisonOnceLiveQueue(_FakeQueue):
        """Serves the poison body only once the sibling's child is LIVE — landing it any
        earlier leaves the blast-radius assertion nothing to blast."""

        def __init__(self) -> None:
            super().__init__([[sib_msg]])
            self.served_poison = False

        async def pull(self, batch: int, timeout_s: float) -> list[_FakeMsg]:
            self.pull_calls.append((batch, timeout_s))
            if self._batches:
                return self._batches.pop(0)
            if not self.served_poison and spawned.is_set():
                self.served_poison = True
                return [poison_msg]
            await asyncio.sleep(timeout_s)
            return []

    queue = _PoisonOnceLiveQueue()
    worker = _worker(queue, _FakePublisher(), slots=2, spawn=fake_spawn, drain_grace_s=0.1)
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))  # noqa: SLF001
        await _wait_until(lambda: poison_msg.acked, timeout_s=5.0)
        assert sib.kill_calls == 0, "a live sibling must survive an undecodable message"
        assert sib.terminate_calls == 0, "a live sibling must not be touched at all"
        worker._draining.set()  # noqa: SLF001
        await _wait_until(lambda: sib.terminate_calls == 1 or sib.kill_calls == 1, timeout_s=5.0)
        assert sib.kill_calls == 0, "the sibling must not be caught in any cascade"
        assert sib.terminate_calls == 1, "the sibling must be drained, not killed"
        await claim


async def test_an_undecodable_message_is_acked_so_it_cannot_redeliver_forever() -> None:
    """A body that cannot be decoded can neither be executed nor reported: the topic it
    would name is exactly the thing that is unreadable, so there is no run stream to
    publish a terminal frame to. Acking is what stops it coming back — left unacked it
    redelivers until `max_deliver`, reproducing the same failure on every attempt."""
    msg = _FakeMsg(_undecodable())
    spawns: list[Any] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        spawns.append(kwargs)
        return _FakeProcess(0)

    publisher = _FakePublisher()
    worker = _worker(_FakeQueue(), publisher, spawn=fake_spawn)

    await worker._supervisor.supervise(msg)

    assert msg.acked, "an undecodable message must be settled, not left to redeliver"
    assert not spawns, "nothing may be executed from a body that could not be decoded"
    assert not publisher.published, "there is no topic to publish a terminal frame to"


async def test_a_body_that_names_no_topic_is_settled_like_an_undecodable_one() -> None:
    """The decode can succeed and still not name a run: `topic_of_message` indexes
    `job_env.TOPIC` and raises `KeyError` when the mapping lacks it. Same class of defect,
    same containment — the alternative is the same pod-wide cascade."""
    msg = _FakeMsg(json.dumps({"something": "else"}).encode())
    worker = _worker(_FakeQueue(), _FakePublisher(), spawn=_async_proc(_FakeProcess(0)))

    await worker._supervisor.supervise(msg)

    assert msg.acked, "a body that names no topic must be settled, not left to redeliver"


async def test_an_unreadable_deadline_executes_the_run_instead_of_killing_the_pod() -> None:
    """`_capability_expired` and `_hard_wall_s` both `float()` the message's deadline, and
    a body that decodes perfectly well can still carry a non-numeric one. Unguarded, that
    raised out of the claim into the shared TaskGroup — the same cascade, from a third site.

    INVARIANT: an unreadable deadline is treated as ABSENT, which is the safe direction
    both methods already document (not expired; unbounded). Nothing is lost by deferring:
    the child re-reads the same value and `runner.main._deadline_from_env` REFUSES a
    malformed one, so the run fails fast with its own terminal frame. The worker's only
    obligation is to not die first."""
    msg = _FakeMsg(
        json.dumps(
            {
                job_env.TOPIC: "t-bad-deadline",
                job_env.EXPRESSION: "'hi'",
                job_env.JOB_DEADLINE_S: "whenever",
            }
        ).encode()
    )
    spawns: list[Any] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        spawns.append(kwargs)
        return _FakeProcess(0)

    publisher = _FakePublisher()
    worker = _worker(_FakeQueue(), publisher, spawn=fake_spawn)

    await worker._supervisor.supervise(msg)

    assert len(spawns) == 1, "the run must be executed, not dropped on an unreadable deadline"
    assert msg.acked
    assert not publisher.published, "an unreadable deadline must not read as an expired one"


async def test_an_unreadable_stream_grace_does_not_kill_the_pod_either() -> None:
    """`_hard_wall_s` also `float()`s `STREAM_GRACE_S`, which travels in the same mapping
    and can be malformed independently of the deadline — a second unguarded conversion on
    the same line, and the same cascade if it raises."""
    msg = _FakeMsg(
        json.dumps(
            {
                job_env.TOPIC: "t-bad-grace",
                job_env.EXPRESSION: "'hi'",
                job_env.JOB_DEADLINE_S: "60",
                job_env.STREAM_GRACE_S: "a while",
            }
        ).encode()
    )
    spawns: list[Any] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        spawns.append(kwargs)
        return _FakeProcess(0)

    worker = _worker(_FakeQueue(), _FakePublisher(), spawn=fake_spawn)

    await worker._supervisor.supervise(msg)

    assert len(spawns) == 1, "the run must be executed, not lost to a malformed grace"
    assert msg.acked


# --- 10. the control subject (OME-1090) ----------------------------------------------------


class _FakeControlMessage:
    """A control request: records whether (and how) the worker replied."""

    def __init__(self, subject: str) -> None:
        self.subject = subject
        self.data = b""
        self.replied: list[bytes] = []

    async def respond(self, data: bytes = b"") -> None:
        self.replied.append(data)


class _FakeControl:
    """A control channel the test feeds requests into, one at a time."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[_FakeControlMessage] = asyncio.Queue()

    def feed(self, msg: _FakeControlMessage) -> None:
        self._queue.put_nowait(msg)

    async def subscribe(self, subject: str) -> Any:
        async def _messages() -> Any:
            while True:
                yield await self._queue.get()

        return SimpleNamespace(messages=_messages())


async def test_the_control_request_reaches_only_the_owning_worker() -> None:
    """A control request for a topic this worker owns is answered and SIGTERMs the child;
    a request for a topic it does not own is ignored — no reply, so the App's timeout
    falls back to the tombstone."""
    queue = _FakeQueue([[_FakeMsg(encode_message("t1", "'hi'", 60))]])
    procs: list[_FakeProcess] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        proc = _FakeProcess(hang=True)
        procs.append(proc)
        return proc

    publisher = _FakePublisher()
    control = _FakeControl()
    worker = _worker(queue, publisher, slots=1, spawn=fake_spawn, control=control)
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))
        ctl = tg.create_task(worker._control_loop(tg))

        await _wait_until(lambda: len(procs) == 1)
        owned = _FakeControlMessage("url4.runctl.t1")
        foreign = _FakeControlMessage("url4.runctl.t2")
        control.feed(owned)
        control.feed(foreign)

        await _wait_until(lambda: bool(owned.replied))
        assert not foreign.replied, "a non-owner must not reply"
        assert procs[0].terminate_calls == 1

        # The child died on SIGTERM; the supervisor classifies the death as a cancel and
        # publishes the one `Terminated(stopped)` frame.
        await _wait_until(
            lambda: bool(publisher.published) and publisher.published[-1].data.status == "stopped"
        )
        frame = publisher.published[-1]
        assert frame.data.error is not None and frame.data.error.code == CANCELLED

        claim.cancel()
        ctl.cancel()


async def test_run_completes_after_the_drain_signal_with_a_control_channel_attached() -> None:
    """`Worker.run()` must RETURN once the drain signal fires — even with the control
    channel attached. The TaskGroup awaits `_control_loop`, whose message iterator only
    ends when the connection closes, and `run_worker` closes that only AFTER `run()`
    returns: a control loop that cannot exit turns every rolling deploy into a hang
    until the kubelet SIGKILLs the pod — the deploy-interrupts-runs regression the
    drain exists to prevent."""
    queue = _FakeQueue([[_FakeMsg(encode_message("t-run", "'hi'", 60))]])
    procs: list[_FakeProcess] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        proc = _FakeProcess(hang=True)
        procs.append(proc)
        return proc

    publisher = _FakePublisher()
    control = _FakeControl()
    worker = _worker(
        queue, publisher, slots=1, spawn=fake_spawn, control=control, drain_grace_s=0.05
    )
    run_task = asyncio.create_task(worker.run())

    await _wait_until(lambda: len(procs) == 1)
    worker._draining.set()  # exactly what the SIGTERM handler in run() does
    await asyncio.wait_for(run_task, timeout=5.0)  # must COMPLETE, not hang

    assert procs[0].terminate_calls == 1
    assert publisher.published[-1].data.status == "stopped"


async def test_a_cancel_during_the_spawn_window_is_answered_and_enacted() -> None:  # noqa: PLR0915
    """A cancel that lands between the supervisor's terminal-frame check and the child's
    registration used to get NO reply — the control loop ignored it, the App's timeout
    expired and it tombstoned the queued run, and the child ran to completion and
    published its own terminal frame: TWO terminal frames for one run. The control loop
    now answers from the starting registry (so the App writes nothing) and the supervisor
    enacts the cancel the moment the child exists.

    WHY the complexity is accepted rather than split: this is one linear scenario — a
    cancel fed mid-spawn, answered, then enacted at registration. Carving the assertions
    into helpers would obscure exactly the ordering under test; the story is the test."""
    queue = _FakeQueue([[_FakeMsg(encode_message("t-race", "'hi'", 60))]])
    procs: list[_FakeProcess] = []
    spawn_entered = asyncio.Event()
    release_spawn = asyncio.Event()

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        spawn_entered.set()
        await release_spawn.wait()  # the cancel lands HERE, mid-spawn
        proc = _FakeProcess(hang=True)
        procs.append(proc)
        return proc

    publisher = _FakePublisher()
    control = _FakeControl()
    worker = _worker(queue, publisher, slots=1, spawn=fake_spawn, control=control)
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))
        ctl = tg.create_task(worker._control_loop(tg))

        await _wait_until(lambda: spawn_entered.is_set())
        assert worker._starting == {"t-race"}, "the claim loop registers the run before spawn"

        cancel = _FakeControlMessage("url4.runctl.t-race")
        control.feed(cancel)
        await _wait_until(lambda: bool(cancel.replied))
        assert "t-race" in worker._cancelled, "the cancel is acknowledged, not ignored"

        release_spawn.set()
        await _wait_until(lambda: procs and procs[0].terminate_calls == 1)
        await _wait_until(
            lambda: bool(publisher.published) and publisher.published[-1].data.status == "stopped"
        )
        assert len(publisher.published) == 1, "exactly one terminal frame"
        frame = publisher.published[0]
        assert frame.data.error is not None and frame.data.error.code == CANCELLED

        claim.cancel()
        ctl.cancel()


# --- review follow-up: the cancel must be recorded before the ack that promises it ----------


class _GatedRespondControlMessage(_FakeControlMessage):
    """A control request whose `respond` SUSPENDS until released — the network I/O window
    the old ordering raced in."""

    def __init__(self, subject: str, gate: asyncio.Event) -> None:
        super().__init__(subject)
        self._gate = gate

    async def respond(self, data: bytes = b"") -> None:
        await self._gate.wait()
        await super().respond(data)


async def test_a_cancel_acked_during_a_slow_respond_is_still_enacted() -> None:
    """`respond` is real network I/O — a suspension point. The old order (ack, THEN
    record the cancel) let the spawn complete and the supervisor's registration check
    (`if topic in self._cancelled`) run inside that window: the mark was absent, the
    child was never terminated, and the App — already holding "ok" — wrote no tombstone:
    the caller believed the run was stopped while it ran to completion. The mark now
    precedes the ack, so the registration check sees it on every schedule order."""

    spawn_gate = asyncio.Event()
    respond_gate = asyncio.Event()

    async def fake_spawn(*args: Any, **kwargs: Any) -> Any:
        await spawn_gate.wait()  # mid-spawn (fork/exec) until the test releases it
        return proc

    proc = _FakeProcess(hang=True)
    queue = _FakeQueue([[_FakeMsg(encode_message("t-slowresp", "'hi'", 60))]])
    control = _FakeControl()
    # Bound to a local instead of read back via `worker._publisher` (typed to the
    # `_Publisher` Protocol, which rightly does not declare `published`).
    publisher = _FakePublisher()
    worker = _worker(queue, publisher, slots=1, spawn=fake_spawn, control=control)

    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))
        ctl = tg.create_task(worker._control_loop(tg))

        # The run is STARTING (spawn suspended); the cancel arrives mid-spawn.
        await _wait_until(lambda: "t-slowresp" in worker._starting)
        cancel = _GatedRespondControlMessage("url4.runctl.t-slowresp", respond_gate)
        control.feed(cancel)
        # The control loop is now suspended INSIDE respond() — with the mark already
        # recorded (the fix); in the old order the mark did not exist yet.
        await _wait_until(lambda: "t-slowresp" in worker._cancelled)

        # The spawn completes while the ack is still in flight: the registration check
        # runs HERE, on every schedule order — and with the mark already recorded it
        # terminates the child the moment it exists. (The whole post-spawn chain is one
        # scheduling step — no await between register and terminate — so the DURABLE
        # terminal frame is the observable, not the transient registry entry.)
        spawn_gate.set()
        await _wait_until(
            lambda: publisher.published and publisher.published[-1].data.status == "stopped"
        )
        frame = publisher.published[-1]
        assert frame.data.error is not None and frame.data.error.code == CANCELLED

        respond_gate.set()  # the ack finally leaves — AFTER the cancel was already enacted
        await _wait_until(lambda: cancel.replied == [b"ok"])

        claim.cancel()
        ctl.cancel()


def topic_starting(worker: Worker) -> bool:
    return "t-slowresp" in worker._starting


def topic_cancelled(worker: Worker) -> bool:
    return "t-slowresp" in worker._cancelled


async def test_cancels_stay_answered_through_the_drain_window() -> None:
    """P2-12: the control loop used to exit the instant the drain signal fired, while
    `_children_by_topic` stayed populated for the whole `drain_grace_s` window — every
    `url4.runctl.*` request in that window timed out, the App tombstoned a run that was
    still executing and still billing, and the caller was told the run stopped when it
    had not. The loop now serves until the drain phase completes, so a cancel issued
    mid-drain is answered and enacted."""
    queue = _FakeQueue([[_FakeMsg(encode_message("t-drainctl", "'hi'", 60))]])
    procs: list[_FakeProcess] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        proc = _FakeProcess(hang=True)
        procs.append(proc)
        return proc

    publisher = _FakePublisher()
    control = _FakeControl()
    worker = _worker(
        queue, publisher, slots=1, spawn=fake_spawn, control=control, drain_grace_s=0.3
    )
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))  # noqa: SLF001
        ctl = tg.create_task(worker._control_loop(tg))  # noqa: SLF001

        await _wait_until(lambda: len(procs) == 1)
        worker._draining.set()  # noqa: SLF001 — the drain signal fires; the run is draining
        # Let the signal resolve the control loop's pending wait BY ITSELF first: feeding
        # in the same tick lets a drain-exiting loop observe both waiters done and handle
        # the request anyway — the exact schedule-order dependence the fix removes.
        await asyncio.sleep(0.05)
        msg = _FakeControlMessage("url4.runctl.t-drainctl")
        control.feed(msg)
        await _wait_until(lambda: bool(msg.replied))
        assert procs[0].terminate_calls == 1, "the mid-drain request must SIGTERM the child"
        assert msg.replied == [b"ok"]
        await claim
        await ctl


# --- 11. a cancel accepted in the starting window is a PROMISE (pass-3 #3) -----------------


async def test_a_cancel_accepted_while_starting_is_enacted_not_lost_to_an_unreadable_tail() -> None:
    """Pass-3 #3: the control loop answers `ok` for a topic in `_starting`, so
    `QueueJobRunner.stop()` takes the "a worker owns it" branch and writes NO tombstone —
    the worker now owns the promise that the run is stopped, and the client already has its
    204. That promise lived only in the in-memory `_cancelled` set, and `supervise`'s
    `finally` discards it on EVERY exit — including `_claim`'s early return on an
    unreadable tail, which does not ack. The message then redelivered, found no terminal
    frame anywhere (the App wrote none, the worker published none), passed every claim
    gate, and executed the run to completion — a run the caller was told was stopped.

    INVARIANT: the cancel is enacted BEFORE the tail read, and the terminal frame is what
    makes it durable. A redelivery — to this worker or, since the durable consumer is
    shared, to any other — sees the frame at its own claim gate and acks it away."""
    topic = "t-cancel-starting"
    msg = _FakeMsg(encode_message(topic, "'hi'", 60))
    spawns: list[Any] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        spawns.append(kwargs)
        return _FakeProcess(0)

    class _UnreadableTailPublisher(_FakePublisher):
        """The tail read fails — the blip that used to strand the promise."""

        async def last_frame(self, topic: str) -> TerminatedEvent | None:
            raise QueueReadError("stream tail unreadable")

    publisher = _UnreadableTailPublisher()
    worker = _worker(_FakeQueue(), publisher, spawn=fake_spawn)
    # What the control loop does when a cancel lands on a topic that is still starting.
    worker._cancelled.add(topic)  # noqa: SLF001

    await worker._supervisor.supervise(msg)

    assert not spawns, "a run already cancelled must never be spawned"
    assert len(publisher.published) == 1, "the accepted cancel must leave a terminal frame"
    frame = publisher.published[0]
    assert frame.data.status == "stopped"
    assert frame.data.error is not None and frame.data.error.code == CANCELLED
    assert msg.acked, "the settled cancel must not redeliver into an execution"


async def test_a_run_cancelled_before_it_starts_is_stopped_without_spawning() -> None:
    """The same promise on the ordinary path, with a perfectly readable stream: a cancel
    accepted while the topic was starting means there is nothing to execute. Spawning the
    child and letting the control loop SIGTERM it afterwards would pay for a process, and
    a model call or two, to reach the outcome already promised."""
    topic = "t-cancel-clean"
    msg = _FakeMsg(encode_message(topic, "'hi'", 60))
    spawns: list[Any] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        spawns.append(kwargs)
        return _FakeProcess(0)

    publisher = _FakePublisher()
    worker = _worker(_FakeQueue(), publisher, spawn=fake_spawn)
    worker._cancelled.add(topic)  # noqa: SLF001

    await worker._supervisor.supervise(msg)

    assert not spawns, "a cancelled run must not be spawned"
    assert len(publisher.published) == 1
    assert publisher.published[0].data.status == "stopped"
    assert msg.acked


# --- the spawn-time io budget counts committed spawns (review follow-up) --------------------


async def test_concurrent_spawns_from_one_claim_batch_divide_the_io_budget() -> None:
    """The claim loop hands several claimed messages to several tasks at once, and each
    computes its child's io budget BEFORE awaiting the spawn — every `await` is a
    preemption point, so two siblings both read `len(children) == 0` and both took the
    FULL capacity: the exact burst the fair share exists to divide. The reservation is
    now taken synchronously before the read, so each later sibling's budget counts every
    spawn already committed (the first of the batch keeps the whole budget — its budget
    was fixed before any sibling committed, the same spawn-fixed limitation as sibling
    exits)."""
    from screamingface_engine import job_env

    budgets: list[int] = []

    async def slow_spawn(*args: Any, env: Any = None, **kwargs: Any) -> _FakeProcess:
        await asyncio.sleep(0)  # the preemption point: the sibling reserves and reads now
        budgets.append(int(env[job_env.IO_CONCURRENCY]))  # type: ignore[index]
        proc = _FakeProcess(exit_code=0)
        proc.release(0)
        return proc

    msgs = [_FakeMsg(encode_message(f"t-io-{i}", "'hi'", 60)) for i in range(2)]
    worker = _worker(_FakeQueue([msgs]), _FakePublisher(), slots=2, spawn=slow_spawn, io_capacity=8)
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))
        await _wait_until(lambda: len(budgets) == 2)
        claim.cancel()

    assert budgets[0] == 8, "the first spawn of the batch has the pool to itself"
    assert budgets[1] == 4, "the second must divide against its sibling's committed spawn"


async def test_a_redelivered_message_past_its_start_window_is_acked_with_a_worker_lost_frame() -> (
    None
):
    topic = "t-lost"
    publisher = _FakePublisher()
    msg = _FakeMsg(
        encode_message(topic, "'hi'", 60),
        published_at=datetime.now(UTC) - timedelta(seconds=100),
    )
    msg.metadata.num_delivered = 2
    spawned: list[Any] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        spawned.append(args)
        return _FakeProcess()

    worker = _worker(_FakeQueue(), publisher, spawn=fake_spawn)
    await worker._supervisor.supervise(msg)

    assert msg.acked
    assert not spawned
    assert len(publisher.published) == 1
    frame = publisher.published[0]
    assert frame.data.status == "failed"
    assert frame.data.error is not None and frame.data.error.code == WORKER_LOST


async def test_a_redelivered_message_inside_its_start_window_runs_again() -> None:
    """Inside the start window a second delivery starts from zero, as before OME-2085."""
    topic = "t-restart"
    publisher = _FakePublisher()
    msg = _FakeMsg(encode_message(topic, "'hi'", 60))  # published now
    msg.metadata.num_delivered = 2
    spawned: list[Any] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        spawned.append(args)
        return _FakeProcess()

    worker = _worker(_FakeQueue(), publisher, spawn=fake_spawn)
    await worker._supervisor.supervise(msg)

    assert len(spawned) == 1
    assert not any(
        getattr(e.data, "error", None) is not None
        and e.data.error.code in (WORKER_LOST, QUEUE_EXPIRED)
        for e in publisher.published
    )


# --- OME-2085: a detached Run's Candidate runs until the Run's deadline (spec C4, C5, C8) ----


async def _supervise_and_spawned(msg: _FakeMsg) -> tuple[list[dict[str, Any]], _FakePublisher]:
    spawns: list[dict[str, Any]] = []

    async def fake_spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        spawns.append(kwargs)
        return _FakeProcess(0)

    publisher = _FakePublisher()
    worker = _worker(_FakeQueue(), publisher, spawn=fake_spawn)
    await worker._supervisor.supervise(msg)
    return spawns, publisher


async def test_a_message_with_a_deadline_gives_the_child_the_time_left() -> None:
    deadline_at = datetime.now(UTC) + timedelta(hours=40)
    msg = _FakeMsg(encode_message("t-left", "'hi'", 57_600, deadline_at=deadline_at))

    spawns, _ = await _supervise_and_spawned(msg)

    [spawn] = spawns
    left = float(spawn["env"][job_env.JOB_DEADLINE_S])
    assert 40 * 3600 - 5 <= left <= 40 * 3600 + 1


def test_the_hard_wall_follows_the_time_left() -> None:
    deadline_at = datetime.now(UTC) + timedelta(hours=40)
    msg = _FakeMsg(encode_message("t-wall-left", "'hi'", 57_600, deadline_at=deadline_at))
    worker = _worker(_FakeQueue(), _FakePublisher())

    run_env = worker._supervisor._run_env(msg)

    left = float(run_env[job_env.JOB_DEADLINE_S])
    assert 40 * 3600 - 5 <= left <= 40 * 3600 + 1
    grace = float(run_env[job_env.STREAM_GRACE_S])
    assert worker._supervisor._hard_wall_s(run_env) == left + grace + 30.0


async def test_a_message_without_a_deadline_keeps_its_job_deadline() -> None:
    """guard: today's behaviour."""
    spawns, _ = await _supervise_and_spawned(_FakeMsg(encode_message("t-plain", "'hi'", 57_600)))

    [spawn] = spawns
    assert spawn["env"][job_env.JOB_DEADLINE_S] == "57600"
    assert job_env.JOB_DEADLINE_AT not in spawn["env"]


async def test_a_deadline_seconds_away_never_gives_the_child_less_than_the_floor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY a fixed clock: the time left must be exact (see the hard-wall test of a detached
    # Candidate in `test_supervisor_terminal_root_source.py`).
    now = datetime.now(UTC)
    monkeypatch.setattr(
        "screamingface_engine.worker.supervisor.datetime",
        SimpleNamespace(now=lambda tz=None: now, fromisoformat=datetime.fromisoformat),
    )
    deadline_at = now + timedelta(seconds=0.5)
    spawns, _ = await _supervise_and_spawned(
        _FakeMsg(encode_message("t-floor", "'hi'", 57_600, deadline_at=deadline_at))
    )

    [spawn] = spawns
    assert spawn["env"][job_env.JOB_DEADLINE_S] == str(job_env.MIN_DEADLINE_LEFT_S) == "1"


@pytest.mark.parametrize(("delivered", "code"), [(1, QUEUE_EXPIRED), (2, WORKER_LOST)])
async def test_a_message_whose_deadline_passed_is_refused(delivered: int, code: str) -> None:
    deadline_at = datetime.now(UTC) - timedelta(seconds=1)
    msg = _FakeMsg(encode_message("t-past", "'hi'", 57_600, deadline_at=deadline_at))
    msg.metadata.num_delivered = delivered

    spawns, publisher = await _supervise_and_spawned(msg)

    assert not spawns
    assert msg.acked
    [frame] = publisher.published
    assert frame.data.status == "failed"
    assert frame.data.error is not None and frame.data.error.code == code


async def test_a_passed_deadline_is_refused_also_without_an_enqueue_stamp() -> None:
    """The deadline check does not need the stamp that the start window needs."""
    deadline_at = datetime.now(UTC) - timedelta(seconds=1)
    msg = _FakeMsg(encode_message("t-no-stamp", "'hi'", 57_600, deadline_at=deadline_at))
    msg.metadata = SimpleNamespace(timestamp=None, num_delivered=1)

    spawns, publisher = await _supervise_and_spawned(msg)

    assert not spawns
    [frame] = publisher.published
    assert frame.data.error is not None and frame.data.error.code == QUEUE_EXPIRED


@pytest.mark.parametrize(("delivered", "code"), [(1, QUEUE_EXPIRED), (2, WORKER_LOST)])
async def test_the_start_window_still_counts_with_a_later_deadline(
    delivered: int, code: str
) -> None:
    """guard: spec C5, the start window does not change."""
    deadline_at = datetime.now(UTC) + timedelta(hours=40)
    msg = _FakeMsg(
        encode_message("t-window", "'hi'", 60, deadline_at=deadline_at),
        published_at=datetime.now(UTC) - timedelta(seconds=100),
    )
    msg.metadata.num_delivered = delivered

    spawns, publisher = await _supervise_and_spawned(msg)

    assert not spawns
    [frame] = publisher.published
    assert frame.data.error is not None and frame.data.error.code == code


async def test_a_second_delivery_inside_the_start_window_runs_with_the_time_left() -> None:
    deadline_at = datetime.now(UTC) + timedelta(hours=2)
    msg = _FakeMsg(
        encode_message("t-again", "'hi'", 60, deadline_at=deadline_at),
        published_at=datetime.now(UTC) - timedelta(seconds=10),
    )
    msg.metadata.num_delivered = 2

    spawns, _ = await _supervise_and_spawned(msg)

    [spawn] = spawns
    assert 7190 <= float(spawn["env"][job_env.JOB_DEADLINE_S]) <= 7201


async def test_an_unreadable_deadline_at_reads_as_absent() -> None:
    body = {
        job_env.TOPIC: "t-bad-at",
        job_env.EXPRESSION: "'hi'",
        job_env.JOB_DEADLINE_S: "60",
        job_env.JOB_DEADLINE_AT: "soon",
    }
    spawns, publisher = await _supervise_and_spawned(_FakeMsg(json.dumps(body).encode()))

    [spawn] = spawns
    assert spawn["env"][job_env.JOB_DEADLINE_S] == "60"
    assert not publisher.published


@pytest.mark.parametrize(
    ("delivered", "message"),
    [
        (1, "the Run's deadline passed before the run started"),
        (2, "the run lost its worker and the Run's deadline has passed"),
    ],
)
async def test_a_refusal_for_a_passed_deadline_names_the_deadline(
    delivered: int, message: str
) -> None:
    """STORY: a detached Run with a 2 h deadline loses a worker near its end. Its owner must not
    read "after its start window": the 16 h start window was not the limit that ended the run."""
    deadline_at = datetime.now(UTC) - timedelta(seconds=1)
    msg = _FakeMsg(encode_message("t-past-text", "'hi'", 57_600, deadline_at=deadline_at))
    msg.metadata.num_delivered = delivered

    _, publisher = await _supervise_and_spawned(msg)

    [frame] = publisher.published
    assert frame.data.error is not None and frame.data.error.message == message


@pytest.mark.parametrize(
    ("delivered", "message"),
    [
        (1, "the run's capability expired while queued"),
        (2, "the run lost its worker after its start window"),
    ],
)
async def test_a_refusal_for_the_start_window_keeps_its_text_with_a_later_deadline(
    delivered: int, message: str
) -> None:
    deadline_at = datetime.now(UTC) + timedelta(hours=40)
    msg = _FakeMsg(
        encode_message("t-window-text", "'hi'", 60, deadline_at=deadline_at),
        published_at=datetime.now(UTC) - timedelta(seconds=100),
    )
    msg.metadata.num_delivered = delivered

    _, publisher = await _supervise_and_spawned(msg)

    [frame] = publisher.published
    assert frame.data.error is not None and frame.data.error.message == message
