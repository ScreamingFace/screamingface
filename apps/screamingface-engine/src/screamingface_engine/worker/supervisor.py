"""One run's supervision (OME-1089): claim → dedupe → spawn → heartbeat → classify → ack.

The worker's crash domain is ONE run: each claimed message is forked as a child process
running the existing ``screamingface-engine run`` entrypoint, and this module owns that
child's whole life — the dedupe check before it starts, the in-progress heartbeats that
keep a 16-hour run from looking abandoned, the hard wall that replaces
``activeDeadlineSeconds``, the drain path, and the named terminal frame that turns a
dead child into something a client can actually see.

LAYERING: this module imports the serving half and ``runner_queue``, and NOTHING from the
run half — the run is spawned as a child process, never imported (see the layering note
in :mod:`screamingface_engine.worker`).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sys
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, cast

from nats.errors import NoRespondersError

from screamingface_engine import job_env
from screamingface_engine.adapters.jetstream import QueueReadError
from screamingface_engine.candidate_outcomes import (
    CandidateOutcome,
    CandidateOutcomeStream,
    OutcomeStatus,
    publish_outcome,
)
from screamingface_engine.client_provenance import CLIENT_VERSION_ENV
from screamingface_engine.evidence_retention import subject_retained
from screamingface_engine.logs import run_scope
from screamingface_engine.run_evidence import publish_landed
from screamingface_engine.runner_queue import (
    UNDECODABLE_BODY_ERRORS,
    decode_message,
    topic_of_message,
)
from screamingface_engine.subjects import (
    ENQUEUED_AT_HEADER,
    RUN_ROOT_NODE,
    ownership_subject_for,
)
from screamingface_engine.worker.memory_watch import MEMORY_POLL_S, RunMemoryGuard
from screamingface_engine.worker.metrics import WorkerMetrics
from screamingface_engine.worker.outcome_retry import OutcomeRetries
from screamingface_engine.worker.prepared_proposals import (
    PreparedGet,
    PreparedProposals,
    end_report_of,
    exit_proposal,
    prepared_get,
)
from screamingface_engine.worker.prepared_start import PreparedStarts, Step, begin_step
from screamingface_engine.worker.topic_claim import ClaimGate, FinishingMessage
from screamingface_engine.worker.warm_pool import SPAWN_FAILED, LaunchFailed
from url4.streaming.protocol import (
    ErrorInfo,
    OutboundFrame,
    TerminatedData,
    TerminatedEvent,
    source_for,
)

logger = logging.getLogger(__name__)


def _seconds(value: float | None) -> str:
    """A seconds field for a log line: whole seconds, or `-` when unknown (OME-1924)."""
    return "-" if value is None else f"{value:.0f}"


TerminalStatus = Literal["succeeded", "failed", "stopped", "timed_out"]
"""The four terminal statuses a run can end in (``TerminatedData.status``)."""

# The named error codes the worker itself publishes. Each is a real, client-visible
# reason — the whole point of the worker's terminal frames is that a dead child reads as
# a named failure rather than silence.
QUEUE_EXPIRED = "queue_expired"
"""The run's capability expired while it sat in the queue; it was dropped unexecuted."""
WORKER_LOST = "worker_lost"
"""A second delivery of a run came after the run's start window or after its Run's deadline. In
almost every case the run started on a worker that was then lost, and the worker does not start
it again from zero (OME-2085 spec C8). A message that a worker took and gave back without a start
counts too."""
# The code and the text of a refused message, by (a second delivery, the Run's deadline passed).
# WHY two texts for each code: the owner must read the limit that ended the run. A detached Run's
# deadline can be much shorter than the 16 h start window (OME-2085 spec C5).
_REFUSALS: dict[tuple[bool, bool], tuple[str, str]] = {
    (True, True): (WORKER_LOST, "the run lost its worker and the Run's deadline has passed"),
    (True, False): (WORKER_LOST, "the run lost its worker after its start window"),
    (False, True): (QUEUE_EXPIRED, "the Run's deadline passed before the run started"),
    (False, False): (QUEUE_EXPIRED, "the run's capability expired while queued"),
}
# The text of a prepared start its begin ended before any child existed (Unit 6, C14).
_UNBEGUN: dict[str, str] = {
    WORKER_LOST: "the run lost its worker; its prepared inputs are not read a second time",
    QUEUE_EXPIRED: "the run's prepared inputs expired while it was queued",
}
WORKER_DRAINING = "worker_draining"
"""The worker is draining and stopped the run before it finished."""
CANCELLED = "cancelled"
"""The run was cancelled by its owner over the control subject (OME-1090).

The App's queued-cancel tombstone uses the same code (``adapters.queue_runner``), so a
client sees one reason whether the cancel landed before or after the claim.
"""
DEADLINE_EXCEEDED = "deadline_exceeded"
"""The child hung past the hard wall and was SIGTERM'd, then SIGKILL'd."""
OOM_KILLED = "oom_killed"
"""The child exited 137 — the OS killed it for exceeding its memory budget."""
KILLED = "killed"
"""The child was killed by a signal."""
CHILD_EXITED = "child_exited"
"""The child exited non-zero on its own."""
MEMORY_BUDGET_EXCEEDED = "memory_budget_exceeded"
"""The run's RESIDENT memory (its process tree) went past the per-run budget; the worker stopped
it (OME-1607). Permanent: the same run would fail the same way, so it is not redelivered."""

# Codes whose terminal frame says "do not retry": the run itself, not the substrate, is at fault.
_PERMANENT_CODES = frozenset({MEMORY_BUDGET_EXCEEDED})

# How long a FAILED child's stderr may still drain after its exit before the classifier reads
# what it said (a `MemoryError` names the address-space cap). The pipe usually ends at the exit;
# this only bounds a slow drain, it never delays a clean exit.
OUTPUT_SETTLE_S = 0.5

UNSUPPORTED_SPEC_VERSION = "unsupported_spec_version"
"""The run message's major version is unknown to this worker (erd.md §2)."""
WORLD_CONFIG_MISMATCH = "world_config_mismatch"
"""The App that accepted the run serves another world config than this worker (OME-1770 review).
Retryable: the condition lasts only for the rollout window between the App and the pool."""

# How long a child that ignores SIGTERM is given before the worker SIGKILLs it. The
# child is a Python process with no SIGTERM handler, so this is a backstop for a child
# stuck in uninterruptible I/O, not a normal path.
KILL_GRACE_S = 10.0
# The margin past `deadline_s + STREAM_GRACE_S` before the worker declares a child hung.
# The child enforces `deadline_s` in-process and then waits out `STREAM_GRACE_S` before
# purging its run subject, so a well-behaved child exits before the wall; the margin absorbs
# process teardown.
DEADLINE_MARGIN_S = 30.0
# How often the worker extends a claimed message's ack_wait while its child runs. Far
# below the queue's default ack_wait (60s), so a 16-hour run is never redelivered.
HEARTBEAT_INTERVAL_S = 20.0
# How long the cross-pod ownership probe waits for an owner to answer before the claim
# proceeds anyway (OME-1089). Short on purpose: a local NATS round trip is ~1ms, and a
# NON-owner never replies at all — so the prober pays the FULL timeout in the common case
# (a redelivery of a run nobody is executing, the crash-recovery path), and that wait is
# pure added latency on the run. `adapters.queue_runner.CONTROL_TIMEOUT_S` is the same
# convention on the App side, at the second the App's DELETE can afford.
OWNERSHIP_PROBE_TIMEOUT_S = 0.25


def _float_or_none(raw: str | float | None) -> float | None:
    """A tolerant float: ``None`` when the value is absent OR not a number.

    INVARIANT: never raises. Both callers treat an unreadable number exactly as they treat
    an absent one, which is each one's own documented safe direction (not expired;
    unbounded). An unguarded `float()` on a message field is the same pod-wide cascade an
    undecodable body causes — reached through a value the codec always writes correctly but
    a foreign publisher need not.
    """
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def derived_heartbeat_interval_s(ack_wait_s: float) -> float:
    """The heartbeat cadence the worker runs for a queue with this `ack_wait`.

    WHY derived and not configured: the heartbeat exists to keep `in_progress` fresher than
    `ack_wait`, or JetStream assumes the delivery was lost and redelivers a STILL-RUNNING run
    to a second worker — the double execution the mechanism exists to prevent. The invariant
    `heartbeat <= ack_wait / 3` must hold for EVERY configuration; deriving it from the one
    knob that can violate it makes the invariant hold by construction instead of by an
    operator remembering a comment. The cap keeps the default cadence (20s at the default
    60s `ack_wait`); `Settings` floors `ack_wait` at 3s so the derived cadence never
    collapses below 1s and hammers the broker.
    """
    return min(HEARTBEAT_INTERVAL_S, ack_wait_s / 3.0)


class ClaimedMessage(Protocol):
    """The slice of ``nats.aio.msg.Msg`` the supervisor uses.

    A Protocol rather than the concrete class so the unit tests can hand in a fake without
    importing the broker client.
    """

    data: bytes
    metadata: Any

    async def ack(self) -> None: ...

    async def in_progress(self) -> None: ...


class _ChildProcess(Protocol):
    """The slice of ``asyncio.subprocess.Process`` the supervisor uses."""

    @property
    def returncode(self) -> int | None: ...

    stdout: Any
    stderr: Any

    async def wait(self) -> int: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...


class _OwnershipProber(Protocol):
    """The slice of a core NATS client the ownership probe uses (OME-1089).

    Request/reply only — the supervisor never subscribes; the worker's control loop owns the
    serving side. The same shape as ``adapters.queue_runner._ControlClient``, deliberately:
    both are one core-NATS request against a per-run subject with a short timeout.
    """

    async def request(self, subject: str, payload: bytes, *, timeout: float) -> Any: ...


class _Publisher(Protocol):
    """The slice of ``JetStreamPublisher`` the supervisor uses."""

    async def last_frame(self, topic: str) -> OutboundFrame | None: ...

    async def ensure_stream(self, topic: str) -> None: ...

    async def publish(self, topic: str, event: OutboundFrame) -> None: ...

    async def flush(self) -> None: ...


class _Launcher(Protocol):
    """Starts ONE run's child and returns it once the run is in its hands.

    Production: the warm child pool (`worker.warm_pool.WarmChildPool`, PRD 03), which hands the
    run to an already-started child. `DirectLauncher` spawns a child cold with the whole
    environment — the `spawn=` seam the supervisor's own tests drive.
    """

    async def launch(
        self, env: Mapping[str, str], *, io_budget: Callable[[], int]
    ) -> _ChildProcess: ...


class _GrantLauncher(Protocol):
    """A `_Launcher` that also hands a prepared run's grant to its child, never through its
    environment (Unit 6, C14): the warm child pool and `DirectLauncher`, which drops it."""

    async def launch(
        self, env: Mapping[str, str], *, io_budget: Callable[[], int], grant: str | None = None
    ) -> _ChildProcess: ...


def cold_child_env(
    environ: Mapping[str, str], run_env: Mapping[str, str], io_concurrency: int
) -> dict[str, str]:
    """A cold child's whole environment: the worker's deploy-time env merged with the run's.

    WHY merge rather than pass the run's alone: the message carries only the per-run
    mapping; the deploy-time variables the run mode reads (``NATS_URL``,
    ``AIGATEWAY_BASE_URL``, ``TAVILY_API_KEY``, ``RUNNER_CONFIG``, the artifact store,
    ...) live in the worker Pod's env, and the child inherits exactly what this dict
    says. The run's values win over the worker's ambient ones, and the worker's io budget
    is written last so it is the authority on how wide a run may fan out (the fair-share
    gate cannot span processes, so the budget travels by env).
    """
    env = job_env.without_retired_keys(environ)
    # INVARIANT: only this queue message may declare its Client version.
    env.pop(CLIENT_VERSION_ENV, None)
    env.update(run_env)
    env[job_env.IO_CONCURRENCY] = str(io_concurrency)
    return env


class DirectLauncher:
    """Spawn the run's child cold, under its own ``RLIMIT_AS``, with the whole environment.

    WHY through the exec wrapper and not ``preexec_fn``: CPython documents ``preexec_fn`` as
    unsafe in the presence of threads, and this process runs an event loop plus whatever the
    NATS client starts. The wrapper is a separate tiny process that sets the address-space
    limit and execs ``screamingface-engine run`` in place, so the run inherits the limit and
    the worker never touches the child's memory.
    """

    def __init__(self, spawn: Callable[..., Awaitable[_ChildProcess]], memory_budget_bytes: int):
        self._spawn = spawn
        self._memory_budget_bytes = memory_budget_bytes

    async def launch(
        self, env: Mapping[str, str], *, io_budget: Callable[[], int], grant: str | None = None
    ) -> _ChildProcess:
        # INVARIANT (C14): a grant never goes into an environment. This launcher has no private
        # pipe, so a run it starts gets none and its prepared input reads fail closed.
        del grant
        return await self._spawn(
            sys.executable,
            "-m",
            "screamingface_engine.worker.exec_wrapper",
            str(self._memory_budget_bytes),
            env=cold_child_env(os.environ, env, io_budget()),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )


def _forget(launcher: object, proc: object) -> None:
    """Release a finished child's control reader in a launcher that keeps one (the warm pool)."""
    forget = getattr(launcher, "forget", None)
    if forget is not None:
        forget(proc)


async def _cancel_quietly(*tasks: asyncio.Task[Any] | None) -> None:
    """Cancel and reap side tasks that may already be done; never raise their cancellation."""
    for task in tasks:
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


class RunSupervisor:
    """Supervise one claimed run: dedupe, spawn, heartbeat, hard wall, classify, ack.

    One instance is shared by every supervisor task the worker spawns; the shared state
    it reads (the drain events, the live-children registry) is the worker's, passed in
    at construction. The supervisor itself is stateless between runs.
    """

    def __init__(
        self,
        *,
        publisher: _Publisher,
        memory_budget_bytes: int,
        spawn: Callable[..., Awaitable[_ChildProcess]] | None = None,
        launcher: _Launcher | None = None,
        io_capacity: int,
        draining: asyncio.Event,
        terminating: asyncio.Event,
        children: set[_ChildProcess],
        children_by_topic: dict[str, _ChildProcess],
        cancelled: set[str],
        starting: set[str] | None = None,
        control: _OwnershipProber | None = None,
        worker_id: str | None = None,
        heartbeat_interval_s: float = HEARTBEAT_INTERVAL_S,
        deadline_margin_s: float = DEADLINE_MARGIN_S,
        kill_grace_s: float = KILL_GRACE_S,
        ownership_probe_timeout_s: float = OWNERSHIP_PROBE_TIMEOUT_S,
        metrics: WorkerMetrics | None = None,
        reclaim: Callable[[str], Awaitable[None]] | None = None,
        trim_retained: Callable[[str], Awaitable[None]] | None = None,
        resident_budget_bytes: int | None = None,
        memory_poll_s: float = MEMORY_POLL_S,
        world_digest: str | None = None,
        # FEATURE (OME-1785): where each run's Candidate outcome goes (spec R3).
        outcomes: CandidateOutcomeStream | None = None,
        # FEATURE (E5 P2 spec R3): the claim step of an `exclusive` start. `None` runs every
        # message as before.
        claim_gate: ClaimGate | None = None,
        # FEATURE (E5 P2 spec R6): retries a driver-started run's outcome the stream could not
        # take. `None` publishes every outcome once, as before.
        outcome_retries: OutcomeRetries | None = None,
        # FEATURE (Unit 6, C14): asks the App for a prepared run's grant before its child exists.
        # `None` runs no prepared start: one is left for redelivery, never run without a grant.
        prepared: PreparedStarts | None = None,
    ) -> None:
        self._outcomes, self._claim_gate, self._outcome_retries, self._prepared = (
            outcomes,
            claim_gate,
            outcome_retries,
            prepared,
        )
        # The topics of the driver-started runs this worker is supervising (E5 P2 spec D7), and
        # (FEATURE, Unit 6, C14) the prepared root GETs it holds, by topic, whose endings are
        # proposed to the App and never written to their subjects.
        self._driver_topics, self._prepared_gets, self._proposals = (
            set[str](),
            dict[str, PreparedGet](),
            PreparedProposals(outcomes),
        )
        self._publisher = publisher
        # The sha256 of the world file this worker's children load; None compares nothing.
        self._world_digest = world_digest
        # The per-run RESIDENT budget (OME-1607): None watches nothing. The address-space cap
        # (`memory_budget_bytes`, the exec wrapper's RLIMIT_AS) stays the runaway backstop.
        self._memory = RunMemoryGuard(
            resident_budget_bytes=resident_budget_bytes,
            address_space_bytes=memory_budget_bytes,
            poll_s=memory_poll_s,
        )
        # ONE of the two: production hands in the warm child pool; the `spawn=` seam (a fake
        # process with a whole cold environment) is what the supervisor's own tests drive.
        if (launcher is None) == (spawn is None):
            raise ValueError("pass exactly one of `launcher` and `spawn`")
        self._launcher: _Launcher = (
            launcher if launcher is not None else DirectLauncher(spawn, memory_budget_bytes)  # type: ignore[arg-type]
        )
        self._io_capacity = io_capacity
        # Spawns committed-to but not yet registered in `_children` (review follow-up):
        # the io budget's denominator counts these, so a batch of concurrent spawns
        # divides capacity by every spawn already committed — not just the ones whose
        # subprocess finished starting.
        self._spawning = 0
        self._draining = draining
        self._terminating = terminating
        self._children = children
        # Topics with a run CURRENTLY executing on this worker. A redelivered duplicate
        # (an `ack_wait` shorter than a supervision gap, a broker hiccup) claims here while
        # the original is still alive; without this set the duplicate would fork a second
        # child for one topic and race its sibling to the terminal frame. Sync-guarded —
        # the check-and-add below has no await between it, so on the single event loop it is
        # atomic against every other claim.
        #
        # SCOPE (OME-1089): this set is IN-PROCESS. At `runnerPool.replicas: 1` it was the
        # whole world and the guard was complete; at N pods there are N of these sets and a
        # mid-run redelivery landing on a DIFFERENT pod passed every claim gate and forked a
        # second child for one run. `_owner_elsewhere` is the cross-pod half of the same
        # question.
        self._topics_in_flight: set[str] = set()
        # The topic → child index (OME-1090): the worker's control loop reads it to find
        # the owner of a run, and the supervisor maintains it alongside `_children`.
        self._children_by_topic = children_by_topic
        # Topics a control request has cancelled (OME-1090): the worker adds a topic before
        # SIGTERMing its child, and `_classify` reads it to name the death a cancel rather
        # than a kill.
        self._cancelled = cancelled
        # Runs claimed but not yet spawned (OME-1090): the control loop answers from here
        # during the spawn window. `None` keeps direct construction (older tests) working.
        self._starting = starting if starting is not None else set()
        # The cross-pod ownership channel (OME-1089): a core NATS client for the
        # `url4.runown.<topic>` probe. `None` (every test that does not exercise the probe,
        # and any worker built without a control connection) disables the probe entirely and
        # the claim path is byte-for-byte what it was before — see `_owner_elsewhere`.
        self._control = control
        # This worker instance's identity, sent as the probe payload.
        #
        # WHY it exists: the probing worker is ITSELF subscribed to `url4.runown.*`, and
        # `_supervise` registers the topic in `_starting` BEFORE calling `_claim` — so
        # without an identity on the wire a pod answers its OWN probe, declines its own
        # claim, and the run is never executed by anybody. The handler drops any probe
        # carrying its own id (`worker.loop._handle_ownership`). Fixing it by narrowing the
        # handler to `_children_by_topic` instead would reopen the spawn-window race the
        # `_starting` registry exists to close.
        self._worker_id = worker_id if worker_id is not None else uuid.uuid4().hex
        self._heartbeat_interval_s, self._deadline_margin_s, self._kill_grace_s = (
            heartbeat_interval_s,
            deadline_margin_s,
            kill_grace_s,
        )
        self._ownership_probe_timeout_s = ownership_probe_timeout_s
        # The worker's Prometheus metrics (OME-1092), shared with the claim loop.
        self._metrics = metrics
        # The subject purge a finished run is owed after its grace (RECLAIM_OWNER=worker), run
        # detached so it never holds the run's slot. `None` (the supervisor's unit tests)
        # reclaims nothing; `max_age` is the backstop either way.
        self._reclaim = reclaim
        # The cap a RETAINED run's subject gets in place of the purge (OME-1462). `None` keeps
        # the subject whole until `max_age`, as before the cap.
        self._trim_retained = trim_retained
        self._reclaims: set[asyncio.Task[None]] = set()
        # How each in-flight claim ended, by topic, for the `run finished` line (OME-1924). Set
        # where the ending is decided (terminal publish, settlement, early ack), read once in
        # `_supervise`'s finally. One topic is in flight at most once (the duplicate guard).
        self._endings: dict[str, str] = {}

    async def supervise(self, msg: ClaimedMessage) -> None:
        """Claim one run and see it through to a terminal frame and an ack.

        INVARIANT: the ack is the LAST step, after the child has exited and its terminal
        frame is on the stream. Anything that fails before that leaves the message
        unacked, so the broker redelivers it (up to ``max_deliver``) instead of losing
        the run.
        """
        started = time.monotonic()
        try:
            await self._supervise(msg, started)
        finally:
            if self._metrics is not None:
                self._metrics.run_duration_s.observe(time.monotonic() - started)

    async def _supervise(self, msg: ClaimedMessage, started: float) -> None:
        """The body of :meth:`supervise`, wrapped for the run-duration metric."""
        if self._metrics is not None and self._redelivered(msg):
            self._metrics.redeliveries.inc()
        topic = await self._topic_or_settle(msg)
        if topic is None:
            return
        with run_scope(topic):
            if topic in self._topics_in_flight:
                # A duplicate claim of a run THIS worker is already executing (redelivery
                # racing the in-flight original). The original owns the outcome — its
                # terminal frame and its ack — so the duplicate is acked away immediately:
                # spawning a second child for one topic would race it to the stream, and
                # leaving it unacked would redeliver it in a loop until the original ends.
                logger.warning(
                    "duplicate claim of %s acked away; the run is already executing here", topic
                )
                await msg.ack()
                logger.info("run claim dropped topic=%s reason=duplicate", topic)
                return
            self._topics_in_flight.add(topic)
            # Registered as STARTING from here until the child registers (or fails to):
            # a cancel that lands in the spawn window is answered from this set, so it is
            # acknowledged — not ignored while the child runs to a second terminal frame.
            self._starting.add(topic)
            ending = "error"  # replaced below unless `_claim` raises (M1: never a stale name)
            try:
                await self._claim(msg, topic)
                ending = self._endings.pop(topic, "unknown")
            finally:
                self._forget_claim(topic)
                if self._claim_gate is not None:
                    # A run that ended without its ack stops being answered for, unfinished,
                    # so another worker may take its claim over.
                    self._claim_gate.release(topic)
                self._starting.discard(topic)
                # The cancel mark is per-run (a stale entry would misclassify a LATER run
                # of the same topic), and the control loop can now set it for a run with
                # no child yet — so every exit path clears it, not just `_release_child`.
                self._cancelled.discard(topic)
                self._topics_in_flight.discard(topic)
                # FEATURE: queue visibility in the logs (OME-1924). Every claim that reached
                # here ends with one `run finished` line, whatever path ended it.
                self._log_finished(topic, ending, started)

    def _forget_claim(self, topic: str) -> None:
        """Drop what the claim of ``topic`` kept: its ending, its driver mark, its prepared GET."""
        self._endings.pop(topic, None)
        self._driver_topics.discard(topic)
        self._prepared_gets.pop(topic, None)

    def _log_finished(self, topic: str, outcome: str, started: float) -> None:
        logger.info(
            "run finished topic=%s outcome=%s ran_s=%.0f",
            topic,
            outcome,
            time.monotonic() - started,
        )

    def _waited_s(self, msg: ClaimedMessage) -> float | None:
        """Seconds the run sat in the queue before this claim, or ``None`` when unstamped.

        WHY not the pull's `claim_latency_s`: that metric times the pull call itself, not the
        wait since the App enqueued the run (OME-1924).
        """
        published_at = self._published_at(msg)
        if published_at is None:
            return None
        return max(0.0, (datetime.now(UTC) - published_at).total_seconds())

    async def _topic_or_settle(self, msg: ClaimedMessage) -> str | None:
        """This message's topic, or ``None`` after settling a body that cannot name one.

        INVARIANT: a body this worker cannot decode must never reach the shared TaskGroup.
        `topic_of_message` JSON-decodes the payload and indexes `job_env.TOPIC`, so a
        foreign publisher, a stray `nats pub`, or a codec skew across a rolling deploy
        raises right here — and an exception escaping one supervisor cancels every
        co-located sibling, each of which SIGKILLs its live child on the way out. One
        malformed message took down every healthy run on the pod, and because it was never
        acked it redelivered and did it again until `max_deliver`.

        WHY contained rather than propagated: a message body is DATA arriving from
        off-process, and it can only ever spoil the one message carrying it. A defect in
        the worker's own code is the opposite case — it would break every run — and must
        keep crashing the worker loudly rather than being swallowed here.

        WHY acked rather than left for redelivery: the run cannot be executed (there is no
        env to execute) and cannot be reported (the topic naming its stream is precisely
        the unreadable part), so every redelivery reproduces this exact failure. Settling
        it is the only thing that ends the loop.

        INVARIANT: this is the SINGLE decode gate for the claim path. Every later
        `decode_message(msg.data)` on this path — `_capability_expired`, `_child_env` — is
        safe only BECAUSE this one already succeeded on the same bytes; do not reorder them
        ahead of it.
        """
        try:
            return topic_of_message(msg.data)
        except UNDECODABLE_BODY_ERRORS:
            # The body itself is never logged — it is the caller's and may carry prompts.
            logger.exception(
                "undecodable run-queue message settled without executing; "
                "a publisher is writing bodies this worker's codec cannot read"
            )
            await msg.ack()
            return None

    async def _claim(self, msg: ClaimedMessage, topic: str) -> None:
        """The claim gates and the run, after the duplicate guard has admitted the topic.

        The gates are ORDERED, cheapest and most conclusive first: the local stream read
        before the cross-pod probe's broker round trip, and the probe before the expiry
        drop (OME-1089).

        AIDEV-NOTE: kept to ruff's `max-returns = 3` by delegating each gate. Add a new
        gate as another `_settled_*` helper returning ``bool``, never as a fourth return.
        """
        # WHY first (#1759 review): a cancel accepted while the run started publishes its
        # outcome too, and a driver-started run's goes out with retries (`_send_outcome`).
        msg = self._finishing(msg, topic)
        held = prepared_get(decode_message(msg.data), msg.in_progress)
        if held is not None:
            self._prepared_gets[topic] = held
        if topic in self._cancelled:
            await self._enact_accepted_cancel(msg, topic)
            return
        if await self._already_settled(msg, topic):
            self._endings.setdefault(topic, "settled")
            return
        # FEATURE: queue visibility in the logs (OME-1924): the claim is real from here — a
        # child is about to run. `waited_s` joins the runner log to the App's `run scheduled`.
        logger.info("run claimed topic=%s waited_s=%s", topic, _seconds(self._waited_s(msg)))
        await self._run_child(msg, topic)

    def _finishing(self, msg: ClaimedMessage, topic: str) -> ClaimedMessage:
        """``msg``, for an `exclusive` start, with an ack that first marks a won claim
        finished (E5 P2 spec R3): every ack after a won claim follows the run's terminal frame,
        however the run ends."""
        if not _exclusive(msg):
            return msg
        self._driver_topics.add(topic)
        return msg if self._claim_gate is None else FinishingMessage(msg, self._claim_gate, topic)

    async def _enact_accepted_cancel(self, msg: ClaimedMessage, topic: str) -> None:
        """Keep the promise made when the control loop accepted a cancel for this topic.

        INVARIANT: an accepted cancel is a PROMISE, and this is where it is kept. The
        control loop answers `ok` for a topic that is still starting, so
        `QueueJobRunner.stop()` takes the "a worker owns it" branch and writes NO tombstone
        — the client already holds a 204 and this worker owes the frame.

        The promise used to live only in the in-memory `_cancelled` set, which
        `supervise`'s `finally` discards on EVERY exit — including `_already_settled`'s
        unreadable-tail path, which deliberately does not ack. The message then
        redelivered, found no terminal frame anywhere (the App wrote none, the worker
        published none), passed every gate and executed a run the caller was told was
        stopped.

        WHY this runs BEFORE the tail read rather than beside the other gates: that read is
        the one step in the claim that can fail on a broker blip, and stranding the promise
        is exactly what it did. Publishing first also makes the cancel durable for a
        redelivery that lands on a DIFFERENT worker — the durable consumer is shared, so an
        in-memory mark could never have covered that case at all.

        WHY no child is spawned: the outcome is already promised, so starting the run only
        to SIGTERM it would pay for a process, and a model call or two, to arrive back here.
        """
        await self._publish_terminal(
            topic,
            "stopped",
            CANCELLED,
            "the run was cancelled by its owner",
            started=self._redelivered(msg),
        )
        await msg.ack()

    async def _already_settled(self, msg: ClaimedMessage, topic: str) -> bool:
        """Whether this claim is finished without running (see `_settled_by_tail`), or refused
        because this worker does not speak its message version.

        ORDER MATTERS: the terminal-frame check runs FIRST. A redelivery of a run a newer
        worker already finished must be acked away by `_settled_by_tail` before the version
        refusal ever runs — an OLDER worker that cannot decode a NEWER message's version
        field must not get the chance to publish a second, contradicting terminal frame for
        a run that is already over.
        """
        return (
            await self._settled_by_tail(msg, topic)
            or await self._settled_unsupported_spec(msg, topic)
            or await self._settled_world_mismatch(msg, topic)
            or await self._settled_before_spawn(msg, topic)
        )

    async def _settled_before_spawn(self, msg: ClaimedMessage, topic: str) -> bool:
        """A prepared run's begin, the last gate before its child exists (Unit 6, C14).

        A run without the App's marker spawns as before. A marked one spawns only with the grant
        its begin returned, which rides this delivery to `_run_child`; every other answer is
        settled here.
        INVARIANT: no grant, no child: a marked run is never run as an ordinary one.
        """
        if not job_env.prepared_from_env(decode_message(msg.data)):
            return False
        gate = self._claim_gate
        exclusive = gate is not None and topic in self._driver_topics
        proof = gate.proof(topic) if gate is not None and exclusive else None
        step, grant = await begin_step(self._prepared, proof, redelivered=self._redelivered(msg))
        # WHY on the delivery: a grant lives exactly as long as the claim it was begun for, and
        # only an exclusive start behind the gate, which is a `FinishingMessage`, has one.
        if grant is not None and isinstance(msg, FinishingMessage):
            msg.grant = grant
            return False
        await self._settle_unbegun(msg, topic, step)
        return True

    async def _settle_unbegun(self, msg: ClaimedMessage, topic: str, step: Step) -> None:
        """Settle a prepared start its begin did not grant; no child, so no exit report.

        INVARIANT: a committed outcome is never inferred as a cancel. Its terminal frame is the
        App's to write, so the copy is acked only once that frame is on the stream.
        """
        if step in (Step.LOST, Step.EXPIRED):
            lost = step is Step.LOST
            code = WORKER_LOST if lost else QUEUE_EXPIRED
            await self._publish_terminal(topic, "failed", code, _UNBEGUN[code], started=lost)
            await msg.ack()
        elif step is Step.ACK or (step is Step.TERMINAL and await self._tail_is_terminal(topic)):
            self._endings[topic] = "duplicate"
            await msg.ack()
        else:
            logger.warning("prepared start of %s not begun (%s); left for redelivery", topic, step)
            self._endings[topic] = "redelivery"

    async def _tail_is_terminal(self, topic: str) -> bool:
        try:
            return await self._terminal_frame_exists(topic)
        except QueueReadError:
            return False

    async def _settled_by_tail(self, msg: ClaimedMessage, topic: str) -> bool:
        """Whether this claim is finished without running: the run is over, or it expired.

        ``True`` means the message has been dealt with — acked, or deliberately left for
        redelivery — and the caller must not execute it. One read answers three cases: a
        redelivery of a run that already finished, a cancel that landed before the claim,
        and a stale message whose run is over.
        """
        try:
            already_terminal = await self._terminal_frame_exists(topic)
        except QueueReadError:
            # WHY a local skip and not a crash: the stream tail was UNREADABLE — a transient
            # broker error, not an answer. The worker's supervisors share one TaskGroup, and
            # an error escaping here cancels every co-located run (each one SIGKILLed in its
            # cleanup) — one momentary NATS blip killing N healthy runs. Returning WITHOUT
            # the ack leaves the message for redelivery: the next attempt re-runs this check
            # and, once the broker is readable again, the dedupe answer is the real one.
            logger.warning("stream tail unreadable for %s; leaving the claim for redelivery", topic)
            self._endings[topic] = "redelivery"
            return True
        if already_terminal:
            await msg.ack()
            return True
        return await self._settled_elsewhere_or_expired(msg, topic)

    async def _settled_unsupported_spec(self, msg: ClaimedMessage, topic: str) -> bool:
        """Refuse a run message of a major version this worker does not know (erd.md §2).

        A named `failed` frame and an ack: a newer App's message (a `direct` shape an old worker
        would run as an expression, say) must never execute here, and redelivering it would only
        reach another worker of the same version.
        """
        version = str(decode_message(msg.data).get(job_env.SPEC_VERSION, "1"))
        if version.split(".")[0] in job_env.SUPPORTED_SPEC_MAJORS:
            return False
        await self._publish_terminal(
            topic,
            "failed",
            UNSUPPORTED_SPEC_VERSION,
            f"run message version {version!r} is not supported by this worker",
            started=self._redelivered(msg),
        )
        await msg.ack()
        return True

    async def _settled_world_mismatch(self, msg: ClaimedMessage, topic: str) -> bool:
        """Refuse a run the App accepted under another world config than this worker's.

        INVARIANT (OME-1770 review): a run executes only under the world config of the App that
        accepted it. The App and the pool roll as separate Deployments, so for a while a new App
        can queue a route the old pool does not declare, or the reverse.

        WHY refuse only a PROVEN difference: an unstamped message (an App from before the stamp)
        or a worker that could not read its own file has nothing to compare, and runs as before.
        The caller's frame names no digest; the operator's log line names both.
        """
        stamped = decode_message(msg.data).get(job_env.WORLD_DIGEST)
        if stamped is None or self._world_digest is None or stamped == self._world_digest:
            return False
        logger.warning(
            "world config mismatch for %s: the App stamped %s, this worker serves %s",
            topic,
            stamped,
            self._world_digest,
        )
        await self._publish_terminal(
            topic,
            "failed",
            WORLD_CONFIG_MISMATCH,
            "this run reached a worker serving another world config revision; retry the run",
            started=self._redelivered(msg),
        )
        await msg.ack()
        return True

    async def _refuse_duplicate(self, msg: ClaimedMessage, topic: str) -> bool:
        """Ack a copy away when another worker has, or had, its run.

        An `exclusive` start is claimed (E5 P2 spec R3). The claim takes the place of the
        cross-pod probe for it, and comes before the expiry, version and world refusals, so a
        duplicate copy never publishes a terminal frame onto a live run. Any other start keeps
        OME-1089's probe.
        """
        gate = self._claim_gate
        # WHY the topic, not the message: `_finishing` already decoded it (review round 5).
        if gate is None or topic not in self._driver_topics:
            return await self._refuse_cross_pod_duplicate(msg, topic)
        if await gate.admit(topic):
            # INVARIANT (Unit 6, C14): this delivery's ack finishes the claim it confirmed and no
            # later one, the same worker's included.
            proof = gate.proof(topic)
            if proof is not None and isinstance(msg, FinishingMessage):
                msg.bind(proof.revision)
            return False
        logger.warning("a copy of %s acked away: another worker has, or had, its run", topic)
        if self._metrics is not None:
            self._metrics.cross_pod_duplicate_claims.inc()
        await msg.ack()
        return True

    async def _refuse_cross_pod_duplicate(self, msg: ClaimedMessage, topic: str) -> bool:
        """Ack a redelivered claim away when ANOTHER pod is executing the run (OME-1089).

        The cross-pod twin of the in-process duplicate branch in `_supervise`: the other pod
        owns the outcome — its terminal frame and its ack — so a second child here would race
        it to the stream and bill every model call twice. Acked away rather than left
        unacked, for the same reason the in-process branch acks: an unacked duplicate
        redelivers in a loop until it hits `max_deliver`, and the advisory subscriber
        (`adapters.max_deliveries`) then ends the LIVE run as
        `Terminated(failed, max_deliveries)`.

        Returns whether the message was disposed of here.
        """
        owner = await self._owner_elsewhere(msg, topic)
        if owner is None:
            return False
        logger.warning(
            "duplicate claim of %s acked away; the run is already executing on worker %s",
            topic,
            owner,
        )
        if self._metrics is not None:
            self._metrics.cross_pod_duplicate_claims.inc()
        await msg.ack()
        return True

    async def _settled_elsewhere_or_expired(self, msg: ClaimedMessage, topic: str) -> bool:
        """The two gates that follow the stream read, in cost order (OME-1089).

        ORDER MATTERS: the cross-pod probe runs BEFORE the expiry drop. A redelivery of a
        run ANOTHER pod is executing is acked away by the probe and must not also be handed
        a terminal frame here — publishing QUEUE_EXPIRED or WORKER_LOST would race the live
        run's own frames, which is the very duplication the probe exists to prevent.
        """
        if await self._refuse_duplicate(msg, topic):
            self._endings[topic] = "duplicate"
            return True
        if not self._capability_expired(msg):
            return False
        # INVARIANT: OME-2085 spec C8. A second delivery usually means that the run started on
        # a worker that was lost. Past the start window it is not started again, and
        # `queue_expired` would hide that the run did start. A message that a worker took and
        # gave back (a NAK) without a start is also a second delivery; the broker cannot tell
        # the two apart. The rule is the same for every kind of run.
        started = self._redelivered(msg)
        code, message = _REFUSALS[started, self._past_run_deadline(msg)]
        await self._publish_terminal(topic, "failed", code, message, started=started)
        await msg.ack()
        return True

    def _redelivered(self, msg: ClaimedMessage) -> bool:
        """Whether this claim is a redelivery: the broker delivered the message before.

        A redelivery means a worker died mid-run (or the ack was lost) — the run's
        PROGRESS was lost and it restarts from scratch. The counter is the Observability
        section's redelivery signal.
        """
        return getattr(getattr(msg, "metadata", None), "num_delivered", 1) > 1

    async def _run_child(self, msg: ClaimedMessage, topic: str) -> None:
        """Fork the run as a child, supervise it to its terminal frame, then ack.

        The spawn slot is reserved and released HERE; everything after a successful
        spawn belongs to `_supervise_live_child` — the split is what keeps each half
        inside the house complexity limits without burying the invariants.
        """
        # Reserve the spawn slot SYNCHRONOUSLY, before the budget read below: every
        # `await` is a preemption point, and the old order (budget → await spawn →
        # register) let two batch siblings both read `len(self._children) == 0` and both
        # take the FULL io capacity — the exact burst the fair share exists to divide.
        # The reserve→read pair has no await between it, so on the single event loop it
        # is atomic: a later sibling's budget always counts every spawn already
        # committed-to, whether or not its process has finished starting.
        self._spawning += 1
        promoted = False
        try:
            env = self._run_env(msg)
            try:
                # The io budget is a CALLABLE, read by the launcher at the hand-off itself —
                # after any wait for a child's READY — so the fair share divides by the runs
                # alive when this run starts (WRM-18).
                grant = msg.grant if isinstance(msg, FinishingMessage) else None
                # WHY the cast: only a marked run carries a grant, and the launchers that start
                # one in production are `_GrantLauncher`s; every other launcher keeps the plain
                # call it always had.
                proc = await (
                    self._launcher.launch(env, io_budget=self._io_budget)
                    if grant is None
                    else cast(_GrantLauncher, self._launcher).launch(
                        env, io_budget=self._io_budget, grant=grant
                    )
                )
            except (OSError, LaunchFailed) as exc:
                # The run cannot start at all — a named failure beats silence, and the
                # message is acked so the run is not redelivered to fail the same way.
                code = exc.code if isinstance(exc, LaunchFailed) else SPAWN_FAILED
                # Root source: an ACK timeout can race a child that already started.
                await self._publish_terminal(topic, "failed", code, str(exc))
                await msg.ack()
                return
            self._children.add(proc)
            self._spawning -= 1  # the registries count this spawn from here — no double count
            promoted = True
            self._note_launch(topic, grant)
            await self._supervise_live_child(msg, topic, proc, env)
            self._schedule_reclaim(topic, env)
        finally:
            if not promoted:
                self._spawning -= 1  # the spawn never registered — release its reservation

    def _note_launch(self, topic: str, grant: str | None) -> None:
        """Bind a held prepared GET's later proposals to the grant its child was launched with.

        INVARIANT (Unit 6, C14): only a proposal made after the launch carries an end report.
        """
        held = self._prepared_gets.get(topic)
        if held is not None:
            self._prepared_gets[topic] = replace(held, end_report=end_report_of(grant))

    async def _supervise_live_child(
        self, msg: ClaimedMessage, topic: str, proc: _ChildProcess, env: Mapping[str, str]
    ) -> None:
        """Carry a REGISTERED child to its terminal frame and the ack.

        Registration, the pre-registered cancel, the side-channel tasks, the hard wall,
        and the cleanup that must run even when a sibling's failure cancels this
        supervisor mid-run.
        """
        self._children_by_topic[topic] = proc
        if topic in self._cancelled:
            # A cancel was ACKNOWLEDGED while this child was starting (the control loop
            # replied from the starting registry): enact it the moment the child exists.
            proc.terminate()
        heartbeat = asyncio.create_task(self._heartbeat(msg, topic))
        output = asyncio.create_task(self._forward_output(proc, topic))
        try:
            outcome = await self._wait_for_child(proc, self._hard_wall_s(env), topic=topic)
            if outcome == "finished" and proc.returncode not in (0, None):
                # Let the failed child's last stderr lines (a `MemoryError`) reach the
                # classifier; bounded, and never on a clean exit.
                await asyncio.wait({output}, timeout=OUTPUT_SETTLE_S)
            if self._metrics is not None and proc.returncode is not None:
                # The child's exit code, labeled by code — 137 is the OOM kill the
                # Observability section names explicitly.
                self._metrics.child_exit_codes.labels(code=str(proc.returncode)).inc()
            classification = (
                ("failed", MEMORY_BUDGET_EXCEEDED, self._memory.breach_message(topic))
                if outcome == "memory"
                else self._classify(outcome, proc.returncode, topic)
            )
            await self._publish_ending(topic, classification, proc)
            await msg.ack()
        finally:
            _forget(self._launcher, proc)
            heartbeat.cancel()
            output.cancel()
            # WHY gather and not sequential awaits under one `suppress`: a task that already
            # FAILED (not cancelled) re-raises its own exception on await, and `cancel()` is a
            # no-op on it — so `await heartbeat` would blow the finally block open and skip
            # every line below it (the child stays in `self._children`, a live child is never
            # killed). `return_exceptions=True` makes the gather itself unraisable; the
            # cleanup after it is therefore unconditional.
            for result in await asyncio.gather(heartbeat, output, return_exceptions=True):
                if isinstance(result, BaseException) and not isinstance(
                    result, asyncio.CancelledError
                ):
                    logger.warning("run supervision task failed during cleanup: %r", result)
            self._release_child(proc, topic)
            self._memory.forget(topic)
            if proc.returncode is None:
                # A cancelled supervisor (a sibling failed and the TaskGroup unwound)
                # must not orphan its child.
                proc.kill()

    def _schedule_reclaim(self, topic: str, env: Mapping[str, str]) -> None:
        """Purge the finished run's subject after its grace, detached from the slot.

        A run that ended `failed`/`timed_out` is NOT purged (OME-946): its frames are the
        post-mortem, left for the events stream's 24 h `max_age` — see `evidence_retention` —
        and capped by `trim_retained` (OME-1462) so a failure storm cannot fill the stream.

        INVARIANT (Unit 6, C14): a prepared root GET's subject is never purged here. Its terminal
        is appended by the App, maybe after this grace, and its purge is the App's.
        """
        if self._reclaim is None or job_env.prepared_get_from_env(env):
            return
        grace_s = _float_or_none(env.get(job_env.STREAM_GRACE_S))
        delay = job_env.DEFAULT_STREAM_GRACE_S if grace_s is None else grace_s
        reclaim = self._reclaim
        trim = self._trim_retained
        last_frame = self._publisher.last_frame

        async def _later() -> None:
            await asyncio.sleep(delay)
            try:
                # WHY read the tail AFTER the grace and not at exit: the worker's own
                # classified frame (a crash, a deadline) is published after the child exits,
                # and the tail is the one account of the ending both publishers share.
                if await subject_retained(last_frame, topic):
                    logger.info("kept the subject of failed run %s for post-mortem", topic)
                    if trim is not None:
                        await trim(topic)
                    return
                await reclaim(topic)
            except Exception:
                # Best-effort, as the child's own teardown was: `max_age` removes the frames.
                logger.warning("could not reclaim the subject of %s", topic, exc_info=True)

        task = asyncio.create_task(_later())
        self._reclaims.add(task)
        task.add_done_callback(self._reclaims.discard)

    def cancel_reclaims(self) -> None:
        """Drop the pending purges (the worker is stopping); `max_age` covers them."""
        for task in tuple(self._reclaims):
            task.cancel()

    def _release_child(self, proc: _ChildProcess, topic: str) -> None:
        """Drop a finished child from every registry the worker shares.

        The cancel mark is per-run: a stale entry would misclassify a LATER run of the
        same topic whose child died from a signal that was not a cancel.
        """
        self._children.discard(proc)
        self._children_by_topic.pop(topic, None)
        self._cancelled.discard(topic)

    async def _publish_if_needed(
        self, topic: str, classification: tuple[TerminalStatus, str, str] | None
    ) -> None:
        """Publish the worker's named terminal frame unless the child already did.

        WHY the read is guarded (review follow-up P2-1): this runs AFTER the child
        exited, in the supervisor task that still has to ack. An unguarded read that
        raised ``QueueReadError`` escaped into the shared TaskGroup and cancelled every
        co-located supervisor — each sibling's cleanup SIGKILLs its live child, so one
        momentary broker blip at one child's exit killed N healthy runs (the same
        cascade as the claim-time gate, reached from the exit side). The run genuinely
        DID end, so on an unreadable tail the classified frame is published anyway —
        the named frame is the client's only account of a kill/OOM/deadline death, and
        the read-exists race (a child that published its own frame in the instant before
        the read failed) only ever risks one extra terminal frame, never a lost run.
        The ack always runs either way.
        """
        if classification is None:
            return
        try:
            already_terminal = await self._terminal_frame_exists(topic)
        except QueueReadError:
            logger.warning(
                "terminal-frame read unreadable for %s; publishing the classified frame",
                topic,
            )
            already_terminal = False
        if not already_terminal:
            try:
                await self._publish_terminal(topic, *classification)
            except Exception as exc:
                # WHY swallowed and not raised (review follow-up V-7): the run HAS ended —
                # this publish is the ACCOUNT of that ending, not the ending itself, and it
                # is a broker call made during the very blip that may have caused it. Left
                # unguarded its failure escaped into the shared TaskGroup, cancelling every
                # co-located supervisor (each sibling's cleanup SIGKILLs a live child — the
                # P2-1 cascade, reached from the publish side) and skipping the ack, so the
                # FINISHED run redelivered and was executed a second time. Losing the frame
                # is the bounded cost: the child's own frames are already on the stream, the
                # client's hold times out, and the operator sees this line. `CancelledError`
                # is a `BaseException` and still propagates.
                logger.error(
                    "terminal publish failed for %s; the run has ended and is acked "
                    "without its worker frame: %r",
                    topic,
                    exc,
                )

    # --- the claim-time checks ------------------------------------------------------------

    async def _terminal_frame_exists(self, topic: str) -> bool:
        """Whether the run's stream already ends in a terminal frame.

        True means the run is over — the message is redelivery, a cancel that landed
        before the claim, or a stale drop — so the worker acks and skips rather than
        running it a second time.
        """
        frame = await self._publisher.last_frame(topic)
        return isinstance(frame, TerminatedEvent)

    async def _owner_elsewhere(self, msg: ClaimedMessage, topic: str) -> str | None:
        """The id of ANOTHER worker executing this run right now, or ``None`` (OME-1089).

        The cross-pod half of the duplicate guard. `_topics_in_flight` answers only for THIS
        process; the other two claim gates both pass for a still-RUNNING run
        (`_terminal_frame_exists` matches only a `TerminatedEvent`, and a live run's stream
        tail is a Span or a Log; `_capability_expired` is False inside the deadline). So at
        `replicas > 1` nothing in the claim path answered "is another pod running this?" and
        a mid-run redelivery landing on a second pod forked a SECOND child for one run: two
        children publishing to one event stream, both racing to the terminal frame, and every
        model call paid for twice.

        WHY ONLY ON REDELIVERY: the queue is `WorkQueue` retention and each bucket subject
        maps to exactly ONE durable consumer, so a message is outstanding on at most one
        worker at a time — a FIRST delivery cannot be a duplicate of anything. Two pods can
        only ever hold the same message via redelivery. Gating on `_redelivered` therefore
        puts the guard exactly on the path where duplication is possible and leaves the
        normal claim path at ZERO added cost (no broker round trip, no added latency).

        WHY IT FAILS OPEN — a timeout, a `NoRespondersError`, a connection error, or no
        control client at all all return `None` and the run PROCEEDS: the only other option
        is declining the claim, and declining is how runs get LOST. `max_deliver=2` gives a
        run exactly one redelivery; a decline leaves the message unacked, it redelivers once,
        and a second decline hits `max_deliver` and the advisory subscriber ends the run as
        `Terminated(failed, max_deliveries)` — a run that today would re-run and succeed. A
        partitioned owner that cannot answer this probe also cannot publish frames and will
        die on its own deadline, so failing open costs at most the duplicate we already have
        today, while failing closed can destroy a run. Losing runs is worse than
        double-running them.
        """
        control = self._control
        if control is None or not self._redelivered(msg):
            return None
        reply: Any = None
        try:
            reply = await control.request(
                ownership_subject_for(topic),
                self._worker_id.encode(),
                timeout=self._ownership_probe_timeout_s,
            )
        except (TimeoutError, NoRespondersError):
            # "Nobody owns this run" — a timeout because a non-owner deliberately stays
            # silent, and `NoRespondersError` (not a `TimeoutError` subclass) as the same
            # answer delivered faster: the broker reports nothing subscribed to
            # `url4.runown.*` at all, which is a fleet of workers running the OLD code.
            pass
        except Exception as exc:
            # A broker error is not an answer. Failing open is the same decision as above,
            # and the log line is what tells an operator the guard was unavailable.
            # `CancelledError` is a `BaseException` and still propagates.
            logger.warning("ownership probe for %s failed with %r; claiming anyway", topic, exc)
        if reply is None:
            return None
        # The owner names itself in the reply, so the refusal's warning can point at the pod
        # that actually holds the run; a reply with no payload still means "owned".
        return getattr(reply, "data", b"").decode(errors="replace") or "unknown"

    def _capability_expired(self, msg: ClaimedMessage) -> bool:
        """Whether the run's capability has expired while it sat in the queue.

        The run's deadline counts from when the message was PUBLISHED: a message claimed
        after ``deadline_s`` has elapsed has no time left to run, so executing it would
        only produce an immediate timeout. The worker drops it with a named
        ``queue_expired`` frame instead of executing it late. A second delivery gets
        ``worker_lost`` instead (see `_settled_elsewhere_or_expired`). A message with no readable
        timestamp or deadline is treated as not expired — the safe direction.

        WHY the stamped header and not `msg.metadata.timestamp`: nats-py's metadata
        records the DELIVERY moment — when this worker PULLED the message — so a backlogged
        run reads as age ~0 exactly when it waited the longest, and the drop below never
        fired for the runs it exists to catch. The publisher stamps the enqueue wall-clock
        on the message (`subjects.ENQUEUED_AT_HEADER`); a message without the stamp (published
        before it existed) falls back to the delivery timestamp — the pre-stamp semantics,
        never worse.

        A message whose `deadline_at` has passed is refused the same way (OME-2085 spec C5); the
        start window itself does not change.
        """
        if self._past_run_deadline(msg):
            return True
        env = decode_message(msg.data)
        published_at = self._published_at(msg)
        # An unreadable deadline reads as an ABSENT one — "treated as not expired, the safe
        # direction" this docstring already states, now true of a malformed value too.
        deadline_s = _float_or_none(env.get(job_env.JOB_DEADLINE_S))
        if published_at is None or deadline_s is None:
            return False
        return (datetime.now(UTC) - published_at).total_seconds() >= deadline_s

    @staticmethod
    def _past_run_deadline(msg: ClaimedMessage) -> bool:
        """Whether the message carries a `deadline_at` that has passed (OME-2085 spec C5). A
        message with no readable `deadline_at` has none, so this is False."""
        left = job_env.deadline_left_s(decode_message(msg.data), datetime.now(UTC))
        return left is not None and left <= 0

    def _published_at(self, msg: ClaimedMessage) -> datetime | None:
        """The message's enqueue moment: the stamped header first, delivery time as fallback."""
        headers = getattr(msg, "headers", None) or {}
        raw = headers.get(ENQUEUED_AT_HEADER) if hasattr(headers, "get") else None
        if raw:
            try:
                stamped = datetime.fromisoformat(raw)
            except ValueError:
                stamped = None
            if stamped is not None:
                return stamped if stamped.tzinfo is not None else stamped.replace(tzinfo=UTC)
        return getattr(getattr(msg, "metadata", None), "timestamp", None)

    # --- the child ------------------------------------------------------------------------

    def _run_env(self, msg: ClaimedMessage) -> dict[str, str]:
        """The run's own environment: the message's per-run mapping, under the worker's policy.

        This is what reaches a warm child in its RUN_SPEC, and what a cold child's environment
        is merged from (`cold_child_env`).

        OME-2085 spec C4: for a message with `deadline_at`, the child's ``JOB_DEADLINE_S`` is the
        time left to it, never below ``job_env.MIN_DEADLINE_LEFT_S``. The hard wall reads the
        same mapping (`_hard_wall_s`), so the two timers agree.
        """
        env = dict(decode_message(msg.data))
        # INVARIANT: an incoming queue message cannot escalate deployment privacy policy.
        env[job_env.ACTIVITY_LEVEL] = os.environ.get(job_env.ACTIVITY_LEVEL, "full")
        left = job_env.deadline_left_s(env, datetime.now(UTC))
        if left is not None:
            env[job_env.JOB_DEADLINE_S] = str(job_env.child_deadline_s(left))
        return env

    def _child_env(self, msg: ClaimedMessage) -> dict[str, str]:
        """A COLD child's whole environment for this message (see `cold_child_env`)."""
        return cold_child_env(os.environ, self._run_env(msg), self._io_budget())

    def _io_budget(self) -> int:
        """The spawn-time io budget: `io_capacity / (active children + committed spawns)`,
        floored at 1 — the deployed half of OME-908's fair share.

        WHY a division rather than the static `io_capacity`: with `N` children running, each
        gets `io_capacity / N` of the gateway's downstream capacity, so one benchmark-sized run
        cannot monopolize it. WHY FIXED at spawn: the budget travels by env and the child is a
        separate process — it does not rebalance when a sibling exits (the dynamic
        `FairShareGate` is local-mode only; a cross-process control socket is the declared
        follow-up). The caller's OWN reservation is included (`_run_child` reserves before
        reading this — synchronously, no await between — so two siblings spawning in one
        claim batch cannot both divide by one and take the full capacity each); the first
        spawn of a batch keeps the whole budget because its budget was fixed before any
        sibling committed — the same spawn-fixed limitation as sibling exits.
        """
        return max(1, self._io_capacity // max(1, len(self._children) + self._spawning))

    def _hard_wall_s(self, env: Mapping[str, str]) -> float | None:
        """The worker's hard wall for this run: ``deadline_s + STREAM_GRACE_S + margin``.

        The child enforces ``deadline_s`` in-process (publishing ``Terminated(timed_out)``)
        and then waits out ``STREAM_GRACE_S`` before purging its run subject, so a
        well-behaved child exits by ``deadline_s + STREAM_GRACE_S``. Past the wall the
        child is hung and the worker SIGTERMs, then SIGKILLs — this replaces
        ``activeDeadlineSeconds``. A message with no deadline (the codec always writes
        one) is unbounded, mirroring the child's own reading.
        """
        # An unreadable deadline reads as an absent one — unbounded, exactly as the
        # docstring above says a message with no deadline is. Nothing is lost by deferring:
        # the child re-reads the same value and `runner.main._deadline_from_env` REFUSES a
        # malformed one, so such a run fails fast with its own terminal frame.
        deadline_s = _float_or_none(env.get(job_env.JOB_DEADLINE_S))
        if deadline_s is None:
            return None
        # WHY the grace falls back to the DEFAULT rather than going unbounded like the
        # deadline: it is an additive teardown allowance, so the shipped value keeps the
        # wall meaningful, where dropping the wall entirely would leave a hung child
        # unbounded over one malformed field the run never depends on.
        grace_s = _float_or_none(env.get(job_env.STREAM_GRACE_S))
        if grace_s is None:
            grace_s = job_env.DEFAULT_STREAM_GRACE_S
        return deadline_s + grace_s + self._deadline_margin_s

    async def _wait_for_child(
        self, proc: _ChildProcess, hard_wall_s: float | None, *, topic: str | None = None
    ) -> str:
        """Wait for the child to exit, bounded by the hard wall; return how it ended.

        ``"finished"`` — the child exited on its own. ``"draining"`` — the drain handler
        fired (the supervisor terminated THIS child): it exited from the SIGTERM within the
        kill grace, or had to be SIGKILL'd. ``"deadline"`` — the hard wall expired and the
        worker killed it. ``"memory"`` — the run's resident memory went past its budget
        (OME-1607) and the worker killed it, the same SIGTERM-then-SIGKILL as the wall.
        """
        wait_task = asyncio.create_task(proc.wait())
        term_task = asyncio.create_task(self._terminating.wait())
        memory_task = self._memory.watch(getattr(proc, "pid", None)) if topic else None
        try:
            done, _ = await asyncio.wait(
                {task for task in (wait_task, term_task, memory_task) if task is not None},
                timeout=hard_wall_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            await _cancel_quietly(term_task, memory_task)
        if term_task in done:
            # Checked BEFORE `wait_task in done`, deliberately: when BOTH completed — the
            # drain fired and the child exited in the same scheduling batch — the exit is
            # the drain's doing (or landed microseconds before its SIGTERM, which is
            # operationally the same event). Reading that race as a natural "finished"
            # would hand the classifier a drain kill as the child's own exit, and a child
            # that dies from the SIGTERM (rc -15) would be published as a failure.
            return await self._finish_drained(proc, wait_task)
        if wait_task in done:
            # Checked BEFORE the memory watch: a child that ended in the same batch as a
            # breach ended on its own, and its own frame stands.
            await wait_task
            return "finished"
        # The hard wall expired, or the run went over its resident budget: SIGTERM, then
        # SIGKILL — one kill path for both.
        await _cancel_quietly(wait_task)
        await self._kill_with_grace(proc)
        outcome = "deadline"
        if (
            memory_task is not None
            and memory_task in done
            and not memory_task.cancelled()
            and memory_task.exception() is None
            and topic is not None
        ):
            reading = memory_task.result()
            self._memory.record_breach(topic, reading)
            logger.warning(
                "run %s used %d bytes of resident memory, over its budget of %s; stopped it",
                topic,
                reading,
                self._memory.resident_budget_bytes,
            )
            outcome = "memory"
        return outcome

    async def _finish_drained(self, proc: _ChildProcess, wait_task: asyncio.Task[int]) -> str:
        """The drain phase fired for THIS child: let it exit within the kill grace, or kill it.

        Its phase-2 pass SIGTERMs every child still registered, within one poll of it
        appearing (review follow-up), and the child that ignores the SIGTERM gets the
        kill-grace backstop below.
        """
        try:
            await asyncio.wait_for(wait_task, timeout=self._kill_grace_s)
        except TimeoutError:
            # WHY a FRESH `proc.wait()` and not `await wait_task`: `wait_for`
            # CANCELLED `wait_task` when it timed out, and awaiting a cancelled
            # task re-raises `CancelledError` — which would abort `supervise`
            # before the `Terminated(stopped, worker_draining)` frame and the ack,
            # and the run would redeliver and execute twice. Reap on a new wait,
            # the same shape `_kill_with_grace` uses.
            proc.kill()
        await proc.wait()
        return "draining"

    async def _kill_with_grace(self, proc: _ChildProcess) -> None:
        """SIGTERM, then SIGKILL after ``kill_grace_s`` — the hard-wall backstop."""
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=self._kill_grace_s)
        except TimeoutError:
            proc.kill()
            await proc.wait()

    def _classify(
        self, outcome: str, returncode: int | None, topic: str
    ) -> tuple[TerminalStatus, str, str] | None:
        """The named terminal frame the worker must publish for a child that published none.

        Returns ``(status, code, message)``, or ``None`` when the worker must add
        nothing: a clean exit means the child's own teardown already put a terminal frame
        on the subject (or purged it, keeping that frame), so a second one would be a
        duplicate.
        """
        if outcome == "deadline":
            status, code, message = (
                "timed_out",
                DEADLINE_EXCEEDED,
                "the run exceeded its deadline and was killed",
            )
        elif outcome == "draining":
            # WHY `outcome` alone and not `or self._draining.is_set()`: the drain flag is
            # GLOBAL — set for the whole grace window, while unrelated children keep exiting
            # for their OWN reasons (an OOM, a crash) inside that window. Trusting the flag
            # relabeled every such exit as a benign drain-stop, masking real failures during
            # rolling deploys — precisely when someone is watching deploy health. The
            # drain-caused kills are exactly the ones `_wait_for_child` reports as
            # `"draining"` (it saw the drain fire for THIS child); that causality is the
            # classifier's only input.
            # WHY failed for a prepared GET (Unit 6, C14): only its owner's stop ends it
            # stopped; a drain is this worker not finishing it.
            status, code, message = (
                "failed" if topic in self._prepared_gets else "stopped",
                WORKER_DRAINING,
                "the worker is draining; the run was stopped",
            )
        elif topic in self._cancelled and returncode is not None and returncode < 0:
            # A control request SIGTERM'd this child (OME-1090): the death is a cancel, not
            # a kill. A child that exited 0 on its own before the request landed is NOT
            # classified here — its own terminal frame stands.
            status, code, message = (
                "stopped",
                CANCELLED,
                "the run was cancelled by its owner",
            )
        elif returncode == 0:
            return None
        elif returncode == 137:
            status, code, message = (
                "failed",
                OOM_KILLED,
                "the run was killed for exceeding its memory budget",
            )
        elif returncode is not None and returncode < 0:
            status, code, message = (
                "failed",
                KILLED,
                f"the run was killed by signal {-returncode}",
            )
        else:
            status, code, message = (
                "failed",
                CHILD_EXITED,
                # The address-space backstop (RLIMIT_AS) may be the cause: the code stays
                # `child_exited` (Linux CI pins it); the note names the cause and the value.
                f"the run exited with status {returncode}{self._memory.exit_note(topic)}",
            )
        return status, code, message

    # --- the child's side channels --------------------------------------------------------

    async def _heartbeat(self, msg: ClaimedMessage, topic: str) -> None:
        """Extend the claimed message's ack_wait while its child runs.

        Without this, a run longer than the queue's ``ack_wait`` (60s) would be
        redelivered mid-run and a second worker would fork a SECOND child for it. The
        heartbeat is cancelled the moment the child exits.

        CORRECTION (OME-1089): this docstring used to claim the redelivery was harmless
        because "a second worker would claim it, see the run's own frames on the stream, and
        ack it away". The code has never done that — `_terminal_frame_exists` matches only a
        `TerminatedEvent`, and a RUNNING run's stream tail is a Span or a Log, so the gate
        admits it. The heartbeat is therefore the FIRST line of defence, not a nicety, and
        `_owner_elsewhere` is the second: the cross-pod probe that actually answers "is this
        run executing somewhere else?" when a sustained broker outage has starved this loop
        for longer than `ack_wait`.
        """
        while True:
            await asyncio.sleep(self._heartbeat_interval_s)
            try:
                await msg.in_progress()
            except asyncio.CancelledError:
                raise  # the run is over — the supervisor cancelled this task
            except Exception:
                # A transient broker failure (a connection blip, a protocol error) must not
                # kill the heartbeat: the task dying here means the ack_wait runs out, the
                # message is redelivered mid-run, and a second worker double-runs it — the
                # exact outcome the heartbeat exists to prevent. Log and keep the loop; the
                # broker recovers or the run ends, and either way the next extension retries.
                logger.exception("heartbeat extension failed for %s; retrying next interval", topic)

    async def _forward_output(self, proc: _ChildProcess, topic: str) -> None:
        """Forward the child's stdout/stderr to the worker's log, topic-bound.

        The child's own logs are the operator's view of a run that is not the stream, and
        they must be attributable to the run. The worker adds no logging of its own about
        the expression — ``runner/main.py`` already logs its length rather than its
        content (OME-990), and the worker must not undo that.
        """

        async def _drain(stream: Any, level: int) -> None:
            if stream is None:
                return
            while True:
                line = await stream.readline()
                if not line:
                    return
                if level == logging.WARNING:
                    self._memory.note_stderr(topic, line)
                logger.log(
                    level, "run output topic=%s %s", topic, line.decode(errors="replace").rstrip()
                )

        await asyncio.gather(
            _drain(proc.stdout, logging.INFO),
            _drain(proc.stderr, logging.WARNING),
        )

    async def _publish_terminal(
        self, topic: str, status: TerminalStatus, code: str, message: str, *, started: bool = True
    ) -> None:
        """Publish a named terminal frame to the run's subject.

        The frame is a root frame: its ``source`` is the run's ROOT node (`RUN_ROOT_NODE`, the
        node the child's `lifecycle.run` publishes under), so a client attached to the run sees it
        as the run's outcome. The transport source ``/trace/<topic>`` is NOT the root — a client
        ignores a terminal from it and keeps waiting (OME-1607).

        ``started=False`` is for a FIRST delivery that never reached a child (expired in the
        queue, a refused spec, a cancel before the child existed): no root node was ever
        published, so the frame keeps the transport source, and a client of such a run ends on the
        first terminal it reads. A redelivery passes ``started=True``: the earlier delivery's
        child may have published the root before its worker died, and a client that saw it waits
        for a root terminal.

        This is an UNSEQUENCED frame (I-EV3):
        `JetStreamPublisher.publish_next` reads the subject's last frame and appends this one
        at `last + 1` under `Nats-Expected-Last-Subject-Sequence` — the broker no longer
        assigns the sequence — so the client's replay cursor advances past it exactly as it
        would past the child's own terminal frame.

        INVARIANT (Unit 6, C14): no worker writes a prepared root GET's terminal. Its ending is
        proposed to the App, which appends the kind it commits.
        """
        self._endings[topic] = str(status)  # the `run finished` outcome (OME-1924)
        held = self._prepared_gets.get(topic)
        if held is not None:
            await self._proposals.propose(topic, held, CandidateOutcome(status, code))
            return
        if self._metrics is not None:
            self._metrics.terminals.labels(code=code).inc()
        await self._publisher.ensure_stream(topic)
        landed = await publish_landed(
            self._publisher,
            topic,
            TerminatedEvent(
                id=uuid.uuid4().hex,
                source=source_for(topic, RUN_ROOT_NODE) if started else source_for(topic),
                subject=topic,
                time=datetime.now(UTC),
                data=TerminatedData(
                    status=status,
                    error=ErrorInfo(code=code, message=message, permanent=code in _PERMANENT_CODES),
                ),
            ),
        )
        await self._publisher.flush()
        # INVARIANT (spec R3): the worker's own outcome, with no cost, only when its frame is
        # the run's. A child that reported first already published its own frame.
        if landed:
            await self._send_outcome(topic, CandidateOutcome(status, code))

    async def _publish_ending(
        self,
        topic: str,
        classification: tuple[TerminalStatus, str, str] | None,
        proc: _ChildProcess,
    ) -> None:
        """The run's terminal frame when the child wrote none, then the child's own outcome.

        A prepared root GET gets neither: one proposal for the exit (Unit 6, C14).
        """
        held = self._prepared_gets.get(topic)
        if held is not None:
            child = await self._child_outcome(topic, proc)
            ending = exit_proposal(child, classification, clean_exit=CHILD_EXITED)
            self._endings[topic] = str(ending.status)
            await self._proposals.propose(topic, held, ending)
            return
        if classification is not None:
            self._endings[topic] = str(classification[0])
        await self._publish_if_needed(topic, classification)
        await self._publish_settlement(topic, proc)

    async def _publish_settlement(self, topic: str, proc: _ChildProcess) -> None:
        """Publish the outcome the child reported on its control pipe, if it sent one.

        The child sends it only when its own frames reached the stream, so the outcome follows
        the frame the Client reads (spec R3). A child that died first sent none.
        """
        outcome = await self._child_outcome(topic, proc)
        if outcome is not None:
            # The child's own verdict is the ending on-call reads (OME-1924), over the
            # worker's classification of the exit.
            self._endings[topic] = str(outcome.status)
            await self._send_outcome(topic, outcome)

    async def _send_outcome(self, topic: str, outcome: CandidateOutcome) -> None:
        """Publish a Candidate's outcome: a driver-started run's with retries (E5 P2 spec R6),
        any other's once, as before."""
        if self._outcome_retries is not None and topic in self._driver_topics:
            await self._outcome_retries.publish(topic, outcome)
        else:
            await publish_outcome(self._outcomes, topic, outcome)

    async def drain_outcomes(self, grace_s: float) -> None:
        """Let the outcomes still being retried land within ``grace_s``, then stop them."""
        if self._outcome_retries is not None:
            await self._outcome_retries.drain(grace_s)

    async def _child_outcome(self, topic: str, proc: _ChildProcess) -> CandidateOutcome | None:
        settlement = getattr(self._launcher, "settlement", None)
        settled = None if self._outcomes is None or settlement is None else await settlement(proc)
        if settled is None:
            return None
        try:
            status = cast(OutcomeStatus, settled.status)
            # E5 P2 spec §4.3: the child's record, as it cut it to fit, rides the outcome; so does
            # its frame's permanence (C14), for a prepared GET's frame the App appends.
            return CandidateOutcome(
                status,
                settled.error_code,
                settled.cost_usd,
                settled.finished_at,
                settled.record,
                permanent=settled.permanent,
            )
        except ValueError as exc:
            logger.warning("the child of %s reported an outcome no run can have: %r", topic, exc)
            return None


def _exclusive(msg: ClaimedMessage) -> bool:
    """Whether the Engine's driver sent this start (E5 P2 spec D7). Safe: `_topic_or_settle`
    already decoded the same bytes."""
    return job_env.exclusive_from_env(decode_message(msg.data))


__all__ = [
    "CANCELLED",
    "CHILD_EXITED",
    "DEADLINE_EXCEEDED",
    "DEADLINE_MARGIN_S",
    "HEARTBEAT_INTERVAL_S",
    "KILL_GRACE_S",
    "KILLED",
    "MEMORY_BUDGET_EXCEEDED",
    "OOM_KILLED",
    "OWNERSHIP_PROBE_TIMEOUT_S",
    "QUEUE_EXPIRED",
    "RunSupervisor",
    "SPAWN_FAILED",
    "WORKER_DRAINING",
    "WORKER_LOST",
]
