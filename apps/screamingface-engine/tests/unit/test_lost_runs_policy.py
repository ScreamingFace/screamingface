"""The lost-run sweep's policy (OME-2058 spec D2, D4, D5; owner decisions Q1-Q3).

FEATURE: find and fail a run the queue will never start (GitHub #2107).

No broker: every test drives a fake that answers the sweep's reads by hand and calls `sweep()`
directly. The verdict table is one test per row; the rest pin the order of the reads, which is
what keeps a run that actually started from ever being failed.
"""

from datetime import UTC, datetime
from typing import Any

import pytest

from screamingface_engine.lost_runs import LostRunSource, LostRunSweeper, lost_reason
from screamingface_engine.ports import QueueReadError
from screamingface_engine.runner_queue import BucketReading
from url4.streaming.protocol import (
    OutboundFrame,
    StartedData,
    StartedEvent,
    TerminatedData,
    TerminatedEvent,
)

GRACE = 300.0
SUBJECT = "url4-runq.03"
T0 = datetime(2026, 12, 7, 9, 0, 0, tzinfo=UTC)


def _reading(*, delivered: int, running: int, queued: int = 0) -> BucketReading:
    return BucketReading(
        running=running, queued=queued, max_ack_pending=4, delivered_stream_seq=delivered
    )


def _started(topic: str) -> OutboundFrame:
    return StartedEvent(
        id="s", source=f"/runs/{topic}", subject=topic, time=T0, data=StartedData(url4="'hi'")
    )


def _ended(topic: str) -> OutboundFrame:
    return TerminatedEvent(
        id="e",
        source=f"/runs/{topic}",
        subject=topic,
        time=T0,
        data=TerminatedData(status="succeeded"),
    )


class _Runs:
    """The sweep's whole view of the queue runner, answered by hand.

    `frames` is the event-stream tail per topic; `frames_after_queue_reads` replaces it once the
    broker has been read (a run that started while the sweep looked). `subjects` maps a sequence
    to its bucket subject (absent = the message is gone); `readings` maps a subject to its bucket
    consumer reading (absent = no consumer yet). `owned` topics answer the ownership probe.
    """

    def __init__(self) -> None:
        self.ages: dict[str, float] = {}
        self.seqs: dict[str, int] = {}
        self.frames: dict[str, OutboundFrame] = {}
        self.frames_after_queue_reads: dict[str, OutboundFrame] = {}
        self.subjects: dict[int, str] = {}
        self.readings: dict[str, BucketReading] = {}
        self.owned: set[str] = set()
        self.raising: set[str] = set()  # which read raises: frame|message|reading|owner|fail
        self.calls: list[str] = []
        self.failed: list[str] = []

    def accepted_ages(self) -> dict[str, float]:
        return dict(self.ages)

    def accepted_sequences(self) -> dict[str, int]:
        return dict(self.seqs)

    def _maybe_raise(self, read: str) -> None:
        self.calls.append(read)
        if read in self.raising:
            raise QueueReadError(f"{read} unreadable")

    async def last_frame(self, topic: str) -> OutboundFrame | None:
        self._maybe_raise("frame")
        return self.frames.get(topic)

    async def message_subject(self, seq: int) -> str | None:
        self._maybe_raise("message")
        self.frames.update(self.frames_after_queue_reads)
        return self.subjects.get(seq)

    async def bucket_reading(self, subject: str) -> BucketReading | None:
        self._maybe_raise("reading")
        return self.readings.get(subject)

    async def owned_by_worker(self, topic: str) -> bool:
        self._maybe_raise("owner")
        return topic in self.owned

    async def fail_lost_run(self, topic: str) -> bool:
        self._maybe_raise("fail")
        # The real adapter re-reads the tail here: any frame stands, nothing is published.
        if topic in self.frames:
            return False
        self.failed.append(topic)
        return True


def _past_grace(runs: _Runs, topic: str = "t", seq: int = 7) -> None:
    runs.ages[topic] = GRACE + 1
    runs.seqs[topic] = seq


def _sweeper(runs: Any) -> LostRunSweeper:
    return LostRunSweeper(runs, grace_s=GRACE)


# --- the verdict table, one row each, no broker ----------------------------------------------


def test_row_1_a_message_that_is_not_found_is_lost_as_message_gone() -> None:
    assert lost_reason(7, message_found=False, reading=None) == "message_gone"


def test_row_2_a_message_above_the_delivered_sequence_is_waiting() -> None:
    assert lost_reason(7, message_found=True, reading=_reading(delivered=6, running=0)) is None


@pytest.mark.parametrize("delivered", [7, 9])
def test_row_3_a_delivered_message_with_ack_pending_is_waiting(delivered: int) -> None:
    # WHY waiting: a NAK'd message and one inside `ack_wait` both stay ack-pending (measured).
    assert (
        lost_reason(7, message_found=True, reading=_reading(delivered=delivered, running=1)) is None
    )


@pytest.mark.parametrize("delivered", [7, 9])
def test_row_4_a_delivered_message_with_nothing_pending_is_lost_as_consumer_forgot(
    delivered: int,
) -> None:
    reading = _reading(delivered=delivered, running=0)
    assert lost_reason(7, message_found=True, reading=reading) == "consumer_forgot"


@pytest.mark.asyncio
@pytest.mark.parametrize("read", ["frame", "message", "reading", "owner", "fail"])
async def test_row_5_any_read_that_raises_decides_nothing_and_is_asked_again(read: str) -> None:
    runs = _Runs()
    _past_grace(runs)
    runs.readings[SUBJECT] = _reading(delivered=9, running=0)
    runs.subjects[7] = SUBJECT
    runs.raising.add(read)
    sweeper = _sweeper(runs)

    await sweeper.sweep()
    assert runs.failed == []
    assert sweeper.lost_total == {"message_gone": 0, "consumer_forgot": 0}

    # UNKNOWN is not a verdict: the next sweep asks again, and then decides.
    runs.raising.clear()
    await sweeper.sweep()
    assert runs.failed == ["t"]


def test_row_6_a_bucket_with_no_consumer_yet_is_waiting() -> None:
    assert lost_reason(7, message_found=True, reading=None) is None


# --- the sweep around the verdict --------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_message_gone_run_is_failed_counted_and_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    runs = _Runs()
    _past_grace(runs)
    runs.ages["t"] = 412.6
    sweeper = _sweeper(runs)

    with caplog.at_level("WARNING", logger="screamingface_engine.lost_runs"):
        await sweeper.sweep()
        await sweeper.sweep()

    assert runs.failed == ["t"]
    assert sweeper.lost_total == {"message_gone": 1, "consumer_forgot": 0}
    lines = [r.getMessage() for r in caplog.records if "lost run" in r.getMessage()]
    assert lines == ["lost run failed topic=t wait_s=413 reason=message_gone"]


@pytest.mark.asyncio
async def test_a_consumer_forgot_run_is_failed_and_counted() -> None:
    runs = _Runs()
    _past_grace(runs)
    runs.subjects[7] = SUBJECT
    runs.readings[SUBJECT] = _reading(delivered=7, running=0)
    sweeper = _sweeper(runs)

    await sweeper.sweep()

    assert runs.failed == ["t"]
    assert sweeper.lost_total == {"message_gone": 0, "consumer_forgot": 1}


@pytest.mark.asyncio
async def test_the_reading_is_of_the_bucket_the_message_is_on() -> None:
    runs = _Runs()
    _past_grace(runs)
    runs.subjects[7] = SUBJECT
    # Another bucket has forgotten everything; this run's bucket has not delivered it yet.
    runs.readings["url4-runq.00"] = _reading(delivered=50, running=0)
    runs.readings[SUBJECT] = _reading(delivered=3, running=0)

    await _sweeper(runs).sweep()

    assert runs.failed == []


@pytest.mark.asyncio
async def test_a_run_under_the_grace_is_not_read_at_all() -> None:
    runs = _Runs()
    runs.ages["t"] = GRACE - 0.001
    runs.seqs["t"] = 7

    await _sweeper(runs).sweep()

    # WHY asserted: a healthy pool must cost no broker read inside the grace.
    assert runs.calls == []
    assert runs.failed == []


@pytest.mark.asyncio
@pytest.mark.parametrize("frame", [_started, _ended])
async def test_a_run_with_any_frame_is_skipped_and_never_read_again(frame: Any) -> None:
    runs = _Runs()
    _past_grace(runs)
    runs.frames["t"] = frame("t")
    sweeper = _sweeper(runs)

    await sweeper.sweep()
    await sweeper.sweep()

    assert runs.failed == []
    # A run that started is decided for good: one tail read, no queue read, ever.
    assert runs.calls == ["frame"]


@pytest.mark.asyncio
async def test_a_run_with_no_kept_sequence_is_skipped() -> None:
    runs = _Runs()
    runs.ages["t"] = GRACE + 1  # accepted before PR 1 deployed, or its publish outcome unknown

    await _sweeper(runs).sweep()

    assert runs.calls == []
    assert runs.failed == []


@pytest.mark.asyncio
async def test_a_waiting_run_is_asked_again_and_failed_once_it_is_lost() -> None:
    runs = _Runs()
    _past_grace(runs)
    runs.subjects[7] = SUBJECT
    runs.readings[SUBJECT] = _reading(delivered=7, running=1)
    sweeper = _sweeper(runs)

    await sweeper.sweep()
    assert runs.failed == []

    runs.readings[SUBJECT] = _reading(delivered=7, running=0)
    await sweeper.sweep()
    assert runs.failed == ["t"]


@pytest.mark.asyncio
async def test_a_saturated_bucket_never_fails_a_waiting_run() -> None:
    """The 2026-09-28 owner decision: a run that only waits for a slot is never failed, however
    long it waits. Every slot is busy and the run is not delivered yet."""
    runs = _Runs()
    _past_grace(runs)
    runs.ages["t"] = 16 * 3600.0
    runs.subjects[7] = SUBJECT
    runs.readings[SUBJECT] = _reading(delivered=6, running=4, queued=3)
    sweeper = _sweeper(runs)

    for _ in range(5):
        await sweeper.sweep()

    assert runs.failed == []
    assert sweeper.lost_total == {"message_gone": 0, "consumer_forgot": 0}


@pytest.mark.asyncio
async def test_the_sweep_needs_no_attached_client() -> None:
    # WHY: a lost run is lost whether or not anyone watches; the sweeper takes no audience.
    runs = _Runs()
    _past_grace(runs)

    await LostRunSweeper(runs, grace_s=GRACE).sweep()

    assert runs.failed == ["t"]


def test_the_cadence_is_the_shared_grace_rule() -> None:
    assert _sweeper(_Runs()).tick_s == 37.5


def test_the_fake_is_a_lost_run_source() -> None:
    assert isinstance(_Runs(), LostRunSource)


@pytest.mark.asyncio
async def test_the_decided_set_is_pruned_with_the_runners_record() -> None:
    runs = _Runs()
    _past_grace(runs)
    sweeper = _sweeper(runs)
    await sweeper.sweep()
    del runs.ages["t"], runs.seqs["t"]
    await sweeper.sweep()

    # The same topic accepted again later is a new run, and is checked again.
    _past_grace(runs)
    runs.failed.clear()
    await sweeper.sweep()
    assert runs.failed == ["t"]


# --- the race: a run that actually started is never failed -------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("message_found", [False, True])
async def test_a_run_that_finished_while_the_broker_was_read_is_not_failed(
    message_found: bool,
) -> None:
    """A healthy run claimed, finished and acked while the sweep read the broker: the first
    tail read saw no frame, and the queue reads say lost — the message is gone, or (acked
    between the two reads) still found with nothing pending. The worker publishes its frames
    BEFORE its ack, so the failure path's re-read of the tail finds them, and the first real
    outcome stands."""
    runs = _Runs()
    _past_grace(runs)
    if message_found:
        runs.subjects[7] = SUBJECT
        runs.readings[SUBJECT] = _reading(delivered=7, running=0)  # acked: nothing pending
    runs.frames_after_queue_reads["t"] = _ended("t")
    sweeper = _sweeper(runs)

    await sweeper.sweep()
    await sweeper.sweep()

    assert runs.failed == []
    assert sweeper.lost_total == {"message_gone": 0, "consumer_forgot": 0}


@pytest.mark.asyncio
async def test_a_run_that_only_started_while_the_broker_was_read_is_not_failed() -> None:
    """A StartedEvent alone (no terminal frame) is enough: a running run is never failed."""
    runs = _Runs()
    _past_grace(runs)
    runs.subjects[7] = SUBJECT
    runs.readings[SUBJECT] = _reading(delivered=7, running=0)
    runs.frames_after_queue_reads["t"] = _started("t")

    await _sweeper(runs).sweep()

    assert runs.failed == []


@pytest.mark.asyncio
@pytest.mark.parametrize("message_found", [False, True])
async def test_a_run_a_worker_holds_is_not_failed(message_found: bool) -> None:
    """A worker that claimed the run and is still starting it has published no frame yet. Its
    copy can already be gone from the stream: a redelivery to another pod during a slow start
    is acked away as a duplicate. The ownership probe answers for it, so the run waits."""
    runs = _Runs()
    _past_grace(runs)
    if message_found:
        runs.subjects[7] = SUBJECT
        runs.readings[SUBJECT] = _reading(delivered=7, running=0)
    runs.owned.add("t")
    sweeper = _sweeper(runs)

    await sweeper.sweep()

    assert runs.failed == []
    # Not decided: once nobody holds it and it has no frame, it is lost.
    runs.owned.clear()
    await sweeper.sweep()
    assert runs.failed == ["t"]


@pytest.mark.asyncio
async def test_the_reads_run_in_the_safe_order() -> None:
    """The order the race analysis depends on: the tail first (cheap skip), then the message,
    then its bucket's consumer, then the ownership probe, and the failure (which re-reads the
    tail) last. Nothing is published before every check has answered."""
    runs = _Runs()
    _past_grace(runs)
    runs.subjects[7] = SUBJECT
    runs.readings[SUBJECT] = _reading(delivered=7, running=0)

    await _sweeper(runs).sweep()

    assert runs.calls == ["frame", "message", "reading", "owner", "message", "reading", "fail"]


@pytest.mark.asyncio
async def test_a_waiting_run_is_not_probed_or_failed() -> None:
    runs = _Runs()
    _past_grace(runs)
    runs.subjects[7] = SUBJECT
    runs.readings[SUBJECT] = _reading(delivered=7, running=2)

    await _sweeper(runs).sweep()

    assert runs.calls == ["frame", "message", "reading"]
