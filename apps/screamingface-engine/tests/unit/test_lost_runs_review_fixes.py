"""The lost-run sweep's review fixes (OME-2058, PR #2302 review), with no broker.

FEATURE: find and fail a run the queue will never start (GitHub #2107).

1. "The run has a frame" is read on the RAW message: a frame this App cannot decode (a newer
   worker's frame) still stands, and the failure is written only onto an empty subject.
2. An App-side connection problem never reads as "no worker holds the run".
3. One consumer read per bucket per sweep.
4. One run's unexpected error does not abort the rest of the sweep.
"""

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import nats.errors
import pytest
from nats.js.errors import NotFoundError

from screamingface_engine.adapters.jetstream import JetStreamPublisher
from screamingface_engine.adapters.queue_runner import ControlClient, QueueJobRunner
from screamingface_engine.lost_runs import LostRunSweeper
from screamingface_engine.ports import QueueReadError
from screamingface_engine.runner_queue import BucketReading
from url4.streaming.protocol import OutboundFrame, TerminatedEvent

GRACE = 300.0
T0 = datetime(2026, 12, 7, 9, 0, 0, tzinfo=UTC)
SUBJECT = "q.00"


# --- 1a. raw presence on the publisher ---------------------------------------------------------


class _FakeEventsJs:
    def __init__(self, value: Any) -> None:
        self.value = value

    async def get_last_msg(self, stream: str, subject: str) -> Any:
        if isinstance(self.value, BaseException):
            raise self.value
        return self.value


def _publisher(value: Any) -> JetStreamPublisher:
    publisher = JetStreamPublisher("nats://unused:4222")

    async def _fake_jetstream() -> _FakeEventsJs:
        return _FakeEventsJs(value)

    publisher._jetstream = _fake_jetstream  # type: ignore[assignment,method-assign]
    return publisher


@pytest.mark.asyncio
async def test_a_frame_this_app_cannot_decode_still_counts_as_a_frame() -> None:
    publisher = _publisher(SimpleNamespace(seq=5, data=b'{"type": "a.newer.event.v2"}'))

    # `last_frame` keeps its meaning (other callers rely on it) ...
    assert await publisher.last_frame("t") is None
    # ... and the raw read says what is actually on the subject.
    assert await publisher.has_any_frame("t") is True


@pytest.mark.asyncio
async def test_an_empty_subject_has_no_frame() -> None:
    assert await _publisher(NotFoundError()).has_any_frame("t") is False


@pytest.mark.asyncio
async def test_a_transport_failure_on_the_raw_read_is_a_queue_read_error() -> None:
    with pytest.raises(QueueReadError):
        await _publisher(nats.errors.TimeoutError()).has_any_frame("t")


# --- 1. the runner decides on raw presence, and writes only onto an empty subject -----------


class _Queue:
    async def publish(
        self, message: bytes, *, identity: Mapping[str, str] | None = None, enqueued_at: Any = None
    ) -> int:
        return 7

    async def depth(self) -> int:
        return 0

    async def oldest_age(self) -> float | None:
        return None


class _RawPublisher:
    """A publisher with the raw read and the conditional first write, like the real one."""

    def __init__(self, *, raw_frame: bool = False, first_refused: bool = False) -> None:
        self.raw_frame = raw_frame
        self.first_refused = first_refused
        self.firsts: list[tuple[str, OutboundFrame]] = []
        self.published: list[tuple[str, OutboundFrame]] = []

    async def last_frame(self, topic: str) -> OutboundFrame | None:
        return None  # whatever is there, this App cannot decode it

    async def has_any_frame(self, topic: str) -> bool:
        return self.raw_frame

    async def publish_first(self, topic: str, event: OutboundFrame) -> bool:
        self.firsts.append((topic, event))
        return not self.first_refused

    async def ensure_stream(self, topic: str) -> None:
        pass

    async def publish(self, topic: str, event: OutboundFrame) -> None:
        self.published.append((topic, event))

    async def flush(self) -> None:
        pass


class _Control:
    def __init__(
        self,
        *,
        reply: bool = False,
        disconnected_before: bool = False,
        disconnected_after: bool = False,
    ) -> None:
        self.reply = reply
        self.is_disconnected = disconnected_before
        self._after = disconnected_after
        self.requests = 0

    async def request(self, subject: str, payload: bytes, *, timeout: float) -> Any:
        self.requests += 1
        self.is_disconnected = self._after
        if self.reply:
            return SimpleNamespace(data=b"w")
        raise TimeoutError


def _runner(publisher: Any = None, control: Any = None) -> QueueJobRunner:
    return QueueJobRunner(
        queue=_Queue(),
        publisher=publisher if publisher is not None else _RawPublisher(),
        control=control if control is not None else _Control(),
        clock=lambda: T0,
        capability_lifetime_s=58_800,
    )


@pytest.mark.asyncio
async def test_the_runner_reads_raw_presence() -> None:
    assert await _runner(_RawPublisher(raw_frame=True)).has_any_frame("t") is True
    assert await _runner(_RawPublisher(raw_frame=False)).has_any_frame("t") is False


@pytest.mark.asyncio
async def test_fail_lost_run_never_writes_over_a_frame_it_cannot_decode() -> None:
    publisher = _RawPublisher(raw_frame=True)

    assert await _runner(publisher).fail_lost_run("t") is False
    assert publisher.firsts == [] and publisher.published == []


@pytest.mark.asyncio
async def test_the_failure_is_written_only_onto_an_empty_subject() -> None:
    publisher = _RawPublisher()

    assert await _runner(publisher).fail_lost_run("t") is True

    [(topic, frame)] = publisher.firsts
    assert topic == "t" and isinstance(frame, TerminatedEvent)
    assert publisher.published == [], "the unconditional append is never used for this write"


@pytest.mark.asyncio
async def test_a_frame_that_lands_before_the_write_makes_the_broker_refuse_it() -> None:
    publisher = _RawPublisher(first_refused=True)

    assert await _runner(publisher).fail_lost_run("t") is False


# --- 2. the ownership probe and the App's own connection ---------------------------------------


@pytest.mark.asyncio
async def test_a_timeout_on_a_healthy_connection_means_not_held() -> None:
    assert await _runner(control=_Control()).owned_by_worker("t") is False


@pytest.mark.asyncio
async def test_a_probe_on_a_disconnected_client_is_unknown_and_not_sent() -> None:
    control = _Control(disconnected_before=True)

    with pytest.raises(QueueReadError):
        await _runner(control=control).owned_by_worker("t")
    assert control.requests == 0


@pytest.mark.asyncio
async def test_a_timeout_while_the_client_reconnects_is_unknown() -> None:
    """nats-py buffers a request made during a reconnect and then times it out: that is the
    App's blip, not a worker's silence."""
    with pytest.raises(QueueReadError):
        await _runner(control=_Control(disconnected_after=True)).owned_by_worker("t")


@pytest.mark.asyncio
async def test_a_reply_is_held_whatever_the_connection_state_after() -> None:
    control = _Control(reply=True, disconnected_after=True)
    assert await _runner(control=control).owned_by_worker("t") is True


def test_a_control_client_never_dialed_is_not_disconnected() -> None:
    assert ControlClient("nats://unused:4222").is_disconnected is False


@pytest.mark.parametrize(("connected", "disconnected"), [(True, False), (False, True)])
def test_a_dialed_control_client_reports_its_connection(
    connected: bool, disconnected: bool
) -> None:
    client = ControlClient("nats://unused:4222")
    client._nc = SimpleNamespace(is_connected=connected)  # type: ignore[assignment]

    assert client.is_disconnected is disconnected


# --- the sweep: raw presence, one consumer read per bucket, per-topic isolation -------------


class _Runs:
    def __init__(self) -> None:
        self.ages: dict[str, float] = {}
        self.seqs: dict[str, int] = {}
        self.raw: set[str] = set()
        self.subjects: dict[int, str] = {}
        self.readings: dict[str, BucketReading] = {}
        self.boom: dict[str, BaseException] = {}
        self.reading_calls: list[str] = []
        self.failed: list[str] = []

    def accepted_ages(self) -> dict[str, float]:
        return dict(self.ages)

    def accepted_sequences(self) -> dict[str, int]:
        return dict(self.seqs)

    async def last_frame(self, topic: str) -> OutboundFrame | None:
        return None  # nothing this App can decode

    async def has_any_frame(self, topic: str) -> bool:
        if topic in self.boom:
            raise self.boom[topic]
        return topic in self.raw

    async def message_subject(self, seq: int) -> str | None:
        return self.subjects.get(seq)

    async def bucket_reading(self, subject: str) -> BucketReading | None:
        self.reading_calls.append(subject)
        return self.readings.get(subject)

    async def owned_by_worker(self, topic: str) -> bool:
        return False

    async def fail_lost_run(self, topic: str) -> bool:
        self.failed.append(topic)
        return True


def _run(runs: _Runs, topic: str, seq: int) -> None:
    runs.ages[topic] = GRACE + 1
    runs.seqs[topic] = seq


@pytest.mark.asyncio
async def test_the_sweep_skips_a_run_whose_only_frame_it_cannot_decode() -> None:
    runs = _Runs()
    _run(runs, "t", 7)
    runs.raw.add("t")

    await LostRunSweeper(runs, grace_s=GRACE).sweep()

    assert runs.failed == []
    assert runs.reading_calls == []


@pytest.mark.asyncio
async def test_many_waiting_runs_on_one_bucket_cost_one_consumer_read_per_sweep() -> None:
    runs = _Runs()
    for i in range(50):
        _run(runs, f"t{i}", 100 + i)
        runs.subjects[100 + i] = SUBJECT
    runs.readings[SUBJECT] = BucketReading(4, 46, 4, delivered_stream_seq=103)
    sweeper = LostRunSweeper(runs, grace_s=GRACE)

    await sweeper.sweep()
    assert runs.reading_calls == [SUBJECT]
    await sweeper.sweep()
    # Memoised within ONE sweep only: the next sweep reads the bucket again.
    assert runs.reading_calls == [SUBJECT, SUBJECT]
    assert runs.failed == []


@pytest.mark.asyncio
async def test_one_runs_unexpected_error_does_not_stop_the_others(
    caplog: pytest.LogCaptureFixture,
) -> None:
    runs = _Runs()
    _run(runs, "a", 1)
    _run(runs, "b", 2)
    runs.boom["a"] = RuntimeError("bug")
    sweeper = LostRunSweeper(runs, grace_s=GRACE)

    with caplog.at_level("ERROR", logger="screamingface_engine.lost_runs"):
        await sweeper.sweep()

    assert runs.failed == ["b"]
    assert any("topic=a" in r.getMessage() and r.exc_info for r in caplog.records)
    # Not decided: asked again next sweep.
    del runs.boom["a"]
    await sweeper.sweep()
    assert runs.failed == ["b", "a"]


@pytest.mark.asyncio
async def test_cancellation_still_propagates_out_of_the_sweep() -> None:
    runs = _Runs()
    _run(runs, "a", 1)
    runs.boom["a"] = asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await LostRunSweeper(runs, grace_s=GRACE).sweep()
