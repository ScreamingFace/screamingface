"""The max-deliveries advisory subscriber (OME-1090): a run the queue gave up on gets a
named terminal failure on its own event stream.

JetStream publishes `$JS.EVENT.ADVISORY.CONSUMER.MAX_DELIVERIES.<stream>.<consumer>`
when a queue message has been redelivered `max_deliver` times without an ack — the queue
gave up on the run. The App subscribes, reads the queue message the advisory names by its
stream sequence, decodes the run's topic from it (the same env-mapping codec the queue
carries), and publishes `Terminated(failed)` to the run's stream, so the run's status
derivation reads that frame like any other terminal outcome instead of a silent
disappearance.

INVARIANT (OME-2058): the advisory is read as the BROKER sends it. nats-server 2.10 sends
`stream_seq` and `deliveries` and no message body. An earlier version read only an embedded
`message.data`, which the broker never sends, so no run was ever failed.

LAYERING: a shared leaf — it imports only the shared leaves (`adapters.jetstream`,
`runner_queue`) and the broker client, so both the control plane and the worker half may
import it.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import nats
import nats.errors
from nats.aio.client import Client
from nats.js.errors import NotFoundError

from screamingface_engine.adapters.jetstream import JetStreamPublisher, QueueReadError
from screamingface_engine.candidate_outcomes import (
    CandidateOutcome,
    CandidateOutcomeStream,
    publish_outcome,
)
from screamingface_engine.ports import PreparedFailure
from screamingface_engine.run_evidence import publish_landed
from screamingface_engine.runner_queue import UNDECODABLE_BODY_ERRORS, topic_of_message
from screamingface_engine.subjects import RUN_QUEUE_STREAM
from url4.streaming.protocol import (
    ErrorInfo,
    TerminatedData,
    TerminatedEvent,
    source_for,
)

logger = logging.getLogger(__name__)


def advisory_subject_for(stream: str) -> str:
    """The max-deliveries advisory subject for one queue stream's durable consumers.

    Advisories are broker-published on ``$JS.EVENT.ADVISORY.CONSUMER.MAX_DELIVERIES.
    <stream>.<consumer>``, so the stream token follows the CONFIGURED queue name — a
    subscription built on a hardcoded stream matches nothing the moment an operator
    renames the queue, and every run the queue gives up on ends without a terminal
    frame (review follow-up P2-4).
    """
    return f"$JS.EVENT.ADVISORY.CONSUMER.MAX_DELIVERIES.{stream}.*"


# The advisor's default subject: the default queue stream. The stream token is wildcarded
# for the CONSUMER — a consumer is `url4-runners-<bucket>`, ONE token (dashes are not NATS
# separators), so `.*` matches it while `.url4-runners.*` would demand a second token and
# match nothing.
MAX_DELIVERIES_ADVISORY_SUBJECT = advisory_subject_for(RUN_QUEUE_STREAM)
# The named failure code on the frame the advisor publishes: the queue gave up on the run.
MAX_DELIVERIES = "max_deliveries"
MAX_DELIVERIES_MESSAGE = "the queue gave up on this run after max_deliver attempts"
# How long the subscription loop waits before retrying after a connection failure.
RETRY_DELAY_S = 5.0


def stream_seq_of_advisory(payload: bytes) -> int | None:
    """The queue message's stream sequence from a max-deliveries advisory; None when the
    payload names none. This is the field a real broker sends (see the module docstring)."""
    try:
        seq = json.loads(payload.decode("utf-8"))["stream_seq"]
    except (KeyError, TypeError, ValueError):
        return None
    # `bool` is an `int` in Python; a sequence is a positive integer and nothing else.
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
        return None
    return seq


def topic_of_advisory(payload: bytes) -> str | None:
    """The run's topic from an advisory that EMBEDS the queue message; None otherwise.

    nats-server 2.10 embeds nothing, so on a real broker this returns None and `_handle`
    reads the message by `stream_seq_of_advisory` instead. Kept for a payload that does
    carry `message.data` (the original queue message's body, base64-encoded).
    """
    try:
        advisory = json.loads(payload.decode("utf-8"))
        raw = base64.b64decode(advisory["message"]["data"])
        return topic_of_message(raw)
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


async def publish_named_failure(
    publisher: Any,
    topic: str,
    *,
    code: str,
    message: str,
    clock: Callable[[], datetime],
    outcomes: CandidateOutcomeStream | None,
    first_only: bool = False,
) -> bool:
    """Publish `Terminated(failed, <code>)` as the run's root frame, flush, and publish the
    Candidate outcome when the frame landed; True when it landed.

    Shared by the App's two writers of a named queue failure: the max-deliveries advisor and
    the lost-run sweep (`QueueJobRunner.fail_lost_run`, OME-2058). WHY the tail check is NOT
    in here: each caller has its own rule for which frame stands (the advisor: a terminal one;
    the sweep: any frame), and each reads the tail itself before calling this.

    INVARIANT (spec R3): a final success that landed first keeps its own outcome — the
    JetStream publisher's `publish_next` writes nothing after another terminal frame, and the
    Candidate outcome is published only for a frame that landed.

    `first_only` (the lost-run sweep): the frame is written only onto an EMPTY subject, through
    the publisher's `publish_first`, so the broker refuses it when any frame landed first. A
    publisher without `publish_first` (an in-memory one) appends as before.
    """
    await publisher.ensure_stream(topic)
    frame = TerminatedEvent(
        id=uuid.uuid4().hex,
        source=source_for(topic),
        subject=topic,
        time=clock(),
        data=TerminatedData(status="failed", error=ErrorInfo(code=code, message=message)),
    )
    publish_first = getattr(publisher, "publish_first", None) if first_only else None
    if publish_first is not None:
        landed = bool(await publish_first(topic, frame))
    else:
        landed = await publish_landed(publisher, topic, frame)
    await publisher.flush()
    if landed:
        await publish_outcome(outcomes, topic, CandidateOutcome("failed", code))
    return landed


class MaxDeliveriesAdvisor:
    """Subscribes to the max-deliveries advisory and publishes a named terminal failure
    for each run the queue gave up on.

    The subscription is a background task on the App's event loop; a dropped connection is
    logged and retried, so a broker blip never silently stops the advisor. The publisher
    and the core connection are this object's own, closed by `aclose` at shutdown.
    """

    def __init__(
        self,
        nats_url: str,
        *,
        run_queue_stream: str = RUN_QUEUE_STREAM,
        clock: Callable[[], datetime] | None = None,
        outcomes: CandidateOutcomeStream | None = None,
        prepared: PreparedFailure | None = None,
    ) -> None:
        self._url = nats_url
        # FEATURE (OME-1785): where the named failure's Candidate outcome goes.
        self._outcomes = outcomes
        # FEATURE (Unit 6, C14): Runs' decision of a prepared root GET's failure, asked first.
        self._prepared = prepared
        self._run_queue_stream = run_queue_stream
        # The advisory subject follows the CONFIGURED stream name (review follow-up P2-4):
        # a renamed queue publishes advisories on a different subject, and a subscription
        # on the default would silently stop hearing every max-deliveries event.
        self._subject = advisory_subject_for(run_queue_stream)
        self._clock = clock if clock is not None else (lambda: datetime.now(UTC))
        self._nc: Client | None = None
        self._publisher: JetStreamPublisher | None = None
        # The max-deliveries advisories handled (OME-1092): the /metrics collector's input.
        self.advisories_total = 0
        # Reads one queue message's body by stream sequence; None when the message is gone.
        # Bound to the live connection by `_serve`; unbound, a real advisory cannot be
        # resolved to a run and is logged.
        self._read_queue_message: Callable[[int], Awaitable[bytes | None]] | None = None

    async def run(self) -> None:
        """Serve the advisory subscription for the process's lifetime, retrying failures.

        WHY close and sleep on EVERY iteration (review follow-up P2-5): a dropped
        subscription ends its `async for` NORMALLY — `_serve` returns without raising —
        so a closed connection is only distinguishable from a healthy long-running one by
        the fact that `_serve` returned. Retrying without closing leaked the previous
        publisher's own lazy NATS connection, and without sleeping, a subscription that
        died immediately reconnected in a hot loop.
        """
        while True:
            try:
                await self._serve()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "max-deliveries advisory subscription failed; retrying in %.0fs",
                    RETRY_DELAY_S,
                )
            finally:
                # Runs on the normal-return (disconnect) path too, so the nc/publisher
                # pair of a dead iteration is always closed before the next connects.
                await self.aclose()
            await asyncio.sleep(RETRY_DELAY_S)

    async def _serve(self) -> None:
        """Connect, subscribe, and forward every advisory to `_handle`."""
        nc = await nats.connect(self._url)
        self._nc = nc
        publisher = JetStreamPublisher(self._url)
        self._publisher = publisher
        self._bind_reader(nc)
        sub = await nc.subscribe(self._subject)
        async for msg in sub.messages:
            await self._handle(publisher, msg.data)

    def _bind_reader(self, nc: Client) -> None:
        """Read queue messages over `nc`: `get_msg` on the queue stream, by sequence."""
        js = nc.jetstream()

        async def read(seq: int) -> bytes | None:
            try:
                msg = await js.get_msg(self._run_queue_stream, seq)
            except NotFoundError:
                return None
            except (nats.errors.Error, OSError) as exc:
                raise QueueReadError(f"queue message {seq} unreadable: {exc!r}") from exc
            return msg.data

        self._read_queue_message = read

    async def _handle(self, publisher: Any, payload: bytes) -> None:
        """Publish the named terminal failure for one advisory.

        INVARIANT: every advisory leaves exactly one log line — the run it failed, or why
        no run was failed. A give-up that leaves no trace is the fault this fixes.
        """
        topic = topic_of_advisory(payload)
        seq = stream_seq_of_advisory(payload)
        if topic is None:
            topic = await self._topic_by_sequence(seq)
        if topic is None:
            return
        self.advisories_total += 1
        logger.info(
            "max-deliveries advisory: the queue gave up on %s (queue sequence %s)", topic, seq
        )
        await self._publish_failure(publisher, topic)

    async def _topic_by_sequence(self, seq: int | None) -> str | None:  # noqa: PLR0911 - one exit per outcome
        """The topic of the queue message at `seq`; None (logged) when it cannot be read.

        The exhausted message stays in the WorkQueue stream (measured, OME-2058), so the
        read normally succeeds. It is gone when the run was acked in the same moment or
        the message aged out; then there is no run to name, and nothing is failed.
        """
        if seq is None or self._read_queue_message is None:
            logger.warning("max-deliveries advisory names no readable queue message; skipped")
            return None
        try:
            body = await self._read_queue_message(seq)
        except QueueReadError:
            logger.warning(
                "max-deliveries advisory for queue sequence %d skipped: message unreadable", seq
            )
            return None
        if body is None:
            logger.warning(
                "max-deliveries advisory for queue sequence %d skipped: message is gone", seq
            )
            return None
        try:
            return topic_of_message(body)
        except UNDECODABLE_BODY_ERRORS:
            logger.warning(
                "max-deliveries advisory for queue sequence %d skipped: body names no run", seq
            )
            return None

    async def _publish_failure(self, publisher: Any, topic: str) -> None:
        """Publish `Terminated(failed, max_deliveries)` to the run's stream — only if the
        stream does not already end in a terminal frame.

        The frame is a root frame (``source`` is the run's own), so a client attached to
        the run sees it as the run's outcome, exactly like the worker's own terminal
        frames.

        WHY the terminal check first (review follow-up): the advisory and the run race.
        A worker on its FINAL redelivery can complete and publish `Terminated(succeeded)`
        right as the expired `ack_wait` fires this advisory — the run finished, the
        broker merely did not see the ack in time. Publishing unconditionally appended
        `failed` AFTER the success, and `status()` — a last-frame read — reported a
        succeeded run as failed. The check reads the tail like every other terminal
        writer here (`supervisor._publish_if_needed`, `queue_runner.stop`) so the FIRST
        real outcome stands. An UNREADABLE tail is not "no frame" — it skips (logged)
        rather than gambling a failure frame onto a possibly-finished run.
        """
        if await self._decided_by_runs(topic) or await self._tail_ended(publisher, topic):
            return
        await publish_named_failure(
            publisher,
            topic,
            code=MAX_DELIVERIES,
            message=MAX_DELIVERIES_MESSAGE,
            clock=self._clock,
            outcomes=self._outcomes,
        )

    async def _decided_by_runs(self, topic: str) -> bool:
        """Whether Runs decided the failure: True for a prepared root GET's topic (Unit 6, C14),
        whose kind that stands is then on the stream, and for one whose decision could not be
        read, which writes nothing; False for any other topic.

        WHY before the tail: the decision, not the tail, says whether a prepared GET ended.
        """
        if self._prepared is None:
            return False
        try:
            decided = await self._prepared(topic, MAX_DELIVERIES, MAX_DELIVERIES_MESSAGE)
        except Exception as exc:
            logger.warning(
                "max-deliveries advisory for %s skipped: run decision unreadable (%s)",
                topic,
                type(exc).__name__,
            )
            return True
        return decided is not None

    @staticmethod
    async def _tail_ended(publisher: Any, topic: str) -> bool:
        """Whether the run's stream ends in a terminal frame, or cannot be read (logged)."""
        try:
            last = await publisher.last_frame(topic)
        except QueueReadError:
            logger.warning("max-deliveries advisory for %s skipped: stream tail unreadable", topic)
            return True
        return isinstance(last, TerminatedEvent)

    async def aclose(self) -> None:
        """Close the publisher and the core connection."""
        if self._publisher is not None:
            await self._publisher.close()
            self._publisher = None
        if self._nc is not None:
            await self._nc.close()
            self._nc = None


__all__ = [
    "MAX_DELIVERIES",
    "MAX_DELIVERIES_ADVISORY_SUBJECT",
    "MAX_DELIVERIES_MESSAGE",
    "MaxDeliveriesAdvisor",
    "RETRY_DELAY_S",
    "advisory_subject_for",
    "publish_named_failure",
    "stream_seq_of_advisory",
    "topic_of_advisory",
]
