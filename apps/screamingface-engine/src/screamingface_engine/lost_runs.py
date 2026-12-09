"""Finds a run the queue will never start, and fails it by name (OME-2058, GitHub #2107).

FEATURE: find and fail a run the queue will never start (spec
docs/spec/2026-12-02-queue-lost-run-reconcile.md, D2, D4, D5; owner decisions Q1-Q3).

STORY: as a researcher whose run was accepted and then dropped by the queue, I get a named
failure and can submit it again, instead of a "queued" run that sits for 16 hours.

WHY this module exists: on 2026-11-28 two accepted runs never started, and nothing could tell
them from runs that wait for a slot. For each run this App accepted that has no frame past the
grace, the sweep asks the broker whether it will still deliver the run's queue message:

| Broker reads | Verdict |
|---|---|
| message not found | lost, `message_gone` |
| found, above the bucket consumer's delivered stream sequence | waiting |
| found, at or below it, `num_ack_pending > 0` | waiting |
| found, at or below it, `num_ack_pending = 0` | lost, `consumer_forgot` |
| any read raises | unknown: nothing decided, asked again next sweep |
| the bucket has no consumer yet | waiting |

THE ORDER OF THE READS (what keeps a run that started from ever being failed):

1. The run's event-stream tail, RAW: any message on the subject, decodable by this build or
   not (a newer worker's frame). Any frame: the run started, and that is final. A cheap skip.
2. The queue message by its kept sequence, then that bucket's consumer. The verdict above.
3. The ownership probe: a worker still STARTING the run has no frame yet, and its message can
   already be gone (a redelivery during a slow start, acked away as a duplicate by another
   pod). A worker that answers holds the run: waiting.
3b. Step 2 AGAIN, fresh (no memo): a durable consumer recreated while the probe ran delivers
   the message again. Only the same "lost" verdict, for the same reason, goes on to step 4; a
   changed verdict or a read that raises decides nothing.
4. `fail_lost_run` re-reads the raw tail and publishes nothing over ANY frame, and its write is
   conditional on an EMPTY subject, so the broker refuses it if a frame lands in between. A
   worker publishes its frames before it acks, so a run that finished while steps 1-3 ran is
   found here.

INVARIANTS:

- A WAITING RUN IS NEVER FAILED (owner decision 2026-09-28, docs/spec/2026-09-28-engine-
  unclaimed-run-warning.md). A message not yet delivered, or one the consumer still holds as
  pending (a NAK'd one included, measured), reads waiting however long it waits.
- UNKNOWN IS NOT A VERDICT. A read that raises `QueueReadError` decides nothing.
- AT MOST ONCE PER RUN. A topic is DECIDED when it shows a frame or when the failure is
  written; the decided set is pruned against the runner's record.
- NO QUEUE INTERNALS IN CLIENT TEXT: the frame's text is `QUEUE_LOST_MESSAGE` in the adapter.
- NO REQUEUE (Q1): a run that started and lost its StartedEvent could execute twice.

LIMITS (accepted for this version):

- SINGLE REPLICA. Only the App replica that accepted a run remembers its sequence, as for the
  unclaimed-run warner.
- RUNS ACCEPTED BEFORE AN APP RESTART ARE NOT CHECKED (Q3): the record is in memory. An
  exhausted one is still failed through the max-deliveries advisory.
- A worker that cannot answer the ownership probe within `CONTROL_TIMEOUT_S` (an old build, one
  cut off from the broker, or one whose event loop is stalled past the timeout) reads as holding
  nothing. A probe on the App's OWN disconnected control client is unknown, never "not held",
  and so is one whose connection dropped while it was in flight, even if it is back by the
  time the timeout is handled.
- A BUSY BUCKET DEFERS `consumer_forgot`: `num_ack_pending` is per bucket, so while ANY
  unrelated delivery on the same bucket is pending, a forgotten message reads waiting. It is
  found on a sweep when the bucket has nothing pending. `message_gone` is not deferred.
- A WINDOW OF A FEW BROKER ROUND TRIPS REMAINS between the re-read of step 3b and the write of
  step 4: a consumer recreated inside it is not seen, because JetStream has no write
  conditional on a consumer's state. The write still never lands over any frame.

COST: per run past the grace, per sweep, one raw tail read and one `get_msg`; each bucket
consumer is read at most once per sweep (memoised inside one `sweep()` call). A run that reads
lost costs one ownership probe, one more `get_msg` and one more consumer read (step 3b).

AIDEV-NOTE: POLICY ONLY — no FastAPI, no task ownership, no adapter import. It reaches the
queue through `LostRunSource`, which `QueueJobRunner` satisfies. The loop lives in
`app.py::_install_lost_run_sweeper`. The sweep does not read the D3 give-up record (plan PR 2):
an exhausted message reads `consumer_forgot` on its own.
"""

from __future__ import annotations

import logging
from typing import Literal, Protocol, runtime_checkable

from screamingface_engine.ports import QueueReadError
from screamingface_engine.reaper import tick_for_grace
from screamingface_engine.runner_queue import BucketReading
from url4.streaming.protocol import OutboundFrame

_logger = logging.getLogger(__name__)

type LostReason = Literal["message_gone", "consumer_forgot"]
LOST_REASONS: tuple[LostReason, ...] = ("message_gone", "consumer_forgot")


def lost_reason(  # noqa: PLR0911 - one exit per verdict-table row
    seq: int, *, message_found: bool, reading: BucketReading | None
) -> LostReason | None:
    """Why the queue will never deliver the message at `seq`, or None when it still may.

    `reading` is the consumer of the bucket the message is on; None = no consumer bound yet.
    """
    if not message_found:
        # WorkQueue retention removes a message only on an ack, `max_age` or a purge.
        return "message_gone"
    if reading is None or seq > reading.delivered_stream_seq:
        # Not delivered yet: it waits for a slot.
        return None
    if reading.running > 0:
        # WHY waiting: `num_ack_pending` is per bucket, so this says only that the broker still
        # holds SOMETHING as delivered. It may be this message (inside `ack_wait`, or NAK'd and
        # waiting to be redelivered). Reading it as waiting can miss a lost run, never fail a
        # live one.
        return None
    # Delivered, and the broker holds nothing as delivered: it has nothing to redeliver.
    return "consumer_forgot"


@runtime_checkable
class LostRunSource(Protocol):
    """The runner reads the sweep needs, and its one write. `QueueJobRunner` satisfies it.

    Every async read raises `QueueReadError` when the broker cannot be read.
    """

    def accepted_ages(self) -> dict[str, float]: ...

    def accepted_sequences(self) -> dict[str, int]: ...

    # WHY `last_frame` and not `has_any_frame` here: the sweep prefers the raw
    # `has_any_frame(topic) -> bool` (`QueueJobRunner` has it, see `_has_any_frame`) and falls
    # back to `last_frame` for a source without it.
    async def last_frame(self, topic: str) -> OutboundFrame | None: ...

    async def message_subject(self, seq: int) -> str | None: ...

    async def bucket_reading(self, subject: str) -> BucketReading | None: ...

    async def owned_by_worker(self, topic: str) -> bool: ...

    async def fail_lost_run(self, topic: str) -> bool: ...


class LostRunSweeper:
    """Fails, once, each accepted run past the grace that the queue will never start."""

    def __init__(self, runs: LostRunSource, *, grace_s: float) -> None:
        self._runs = runs
        self._grace_s = grace_s
        self._tick_s = tick_for_grace(grace_s)
        self._decided: set[str] = set()
        self._lost_total: dict[LostReason, int] = dict.fromkeys(LOST_REASONS, 0)

    @property
    def grace_s(self) -> float:
        return self._grace_s

    @property
    def tick_s(self) -> float:
        """Seconds between sweeps. The loop in `app.py` reads its cadence from here."""
        return self._tick_s

    @property
    def lost_total(self) -> dict[str, int]:
        """Runs failed as lost, per reason: the /metrics collector's input. A copy."""
        return {reason: count for reason, count in self._lost_total.items()}

    async def sweep(self) -> None:
        """Check every undecided run past the grace that has a kept queue sequence.

        Split from the loop that calls it so tests drive the policy with no sleeps.
        """
        ages = self._runs.accepted_ages()
        seqs = self._runs.accepted_sequences()
        self._decided &= ages.keys()
        # Each bucket consumer is read at most once per sweep (PR #2302 review: at a full
        # backlog every waiting run is asked every tick). WHY this is safe: a reading taken
        # BEFORE a later run's `get_msg` can only under-report `delivered_stream_seq`, which
        # reads "waiting", never "lost".
        readings: dict[str, BucketReading | None] = {}
        for topic, age in ages.items():
            seq = seqs.get(topic)
            # A run with no sequence (accepted before the sequence was kept, or its publish
            # outcome was unknown) cannot be asked about, and is skipped.
            if age >= self._grace_s and seq is not None and topic not in self._decided:
                try:
                    await self._check(topic, seq, age, readings)
                except QueueReadError:
                    _logger.warning("lost-run check: broker unreadable topic=%s", topic)
                except Exception:
                    # One run's defect must not stop the others; logged loudly, and undecided,
                    # so asked again next sweep. `CancelledError` is not an Exception.
                    _logger.exception("lost-run check failed topic=%s", topic)

    async def _has_any_frame(self, topic: str) -> bool:
        raw = getattr(self._runs, "has_any_frame", None)
        if raw is not None:
            return bool(await raw(topic))
        return await self._runs.last_frame(topic) is not None

    async def _verdict(
        self, seq: int, readings: dict[str, BucketReading | None] | None
    ) -> LostReason | None:
        """The verdict table's answer for `seq`. `readings` memoises each bucket consumer within
        one sweep; None reads it fresh."""
        subject = await self._runs.message_subject(seq)
        reading = None
        if subject is not None:
            if readings is None:
                reading = await self._runs.bucket_reading(subject)
            else:
                if subject not in readings:
                    readings[subject] = await self._runs.bucket_reading(subject)
                reading = readings[subject]
        return lost_reason(seq, message_found=subject is not None, reading=reading)

    async def _check(
        self, topic: str, seq: int, age: float, readings: dict[str, BucketReading | None]
    ) -> None:
        """Decide one run past the grace; the order of the reads is the module docstring's."""
        if await self._has_any_frame(topic):
            self._decided.add(topic)
            return
        reason = await self._verdict(seq, readings)
        # INVARIANT (PR #2302 review 2): after the probe the verdict is read AGAIN, fresh (no
        # memo), right before the write. A consumer recreated while the probe ran delivers the
        # message again; a verdict that changed, or a read that raises, decides nothing.
        if (
            reason is None
            or await self._runs.owned_by_worker(topic)
            or await self._verdict(seq, None) != reason
        ):
            return
        landed = await self._runs.fail_lost_run(topic)
        # INVARIANT: decided whether or not the failure landed. False means a frame stands (the
        # run started after all), and that verdict is final too.
        self._decided.add(topic)
        if not landed:
            return
        self._lost_total[reason] += 1
        _logger.warning("lost run failed topic=%s wait_s=%.0f reason=%s", topic, age, reason)


__all__ = ["LOST_REASONS", "LostReason", "LostRunSource", "LostRunSweeper", "lost_reason"]
