"""The queue half of the lost-run sweep (OME-2058 spec D2, Q1): what `RunQueue` and
`QueueJobRunner` answer for it, with no broker.

FEATURE: find and fail a run the queue will never start (GitHub #2107).
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import nats.errors
import pytest
from nats.errors import NoRespondersError
from nats.js.errors import NotFoundError

from screamingface_engine.adapters.max_deliveries import MAX_DELIVERIES, MaxDeliveriesAdvisor
from screamingface_engine.adapters.queue_runner import (
    QUEUE_LOST,
    QUEUE_LOST_MESSAGE,
    QueueJobRunner,
)
from screamingface_engine.lost_runs import LostRunSource
from screamingface_engine.ports import QueueReadError
from screamingface_engine.runner_queue import BucketReading, RunQueue
from url4.streaming.protocol import (
    OutboundFrame,
    StartedData,
    StartedEvent,
    TerminatedData,
    TerminatedEvent,
)

T0 = datetime(2026, 12, 7, 9, 0, 0, tzinfo=UTC)


# --- BucketReading: the shared type keeps its meaning --------------------------------------------


def test_a_reading_built_without_the_new_field_still_works() -> None:
    reading = BucketReading(running=1, queued=2, max_ack_pending=4)
    assert reading.delivered_stream_seq == 0


def test_the_delivered_sequence_does_not_change_what_a_reading_equals() -> None:
    # WHY: the autoscaler's readings are compared whole (in tests and in the sampler); the
    # delivered sequence is a position, not part of the demand.
    assert BucketReading(1, 2, 4, delivered_stream_seq=9) == BucketReading(1, 2, 4)


# --- RunQueue: one message, one bucket consumer ----------------------------------------------


class _FakeJetStream:
    def __init__(self) -> None:
        self.messages: dict[int, Any] = {}
        self.infos: dict[str, Any] = {}
        self.calls: list[tuple[str, Any]] = []

    async def get_msg(self, stream: str, seq: int, **_: Any) -> Any:
        self.calls.append(("get_msg", (stream, seq)))
        value = self.messages.get(seq, NotFoundError())
        if isinstance(value, BaseException):
            raise value
        return value

    async def consumer_info(self, stream: str, consumer: str, timeout: float | None = None) -> Any:
        self.calls.append(("consumer_info", (stream, consumer)))
        value = self.infos.get(consumer, NotFoundError())
        if isinstance(value, BaseException):
            raise value
        return value


def _queue(fake: _FakeJetStream) -> RunQueue:
    queue = RunQueue("nats://unused:4222", stream="s", subject_prefix="q", bucket_count=3)

    async def _fake_jetstream() -> _FakeJetStream:
        return fake

    queue._jetstream = _fake_jetstream  # type: ignore[assignment,method-assign]
    return queue


@pytest.mark.asyncio
async def test_message_subject_names_the_bucket_the_message_is_on() -> None:
    fake = _FakeJetStream()
    fake.messages[7] = SimpleNamespace(subject="q.02", data=b"")

    assert await _queue(fake).message_subject(7) == "q.02"
    assert fake.calls == [("get_msg", ("s", 7))]


@pytest.mark.asyncio
async def test_a_message_that_is_not_found_has_no_subject() -> None:
    assert await _queue(_FakeJetStream()).message_subject(7) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [nats.errors.TimeoutError(), nats.errors.ConnectionClosedError()])
async def test_a_transport_failure_on_the_message_read_is_a_queue_read_error(
    error: Exception,
) -> None:
    fake = _FakeJetStream()
    fake.messages[7] = error

    with pytest.raises(QueueReadError):
        await _queue(fake).message_subject(7)


@pytest.mark.asyncio
async def test_bucket_reading_reads_that_buckets_consumer_with_its_delivered_sequence() -> None:
    fake = _FakeJetStream()
    fake.infos["url4-runners-02"] = SimpleNamespace(
        num_ack_pending=0,
        num_pending=3,
        config=SimpleNamespace(max_ack_pending=4),
        delivered=SimpleNamespace(stream_seq=41),
    )

    reading = await _queue(fake).bucket_reading("q.02")

    assert reading == BucketReading(running=0, queued=3, max_ack_pending=4)
    assert reading is not None and reading.delivered_stream_seq == 41
    assert fake.calls == [("consumer_info", ("s", "url4-runners-02"))]


@pytest.mark.asyncio
async def test_a_consumer_that_delivered_nothing_reads_delivered_zero() -> None:
    fake = _FakeJetStream()
    fake.infos["url4-runners-00"] = SimpleNamespace(
        num_ack_pending=None, num_pending=None, config=SimpleNamespace(max_ack_pending=None),
        delivered=None,
    )  # fmt: skip

    reading = await _queue(fake).bucket_reading("q.00")

    assert reading is not None and reading.delivered_stream_seq == 0


@pytest.mark.asyncio
async def test_a_bucket_with_no_consumer_yet_reads_none() -> None:
    assert await _queue(_FakeJetStream()).bucket_reading("q.01") is None


@pytest.mark.asyncio
async def test_a_transport_failure_on_the_consumer_read_is_a_queue_read_error() -> None:
    fake = _FakeJetStream()
    fake.infos["url4-runners-01"] = nats.errors.TimeoutError()

    with pytest.raises(QueueReadError):
        await _queue(fake).bucket_reading("q.01")


# --- QueueJobRunner: pass-throughs, the ownership probe, the named failure ------------------


class _BaseQueue:
    async def publish(
        self, message: bytes, *, identity: Mapping[str, str] | None = None, enqueued_at: Any = None
    ) -> int:
        return 7

    async def depth(self) -> int:
        return 0

    async def oldest_age(self) -> float | None:
        return None


class _ReadingQueue(_BaseQueue):
    def __init__(self) -> None:
        self.subjects: dict[int, str] = {7: "q.02"}
        self.readings: dict[str, BucketReading] = {"q.02": BucketReading(0, 0, 4, 7)}

    async def bucket_readings(self) -> list[BucketReading | None]:
        return list(self.readings.values())

    async def message_subject(self, seq: int) -> str | None:
        return self.subjects.get(seq)

    async def bucket_reading(self, subject: str) -> BucketReading | None:
        return self.readings.get(subject)


class _Publisher:
    def __init__(self, tail: OutboundFrame | None = None, *, unreadable: bool = False) -> None:
        self.tail = tail
        self.unreadable = unreadable
        self.published: list[tuple[str, OutboundFrame]] = []
        self.ensured: list[str] = []
        self.flushes = 0

    async def last_frame(self, topic: str) -> OutboundFrame | None:
        if self.unreadable:
            raise QueueReadError("stream tail unreadable")
        return self.tail

    async def ensure_stream(self, topic: str) -> None:
        self.ensured.append(topic)

    async def publish(self, topic: str, event: OutboundFrame) -> None:
        self.published.append((topic, event))

    async def flush(self) -> None:
        self.flushes += 1


class _Control:
    def __init__(self, *, reply: bool = False, error: Exception | None = None) -> None:
        self.reply = reply
        self.error = error
        self.requested: list[tuple[str, bytes, float]] = []

    async def request(self, subject: str, payload: bytes, *, timeout: float) -> Any:
        self.requested.append((subject, payload, timeout))
        if self.error is not None:
            raise self.error
        if not self.reply:
            raise TimeoutError
        return SimpleNamespace(data=b"worker-1")


class _Outcomes:
    def __init__(self) -> None:
        self.published: list[tuple[str, Any]] = []

    async def publish(self, topic: str, outcome: Any) -> None:
        self.published.append((topic, outcome))


def _runner(
    queue: Any = None,
    publisher: _Publisher | None = None,
    control: _Control | None = None,
    outcomes: Any = None,
) -> QueueJobRunner:
    return QueueJobRunner(
        queue=queue if queue is not None else _ReadingQueue(),
        publisher=publisher if publisher is not None else _Publisher(),
        control=control if control is not None else _Control(),
        clock=lambda: T0,
        capability_lifetime_s=58_800,
        outcomes=outcomes,
    )


def test_the_queue_runner_is_a_lost_run_source() -> None:
    assert isinstance(_runner(), LostRunSource)


def test_the_runner_reads_lost_runs_only_over_a_queue_that_can() -> None:
    assert _runner(_ReadingQueue()).reads_lost_runs is True
    assert _runner(_BaseQueue()).reads_lost_runs is False


@pytest.mark.asyncio
async def test_the_message_and_bucket_reads_pass_through() -> None:
    runner = _runner(_ReadingQueue())

    assert await runner.message_subject(7) == "q.02"
    assert await runner.message_subject(8) is None
    assert await runner.bucket_reading("q.02") == BucketReading(0, 0, 4)


@pytest.mark.asyncio
async def test_the_reads_refuse_a_queue_that_cannot_read_messages() -> None:
    runner = _runner(_BaseQueue())
    with pytest.raises(TypeError):
        await runner.message_subject(7)
    with pytest.raises(TypeError):
        await runner.bucket_reading("q.02")


@pytest.mark.asyncio
async def test_a_worker_that_answers_the_ownership_probe_holds_the_run() -> None:
    control = _Control(reply=True)
    runner = _runner(control=control)

    assert await runner.owned_by_worker("t") is True
    # The side-effect-free ownership subject, never `url4.runctl` (whose handler kills).
    assert control.requested == [("url4.runown.t", b"", runner._control_timeout_s)]


@pytest.mark.asyncio
@pytest.mark.parametrize("control", [_Control(reply=False), _Control(error=NoRespondersError())])
async def test_silence_on_the_ownership_probe_means_no_worker_holds_the_run(
    control: _Control,
) -> None:
    assert await _runner(control=control).owned_by_worker("t") is False


@pytest.mark.asyncio
async def test_a_broken_ownership_probe_is_a_queue_read_error() -> None:
    runner = _runner(control=_Control(error=nats.errors.ConnectionClosedError()))

    with pytest.raises(QueueReadError):
        await runner.owned_by_worker("t")


@pytest.mark.asyncio
async def test_fail_lost_run_publishes_the_named_failure_and_its_outcome() -> None:
    publisher, outcomes = _Publisher(), _Outcomes()
    runner = _runner(publisher=publisher, outcomes=outcomes)

    assert await runner.fail_lost_run("t") is True

    [(topic, frame)] = publisher.published
    assert topic == "t"
    assert isinstance(frame, TerminatedEvent)
    assert frame.subject == "t"
    assert frame.time == T0
    assert frame.data.status == "failed"
    assert frame.data.error is not None
    assert frame.data.error.code == QUEUE_LOST == "queue_lost"
    assert frame.data.error.message == QUEUE_LOST_MESSAGE
    assert publisher.ensured == ["t"]
    assert publisher.flushes == 1
    assert [(t, o.status, o.error_code) for t, o in outcomes.published] == [
        ("t", "failed", "queue_lost")
    ]


def test_the_failure_text_names_no_queue_internals() -> None:
    for internal in ("nats", "jetstream", "pod", "bucket", "url4", "consumer", "sequence"):
        assert internal not in QUEUE_LOST_MESSAGE.lower()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tail",
    [
        StartedEvent(id="s", source="/t", subject="t", time=T0, data=StartedData(url4="'hi'")),
        TerminatedEvent(
            id="e", source="/t", subject="t", time=T0, data=TerminatedData(status="succeeded")
        ),
    ],
)
async def test_fail_lost_run_never_writes_over_any_frame(tail: OutboundFrame) -> None:
    """The first real outcome stands, and a run that only STARTED is never failed either."""
    publisher = _Publisher(tail)

    assert await _runner(publisher=publisher).fail_lost_run("t") is False
    assert publisher.published == []


@pytest.mark.asyncio
async def test_fail_lost_run_on_an_unreadable_tail_raises_and_publishes_nothing() -> None:
    publisher = _Publisher(unreadable=True)

    with pytest.raises(QueueReadError):
        await _runner(publisher=publisher).fail_lost_run("t")
    assert publisher.published == []


@pytest.mark.asyncio
async def test_the_advisor_still_publishes_its_own_failure_through_the_shared_path() -> None:
    """The shared publish keeps the advisor's frame: `max_deliveries`, and a started run with no
    terminal frame is still failed by it (its rule is "a terminal frame stands", unchanged)."""
    publisher = _Publisher(
        StartedEvent(id="s", source="/t", subject="t", time=T0, data=StartedData(url4="'hi'"))
    )
    advisor = MaxDeliveriesAdvisor("nats://unused:4222", clock=lambda: T0)

    await advisor._publish_failure(publisher, "t")

    [(_, frame)] = publisher.published
    assert isinstance(frame, TerminatedEvent)
    assert frame.data.error is not None and frame.data.error.code == MAX_DELIVERIES
