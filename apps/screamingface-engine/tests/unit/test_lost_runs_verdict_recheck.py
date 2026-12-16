"""The loss verdict still holds right before the write (OME-2058, PR #2302 review 2, case 1).

FEATURE: find and fail a run the queue will never start (GitHub #2107).

RULE: a durable consumer recreated while the ownership probe runs makes the same message
waiting again. After the probe the sweep reads the message and its bucket consumer AGAIN,
fresh, and writes the failure only when the verdict is still "lost" for the same reason. A
changed verdict, or a read that fails, decides nothing: the next sweep looks again.
"""

import pytest
from test_lost_runs_review_fixes import GRACE, SUBJECT, _run, _Runs

from screamingface_engine.lost_runs import LostRunSweeper
from screamingface_engine.ports import QueueReadError
from screamingface_engine.runner_queue import BucketReading

FORGOT = BucketReading(0, 0, 4, delivered_stream_seq=9)  # seq 7 delivered, nothing pending
FRESH_CONSUMER = BucketReading(0, 1, 4, delivered_stream_seq=0)  # recreated: nothing delivered


class _RecreatedDuringProbe(_Runs):
    """The bucket consumer is deleted and recreated while the ownership probe runs."""

    async def owned_by_worker(self, topic: str) -> bool:
        self.readings[SUBJECT] = FRESH_CONSUMER
        return False


@pytest.mark.asyncio
async def test_a_consumer_recreated_during_the_probe_leaves_the_run_waiting() -> None:
    runs = _RecreatedDuringProbe()
    _run(runs, "t", 7)
    runs.subjects[7] = SUBJECT
    runs.readings[SUBJECT] = FORGOT
    sweeper = LostRunSweeper(runs, grace_s=GRACE)

    await sweeper.sweep()

    assert runs.failed == []
    assert sweeper.lost_total == {"message_gone": 0, "consumer_forgot": 0}


@pytest.mark.asyncio
async def test_a_run_left_waiting_by_the_recheck_is_asked_again_next_sweep() -> None:
    runs = _RecreatedDuringProbe()
    _run(runs, "t", 7)
    runs.subjects[7] = SUBJECT
    runs.readings[SUBJECT] = FORGOT
    sweeper = LostRunSweeper(runs, grace_s=GRACE)
    await sweeper.sweep()
    runs.reading_calls.clear()

    await sweeper.sweep()

    assert runs.reading_calls != []  # not remembered as decided


class _GoneThenBack(_Runs):
    """`get_msg` reads not-found, then found again on the re-read."""

    def __init__(self) -> None:
        super().__init__()
        self.subject_reads = 0

    async def message_subject(self, seq: int) -> str | None:
        self.subject_reads += 1
        return None if self.subject_reads == 1 else SUBJECT


@pytest.mark.asyncio
async def test_the_message_is_read_again_after_the_probe() -> None:
    runs = _GoneThenBack()
    _run(runs, "t", 7)
    runs.readings[SUBJECT] = BucketReading(1, 0, 4, delivered_stream_seq=9)  # waiting

    await LostRunSweeper(runs, grace_s=GRACE).sweep()

    assert runs.subject_reads == 2
    assert runs.failed == []


class _GoneThenForgotten(_GoneThenBack):
    """`message_gone` on the first read, `consumer_forgot` on the re-read: a different reason
    means the queue changed in between, so the first verdict is not confirmed."""


@pytest.mark.asyncio
async def test_a_verdict_lost_for_a_different_reason_on_the_recheck_decides_nothing() -> None:
    runs = _GoneThenForgotten()
    _run(runs, "t", 7)
    runs.readings[SUBJECT] = FORGOT
    sweeper = LostRunSweeper(runs, grace_s=GRACE)

    await sweeper.sweep()

    assert runs.failed == []
    assert sweeper.lost_total == {"message_gone": 0, "consumer_forgot": 0}


class _RecheckRaises(_Runs):
    """The consumer read after the FIRST sweep's probe cannot be read."""

    probes = 0
    raised = False

    async def owned_by_worker(self, topic: str) -> bool:
        self.probes += 1
        return False

    async def bucket_reading(self, subject: str) -> BucketReading | None:
        if self.probes == 1 and not self.raised:
            self.raised = True
            raise QueueReadError("consumer_info timed out")
        return await super().bucket_reading(subject)


@pytest.mark.asyncio
async def test_a_recheck_that_cannot_read_the_queue_decides_nothing() -> None:
    runs = _RecheckRaises()
    _run(runs, "t", 7)
    runs.subjects[7] = SUBJECT
    runs.readings[SUBJECT] = FORGOT
    sweeper = LostRunSweeper(runs, grace_s=GRACE)

    await sweeper.sweep()
    assert runs.failed == []
    runs.reading_calls.clear()
    await sweeper.sweep()

    # The first sweep decided nothing; the second, reading cleanly, fails the run.
    assert runs.failed == ["t"]
    assert runs.reading_calls == [SUBJECT, SUBJECT]


@pytest.mark.asyncio
async def test_a_run_whose_verdict_holds_after_the_probe_is_failed_on_a_fresh_read() -> None:
    runs = _Runs()
    _run(runs, "t", 7)
    runs.subjects[7] = SUBJECT
    runs.readings[SUBJECT] = FORGOT
    sweeper = LostRunSweeper(runs, grace_s=GRACE)

    await sweeper.sweep()

    assert runs.failed == ["t"]
    assert sweeper.lost_total["consumer_forgot"] == 1
    assert runs.reading_calls == [SUBJECT, SUBJECT]  # the re-read is not the memo


@pytest.mark.asyncio
async def test_a_gone_message_still_gone_after_the_probe_is_failed() -> None:
    runs = _Runs()
    _run(runs, "t", 7)
    sweeper = LostRunSweeper(runs, grace_s=GRACE)

    await sweeper.sweep()

    assert runs.failed == ["t"]
    assert sweeper.lost_total["message_gone"] == 1
