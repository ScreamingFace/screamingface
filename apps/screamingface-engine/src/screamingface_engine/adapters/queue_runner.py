"""The queue-backed `JobRunner` (OME-1090): status is a pure function of the run's own
event stream plus capability validity, and cancellation is queue-aware.

OME-1086 replaces the Kubernetes Job with a durable queue + worker pool. This adapter is
the App's half of that replacement: `schedule()` publishes the run to the queue,
`stop()` writes a `Terminated(stopped)` tombstone for a queued run and reaches a running
one over a core NATS control subject, and `status()`/`exists()` read the run's event
stream instead of a Job.

WHY status is a pure function of the stream: the stream is the one record every replica
can read and the worker already writes — a terminal frame IS the run's outcome, a
`StartedEvent` without one means running, and neither with an unexpired capability means
the run is accepted but not yet started (queued). `JobStatus.scheduled` already means
exactly that, so the port needs no new member, and OME-1059's conflation (a Job that
exists but never starts) is retired structurally: a run that sat queued past its
capability lifetime reads `not_found`, not a phantom `scheduled`.

WHY cancellation is two paths: a queued run has no worker to ask, so the App writes the
tombstone itself and the worker later claims the message, sees the terminal frame, acks,
and never executes — no message deletion by sequence, and the App never learns the
message's sequence. A running run is owned by exactly one worker, so the App asks over
`url4.runctl.<topic>`; only the owner replies (and SIGTERMs its child, which ends in the
worker's own `Terminated(stopped)`), and no reply within a short timeout means "not
running here", falling back to the tombstone.

LAYERING: a shared leaf — it imports only the shared leaves (`runner_queue`, `subjects`,
`adapters.jetstream`), the abstract port, and the broker client, so both the control
plane and the worker half may import it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from datetime import datetime, timedelta
from functools import partial
from typing import Any, NamedTuple, Protocol, runtime_checkable
from uuid import UUID

import nats
import nats.errors
from nats.aio.client import Client
from nats.aio.msg import Msg
from nats.errors import NoRespondersError

from screamingface_engine import job_env
from screamingface_engine.adapters.jetstream import QueueReadError
from screamingface_engine.adapters.max_deliveries import publish_named_failure
from screamingface_engine.candidate_outcomes import (
    CandidateOutcome,
    CandidateOutcomeStream,
    publish_outcome,
)
from screamingface_engine.ports import (
    AppendOutcome,
    IdentityAwareJobRunner,
    PreparedAdmit,
    PreparedFailure,
    PreparedStartUnsupported,
    PreparedStopped,
    StoppedBeforeSchedule,
    TerminalStatus,
)
from screamingface_engine.run_evidence import (
    adopt_or_mint_traceparent,
    log_scheduled,
    publish_landed,
)
from screamingface_engine.runner_queue import (
    BROKER_UNAVAILABLE_ERRORS,
    DEFAULT_CALLER_INFLIGHT_CAP,
    DEFAULT_DEPTH_CEILING,
    DEFAULT_IO_CONCURRENCY,
    DEFAULT_RESERVATION_LEASE_S,
    DEFAULT_STATE_CACHE_TTL_S,
    BucketReading,
    PublishOutcomeUnknown,
    RunQueueUnavailable,
    caller_key,
    encode_message,
)
from screamingface_engine.subjects import (
    RUN_ROOT_NODE,
    control_subject_for,
    ownership_subject_for,
)
from url4.streaming.interfaces import JobRunnerAtCapacity, JobStatus, job_name
from url4.streaming.protocol import (
    CachePolicy,
    ErrorInfo,
    OutboundFrame,
    TerminatedData,
    TerminatedEvent,
    source_for,
)

logger = logging.getLogger(__name__)

# The named reason on the App's queued-cancel tombstone. The worker's control-cancel frame
# uses the same code (`worker.supervisor.CANCELLED`), so a client sees one reason whether
# the cancel landed before or after the claim.
CANCELLED = "cancelled"
# The named reason on the failure the lost-run sweep writes (OME-2058, owner decision Q1): the
# queue will never start this run. The text is the client's, so it names no queue internals.
QUEUE_LOST = "queue_lost"
QUEUE_LOST_MESSAGE = "this run could not be started and will not run; submit it again"
# How long `stop()` waits for a worker to answer the control request before reading "not
# running here". The worker's reply is a local NATS round trip; a second is far beyond it
# and far below the client's patience for a DELETE.
CONTROL_TIMEOUT_S = 1.0
# The floor for a caller-cap `Retry-After` estimate (review follow-up P2-11): tens of
# seconds, so a well-behaved client honouring the header cannot be turned into a hot
# loop against the API for as long as a run can live (16 h, or a detached Run's deadline).
CALLER_RETRY_FLOOR_S = 30
# V-10: the caller retry estimate's upper clamp. The estimate is the age of the caller's
# OLDEST in-flight run, which can reach 16 h (days for a detached Run) — but the slot frees when ANY
# of the caller's runs ends, and a `Retry-After` of hours tells a well-behaved client to
# give up or poll at a useless cadence. The cap is a poll cadence, not a deadline.
CALLER_RETRY_MAX_S = 300

# The sentinel `_read_tail` returns for an UNREADABLE stream tail — distinct from "no
# frame" and from "a terminal frame", because an unreadable broker answers neither
# question. Every caller treats it as UNKNOWN: no tombstone, no state change (review
# follow-up P2-10).
_UNREADABLE_TAIL = object()

# The publish failures after which the broker may have stored the run (spec D1): the run's own
# send went unanswered, or the start was cancelled mid-publish. Any other failure proves nothing
# was stored.
_UNKNOWN_PUBLISH_OUTCOMES: tuple[type[BaseException], ...] = (
    PublishOutcomeUnknown,
    asyncio.CancelledError,
)
# A hold ends twice the run's deadline plus this slack after its attempt (spec D4): a stored
# message is claimable for one deadline and a run claimed then lasts one more, plus the stream
# grace its message carries (the run queue writes this constant, or less, into every message)
# and the worker's kill margins (30 s + 10 s in `worker.supervisor`, which this shared leaf may
# not import). Tests pin both. The 200 s covers clock skew between pods.
_WORKER_KILL_MARGINS_S = 40.0
_HELD_SLOT_SLACK_S = job_env.DEFAULT_STREAM_GRACE_S + _WORKER_KILL_MARGINS_S + 200.0


class _Hold(NamedTuple):
    """The reservation of an attempt whose publish outcome is unknown (spec D2)."""

    caller: str
    topic: str
    token: datetime
    # When the run, if stored, can no longer exist (`_HELD_SLOT_SLACK_S`).
    until: datetime


# WHY 1 h (OME-2085 spec C10): the worker's limit for a detached Run's Candidate is the Run's
# deadline plus the driver's backstop (120 s), and its hard wall adds the stream grace and the
# kill margins. One hour covers these and a clock skew between pods.
_DEADLINE_RECORD_SLACK = timedelta(hours=1)


class _Scheduled(NamedTuple):
    """This replica's record of a run it accepted (OME-2085 spec C10, plan P6)."""

    # When the queue acknowledged the publish: `accepted_ages` reads it.
    accepted_at: datetime
    # When the run can no longer be alive: the capability boundary and `_prune` read it.
    valid_until: datetime
    # The stream sequence of the publish acknowledgement (OME-2058 spec D1); `None` when the
    # queue gave none. `accepted_sequences` reads it; it leaves with the record.
    queue_seq: int | None = None


class _UnreadStop(NamedTuple):
    """A prepared start whose read of a stop after its publish could not tell (Unit 6, C14):
    what `settle_prepared_stop` frees once its GET confirms that stop."""

    admission_id: UUID
    caller: str
    reservation: datetime
    record: _Scheduled


class _Queue(Protocol):
    """The slice of ``RunQueue`` the queue runner uses."""

    async def publish(
        self,
        message: bytes,
        *,
        identity: Mapping[str, str] | None = None,
        enqueued_at: datetime | None = None,
    ) -> int | None:
        """Returns the stream sequence of the acknowledgement (`RunQueue` always does).

        WHY `int | None`: a queue that reports no sequence (the older fakes) keeps the run with
        no sequence rather than breaking it.

        INVARIANT: raises `PublishOutcomeUnknown` when the run may be stored; the runner
        holds the caller's slot on that type alone."""
        ...

    # Both count only UNCLAIMED runs — queued, not yet delivered to a worker. A running run
    # stays in the queue stream until its ack at the run's end, so it is never "depth".
    async def depth(self) -> int: ...

    async def oldest_age(self) -> float | None: ...


@runtime_checkable
class _BucketReader(Protocol):
    """The slice of ``RunQueue`` that reads every bucket's consumer (runner-pool autoscaling).

    WHY a separate protocol and not a method on `_Queue`: every fake queue in the unit suite
    implements `_Queue`, and that suite is append-only, so adding `bucket_readings` to `_Queue`
    would fail pyright on each of those fakes. The real `RunQueue` always implements this
    protocol; `QueueJobRunner.reads_buckets` tells the composition root whether a queue does.
    """

    async def bucket_readings(self) -> list[BucketReading | None]: ...


@runtime_checkable
class _MessageReader(Protocol):
    """The slice of ``RunQueue`` the lost-run sweep reads (OME-2058 spec D2): one message by
    sequence, one bucket consumer by subject.

    WHY a separate protocol, as `_BucketReader`: the unit suite's fake queues are append-only
    and implement neither; `QueueJobRunner.reads_lost_runs` tells the composition root.
    """

    async def message_subject(self, seq: int) -> str | None: ...

    async def bucket_reading(self, subject: str) -> BucketReading | None: ...


@runtime_checkable
class _Appender(Protocol):
    """The slice of ``JetStreamPublisher`` a prepared GET's terminal is appended through (C14).

    WHY a separate protocol, as `_BucketReader`: the unit suite's fake publishers implement
    `_Publisher` only; a publisher without it appends no prepared terminal.
    """

    async def append_next(
        self,
        topic: str,
        event: OutboundFrame,
        *,
        writer: str | None = None,
        on_terminal: Callable[[TerminatedEvent], None] | None = None,
    ) -> AppendOutcome: ...


class _Publisher(Protocol):
    """The slice of ``JetStreamPublisher`` the queue runner uses."""

    async def last_frame(self, topic: str) -> OutboundFrame | None: ...

    async def ensure_stream(self, topic: str) -> None: ...

    async def publish(self, topic: str, event: OutboundFrame) -> None: ...

    async def flush(self) -> None: ...


class _ControlClient(Protocol):
    """The slice of a core NATS client the queue runner uses for the control request."""

    async def request(self, subject: str, payload: bytes, *, timeout: float) -> Any: ...


class ControlClient:
    """A lazy core-NATS client for the run-control request/reply channel.

    WHY lazy, like ``RunQueue``'s own connection: the factory constructs the queue runner
    synchronously at App build time, and nothing may dial the broker until the first
    request actually needs it. The lock and the re-check under it are the same
    single-connection story as ``_JetStreamConnection._jetstream``.
    """

    def __init__(self, nats_url: str) -> None:
        self._url = nats_url
        self._nc: Client | None = None
        self._lock = asyncio.Lock()
        self._interruptions = 0

    async def _client(self) -> Client:
        nc = self._nc
        if nc is not None and not nc.is_closed:
            return nc
        async with self._lock:
            nc = self._nc
            if nc is not None and not nc.is_closed:
                return nc
            nc = await nats.connect(self._url, disconnected_cb=self._on_disconnected)
            self._nc = nc
            return nc

    async def _on_disconnected(self) -> None:
        self._interruptions += 1

    @property
    def interruptions(self) -> int:
        """How many times a connection of this client dropped (nats-py's disconnected
        callback). Compared before and after a request: a change means the request may have
        lost its reply in flight, even when the connection is back now (PR #2302 review 2).
        """
        return self._interruptions

    @property
    def is_disconnected(self) -> bool:
        """True when this client has dialed and is RECONNECTING now. A client never dialed, or
        one that reached CLOSED, is not disconnected: its next request dials. Read only.

        FEATURE: lost-run sweep (OME-2058, PR #2302 review): a request made while reconnecting
        is buffered and then times out, which must not read as "no worker replied".
        WHY a CLOSED client is not (review 2): nats-py gives up reconnecting and closes after a
        long outage. Reading that as down forever rejected every probe before `_client()` could
        redial, so the sweep never recovered on its own.
        """
        nc = self._nc
        return nc is not None and not nc.is_connected and not getattr(nc, "is_closed", False)

    async def request(self, subject: str, payload: bytes = b"", *, timeout: float) -> Msg:
        nc = await self._client()
        return await nc.request(subject, payload, timeout=timeout)

    async def close(self) -> None:
        if self._nc is not None:
            await self._nc.close()


class QueueJobRunner(IdentityAwareJobRunner):
    """Implements `JobRunner` over the durable run queue and the run's own event stream.

    ``queue``, ``publisher`` and ``control`` are injected (the factory builds the real
    ``RunQueue``, ``JetStreamPublisher`` and ``ControlClient``; tests hand in fakes).
    ``clock`` and ``capability_lifetime_s`` are the capability-validity inputs: a run with
    no stream evidence is ``scheduled`` while its record is valid and ``not_found`` after. The
    record is valid for the capability lifetime, or until a detached Run's deadline plus 1 h
    when that is later (`_Scheduled.valid_until`, OME-2085 spec C10).

    INVARIANT: the schedule-time record is in-memory, like ``InProcessJobRunner._tasks`` —
    this is not a new store. The terminal and running rows of the status table read the
    event stream and are correct across App replicas; the scheduled/not_found boundary
    uses the local record, and a replica that never scheduled the topic answers
    ``not_found``, which is the conservative direction for the reaper.
    """

    # Runs' decision of a prepared root GET's lost failure; None until the App binds it
    # (`use_prepared_failure`).
    _prepared_failure: PreparedFailure | None = None
    # Who learns of the terminal a prepared append finds already there (Unit 6, C14); None until
    # the App binds it (`observe_prepared_terminals`).
    _observe_prepared: Callable[[TerminalStatus, TerminalStatus], None] | None = None

    def __init__(
        self,
        *,
        queue: _Queue,
        publisher: _Publisher,
        control: _ControlClient,
        clock: Callable[[], datetime],
        capability_lifetime_s: float,
        control_timeout_s: float = CONTROL_TIMEOUT_S,
        io_concurrency: int = DEFAULT_IO_CONCURRENCY,
        extra_models: Callable[[], Sequence[str]] | None = None,
        # FEATURE (OME-1091): depth-based admission. The queue refuses a run when its depth is
        # at the ceiling — the substrate is saturated, and the REST edge maps the refusal to
        # 503 + a `Retry-After` derived from the drain estimate.
        # WHY the ceiling bounds the UNCLAIMED backlog, not the stream's held messages
        # (docs/spec/2026-11-10-queue-depth-unclaimed.md D6): running runs are already
        # bounded by the fleet's slots, so "full" means "too many runs WAIT".
        depth_ceiling: int = DEFAULT_DEPTH_CEILING,
        # FEATURE (OME-1091): the per-caller in-flight cap — how many of one caller's runs may
        # be admitted at once, so one caller's 9-candidate evaluation cannot occupy every slot.
        caller_inflight_cap: int = DEFAULT_CALLER_INFLIGHT_CAP,
        # FEATURE (OME-1091): how long a depth reading stays fresh before the next refresh. The
        # queue itself caches its consumer reading; this is the runner's own window, which
        # is what the reservation counter covers.
        state_cache_ttl_s: float = DEFAULT_STATE_CACHE_TTL_S,
        # FEATURE (OME-1108): the backstop on a reservation's lifetime. The primary release is
        # observation — see `_release_finished_for` — and this bounds what observation cannot
        # speak for: a tail that stays unreadable, an attempt whose publish outcome is unknown,
        # a re-start that ended before it was admitted. It replaces reliance on
        # `capability_lifetime_s` (16.3h), which let a finished run hold a slot for most of a
        # day. It never frees a queued or running run (OME-1880): runs last hours, not minutes.
        reservation_lease_s: float = DEFAULT_RESERVATION_LEASE_S,
        # FEATURE (OME-1770 review): the digest of the world config this App serves, stamped on
        # every run so a worker serving another revision refuses it instead of running it.
        world_digest: str | None = None,
        # FEATURE (OME-1785): where the queued-cancel tombstone's Candidate outcome goes.
        outcomes: CandidateOutcomeStream | None = None,
    ) -> None:
        self._queue = queue
        self._publisher = publisher
        self._outcomes = outcomes
        self._control = control
        self._clock = clock
        self._capability_lifetime_s = capability_lifetime_s
        self._control_timeout_s = control_timeout_s
        self._io_concurrency = io_concurrency
        # WHY a callable and not a snapshot (OME-880): the admitted-model overlay grows
        # while the app runs, and a model admitted a second ago must reach the very next
        # run — the same rule as the inprocess adapter's `_extra_models`.
        self._extra_models = extra_models
        self._world_digest = world_digest
        self._reservation_lease_s = reservation_lease_s
        self._depth_ceiling = depth_ceiling
        self._caller_inflight_cap = caller_inflight_cap
        self._state_cache_ttl_s = state_cache_ttl_s
        # topic → this replica's record of the run: when it accepted it, and until when the run
        # can be alive (the later of the capability lifetime and a detached Run's deadline + 1 h,
        # OME-2085 spec C10). The capability-validity input for the scheduled/not_found boundary;
        # pruned on each schedule.
        self._scheduled_at: dict[str, _Scheduled] = {}
        # topic -> a prepared start whose stop could not be read after its publish (Unit 6, C14);
        # pruned with its record.
        self._unread_stops: dict[str, _UnreadStop] = {}
        # topic → when a bound stop tombstoned it before this replica scheduled it (E5 P1 spec
        # D12): its later `schedule()` queues nothing, so no admission slot waits on a run the
        # worker would skip. Kept, not consumed, so every racing schedule of the topic releases
        # its own reservation; pruned with `_scheduled_at`.
        self._stopped_before_schedule: dict[str, datetime] = {}
        # topic → how many `schedule()` calls of it are in flight on this replica.
        self._scheduling: Counter[str] = Counter()
        # FEATURE (OME-1091): the OME-1065 cache-plus-reservation shape, carried over. The
        # counted resource changed (quota headroom → queue depth); the race did not. `_reserved`
        # counts runs admitted since the last refresh — it closes the read-modify-write race
        # when two `schedule()` calls land in one refresh window. The lock makes refresh +
        # check + reserve atomic.
        #
        # SCOPE (review follow-up): PER-PROCESS, and that is a deploy constraint, not an
        # accident. The App currently runs `replicaCount: 1` (the WS-subscriber registry is
        # in-process; see the Helm values' note) — one process, so one counter IS the fleet
        # counter. Lifting replicas without first moving this state to a shared counter (a
        # NATS KV bucket keyed by caller is the natural fit alongside the queue) re-opens the
        # TOCTOU race across replicas: each admits against its own snapshot, the fleet exceeds
        # the depth ceiling and the per-caller cap by up to one run per replica per window.
        # Do NOT build that shared counter speculatively — it belongs to the ticket that
        # lifts the replica gate, which is the same ticket that fixes the WS registry.
        self._depth_snapshot: int | None = None
        self._oldest_age: float | None = None
        self._depth_cache_time: float | None = None
        self._reserved = 0
        self._admission_lock = asyncio.Lock()
        # The per-caller in-flight tracking: caller → {topic: [admitted_at, ...]} — a LIST,
        # because one caller CAN legitimately re-schedule a live topic (a client retry outside
        # the broker's dedupe window) and each admission is its own reservation, released only
        # by the schedule attempt that minted it (see `_release_reservation`). A run counts
        # until the runner sees its terminal frame (the reaper's polls, a re-schedule
        # pre-check) or its capability expires — the runner cannot observe a finish any other
        # way. Per-process scope: same replica constraint and same future shared-counter
        # design as `_reserved` above.
        self._in_flight_by_caller: dict[str, dict[str, list[datetime]]] = {}
        self._caller_of_topic: dict[str, str] = {}
        # Reservations of attempts whose publish outcome is unknown (spec D2-D4), counted by
        # `_cap_count` until the run's terminal frame is observed, their `until` passes or the
        # lease ends. A list, not a mapping by token: two attempts can share an admission moment.
        self._held: list[_Hold] = []

    # --- the JobRunner port ----------------------------------------------------------------

    async def schedule(
        self,
        topic: str,
        url4: str,
        deadline_s: int,
        *,
        traceparent: str | None = None,
        credential: str | None = None,
        identity: Mapping[str, str] | None = None,
        cache: CachePolicy | None = None,
        answer_seed: int | None = None,
        client_version: str | None = None,
        shape: job_env.RunShape = "expression",
        chat_input: str | None = None,
        capture: bool = False,
        replay_frozen_copy: str | None = None,
        enqueued_at: datetime | None = None,
        result_prefix: str | None = None,
        exclusive: bool = False,
        deadline_at: datetime | None = None,
        source_credentials: Mapping[str, str] | None = None,
    ) -> str:
        """Publish the run to the queue and return its job name.

        `credential` is accepted for port compatibility and DELIBERATELY DROPPED, exactly
        as the inprocess adapter drops it: the queue message carries the caller's verified
        identity and never a bearer token for aigateway. The one token it carries is the caller's
        source credential (`source_credentials`, SyftHub route, owner decision A2), as plain text
        (owner decision N5). The run gives it only to the `/syfthub` route.

        The broker deduplicates a retried submission of the same topic within
        `duplicate_window` (`Nats-Msg-Id` is the topic), which is the queue's
        `JobAlreadyExists` equivalent — the REST pre-check's 409 and the broker's dedupe
        collapse a race into one run.

        Raises:
            JobRunnerAtCapacity: the queue is at its depth ceiling, or the caller has too
                many runs in flight (503 + `Retry-After` at the REST edge).
            RunQueueUnavailable: the broker was unreachable on the admission read or the
                publish (503 + a constant `Retry-After` at the REST edge). Any other broker
                error propagates unchanged (a 500): it would fail the same way on retry.
        """
        encode = partial(
            encode_message,
            topic,
            url4,
            deadline_s,
            identity=identity,
            cache=cache,
            answer_seed=answer_seed,
            client_version=client_version,
            shape=shape,
            chat_input=chat_input,
            capture=capture,
            replay_frozen_copy=replay_frozen_copy,
            result_prefix=result_prefix,
            exclusive=exclusive,
            deadline_at=deadline_at,
            source_credentials=source_credentials,
        )
        return await self._enqueue(
            topic,
            deadline_s,
            encode,
            identity=identity,
            traceparent=traceparent,
            enqueued_at=enqueued_at,
            deadline_at=deadline_at,
        )

    async def schedule_prepared(
        self,
        topic: str,
        url4: str,
        deadline_s: int,
        *,
        admit: PreparedAdmit,
        stopped: PreparedStopped | None = None,
        traceparent: str | None = None,
        identity: Mapping[str, str] | None = None,
        cache: CachePolicy | None = None,
        answer_seed: int | None = None,
        client_version: str | None = None,
        capture: bool = False,
        replay_frozen_copy: str | None = None,
        source_credentials: Mapping[str, str] | None = None,
        result_prefix: str | None = None,
        exclusive: bool = False,
        deadline_at: datetime | None = None,
    ) -> str:
        """`schedule`'s capacity check, as ``admit``'s ``reserve`` before its commit, then the
        publish, for a prepared start (Unit 6, C14). The run carries the admission id ``admit``
        returns; ``stopped`` is read back once its record is kept (`_unless_stopped`)."""
        encode = partial(
            encode_message,
            topic,
            url4,
            deadline_s,
            identity=identity,
            cache=cache,
            answer_seed=answer_seed,
            client_version=client_version,
            capture=capture,
            replay_frozen_copy=replay_frozen_copy,
            result_prefix=result_prefix,
            exclusive=exclusive,
            deadline_at=deadline_at,
            source_credentials=source_credentials,
        )
        return await self._enqueue(
            topic,
            deadline_s,
            encode,
            identity=identity,
            traceparent=traceparent,
            deadline_at=deadline_at,
            admit=admit,
            stopped=stopped,
        )

    async def _enqueue(
        self,
        topic: str,
        deadline_s: int,
        encode: Callable[..., bytes],
        *,
        identity: Mapping[str, str] | None,
        traceparent: str | None,
        enqueued_at: datetime | None = None,
        deadline_at: datetime | None = None,
        admit: PreparedAdmit | None = None,
        stopped: PreparedStopped | None = None,
    ) -> str:
        """Reserve (inside ``admit`` when it is given), publish and record one start of ``topic``.

        ``encode`` renders the message from what this start decides: the traceparent, the App's
        own keys and the admission id.
        """
        if topic in self._stopped_before_schedule:
            # Before admission: a canceled start answers as canceled, never "retry" at capacity.
            raise StoppedBeforeSchedule(topic)
        caller = caller_key(identity)
        with self._in_schedule(topic):
            if admit is None:
                reservation, admission = await self._reserve(identity, topic, caller), None
            else:
                reservation, admission = await self._commit(admit, identity, topic, caller)
            # FEATURE (OME-940): decide the run's traceparent HERE so the control plane can name the
            # run it is queueing, and so `job_env.TRACEPARENT` is always set on the worker's message
            # — left unset, the worker's whole log context (`logs.run_scope`) carries no trace id.
            run_traceparent = adopt_or_mint_traceparent(traceparent)
            try:
                message = encode(
                    traceparent=run_traceparent,
                    io_concurrency=self._io_concurrency,
                    extra_models=() if self._extra_models is None else self._extra_models(),
                    world_digest=self._world_digest,
                    prepared_admission=admission,
                )
                queue_seq = await self._queue.publish(
                    message, identity=identity, enqueued_at=enqueued_at
                )
                # AFTER the publish: a line claiming a run was scheduled when the publish then
                # failed would send an operator hunting a run that never existed.
                log_scheduled(
                    logger, topic=topic, traceparent=run_traceparent, job_name=job_name(topic)
                )
            except BaseException as exc:
                # WHY BaseException and not Exception: a task cancelled mid-publish (a client
                # disconnect, an upstream timeout) raises `CancelledError`, which since 3.8 is
                # NOT an Exception — the release below was skipped and the reservation leaked
                # forever: the caller's in-flight dict accumulated dead topics until every
                # later schedule was refused for runs that never queued. Cleanup runs on the
                # cancellation path too; the bare `raise` still propagates the cancellation.
                # (BaseException also covers KeyboardInterrupt/SystemExit reaching this await —
                # releasing there is harmless, and they still propagate.)
                # WHY the reservation TOKEN and not the (caller, topic) pair: a caller can
                # re-schedule a topic that is STILL LIVE (a client retry outside the broker's
                # dedupe window) — the retry mints its own reservation — and when THAT retry
                # fails, releasing "whatever the caller holds for the topic" would erase the
                # FIRST, still-running admission too, under-counting the caller from then on.
                # The release removes exactly the reservation this attempt minted.
                await self._settle_failed_publish(topic, caller, reservation, exc, deadline_s)
                if isinstance(exc, BROKER_UNAVAILABLE_ERRORS):
                    # AFTER the release or the hold, so the translation can never skip it (a
                    # leaked reservation refuses the caller's next run for a run never queued).
                    raise RunQueueUnavailable("the run could not be durably queued") from exc
                raise
            # A bound stop landed during the publish: the worker skips the message, so the slot
            # would wait on a run that never executes.
            await self._release_if_stopped(topic, caller, reservation)
            record = self._scheduled_at[topic] = self._record(deadline_at, queue_seq)
            if stopped is not None and admission is not None:
                start = _UnreadStop(admission, caller, reservation, record)
                await self._unless_stopped(topic, start, partial(stopped, admission))
            return job_name(topic)

    async def _reserve(
        self, identity: Mapping[str, str] | None, topic: str, caller: str
    ) -> datetime:
        """Reserve the caller's capacity for one start of ``topic``, and answer the reservation."""
        try:
            reservation = await self._admit_or_raise(identity, topic)
        except BROKER_UNAVAILABLE_ERRORS as exc:
            # WHY translated here and not at the REST edge: the route must not learn the broker's
            # exception hierarchy. Nothing was reserved yet: `_admit_or_raise` reserves only
            # after its last broker read, so there is nothing to release.
            raise RunQueueUnavailable("the run queue could not be read at admission") from exc
        # WHY no publish: a bound stop already tombstoned the run (before this call or during
        # admission), and the reservation is newer than the tombstone, so nothing else would
        # ever release it.
        await self._release_if_stopped(topic, caller, reservation)
        return reservation

    async def _commit(
        self, admit: PreparedAdmit, identity: Mapping[str, str] | None, topic: str, caller: str
    ) -> tuple[datetime, UUID]:
        """Run a prepared start's admission, whose ``reserve`` is this start's capacity check, and
        answer the reservation and the admission id.

        INVARIANT (order): the admission decides its refusals before it reserves, so a full or
        unreadable queue never masks a refusal, and a refusal reserves nothing.
        INVARIANT: nothing is published yet, so an admission that raises frees the reservation,
        whatever it committed: an admission that may stand is Runs' to settle, never a held slot.
        """
        reservation: datetime | None = None

        async def reserve() -> None:
            nonlocal reservation
            reservation = await self._reserve(identity, topic, caller)

        try:
            admission = await admit(reserve)
            if reservation is None:
                raise RuntimeError("a prepared admission committed without its reservation")
        except BaseException:
            if reservation is not None:
                await self._release_reservation(topic, caller, reservation)
            raise
        # A bound stop landed during the commit: it won after the admission, and the worker would
        # skip the run, so none is queued.
        await self._release_if_stopped(topic, caller, reservation)
        return reservation, admission

    async def _release_if_stopped(self, topic: str, caller: str, reservation: datetime) -> None:
        """Free this start's reservation and refuse it when a bound stop tombstoned ``topic``."""
        if topic in self._stopped_before_schedule:
            await self._release_reservation(topic, caller, reservation)
            raise StoppedBeforeSchedule(topic)

    async def _unless_stopped(
        self, topic: str, start: _UnreadStop, stopped: Callable[[], Awaitable[bool]]
    ) -> None:
        """Drop the record of a prepared start whose admission a stop decided during its publish,
        free its reservation and refuse it (Unit 6, C14).

        INVARIANT: no record outlives a stop that committed before this read, whichever App
        committed it: the record is kept first and read back after, so a stop that commits later
        finds a run this App accepted, and a cancelled read leaves the record as it was.
        INVARIANT: an unknown decision frees nothing, as an unknown publish frees nothing, until
        the start's own GET confirms the stop (`settle_prepared_stop`).
        """
        try:
            decided = await stopped()
        except Exception as exc:
            # INVARIANT: the type only; a driver's text is not this log's to keep.
            logger.warning(
                "prepared stop not read after the publish topic=%s (%s)", topic, type(exc).__name__
            )
            self._unread_stops[topic] = start
            return
        if not decided:
            return
        await self._forget_stopped(topic, start)
        raise StoppedBeforeSchedule(topic)

    async def settle_prepared_stop(self, topic: str, admission_id: UUID) -> None:
        """`IdentityAwareJobRunner.settle_prepared_stop`: what the start's own read would have
        freed, for the start of ``admission_id`` that kept its record when that read failed."""
        start = self._unread_stops.get(topic)
        if start is None or start.admission_id != admission_id:
            return
        del self._unread_stops[topic]
        await self._forget_stopped(topic, start)

    async def _forget_stopped(self, topic: str, start: _UnreadStop) -> None:
        # WHY by identity: a later start of the topic keeps its own record.
        if self._scheduled_at.get(topic) is start.record:
            del self._scheduled_at[topic]
        await self._release_reservation(topic, start.caller, start.reservation)

    async def _settle_failed_publish(
        self, topic: str, caller: str, reservation: datetime, exc: BaseException, deadline_s: int
    ) -> None:
        """Hold this attempt's reservation if the run may be queued, else release it (spec D1-D4).

        INVARIANT: UNKNOWN NEVER FREES A SLOT, as in `_release_finished_for`. The hold path is
        synchronous, so a cancellation cannot interrupt it. Only this attempt's reservation is
        settled: a retry's definite failure leaves earlier holds standing.
        """
        if isinstance(exc, _UNKNOWN_PUBLISH_OUTCOMES):
            until = self._clock() + timedelta(seconds=2 * deadline_s + _HELD_SLOT_SLACK_S)
            self._held.append(_Hold(caller, topic, reservation, until))
            lease_end = reservation + timedelta(seconds=self._reservation_lease_s)
            logger.warning(
                "run queue publish outcome unknown topic=%s (%s): the caller's slot stays held "
                "until the run's end is observed, or %s at the latest",
                topic,
                type(exc).__name__,
                min(until, lease_end).isoformat(),
            )
            return
        await self._release_reservation(topic, caller, reservation)

    def _cap_count(self, caller: str, topic: str) -> int:
        """What `caller`'s in-flight cap counts for a start of `topic` (spec D3).

        Each live attempt counts one; held attempts beside it add nothing. A topic whose
        attempts are all held counts once, since together they are at most one run. The topic
        being started counts its live attempts only, so its own holds never refuse its retry.
        A hold counts only while its reservation is present.
        """
        held = Counter(
            hold.topic for hold in self._present([h for h in self._held if h.caller == caller])
        )
        count = 0
        for in_flight_topic, tokens in self._in_flight_by_caller.get(caller, {}).items():
            live = len(tokens) - held[in_flight_topic]
            if live > 0:
                count += live
            elif in_flight_topic != topic:
                count += 1
        return count

    @contextlib.contextmanager
    def _in_schedule(self, topic: str) -> Iterator[None]:
        """Count a `schedule()` of `topic` while it runs, so `_prune` keeps the topic's stop
        marker until every schedule that may still read it has finished."""
        self._scheduling[topic] += 1
        try:
            yield
        finally:
            self._scheduling[topic] -= 1
            if not self._scheduling[topic]:
                del self._scheduling[topic]

    async def stop(self, topic: str) -> None:
        await self._stop(topic, bound=False)

    async def stop_landed(self, topic: str) -> bool:
        """Whether the topic's stream ends in a terminal frame.

        WHY (#1759 review): a worker that took the stop over the control subject may die
        before it publishes its stopped frame, and another worker would then run the message's
        redelivery. Until a terminal frame is on the stream the stop stays owed: the next one
        reaches whichever worker holds the topic, or, with none answering, writes the
        tombstone every copy is acked away by. An unreadable tail is no answer.
        """
        frame = await self._read_tail(topic)
        if frame is _UNREADABLE_TAIL:
            raise QueueReadError(f"stream tail unreadable for {topic}: run state unknown")
        return isinstance(frame, TerminatedEvent)

    async def stop_bound(self, topic: str) -> None:
        """As `stop`, but a topic with no frame is tombstoned even when this process has no
        record of scheduling it (E5 P1 spec D12).

        WHY: `_scheduled_at` is per process. A cancel can land before the publish, and an App
        restart forgets every queued run, so plain `stop` would answer for a run that then
        executes. The tombstone written first makes the worker's claim-time gate skip it
        whenever the message lands; a message that never lands leaves one terminal frame.
        """
        await self._stop(topic, bound=True)

    async def append_prepared_terminal(
        self, topic: str, status: TerminalStatus, error: ErrorInfo | None
    ) -> AppendOutcome:
        """`IdentityAwareJobRunner.append_prepared_terminal`: the frame's source is the run's root
        node, as the worker's terminal frames of a started run are, so an attached client reads it
        as the run's outcome.

        WHY the root and not the transport source: a client ends a run only on a terminal from
        the source its root `started` frame bound (OME-1607), and one from ``/trace/<topic>`` once
        that root is seen leaves it waiting for ever.

        Raises:
            PreparedStartUnsupported: the publisher cannot append conditionally.
        """
        if not isinstance(self._publisher, _Appender):
            raise PreparedStartUnsupported(topic)
        event = TerminatedEvent(
            id=uuid.uuid4().hex,
            source=source_for(topic, RUN_ROOT_NODE),
            subject=topic,
            time=self._clock(),
            data=TerminatedData(status=status, error=error),
        )
        observe = self._observe_prepared
        if observe is None:
            return await self._publisher.append_next(topic, event)
        # WHY a report and not a second read: the append's own tail read is what it judged by,
        # and the report changes nothing the append answers.
        return await self._publisher.append_next(
            topic, event, on_terminal=lambda found: observe(status, found.data.status)
        )

    def observe_prepared_terminals(
        self, observe: Callable[[TerminalStatus, TerminalStatus], None]
    ) -> None:
        """`IdentityAwareJobRunner.observe_prepared_terminals`."""
        self._observe_prepared = observe

    async def stop_prepared(self, topic: str) -> None:
        """`IdentityAwareJobRunner.stop_prepared`: the control ask alone.

        WHY none of `_stop`'s steps: a prepared GET's terminal is its committed decision, written
        by its stop, so no tail decides here, no tombstone is written and no schedule is marked
        stopped. A reply, a timeout and no responders all mean the ask was sent.
        """
        await self._request_control(topic)

    async def _stop(self, topic: str, *, bound: bool) -> None:
        """Stop the run: reach a running one over the control subject, else tombstone a
        queued one. Idempotent — unknown and already-terminal topics are no-ops.

        WHY the tombstone comes BEFORE the final control re-ask, not after the first
        ask: nothing orders `stop()` against a worker's claim — the worker can claim the
        queued message in the window between the first ask's timeout and a tombstone
        written afterwards, and its claim-time gate reads the stream exactly once,
        before spawning. Writing the marker FIRST closes that window by construction:
        a claim that lands after it sees the frame at its gate and never executes. The
        re-ask then reaches a worker that claimed BEFORE the marker (it registers the
        topic before spawning, so it answers): the cancel is enacted, and the worker's
        own terminal publish is suppressed by `_publish_if_needed`'s stream re-read —
        the tombstone stays the run's single terminal frame on every interleave. The
        residual race needs a worker stalled longer than `control_timeout_s` between
        fetch and registration — pathological, and its claim-time gate still catches
        the tombstone once it proceeds. A subject that already ends in a terminal frame,
        or that holds no frame at all (never attached, never scheduled), is untouched.

        WHY the tail is RE-READ between the ask and the tombstone (review follow-up):
        the first read is one control-timeout old by then, and nothing orders `stop()`
        against the run itself — a fast run can claim, execute, and publish
        `Terminated(succeeded)` entirely inside the ask's window. Writing the tombstone
        after that appended `stopped` AFTER the real outcome, and `status()` — a
        last-frame read on an append-only stream — reported a succeeded run as stopped,
        forever. The re-read sees the success frame and returns; the residual window
        (success landing between the re-read and the publish) is two broker round trips
        wide, and the confirmation ask below still reaches a live worker, whose own
        publish is suppressed by `_publish_if_needed`'s re-read.

        WHY an unreadable tail RAISES and does not no-op (review follow-ups P2-10 then
        V-2/V-3): an unreadable tail is UNKNOWN — neither terminal nor missing — so
        answering either way would stop a run that might be running or fail to stop one
        that needs stopping. The first P2-10 fix made this a SILENT no-op, which the
        reaper read as a successful reap (deadline popped, `reaped_total` incremented,
        "orphan run reaped" logged) for a run it never touched — the original bug with
        telemetry asserting the opposite — and which let `DELETE /` fall through to
        deleting the stream of a possibly-live run. The typed raise keeps "no state
        change" while making the unknown HONEST: the REST edge answers 503 (retryable),
        and the reaper's existing guard re-arms the deadline, so a retried stop once the
        broker is readable reaches the truth.
        """
        frame = await self._read_tail(topic)
        if frame is _UNREADABLE_TAIL:
            raise QueueReadError(f"stream tail unreadable for {topic}: run state unknown")
        if isinstance(frame, TerminatedEvent):
            return
        if await self._request_control(topic):
            return
        # The ask's window is where a run can finish — and where the tail can become
        # unreadable. Either way the marker is not written: a run that finished during the
        # ask keeps its real outcome, and an unknown tail is never trusted with a state
        # change.
        if await self._tombstone_queued_run(topic, bound=bound):
            # The confirmation pass: a worker that claimed between the first ask and the
            # tombstone answers THIS ask (registration precedes spawn), enacts the cancel,
            # and skips its own terminal frame — the tombstone is the one frame either way.
            await self._request_control(topic)

    async def _tombstone_queued_run(self, topic: str, *, bound: bool) -> bool:
        """Write the queued-cancel marker unless the run finished (or vanished, or went
        unreadable) in the ask window; True when a marker was written.

        The re-read is the overwrite guard: the first read is one control-timeout old by
        now, and a run that completed during the ask must keep its real outcome.
        """
        frame = await self._read_tail(topic)
        if frame is _UNREADABLE_TAIL:
            # WHY raise and not return: unknown is not "already ended". Returning would let the
            # caller delete the stream and clear a Run's owed stop with no tombstone written.
            raise QueueReadError(f"stream tail unreadable for {topic}: run state unknown")
        if isinstance(frame, TerminatedEvent):
            return False
        if frame is None and not bound and topic not in self._scheduled_at:
            # Never scheduled by this App: nothing is queued, so there is nothing to cancel.
            # (The former layout asked the broker whether the per-run stream existed; in a
            # shared stream an empty subject says nothing about the queue.)
            return False
        if frame is None and bound:
            # BEFORE the tombstone's await: a schedule finishing its publish meanwhile must see
            # the stop, or it would report as scheduled a run the worker will skip.
            self._stopped_before_schedule[topic] = self._clock()
        await self._publish_tombstone(topic)
        return True

    async def _read_tail(self, topic: str) -> TerminatedEvent | None | object:
        """The run's stream tail, or the `_UNREADABLE_TAIL` sentinel when the broker
        cannot be read.

        WHY a sentinel and not a raise (review follow-up P2-10): `JetStreamPublisher.
        last_frame` translates a transport-level read failure to `QueueReadError` so the
        caller can distinguish "no frame" from "could not read" — the two have opposite
        meanings for every terminal-frame decision. Every App-side caller (stop, status,
        the reaper through them) treats the sentinel as UNKNOWN and takes no action.
        """
        try:
            return await self._publisher.last_frame(topic)
        except QueueReadError:
            logger.warning("stream tail unreadable for %s; treating as unknown", topic)
            return _UNREADABLE_TAIL

    async def exists(self, topic: str) -> bool:
        """Whether a run is live: scheduled (queued) or running.

        A terminal run does not exist — the reaper's contract, which is what keeps an
        audience-loss stop from landing a second terminal frame on a finished run.
        """
        return await self.status(topic) in ("scheduled", "running")

    async def status(self, topic: str) -> JobStatus:
        """The run's status, derived from its event stream plus capability validity.

        | Evidence on the run's event stream | Status |
        | terminal frame present | its outcome |
        | StartedEvent, no terminal frame | running |
        | neither, capability unexpired | scheduled |
        | neither, capability expired | not_found |

        Any non-terminal frame counts as running evidence: the runner publishes
        `StartedEvent` first, so a log/span/cost frame means the run started, whatever it
        is doing now.

        WHY an unreadable tail RAISES (review follow-ups P2-10 then V-2/V-3): the first
        fix answered ``running`` — assumed alive — reasoning only about the reaper. But
        ``exists()`` is this same status, and ``POST /`` used it to answer 409 "a run
        already exists" for a BRAND-NEW topic on a transient blip: a definitive false
        claim clients do not retry. Unknown is not a state, for any consumer. The typed
        raise lets each caller answer honestly — the REST edge 503s (retryable, no state
        change), and the reaper's guard re-arms for the next sweep.
        """
        frame = await self._read_tail(topic)
        if isinstance(frame, TerminatedEvent):
            # The run is over — release the caller's in-flight slot so the cap reflects what
            # is actually running, not what once was. Guarded against a stale observation of a
            # PRIOR run of a re-scheduled topic (see `_forget_in_flight`).
            self._forget_in_flight(topic, frame)
            return frame.data.status
        if frame is _UNREADABLE_TAIL:
            raise QueueReadError(f"stream tail unreadable for {topic}: run state unknown")
        if frame is not None:
            return "running"
        return "scheduled" if self._capability_valid(topic) else "not_found"

    async def last_frame(self, topic: str) -> OutboundFrame | None:
        """The topic's newest frame on the events stream (E5 P2 spec R7). An unreadable tail
        raises `QueueReadError`, as for the worker's own reads."""
        return await self._publisher.last_frame(topic)

    async def queue_depth(self) -> int:
        """How many runs wait for a worker (unclaimed): a read that bypasses this runner's own
        refresh window (the queue's own ~`state_cache_ttl_s` cache still applies).

        Distinct from `queue_snapshot`, which returns the cached pair `/metrics` scrapes.
        No caller in the App reads this today — the queue-position notice that motivated it
        was removed — but it stays as the adapter's honest answer to the question, and as
        the uncached counterpart the admission path's cached snapshot is measured against.
        """
        return await self._queue.depth()

    def accepted_ages(self) -> dict[str, float]:
        """Seconds since this replica durably accepted each run it still remembers.

        FEATURE: warn the client about an unclaimed queued run (under OME-1086) — the
        unclaimed-run warner's input. It is the schedule-time record the capability-validity
        boundary already keeps (`_scheduled_at`), read on the same clock, so "when was it
        accepted" has ONE answer in this process. A run appears only after its publish was
        acknowledged, and leaves when `_prune` drops it once its record is no longer valid.

        It says nothing about whether the run STARTED — that is `status()`'s stream read,
        which the warner makes only for the runs this snapshot shows past its grace. A copy,
        so the caller cannot mutate the runner's record.
        """
        now = self._clock()
        return {
            topic: (now - record.accepted_at).total_seconds()
            for topic, record in self._scheduled_at.items()
        }

    def accepted_sequences(self) -> dict[str, int]:
        """The queue stream sequence of each accepted run this replica still remembers.

        FEATURE: lost-run check (OME-2058 spec D1). Kept beside the accept time and pruned
        with it. A run whose publish outcome was unknown has no sequence and is absent. A copy.
        """
        return {
            topic: record.queue_seq
            for topic, record in self._scheduled_at.items()
            if record.queue_seq is not None
        }

    @property
    def publisher(self) -> _Publisher:
        """The stream publisher, exposed for the App's events metrics."""
        return self._publisher

    @property
    def caller_inflight_cap(self) -> int:
        """The per-caller in-flight cap this runner enforces — the ``rest.limits.CallerLimits``
        port, read by ``GET /v1/limits`` (OME-1314)."""
        return self._caller_inflight_cap

    def queue_snapshot(self) -> tuple[int | None, float | None]:
        """The last cached (unclaimed depth, oldest-unclaimed age) — the /metrics collector's
        input. Running runs are in neither value.

        Sync and lock-free: the values are written under `_admission_lock` by
        `_refresh_if_stale`, and a scrape reading a half-updated pair is harmless (both are
        gauges). `None` depth means no reading has happened yet; `None` age means the queue
        was empty at the last reading.
        """
        return self._depth_snapshot, self._oldest_age

    async def unclaimed_now(self) -> int:
        """The unclaimed-run count read from the queue NOW, not the admission cache.

        FEATURE: queue visibility in the logs (OME-1924). WHY not `queue_snapshot()`: admission
        refreshes `_depth_snapshot` before it publishes and counts its own runs only in
        `_reserved`, so the cached depth can read 0 for the very run the unclaimed notice warns
        about (HupBaHa, #1840). Running runs are not counted, as in `queue_snapshot`.
        INVARIANT: read-only. It touches no admission state (`_depth_snapshot`, reservations,
        `_admission_lock`).
        """
        return await self._queue.depth()

    @property
    def reads_buckets(self) -> bool:
        """True when the injected queue can read every bucket consumer (`RunQueue` always can).

        The composition root checks it ONCE at install time, so a runner over a queue without the
        capability gets no sampler and `bucket_readings` never raises in a running App.
        """
        return isinstance(self._queue, _BucketReader)

    async def bucket_readings(self) -> list[BucketReading | None]:
        """Every bucket consumer's reading, straight from the queue: the runner-demand sampler's
        input (runner-pool autoscaling, spec D1). This makes `QueueJobRunner` structurally a
        `runner_demand.DemandSource`.

        INVARIANT: read-only. It touches no admission state (`_depth_snapshot`, reservations,
        `_admission_lock`), and the queue never binds or creates a consumer to answer it.

        Raises `TypeError` when the injected queue cannot read buckets. `create_app` checks
        `reads_buckets` first and installs no sampler then, so this is a guard for direct
        callers only.
        """
        queue = self._queue
        if not isinstance(queue, _BucketReader):
            raise TypeError(f"{type(queue).__name__} cannot read per-bucket consumer state")
        return await queue.bucket_readings()

    # --- the lost-run sweep's reads and its one write (OME-2058 spec D2, Q1) ---------------

    @property
    def reads_lost_runs(self) -> bool:
        """True when the injected queue can answer the lost-run sweep (`RunQueue` always can).
        The composition root checks it once, like `reads_buckets`."""
        return isinstance(self._queue, _BucketReader) and isinstance(self._queue, _MessageReader)

    def _message_reader(self) -> _MessageReader:
        queue = self._queue
        if not isinstance(queue, _MessageReader):
            raise TypeError(f"{type(queue).__name__} cannot read queue messages")
        return queue

    async def message_subject(self, seq: int) -> str | None:
        """The bucket subject of the queue message at `seq`, None when it is gone. A transport
        failure raises `QueueReadError`."""
        return await self._message_reader().message_subject(seq)

    async def bucket_reading(self, subject: str) -> BucketReading | None:
        """One bucket consumer's reading, None when no consumer is bound yet. Read only."""
        return await self._message_reader().bucket_reading(subject)

    async def owned_by_worker(self, topic: str) -> bool:
        """Whether a worker holds the run right now: claimed, starting or executing.

        Asks the cross-pod ownership subject (`url4.runown.<topic>`, OME-1089), whose handler
        has NO side effects, never `url4.runctl` (whose handler SIGTERMs the child). A worker
        answers for a run it is still STARTING, before its child has published any frame.

        WHY the sweep asks (the race it closes): a worker whose start outlasts `ack_wait` gets
        its message redelivered, and the other pod acks that copy away as a duplicate. The
        message is then gone while the first worker is still starting the run with no frame
        on the stream. Silence (a timeout, or no responders at all) means no worker holds it.
        Any other failure is unknown and raises `QueueReadError`.

        INVARIANT (PR #2302 review): a timeout means "not held" ONLY on a connection that was up
        before and after the request. nats-py buffers a request made while the App's own control
        connection reconnects and then raises `TimeoutError`: that is the App's blip, UNKNOWN.
        So is a timeout after the connection dropped and came BACK while the request was in
        flight (review 2): the worker's reply may have been lost, so `interruptions` changing
        across the request is unknown too. "No responders" across an interruption is the same
        case (review 3): after a reconnect it can arrive before a worker has re-subscribed.
        """
        if self._control_disconnected():
            raise QueueReadError(f"ownership probe for {topic} not sent: control client is down")
        before = self._control_interruptions()
        try:
            await self._control.request(
                ownership_subject_for(topic), b"", timeout=self._control_timeout_s
            )
        except (NoRespondersError, TimeoutError) as exc:
            # "No responders" after a reconnect can arrive before any worker has re-subscribed
            # (review 3), so it is as unknown as a timeout across an interruption.
            if self._control_disconnected() or self._control_interruptions() != before:
                raise QueueReadError(
                    f"ownership probe for {topic} got no answer while the control client was down"
                ) from exc
            return False
        except (nats.errors.Error, OSError) as exc:
            raise QueueReadError(f"ownership probe for {topic} failed: {exc!r}") from exc
        return True

    def _control_disconnected(self) -> bool:
        """The control client's `is_disconnected`; a client that does not report it (a test
        fake) reads as connected."""
        return getattr(self._control, "is_disconnected", False) is True

    def _control_interruptions(self) -> int:
        """The control client's `interruptions`; a client that does not count them (a test
        fake) reads as never interrupted."""
        count = getattr(self._control, "interruptions", 0)
        return count if isinstance(count, int) else 0

    async def has_any_frame(self, topic: str) -> bool:
        """Whether the run's event stream holds ANY frame, decodable by this build or not.

        WHY not `last_frame(...) is not None` (PR #2302 review): `last_frame` reads a frame this
        build cannot decode (a newer worker's) as None, and a finished run would then read as
        frameless. A publisher without the raw read (an in-memory one) answers by `last_frame`.
        A transport failure raises `QueueReadError`.
        """
        raw = getattr(self._publisher, "has_any_frame", None)
        if raw is not None:
            return bool(await raw(topic))
        return await self._publisher.last_frame(topic) is not None

    async def fail_lost_run(self, topic: str) -> bool:
        """Publish `Terminated(failed, queue_lost)` for a run the sweep found lost, unless the
        run's stream already holds ANY frame; True when the failure landed.

        INVARIANT: the tail is read again HERE (raw, see `has_any_frame`), after every queue
        read, and any frame stands —
        a StartedEvent included, not only a terminal frame (stricter than the advisor's rule):
        a run that started is never failed by this check. A worker publishes its frames
        before it acks the queue message, so a run that finished while the sweep read the
        broker is found here. An unreadable tail raises `QueueReadError`: nothing is gambled.
        """
        if await self.has_any_frame(topic):
            return False
        if self._prepared_failure is not None:
            decided = await self._prepared_failure(topic, QUEUE_LOST, QUEUE_LOST_MESSAGE)
            if decided is not None:
                # INVARIANT (Unit 6, C14): a prepared root GET's failure is Runs' to decide; the
                # kind that stands is on the stream, so nothing of this writer's own follows.
                return decided
        # INVARIANT (PR #2302 review): the write itself is conditional on an EMPTY subject
        # (`first_only`), so a frame that lands between the read above and the write makes the
        # broker refuse it: False, a frame stands.
        return await publish_named_failure(
            self._publisher,
            topic,
            code=QUEUE_LOST,
            message=QUEUE_LOST_MESSAGE,
            clock=self._clock,
            outcomes=self._outcomes,
            first_only=True,
        )

    def use_prepared_failure(self, decide: PreparedFailure) -> None:
        """Have `fail_lost_run` ask ``decide`` before it writes (Unit 6, C14)."""
        self._prepared_failure = decide

    async def aclose(self) -> None:
        """Close the control connection. The queue and publisher own their own connections
        and are closed by their own owners; this runner created only the control client."""
        close = getattr(self._control, "close", None)
        if close is not None:
            await close()

    # --- the two cancel paths --------------------------------------------------------------

    async def _request_control(self, topic: str) -> bool:
        """Ask `url4.runctl.<topic>` whether a worker owns the run; True when one replied.

        A reply means the owner is SIGTERMing its child right now — the run's
        `Terminated(stopped)` is on its way from the worker, so the caller must not also
        write a tombstone. A timeout (or a broker that never delivers) reads as "not
        running here".
        """
        try:
            await self._control.request(
                control_subject_for(topic), b"", timeout=self._control_timeout_s
            )
            return True
        except (TimeoutError, NoRespondersError):
            # A timeout is "nobody replied in time". `NoRespondersError` is the SAME
            # answer delivered faster: the broker itself reports that NOTHING is
            # subscribed to `url4.runctl.*` — a pool scaled to zero, mid-rollout, or a
            # worker that is down. nats-py raises it whenever the server advertises
            # headers (`no_responders`), and it is NOT a `TimeoutError` subclass, so
            # leaving it uncaught 500s `DELETE /` instead of tombstoning the queued run.
            return False

    async def _publish_tombstone(self, topic: str) -> None:
        """Write `Terminated(stopped)` to the run's stream — the queued-cancel path.

        The worker later claims the run's message, sees this frame, acks, and never
        executes. The frame is a root frame (``source`` is the run's own), so a client
        attached to the run sees it as the run's outcome, exactly like the worker's own
        terminal frames.
        """
        await self._publisher.ensure_stream(topic)
        landed = await publish_landed(
            self._publisher,
            topic,
            TerminatedEvent(
                id=uuid.uuid4().hex,
                source=source_for(topic),
                subject=topic,
                time=self._clock(),
                data=TerminatedData(
                    status="stopped",
                    error=ErrorInfo(
                        code=CANCELLED,
                        message="the run was cancelled before it started",
                    ),
                ),
            ),
        )
        await self._publisher.flush()
        # INVARIANT (spec R3): the outcome follows the frame only when this frame is the run's.
        if landed:
            await publish_outcome(self._outcomes, topic, CandidateOutcome("stopped", CANCELLED))

    # --- depth-based admission (OME-1091) ---------------------------------------------------

    async def _admit_or_raise(self, identity: Mapping[str, str] | None, topic: str) -> datetime:
        """Admission gate: refresh the depth snapshot, refuse if the queue is at the ceiling
        or the caller is at its in-flight cap, else reserve.

        Returns the reservation TOKEN (the admission moment) — `schedule`'s failure path
        releases by that token, never by position, so a failed retry of a live topic
        cannot erase the first admission's accounting.

        Raises:
            JobRunnerAtCapacity: the queue is at its depth ceiling, or the caller has too
                many runs in flight. The exception carries the drain estimate so the REST edge
                can derive `Retry-After`.
        """
        caller = caller_key(identity)
        async with self._admission_lock:
            self._prune()
            await self._refresh_if_stale()
            if (
                self._depth_snapshot is not None
                and self._depth_snapshot + self._reserved >= self._depth_ceiling
            ):
                raise JobRunnerAtCapacity(
                    self._depth_snapshot + self._reserved,
                    self._depth_ceiling,
                    retry_after_s=self._drain_estimate_s(),
                )
            count = self._cap_count(caller, topic)
            if count >= self._caller_inflight_cap:
                # FEATURE (OME-1108): a caller at its cap may be held there by runs that have
                # already finished. Nothing else releases them — `status()` is the only
                # observer and it is reached only from the 409 pre-check and the orphan
                # reaper, never from the WebSocket path the SDK actually uses — so before
                # refusing, find out whether these runs are still running. Live deployment
                # refused 7 of 8 candidates against an EMPTY queue and an idle pool this way.
                await self._release_finished_for(caller)
                count = self._cap_count(caller, topic)
            if count >= self._caller_inflight_cap:
                # WHY not the drain estimate (review follow-up P2-11): the cap branch is
                # reached precisely when the queue is NOT at its ceiling, so the drain
                # formula underflows to its floor — a caller behind a long evaluation was
                # told to retry every second. This caller's own runs are what hold the
                # slot; the estimate comes from them.
                raise JobRunnerAtCapacity(
                    count,
                    self._caller_inflight_cap,
                    retry_after_s=self._caller_retry_after_s(caller),
                )
            token = self._clock()
            self._reserved += 1
            self._in_flight_by_caller.setdefault(caller, {}).setdefault(topic, []).append(token)
            self._caller_of_topic[topic] = caller
            return token

    async def _release_finished_for(self, caller: str) -> None:
        """Release the reservations of `caller`'s runs that have already finished.

        The runner's own observation of a finish, from the one piece of positive evidence a
        finished run leaves:

        | Evidence on the run's subject | Meaning | Slot |
        | a terminal frame | the run ended | RELEASE |
        | no frame, or a non-terminal one | queued, or running | hold, past the lease too |
        | the tail unreadable | UNKNOWN | hold until the lease |

        WHY the terminal frame is enough (uniform executor, PRD 01): the reclaim keeps it.
        `run_and_reclaim` purges a finished run's subject with `keep=1`, so its terminal frame
        stays until `max_age` (24 h) — far past the reservation lease (1 h). The former layout
        deleted the whole per-run stream, took the terminal frame with it, and needed "the
        stream is gone" as a second kind of evidence (OME-1108). In a shared stream an empty
        subject is ALSO the state of a queued run, so absence can no longer mean "finished".

        INVARIANT (unchanged): UNKNOWN NEVER FREES A SLOT before the lease. `_UNREADABLE_TAIL`
        releases nothing here until the reservation is older than `reservation_lease_s`.

        WHY the lease of a queued run is applied here and not in `_expire_leases` (OME-1880,
        #1744 review): only a read can tell a queued or running run from a tail the broker
        cannot serve. A run waits in the queue behind its bucket's `max_ack_pending` and then
        runs up to its deadline (16 h, or a detached Run's deadline, OME-2085), so a lease
        counted from admission freed the slot of a
        live run after one hour, and the caller could then admit past its cap, hour after hour.
        A readable tail without a terminal frame now keeps the slot; the capability lifetime
        (`_prune`) still bounds it.

        SCOPED to one caller deliberately: this runs on the admission path, so it must cost no
        more than the decision it informs. A caller below its cap does no reads at all; a caller
        at its cap reads only its own topics, bounded by the cap.
        """
        cutoff = self._clock() - timedelta(seconds=self._reservation_lease_s)
        for topic in sorted(self._in_flight_by_caller.get(caller, {})):
            frame = await self._read_tail(topic)
            if isinstance(frame, TerminatedEvent):
                self._forget_in_flight(topic, frame)
            elif frame is not _UNREADABLE_TAIL:
                continue  # readable, not ended: the run is queued or running
            # Unreadable, or a terminal frame older than the attempt (a re-start that the
            # broker deduplicated into a run that had already ended): the lease is the bound.
            for token in self._queued_tokens(caller, topic):
                if token <= cutoff:
                    self._drop_token(topic, caller, token)

    def _queued_tokens(self, caller: str, topic: str) -> list[datetime]:
        """The reservations of `caller`'s attempts at `topic` that the queue durably accepted:
        the topic has a `scheduled` record and the token is not a hold's (spec D2 of the
        unknown-publish fix). `_expire_leases` leaves these to `_release_finished_for`, which can
        read whether their run is still queued or running."""
        if topic not in self._scheduled_at:
            return []
        tokens = Counter(self._in_flight_by_caller.get(caller, {}).get(topic, ()))
        tokens.subtract(
            hold.token
            for hold in self._present(self._held)
            if hold.caller == caller and hold.topic == topic
        )
        return sorted(tokens.elements())

    def _compact(self, topic: str) -> None:
        """Drop `topic` from the reverse map once no caller holds it, and drop callers left with
        no in-flight topics — the bookkeeping every per-topic release path shares, so the maps
        stay bounded by callers with live runs."""
        if not any(topic in topics for topics in self._in_flight_by_caller.values()):
            self._caller_of_topic.pop(topic, None)
        for caller in [c for c, topics in self._in_flight_by_caller.items() if not topics]:
            del self._in_flight_by_caller[caller]

    def _expire_leases(self) -> None:
        """Drop reservations older than `reservation_lease_s` that observation cannot speak
        for — the backstop for what `_release_finished_for` cannot reach.

        WHY a second mechanism at all: observation needs a readable stream tail, and it cannot
        tell an attempt whose publish outcome is unknown (spec D4 of that fix) from a queued
        run, since both leave an empty subject. A broker that stays unreadable would otherwise
        leave the slot held until the capability expires, which is 16.3 hours — long enough to
        lock a caller out for a working day over a transient fault.

        A reservation the queue durably accepted (`_queued_tokens`) is NOT dropped here
        (OME-1880): its run can wait and run for many hours, and only a read can tell it from
        an unreadable tail. `_release_finished_for` applies the lease to it after that read.
        """
        cutoff = self._clock() - timedelta(seconds=self._reservation_lease_s)
        for caller, by_caller in self._in_flight_by_caller.items():
            for topic in list(by_caller):
                kept = self._within_lease(caller, topic, cutoff)
                if kept:
                    by_caller[topic] = kept
                else:
                    del by_caller[topic]
        held = {topic for topics in self._in_flight_by_caller.values() for topic in topics}
        for topic in [t for t in list(self._caller_of_topic) if t not in held]:
            self._caller_of_topic.pop(topic, None)
        for caller in [c for c, topics in self._in_flight_by_caller.items() if not topics]:
            del self._in_flight_by_caller[caller]

    def _within_lease(self, caller: str, topic: str, cutoff: datetime) -> list[datetime]:
        """`caller`'s reservations at `topic` that `_expire_leases` keeps, in order: those
        admitted after `cutoff`, and the durably queued ones whatever their age."""
        queued = Counter(self._queued_tokens(caller, topic))
        kept = []
        for token in self._in_flight_by_caller[caller][topic]:
            if token > cutoff:
                kept.append(token)
            elif queued[token] > 0:
                queued[token] -= 1
                kept.append(token)
        return kept

    async def _release_reservation(self, topic: str, caller: str, token: datetime) -> None:
        """Release the ONE reservation `token` identifies, for a run that was not durably
        accepted (a publish failure that proves nothing was stored, or a stop before the run
        was queued).

        WHY a token and not the (caller, topic) pair (review follow-up): a caller can
        re-schedule a STILL-LIVE topic — a client retry outside the broker's dedupe window,
        whose publish then fails — and the pair-held entry at that moment is the FIRST
        admission's. Releasing "whatever the caller holds for the topic" erased the live
        admission with the failed retry: the caller's in-flight count dropped by one for
        the rest of that run's lifetime, letting it exceed `caller_inflight_cap` by exactly
        that much. The token removes only the reservation this `schedule` attempt minted;
        the first admission's token survives, in order, in the same list.
        """
        async with self._admission_lock:
            # WHY the floor: `_refresh_if_stale` RESETS the counter on every refresh, and
            # the refresh can land between this run's reserve and its release (a sibling
            # `schedule()` raced it). Decrementing from the reset baseline drove the counter
            # to -1, under-counting depth FOREVER after — one extra run past the ceiling on
            # every subsequent admission check. A release below zero is the refresh having
            # already accounted for this reservation; clamp, and the counter stays honest.
            self._reserved = max(0, self._reserved - 1)
            self._drop_token(topic, caller, token)

    def _drop_token(self, topic: str, caller: str, token: datetime) -> None:
        """Remove the ONE reservation `token` identifies from the per-caller tracking."""
        by_caller = self._in_flight_by_caller.get(caller, {})
        if topic in by_caller:
            with contextlib.suppress(ValueError):
                by_caller[topic].remove(token)
            if not by_caller[topic]:
                del by_caller[topic]
        self._compact(topic)

    async def _refresh_if_stale(self) -> None:
        """Re-read the queue's unclaimed depth and oldest-unclaimed age when the cache is stale.

        The queue itself caches its consumer reading (~2s), so this is one cached refresh;
        the runner's own window is what the reservation counter covers. The depth now reflects
        everything older than the window, so the window's reservations are reset — the counter
        only covers the gap between refreshes.
        """
        now = time.monotonic()
        if (
            self._depth_cache_time is not None
            and now - self._depth_cache_time < self._state_cache_ttl_s
        ):
            return
        self._depth_snapshot = await self._queue.depth()
        self._oldest_age = await self._queue.oldest_age()
        self._depth_cache_time = now
        self._reserved = 0

    def _caller_retry_after_s(self, caller: str) -> int | None:
        """`Retry-After` for a caller refused at its in-flight cap: the age of its OLDEST
        in-flight run, floored at `CALLER_RETRY_FLOOR_S`.

        The reservation tokens ARE admission timestamps, so the oldest token is the
        caller's longest-running run — the closest to done under roughly-equal durations,
        and the only basis available without per-run duration data. `None` when the
        caller holds no reservations (the REST edge falls back to its constant).
        """
        tokens = [
            token
            for topics in self._in_flight_by_caller.get(caller, {}).values()
            for token in topics
        ]
        if not tokens:
            return None
        age_s = (self._clock() - min(tokens)).total_seconds()
        # V-10: clamped above as well as floored — see `CALLER_RETRY_MAX_S`.
        return min(CALLER_RETRY_MAX_S, max(CALLER_RETRY_FLOOR_S, math.ceil(age_s)))

    def _drain_estimate_s(self) -> int | None:
        """Seconds until the queue drains below the ceiling, from the pool's observed
        throughput — the `Retry-After` the REST edge forwards.

        The oldest message's wait implies the drain rate: in a FIFO queue at depth `d` whose
        oldest message has waited `age`, the pool drains at about `d / age` per second, so the
        queue reaches the ceiling in `(depth - ceiling) / rate` seconds. `None` when there is
        no basis (no depth, no age) — the caller falls back to the constant 1.

        INVARIANT: both inputs describe the BACKLOG — the unclaimed depth and the oldest
        UNCLAIMED run's age (docs/spec/2026-11-10-queue-depth-unclaimed.md D7). Fed the held
        count and a running run's age, the formula answered for a queue that does not exist.
        The bucket round-robin is not strict FIFO across buckets; the oldest head across them
        waited longest, so the rate reads low and the estimate errs long — the safe side.
        """
        depth = self._depth_snapshot
        age = self._oldest_age
        if depth is None or age is None or depth <= 0 or age <= 0:
            return None
        # V-10: the admission check admits on `depth + reservations` — reservations that
        # pushed the queue past the ceiling are not yet visible in `_depth_snapshot`, so
        # the raw depth underflowed the formula and the refusal answered `Retry-After: 1`
        # on a genuinely full queue. The estimate uses the same effective depth the
        # admission decision used. (Called under `_admission_lock`, so `_reserved` is
        # stable for the read.)
        depth = depth + self._reserved
        rate = depth / age
        retry = (depth - self._depth_ceiling) / rate
        return max(1, math.ceil(retry))

    def _forget_in_flight(self, topic: str, frame: TerminatedEvent | None = None) -> None:
        """Drop a topic from the per-caller in-flight tracking: the run is over (a terminal
        frame was observed), was never admitted (a publish failure), or its capability expired.

        ``frame`` guards the observed-terminal path against a stale observation: a topic
        re-scheduled after its first run finished still shows the FIRST run's terminal frame,
        and forgetting on that sighting would release the SECOND run's slot. A frame older
        than a tracked admission is that stale sighting and is ignored — checked PER CALLER
        and PER RESERVATION (one caller can hold several for a re-scheduled topic).

        WHY every caller and not `_caller_of_topic[topic]`: admission OVERWRITES that
        mapping when a re-scheduled topic is admitted under a second identity, so the
        first caller's entry would never be reached again — `_prune` routes through here
        too — and that caller permanently loses one of its in-flight slots, surfacing
        eventually as spurious 503s for a caller whose runs have all finished.
        """
        for by_caller in self._in_flight_by_caller.values():
            tokens = by_caller.get(topic)
            if not tokens:
                continue
            # Keep only reservations minted AFTER the sighting — those are live runs the
            # frame cannot speak for. No frame (expiry, never-admitted) keeps nothing.
            kept = [
                t for t in tokens if frame is not None and frame.time is not None and frame.time < t
            ]
            if kept:
                by_caller[topic] = kept
            else:
                del by_caller[topic]
        self._compact(topic)

    # --- capability validity ---------------------------------------------------------------

    def _capability_valid(self, topic: str) -> bool:
        """Whether the run is accepted, and its record still valid (`_Scheduled.valid_until`),
        on this replica's clock.

        A topic this replica never scheduled has no capability to speak of — `not_found`,
        the conservative answer for the reaper.
        """
        record = self._scheduled_at.get(topic)
        if record is None:
            return False
        return self._clock() < record.valid_until

    def _record(self, deadline_at: datetime | None, queue_seq: int | None = None) -> _Scheduled:
        """The record of a run accepted now (OME-2085 spec C10): valid until the later of the
        capability lifetime and its deadline plus `_DEADLINE_RECORD_SLACK`."""
        accepted_at = self._clock()
        valid_until = accepted_at + timedelta(seconds=self._capability_lifetime_s)
        if deadline_at is not None:
            valid_until = max(valid_until, deadline_at + _DEADLINE_RECORD_SLACK)
        return _Scheduled(accepted_at, valid_until, queue_seq)

    def _prune(self) -> None:
        """Drop schedule records whose record is no longer valid (`_Scheduled.valid_until`), so
        the dict stays bounded by the topics accepted within one record lifetime — and release
        their in-flight slots, so the per-caller cap reflects only live runs."""
        now = self._clock()
        expired = [
            topic for topic, record in self._scheduled_at.items() if now >= record.valid_until
        ]
        for topic in expired:
            del self._scheduled_at[topic]
            self._forget_in_flight(topic)
            self._unread_stops.pop(topic, None)
        for topic, at in list(self._stopped_before_schedule.items()):
            if (
                topic not in self._scheduling
                and (now - at).total_seconds() >= self._capability_lifetime_s
            ):
                del self._stopped_before_schedule[topic]
        # OME-1108: the lease is the shorter of the two bounds and is checked on the same
        # path, so a reservation observation cannot speak for does not outlive its run by a
        # capability lifetime. A durably queued run's lease waits for a read (OME-1880).
        self._expire_leases()
        self._prune_holds(now)

    def _prune_holds(self, now: datetime) -> None:
        """Forget holds whose reservation another path released, then free those past `until`
        (spec D4). Forgetting first keeps an expired hold from dropping a live attempt's token."""
        present, self._held = self._present(self._held), []
        for hold in present:
            if now >= hold.until:
                self._drop_token(hold.topic, hold.caller, hold.token)
            else:
                self._held.append(hold)

    def _present(self, holds: list[_Hold]) -> list[_Hold]:
        """The `holds` whose reservation is still tracked, matching equal tokens one by one.
        Shared by `_prune_holds` and `_cap_count`, so they agree on which holds exist."""
        remaining = Counter(
            (caller, topic, token)
            for caller, topic in {(hold.caller, hold.topic) for hold in holds}
            for token in self._in_flight_by_caller.get(caller, {}).get(topic, ())
        )
        present = []
        for hold in holds:
            key = (hold.caller, hold.topic, hold.token)
            if remaining[key] > 0:
                remaining[key] -= 1
                present.append(hold)
        return present


__all__ = [
    "CANCELLED",
    "CONTROL_TIMEOUT_S",
    "QUEUE_LOST",
    "QUEUE_LOST_MESSAGE",
    "ControlClient",
    "QueueJobRunner",
]
