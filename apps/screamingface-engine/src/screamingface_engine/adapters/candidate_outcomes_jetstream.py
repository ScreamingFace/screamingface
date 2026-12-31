"""The deployed `CandidateOutcomeStream`: JetStream stream `url4-candidate-outcomes` (OME-1785).

FEATURE: first-class Runs, E5 P1 spec D4 and R11. Workers and the App's terminal writers publish
each Candidate's outcome here; the App's one writer consumes them through a durable pull consumer
with explicit acks, and acks only after its database commit (spec R4).

INVARIANT: a work queue. An acked outcome is removed; an unacked one is delivered again after
`ack_wait_s`, for as long as the stream keeps it (`max_age_s`, 24 h). So a database outage delays
outcomes but loses none, and reconcile's 48 h `lost` cutoff is safely past every redelivery.

LAYERING: a shared leaf, beside `adapters.jetstream`. It never imports the Run registry.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator
from dataclasses import dataclass, replace
from functools import partial

from nats.aio.client import Client
from nats.aio.msg import Msg
from nats.errors import (
    AuthorizationError,
    ConnectionClosedError,
    NoRespondersError,
    NoServersError,
    OutboundBufferLimitError,
)
from nats.errors import TimeoutError as NatsTimeoutError
from nats.js import JetStreamContext
from nats.js.api import (
    AckPolicy,
    ConsumerConfig,
    ConsumerInfo,
    DiscardPolicy,
    RetentionPolicy,
    StorageType,
    StreamConfig,
)
from nats.js.errors import (
    APIError,
    NoStreamResponseError,
    NotFoundError,
    ServiceUnavailableError,
)

from screamingface_engine.adapters.jetstream import STREAM_NAME_IN_USE_ERR_CODE
from screamingface_engine.adapters.nats_pub_ack import InboxClient, ReplyInbox, within
from screamingface_engine.adapters.outcome_pull import (
    CALL_TIMEOUT_S,
    backlog_of,
    fetch,
    fetch_window_s,
    message_key,
    unsubscribe,
)
from screamingface_engine.candidate_outcomes import (
    DEFAULT_OUTCOMES_MAX_AGE_S,
    MAX_OUTCOME_BYTES,
    CandidateOutcome,
    OutcomeDelivery,
    OutcomeNotAccepted,
    decode_outcome,
    encode_outcome,
)
from screamingface_engine.outcome_flow import OutcomeFlow

logger = logging.getLogger(__name__)

CANDIDATE_OUTCOMES_STREAM = "url4-candidate-outcomes"
# How long one publish may take in all: the connect, making a missing stream again, the send and
# the acknowledgement. WHY under 5 s with a flush: a run's first publish happens before its queue
# message is acked, so it must end well before that message is delivered again.
PUBLISH_TIMEOUT_S = 4.5
FLUSH_TIMEOUT_S = 0.5
# The broker could not be reached for this publish, or no stream listened.
_UNREACHABLE = (
    NoServersError,
    ConnectionClosedError,
    NatsTimeoutError,
    NoRespondersError,
    NoStreamResponseError,
    OutboundBufferLimitError,
    OSError,
)
# How the broker's permission and login refusals read, in lower case.
_ACL_ERRORS = ("permissions violation", "authorization violation")


@dataclass(frozen=True)
class CandidateOutcomesStreamConfig:
    """The stream, and the writer's consumer. Defaults are the chart defaults (spec R11).

    WHY 512 MiB: an outcome that carries its Candidate's record is a few KiB (E5 P2 spec §4.4),
    so this still holds about a hundred thousand, far beyond what a 24 h database outage could
    pile up.
    """

    name: str = CANDIDATE_OUTCOMES_STREAM
    max_age_s: float = DEFAULT_OUTCOMES_MAX_AGE_S
    max_bytes: int = 512 * 1024**2
    replicas: int = 1
    ack_wait_s: float = 30.0

    @property
    def subject(self) -> str:
        return self.name

    @property
    def consumer(self) -> str:
        return f"{self.name}-writer"

    def stream_config(self) -> StreamConfig:
        return StreamConfig(
            name=self.name,
            subjects=[self.subject],
            retention=RetentionPolicy.WORK_QUEUE,
            storage=StorageType.FILE,
            max_age=self.max_age_s,
            max_bytes=self.max_bytes,
            # WHY `NEW`: a full stream refuses the publish, which the runner sees, instead of
            # silently dropping the oldest outcomes that are not written yet.
            discard=DiscardPolicy.NEW,
            max_msg_size=MAX_OUTCOME_BYTES,
            num_replicas=self.replicas,
        )

    def consumer_config(self) -> ConsumerConfig:
        # WHY no `max_deliver`: an outcome is redelivered until it is written or the stream's
        # `max_age` drops it. Giving up sooner would lose an outcome to a database outage.
        return ConsumerConfig(
            durable_name=self.consumer,
            ack_policy=AckPolicy.EXPLICIT,
            ack_wait=self.ack_wait_s,
        )


# The fields startup applies to a live stream; `retention`, `storage` and `subjects` are fixed.
# WHY not `num_replicas`: no setting configures it, so an operator's own replica count is left
# alone.
_MUTABLE_FIELDS = ("max_age", "max_bytes", "discard", "max_msg_size")
# The limits a caller without `update` may find widened but never narrowed: below this code's, an
# outcome could expire or be refused before it is written (spec R4, R6).
_FLOOR_FIELDS = ("max_age", "max_bytes", "max_msg_size")
_IMMUTABLE_FIELDS = ("retention", "storage", "subjects")


def _check_live_stream(
    name: str, current: StreamConfig, wanted: StreamConfig, *, update: bool
) -> None:
    """Refuse a live stream this code cannot keep outcomes on (spec R4, R6, R11)."""
    # WHY `discard` only without `update`: startup applies it (`_MUTABLE_FIELDS`); any other
    # caller refuses a stream that would drop outcomes not yet written.
    checked = _IMMUTABLE_FIELDS if update else (*_IMMUTABLE_FIELDS, "discard")
    for field in checked:
        if getattr(current, field) != getattr(wanted, field):
            raise CandidateOutcomesStreamConfigError(
                f"stream {name!r}: `{field}` is {getattr(current, field)}, "
                f"expected {getattr(wanted, field)}; outcomes would not be kept until written"
            )
    if update:
        return
    for field in _FLOOR_FIELDS:
        if _narrower(getattr(current, field), getattr(wanted, field)):
            raise CandidateOutcomesStreamConfigError(
                f"stream {name!r}: `{field}` is {getattr(current, field)}, below this "
                f"Engine's {getattr(wanted, field)}; outcomes could be lost before they are written"
            )


def _narrower(current: float | None, wanted: float | None) -> bool:
    """Whether a live limit is below this code's. JetStream reads 0 or -1 as unlimited."""
    if current is None or current <= 0:
        return False
    return wanted is not None and wanted > 0 and current < wanted


class CandidateOutcomesStreamConfigError(RuntimeError):
    """The stream exists with a retention, storage, discard policy or subject this code cannot
    run on. Startup fails."""


class JetStreamCandidateOutcomeStream:
    """`CandidateOutcomeStream` over one lazily opened NATS connection."""

    # INVARIANT (spec R6): an unacked outcome outlives any one process, so reconcile waits out
    # the stream's retention instead of settling a pre-restart Candidate as `lost` at once.
    survives_restart = True

    def __init__(self, nats_url: str, *, config: CandidateOutcomesStreamConfig | None = None):
        self._url = nats_url
        self.config = config if config is not None else CandidateOutcomesStreamConfig()
        self._nc: Client | None = None
        self._js: JetStreamContext | None = None
        self._connect_lock = asyncio.Lock()
        self._publish_timeout_s = PUBLISH_TIMEOUT_S
        self._fetch_window_s = fetch_window_s(self.config.ack_wait_s)
        # What the App's one consumer is doing. A process that only publishes uses its count of
        # permission errors, and no more.
        self.flow = OutcomeFlow(ack_wait_s=self.config.ack_wait_s)
        self._acks = ReplyInbox()
        # No stream listened to the last publish: the next one makes it again first.
        self._stream_missing = False

    @property
    def acl_errors(self) -> int:
        """The permission errors the broker reported on this connection."""
        return self.flow.acl_errors

    async def _open(self) -> tuple[Client, JetStreamContext]:
        nc, js = self._nc, self._js
        if js is not None and nc is not None and not nc.is_closed:
            return nc, js
        # WHY the lock: publishers run concurrently, and two racing connects would leak one.
        async with self._connect_lock:
            nc, js = self._nc, self._js
            if js is None or nc is None or nc.is_closed:
                nc = InboxClient(self._acks)
                await nc.connect(self._url, flush_timeout=FLUSH_TIMEOUT_S, error_cb=self._on_error)
                js = nc.jetstream()
                self._nc, self._js = nc, js
            return nc, js

    async def _jetstream(self) -> JetStreamContext:
        return (await self._open())[1]

    async def _on_error(self, error: Exception) -> None:
        """nats-py's asynchronous errors. WHY counted, and nothing more: the broker does not say
        which publish it refused, and an operator can grant the permission while this runs."""
        if isinstance(error, AuthorizationError) or any(
            text in str(error).lower() for text in _ACL_ERRORS
        ):
            self.flow.acl_errors += 1
            logger.error(
                "stream %s: this NATS user is refused by its permissions: %s",
                self.config.name,
                error,
            )
            return
        logger.error("stream %s: NATS connection error", self.config.name, exc_info=error)

    def _require_connected_for_management(self) -> None:
        """Refuse a stream call while the link is down.

        INVARIANT: called before every one of them. Begun then, one would wait in the reconnect
        buffer, which the publishes need, until its caller gave up on it. The link can still go
        down right after this check: that costs one failed call, and no reply (`InboxClient`).
        """
        if self._nc is not None and not self._nc.is_connected:
            raise OutcomeNotAccepted(f"{self.config.name}: the broker is not connected")

    async def ensure_stream(self, *, update: bool = False, update_consumer: bool = True) -> None:
        """Create the stream if it is missing (spec R11), and check what an existing one is.

        ``update=True`` is for the App and the runner pool at startup: they own the chart's
        `candidateOutcomes.*` values, so a changed limit, and the writer's `ack_wait`, are
        applied. INVARIANT: without it a live stream is never rewritten, so a process built with
        the defaults cannot shrink a stream an operator widened. The runner pool passes
        ``update_consumer=False``: the consumer is the App's, which may run another release.

        Ends in bounded time, so an App that cannot reach its broker fails its startup at once.
        """
        js = await within(CALL_TIMEOUT_S, self._jetstream())
        await within(CALL_TIMEOUT_S, self._declare(js, update, update and update_consumer))

    async def _declare(self, js: JetStreamContext, update: bool, update_consumer: bool) -> None:
        wanted = self.config.stream_config()
        self._require_connected_for_management()
        try:
            current = (await js.stream_info(self.config.name)).config
        except NotFoundError:
            current = await self._create(js, wanted)
        _check_live_stream(self.config.name, current, wanted, update=update)
        if update and any(
            getattr(current, field) != getattr(wanted, field) for field in _MUTABLE_FIELDS
        ):
            # INVARIANT: only the fields startup owns change; everything else on the live stream,
            # an operator's replica count included, is sent back as it is.
            owned = {field: getattr(wanted, field) for field in _MUTABLE_FIELDS}
            self._require_connected_for_management()
            await js.update_stream(replace(current, **owned))
            logger.info("stream %s: applied changed limits", self.config.name)
        if update_consumer:
            # WHY here: a durable consumer keeps the config it was created with, so a changed
            # `ack_wait` reaches it only through this explicit update.
            self._require_connected_for_management()
            await js.add_consumer(self.config.name, self.config.consumer_config())

    async def _create(self, js: JetStreamContext, wanted: StreamConfig) -> StreamConfig:
        """Create the stream; returns the config it now has."""
        self._require_connected_for_management()
        try:
            await js.add_stream(wanted)
        except APIError as exc:
            # WHY: the App and the runner pool declare it at the same startup; when the other
            # created it first, reconcile against what it created.
            if exc.err_code != STREAM_NAME_IN_USE_ERR_CODE:
                raise
            self._require_connected_for_management()
            return (await js.stream_info(self.config.name)).config
        return wanted

    async def publish(self, topic: str, outcome: CandidateOutcome) -> None:
        payload = encode_outcome(topic, outcome)
        try:
            await within(self._publish_timeout_s, self._send(payload))
        except (ServiceUnavailableError, *_UNREACHABLE) as exc:
            if isinstance(exc, NoStreamResponseError):
                self._stream_missing = True
            # E5 P2 spec R6: a full stream answers 503 (code 10077); either way, a later
            # publish may land, so the caller may try again.
            raise OutcomeNotAccepted(
                f"{self.config.name} did not take an outcome: {exc!r}"
            ) from exc

    async def _send(self, payload: bytes) -> None:
        nc, _ = await self._open()
        if self._stream_missing:
            await self._make_again()
        await self._acks.publish(nc, self.config.subject, payload)

    async def _make_again(self) -> None:
        """The stream was deleted under a live process: declare it as startup does, without
        changing one another process made first.

        INVARIANT: what startup refuses is refused here too. A stream that would drop outcomes not
        yet written takes none, and each later publish looks again until an operator corrects it.
        """
        await self.ensure_stream()
        self._stream_missing = False

    async def probe(self) -> None:
        started = self.flow.clock()
        try:
            info = await within(CALL_TIMEOUT_S, self._consumer_info())
        except Exception as exc:
            linked = self._nc is not None and self._nc.is_connected
            missing = isinstance(exc, NotFoundError)
            self.flow.probe_failed(started, missing=missing, linked=linked)
            logger.warning("stream %s: could not read its consumer: %r", self.config.name, exc)
            return
        self.flow.probed(backlog_of(info), started)

    async def _consumer_info(self) -> ConsumerInfo:
        js = await self._jetstream()
        self._require_connected_for_management()
        return await js.consumer_info(self.config.name, self.config.consumer)

    async def consume(self) -> AsyncGenerator[OutcomeDelivery, None]:
        flow = self.flow
        flow.binding()
        try:
            while True:
                sub = await self._bind()
                try:
                    while not flow.rebind_wanted:
                        for msg in await fetch(sub, flow, self._fetch_window_s):
                            delivery = await self._delivery(msg)
                            if delivery is not None:
                                yield delivery
                finally:
                    # WHY: a new pull follows, here or in the writer; the old subscription goes.
                    await unsubscribe(sub)
                flow.rebinds += 1
                logger.warning("stream %s: the pull went dead; binding again", self.config.name)
        finally:
            flow.released()

    async def _bind(self) -> JetStreamContext.PullSubscription:
        name, wanted = self.config.name, self.config.consumer_config()
        js = await within(CALL_TIMEOUT_S, self._jetstream())
        # WHY add first: `pull_subscribe` binds an existing durable as it is, so a changed
        # `ack_wait`, or a durable made by hand with a `max_deliver`, would silently stay. The
        # server updates an existing durable's editable fields, and refuses the rest loudly.
        self._require_connected_for_management()
        await within(CALL_TIMEOUT_S, js.add_consumer(name, wanted))
        self._require_connected_for_management()
        pull = js.pull_subscribe(
            self.config.subject, durable=self.config.consumer, stream=name, config=wanted
        )
        sub = await within(CALL_TIMEOUT_S, pull)
        self.flow.bound()
        return sub

    async def _delivery(self, msg: Msg) -> OutcomeDelivery | None:
        try:
            topic, outcome = decode_outcome(msg.data)
        except ValueError:
            # WHY term, not nak: no writer can ever decode it, and redelivering it forever would
            # only keep it ahead of real outcomes.
            logger.error("dropping a malformed candidate outcome on %s", self.config.name)
            await msg.term()
            self.flow.settled(message_key(msg))
            return None
        key = message_key(msg)
        return OutcomeDelivery(
            topic,
            outcome,
            partial(self._ack, msg),
            key=key,
            _extend=partial(self._extend, msg),
            _release=partial(self.flow.settled, key),
        )

    async def _ack(self, msg: Msg) -> None:
        await msg.ack()
        self.flow.settled(message_key(msg))

    async def _extend(self, msg: Msg) -> None:
        # WHY not while the link is down: it would fill the reconnect buffer that publishes need.
        if self._nc is not None and self._nc.is_connected:
            await within(CALL_TIMEOUT_S, msg.in_progress())

    async def close(self) -> None:
        # WHY close, not drain: nats-py's drain() raises ConnectionReconnectingError while the
        # client is still connecting or reconnecting, so a shutdown would depend on the broker
        # answering. Each publish awaits the stream's ack, and a fetched outcome that was never
        # acked is redelivered after `ack_wait`, so closing loses nothing a drain would keep.
        # INVARIANT: the handles are dropped even when closing fails.
        try:
            if self._nc is not None and not self._nc.is_closed:
                await self._nc.close()
        finally:
            self._nc = self._js = None


__all__ = [
    "CANDIDATE_OUTCOMES_STREAM",
    "CandidateOutcomesStreamConfig",
    "CandidateOutcomesStreamConfigError",
    "JetStreamCandidateOutcomeStream",
]
