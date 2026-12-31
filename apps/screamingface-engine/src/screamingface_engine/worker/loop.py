"""The worker's claim loop (OME-1089): a slot pool that pulls runs from the durable
queue and supervises each as a child process.

The loop is deliberately small: it owns the slot accounting (the worker's only shared
mutable state), the pull cadence, and the drain path. Everything about ONE run — the
dedupe check, the spawn, the heartbeats, the hard wall, the terminal frame — lives in
:class:`screamingface_engine.worker.supervisor.RunSupervisor`, so the loop reads as what
it is: claim up to the free slots, hand each message to a supervisor, and on SIGTERM
stop claiming and let the children drain.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

import nats

from screamingface_engine.candidate_outcomes import CandidateOutcomeStream
from screamingface_engine.config import Settings

if (
    TYPE_CHECKING
):  # the adapters are imported lazily at runtime; only the annotation needs the names
    from screamingface_engine.adapters.jetstream import JetStreamPublisher
    from screamingface_engine.runner_queue import RunQueue
from screamingface_engine.runner_queue import UNDECODABLE_BODY_ERRORS, topic_of_message
from screamingface_engine.subjects import (
    CLAIM_SUBJECT_PREFIX,
    CONTROL_SUBJECT_PREFIX,
    OWNERSHIP_SUBJECT_PREFIX,
)
from screamingface_engine.topic_claims import TopicClaims
from screamingface_engine.worker.deletion_cost import DeletionCostPublisher, PodCostWriter
from screamingface_engine.worker.kube_pod import build_pod_cost_writer
from screamingface_engine.worker.metrics import (
    WorkerMetrics,
    build_worker_metrics,
    register_events_publish_conflicts_metrics,
    register_outcome_stream_metrics,
)
from screamingface_engine.worker.outcome_retry import OutcomeRetries
from screamingface_engine.worker.prepared_start import BEGIN_BUDGET_S, PreparedBegin, PreparedStarts
from screamingface_engine.worker.slot_report import SlotReportPublisher
from screamingface_engine.worker.supervisor import (
    DEADLINE_MARGIN_S,
    HEARTBEAT_INTERVAL_S,
    KILL_GRACE_S,
    OWNERSHIP_PROBE_TIMEOUT_S,
    ClaimedMessage,
    RunSupervisor,
    _ChildProcess,
    _Publisher,
    derived_heartbeat_interval_s,
)
from screamingface_engine.worker.topic_claim import DEFAULT_CLAIM_BUDGET_S, ClaimGate
from screamingface_engine.worker.warm_pool import WarmChildPool, process_spawner
from screamingface_engine.world.config import config_file_digest
from url4.streaming.protocol import TerminatedEvent

logger = logging.getLogger(__name__)

# How long a pull waits for the first message before the loop re-checks the drain signal.
# Short on purpose: the drain signal is only noticed between pulls, so a long timeout
# would delay a drain by that long.
PULL_TIMEOUT_S = 5.0
# How often the drain phase re-checks whether the in-flight children have finished.
_DRAIN_POLL_S = 0.05
# The least time a drain gives the outcomes still being retried (E5 P2 spec R6), even when its
# runs used the whole grace. WHY 10: inside the chart's 15 s terminal-publish budget, which the
# pod's termination grace adds after `drainGraceS` and the kill grace
# (`deployment-runner.yaml`), so the kubelet does not cut it short.
OUTCOME_DRAIN_FLOOR_S = 10.0


# How often a pull that failed on a transient broker error is retried. Short: the claim
# loop is only blocked for the retry, and a broker that is down fails the NEXT connect too —
# this is a backoff, not the recovery mechanism.
_PULL_RETRY_S = 1.0


class _Queue(Protocol):
    """The slice of ``RunQueue`` the worker uses."""

    async def pull(self, batch: int, timeout_s: float) -> Sequence[ClaimedMessage]: ...

    async def release_held(self) -> int: ...


@runtime_checkable
class _ConsumerReconciler(Protocol):
    """The optional slice of ``RunQueue`` a starting worker uses to bring the bucket
    consumers' ``max_ack_pending`` to its configured value (OME-1314).

    WHY separate from ``_Queue``: test fakes implement ``_Queue`` and must keep working; a
    queue without this method is simply not reconciled.
    """

    async def reconcile_consumers(self) -> int: ...


class _ControlMessage(Protocol):
    """The slice of ``nats.aio.msg.Msg`` the control loop uses."""

    subject: str
    data: bytes

    async def respond(self, data: bytes) -> None: ...


class _ControlSubscription(Protocol):
    """The slice of ``nats.aio.subscription.Subscription`` the control loop uses."""

    @property
    def messages(self) -> AsyncIterator[_ControlMessage]: ...


class _Control(Protocol):
    """The slice of a core NATS client the worker's control channels use.

    ``request`` is the CLIENT side of the cross-pod ownership probe (OME-1089): the
    supervisor asks `url4.runown.<topic>` whether another pod is executing a redelivered
    run. Declared here rather than on a second injected client because the worker already
    holds exactly one core-NATS connection for `url4.runctl.*` and both channels are the
    same connection's business — see `adapters.queue_runner._ControlClient` for the App's
    identical slice of the same client.
    """

    async def subscribe(self, subject: str) -> _ControlSubscription: ...

    async def request(self, subject: str, payload: bytes, *, timeout: float) -> Any: ...


def _terminate_child(proc: _ChildProcess) -> None:
    """SIGTERM ``proc`` unless it has already exited.

    WHY the guard (review follow-up V-1): `_release_child` removes a finished child only AFTER
    its publish and ack round trips, so an EXITED child is routinely still registered when a
    stop or the drain reaches it, and `terminate()` on one is NOT harmless. A real transport
    raises `ProcessLookupError` (an `OSError`) from `_check_proc` once the process is reaped;
    unsuppressed it escapes into the worker's shared TaskGroup and kills every sibling's live
    child, the P2-1 cascade. A child whose exit was observed is skipped outright; one reaped in
    the window before the watcher fires (returncode still None) is suppressed.
    """
    if proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        proc.terminate()


class Worker:
    """The slot pool: claim runs from the queue, supervise each as a child process.

    ``queue`` and ``publisher`` are injected (the composition root builds the real
    ``RunQueue`` and ``JetStreamPublisher``; tests hand in fakes). ``spawn`` defaults to
    ``asyncio.create_subprocess_exec`` and is injectable so tests can hand in a fake
    process.
    """

    def __init__(
        self,
        *,
        queue: _Queue,
        publisher: _Publisher,
        slots: int,
        drain_grace_s: float,
        io_capacity: int,
        memory_budget_bytes: int,
        resident_budget_bytes: int | None = None,
        spawn: Callable[..., Awaitable[_ChildProcess]] | None = None,
        warm_children: int = 0,
        reclaim: Callable[[str], Awaitable[None]] | None = None,
        trim_retained: Callable[[str], Awaitable[None]] | None = None,
        control: _Control | None = None,
        pull_timeout_s: float = PULL_TIMEOUT_S,
        heartbeat_interval_s: float = HEARTBEAT_INTERVAL_S,
        deadline_margin_s: float = DEADLINE_MARGIN_S,
        kill_grace_s: float = KILL_GRACE_S,
        ownership_probe_timeout_s: float = OWNERSHIP_PROBE_TIMEOUT_S,
        metrics: WorkerMetrics | None = None,
        world_digest: str | None = None,
        outcomes: CandidateOutcomeStream | None = None,
        deletion_cost: DeletionCostPublisher | None = None,
        slot_report: SlotReportPublisher | None = None,
        claims: TopicClaims | None = None,
        topic_claim_budget_s: float = DEFAULT_CLAIM_BUDGET_S,
        prepared: PreparedStarts | None = None,
    ) -> None:
        if slots < 1:
            raise ValueError(f"worker slots must be >= 1, got {slots}")
        self._queue = queue
        self._publisher = publisher
        self._slots = slots
        self._drain_grace_s = drain_grace_s
        self._pull_timeout_s = pull_timeout_s
        # The worker's Prometheus metrics (OME-1092). `None` (tests, or a worker built
        # without the composition root) builds a fresh instance on its own registry, so
        # nothing here ever touches a shared registry.
        self._metrics = metrics if metrics is not None else build_worker_metrics()
        self._metrics.slots_total.set(slots)
        # FEATURE (OME-1931): the pod-deletion-cost publisher. `None` (the default, and the
        # feature off) writes nothing; the busy-slot gauge is unchanged either way.
        # FEATURE (OME-2133): the slot-report publisher. `None` (the default) publishes nothing.
        self._deletion_cost, self._slot_report = deletion_cost, slot_report
        # The writer task; cancelled at the drain signal (spec D2), awaited and closed at exit.
        self._cost_task: asyncio.Task[None] | None = None
        # The run-control channel (OME-1090): a core NATS client subscribed to
        # `url4.runctl.*` — and, since OME-1089, to `url4.runown.*` as well. `None` disables
        # both loops AND the ownership probe (tests that do not exercise cancellation).
        self._control = control
        # This worker POD's identity (OME-1089), minted per process and sent as the payload
        # of every ownership probe.
        #
        # WHY it exists: this worker is itself subscribed to `url4.runown.*`, and a claim
        # registers its topic in `_starting` BEFORE the probe goes out — so without an id on
        # the wire a pod would answer its OWN probe, veto its own claim, and the run would
        # never execute anywhere (a redelivery-after-crash deadlock). `_handle_ownership`
        # drops any probe carrying this id.
        self._worker_id = uuid.uuid4().hex
        # The drain signal: set by SIGTERM/SIGINT (or by a test). The claim loop stops
        # pulling once it is set; the supervisors read it to classify a drain termination.
        self._draining = asyncio.Event()
        # Set by the drain phase AFTER `drain_grace_s` has elapsed, the moment it SIGTERMs
        # the remaining children. A supervisor waiting on a child that ignores SIGTERM
        # wakes on this and SIGKILLs instead of waiting out the hard wall.
        self._terminating = asyncio.Event()
        # Set when the drain phase has COMPLETED (the grace window elapsed, the remaining
        # children were SIGTERM'd, and the pool is empty). The control loop exits on THIS
        # rather than on `_draining` (review follow-up P2-12): with the signal only, every
        # `url4.runctl.*` request in the drain window went unanswered — see `_control_loop`.
        self._drained = asyncio.Event()
        # The live children, shared with the supervisors: the drain phase reads it to know
        # when the pool has drained, and SIGTERMs whatever is left.
        self._children: set[_ChildProcess] = set()
        # The topic → child index (OME-1090): the control loop reads it to find the owner
        # of a run; the supervisors maintain it alongside `_children`.
        self._children_by_topic: dict[str, _ChildProcess] = {}
        # Topics a control request has cancelled (OME-1090): the control loop adds a topic
        # before SIGTERMing its child; the supervisors read it to classify the death.
        self._cancelled: set[str] = set()
        # Runs this worker has CLAIMED but not yet spawned (OME-1090): the control loop
        # answers from here while a run is starting, so a cancel that lands in the spawn
        # window gets a reply (and the App writes no tombstone) instead of being ignored
        # until the child has run to completion — two terminal frames. The claim loop
        # registers a topic BEFORE creating the supervisor task (closing the scheduling
        # gap), and the supervisor clears it once the child registers (or fails to).
        self._starting: set[str] = set()
        # The topics whose claim this worker won (E5 P2 spec R3), from the win until the claim
        # is marked finished: `_handle_claim` answers a contender from here, never from
        # `_starting`, which holds a topic before any claim.
        self._claimed: set[str] = set()
        # The in-flight supervisor tasks — the slot accounting. asyncio is single-threaded,
        # so no lock is needed; the fetch batch is computed from the free slots below.
        self._active: set[asyncio.Task[None]] = set()
        # WHY the pool only when no `spawn` is injected: `spawn` is the supervisor's test seam
        # (a fake process with a whole cold environment). Production has no `spawn`, and every
        # run goes through the warm child pool — `warm_children=0` included, which spawns on
        # the claim through the same READY/spec/ACK protocol (PRD 03).
        self._pool: WarmChildPool | None = None
        if spawn is None:
            self._pool = WarmChildPool(
                spawn_warm=process_spawner(
                    asyncio.create_subprocess_exec,
                    memory_budget_bytes=memory_budget_bytes,
                    environ=os.environ,
                    worker_reclaims=reclaim is not None,
                ),
                size=min(warm_children, slots),
                slots=slots,
                busy=lambda: len(self._active),
                metrics=self._metrics,
            )
        self._supervisor = RunSupervisor(
            publisher=publisher,
            spawn=spawn,
            launcher=self._pool,
            # The pool's children leave their subject to the worker (RECLAIM_OWNER).
            reclaim=reclaim if self._pool is not None else None,
            # Ungated: the supervisor only trims on its reclaim path, which `reclaim` gates.
            trim_retained=trim_retained,
            memory_budget_bytes=memory_budget_bytes,
            resident_budget_bytes=resident_budget_bytes,
            io_capacity=io_capacity,
            draining=self._draining,
            terminating=self._terminating,
            children=self._children,
            children_by_topic=self._children_by_topic,
            cancelled=self._cancelled,
            starting=self._starting,
            control=control,
            worker_id=self._worker_id,
            heartbeat_interval_s=heartbeat_interval_s,
            deadline_margin_s=deadline_margin_s,
            kill_grace_s=kill_grace_s,
            ownership_probe_timeout_s=ownership_probe_timeout_s,
            metrics=self._metrics,
            world_digest=world_digest,
            outcomes=outcomes,
            outcome_retries=(
                None if outcomes is None else OutcomeRetries(outcomes, metrics=self._metrics)
            ),
            claim_gate=(
                None
                if claims is None
                else ClaimGate(
                    claims=claims,
                    worker_id=self._worker_id,
                    ask=control,
                    ended=self._ended,
                    claimed=self._claimed,
                    budget_s=topic_claim_budget_s,
                )
            ),
            prepared=prepared,
        )

    async def run(self) -> None:
        """Run the worker until the drain signal, then drain and exit.

        The supervisors live in a ``TaskGroup`` so a failure cancels siblings
        deterministically: one run's supervision blowing up (a broker error, a bug) stops
        the pool rather than leaving the other runs unsupervised.
        """
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self._draining.set)
        if self._pool is not None:
            self._pool.start()
        cost_task = self._start_deletion_cost()
        slot_task = self._start_slot_report()
        try:
            # FEATURE (OME-1314, spec D2): apply the configured `max_ack_pending` to the
            # existing bucket consumers ONCE, at start. INVARIANT: never on the subscription
            # re-bind, so old pods draining through a rollout never write and new pods write
            # once, all with the same value. `reconcile_consumers` never raises.
            if isinstance(self._queue, _ConsumerReconciler):
                await self._queue.reconcile_consumers()
            async with asyncio.TaskGroup() as tg:
                tg.create_task(self._claim_loop(tg))
                if self._control is not None:
                    tg.create_task(self._control_loop(tg))
                    tg.create_task(self._ownership_loop())
                    tg.create_task(
                        self._serve_subject(f"{CLAIM_SUBJECT_PREFIX}.*", self._handle_claim)
                    )
        finally:
            await self._stop_deletion_cost(cost_task)
            await self._stop_slot_report(slot_task)
            self._supervisor.cancel_reclaims()
            if self._pool is not None:
                await self._pool.drain()
            for sig in (signal.SIGTERM, signal.SIGINT):
                loop.remove_signal_handler(sig)

    def _start_deletion_cost(self) -> asyncio.Task[None] | None:
        """Start the pod-deletion-cost writer task, after one start write (OME-1931)."""
        if self._deletion_cost is None:
            return None
        # Spec D2, the start write: a container restart keeps the pod and its OLD annotation, and
        # the worker cannot read it (no `get` verb), so it writes the current count (usually 0).
        self._deletion_cost.notify(len(self._active))
        # INVARIANT (spec D3): its own task, NOT in the supervisors' TaskGroup, so a writer
        # failure can never cancel a run.
        self._cost_task = asyncio.create_task(self._deletion_cost.run())
        return self._cost_task

    async def _stop_deletion_cost(self, task: asyncio.Task[None] | None) -> None:
        """Cancel the writer task and close the writer. Never raises."""
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if self._deletion_cost is not None:
            await self._deletion_cost.aclose()

    def _start_slot_report(self) -> asyncio.Task[None] | None:
        """Start the slot-report task, after one start report (OME-2133)."""
        if self._slot_report is None:
            return None
        self._slot_report.notify(len(self._active))
        # INVARIANT (spec D2): its own task, NOT in the supervisors' TaskGroup, so a publish
        # failure can never cancel a run.
        return asyncio.create_task(self._slot_report.run())

    async def _stop_slot_report(self, task: asyncio.Task[None] | None) -> None:
        """Cancel the report task and send the `gone` report. Never raises."""
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if self._slot_report is not None:
            await self._slot_report.aclose()

    def _reports_at_drain(self) -> None:
        """What the two publishers do at the drain signal. Sync, cannot raise."""
        # OME-1931 spec D2: no write after the drain signal. Cancel the writer task NOW:
        # Worker.run's finally runs only after the drain (up to drainGraceS), and until then a
        # paced write or a retry of a failed write would still go out.
        if self._cost_task is not None:
            self._cost_task.cancel()
        # FEATURE (OME-2133, spec D2): the slot report says `draining` from here on. Its task
        # keeps running through the drain, so the refresh goes on.
        if self._slot_report is not None:
            self._slot_report.set_draining()

    async def _claim_loop(self, tg: asyncio.TaskGroup) -> None:
        """Claim runs from the queue and supervise them, until the drain signal.

        INVARIANT: the fetch batch is computed from FREE slots — ``worker_slots`` minus
        the supervisors in flight — so the worker never holds more unacked messages than
        it can run, and never starves sibling pull consumers by fetching more than the
        pool can hold. When every slot is busy the loop waits for a supervisor to finish
        before pulling again.
        """
        while not self._draining.is_set():
            free = self._slots - len(self._active)
            if free <= 0:
                if self._active:
                    await self._await_free_slot()
                continue
            pull_started = time.monotonic()
            # The loop-liveness signal: stamped on every pull ATTEMPT, before the await —
            # a loop wedged inside a pull (or never reaching one) stops advancing this
            # gauge while the scrape thread stays healthy. See the gauge's docstring for
            # the alert shape.
            self._metrics.last_claim_attempt.set(time.time())
            try:
                msgs = await self._queue.pull(free, timeout_s=self._pull_timeout_s)
            except Exception as exc:
                # WHY a local catch and not a crash (review follow-up N-3): `pull` wraps
                # the broker calls — the fetch itself and the `ensure_stream` it guards —
                # and a transient broker error escaping here would land in the shared
                # TaskGroup and cancel every co-located supervisor, SIGKILLing N healthy
                # children: the same cascade as the supervisor's own guarded reads,
                # reached from the claim side. Log and retry; if the loop is genuinely
                # wedged, the claim-liveness gauge stops advancing and the operator's
                # alert fires. `CancelledError` is a `BaseException` and passes through,
                # so a shutdown still lands.
                logger.warning("queue pull failed with %r; retrying in %.1fs", exc, _PULL_RETRY_S)
                # V-5: the failure counter is the alert lever the liveness stamp cannot
                # be — the stamp advances on every ATTEMPT, so a pull that keeps failing
                # (or silently returning nothing) still looks alive. A rising counter is
                # the operator's signal that the worker's broker path needs attention.
                self._metrics.pull_failures_total.inc()
                await asyncio.sleep(_PULL_RETRY_S)
                continue
            self._metrics.claim_latency_s.observe(time.monotonic() - pull_started)
            for msg in msgs:
                # Register the run as STARTING before the supervisor task exists: a cancel
                # that arrives while the claim loop is between pulls must find the topic,
                # or the control loop ignores it and the App tombstones a run this worker
                # is about to own (two terminal frames — the race OME-1090's fix closes).
                # INVARIANT: the decode is SUPPRESSED here and settled in `supervise`. This
                # line runs on the claim loop's own stack, inside the shared TaskGroup, so
                # an undecodable body raising here cancels every co-located supervisor and
                # SIGKILLs each one's live child — the cascade the guarded `pull` above
                # exists to prevent, reached one line later. A body with no readable topic
                # has no run to register and nothing to cancel, so skipping the
                # registration is not merely safe, it is the correct entry.
                with contextlib.suppress(*UNDECODABLE_BODY_ERRORS):
                    self._starting.add(topic_of_message(msg.data))
                task = tg.create_task(self._supervisor.supervise(msg))
                self._active.add(task)
                task.add_done_callback(self._on_task_done)
            # WHY the busy-slot gauge is set AFTER the add loop, not before (review
            # follow-up): the old order reported the pre-claim count in the window between
            # the pull returning and the tasks registering — a scrape landing there during a
            # bursty claim under-reported utilization by the just-claimed batch, biasing
            # capacity dashboards LOW at the moments of highest throughput.
            self._report_busy()
        self._reports_at_drain()
        await self._drain()

    async def _await_free_slot(self) -> None:
        """Block until a supervisor finishes or the drain signal fires.

        The drain signal is in the race so a FULL pool cannot deadlock the drain: the
        supervisors would never finish on their own, and the drain handler runs only
        after this loop exits. Any tasks that completed alongside the winner are
        reaped here — `_on_task_done` will also fire for them, and `discard` is
        idempotent."""
        drain_task = asyncio.create_task(self._draining.wait())
        try:
            done, _ = await asyncio.wait(
                {*self._active, drain_task}, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            # INVARIANT (OME-2094): join the waiter but keep the CALLER's cancel. A suppressed
            # await swallowed it, and after a TaskGroup's one abort the claim loop pulled forever.
            drain_task.cancel()
            await asyncio.gather(drain_task, return_exceptions=True)
            if not drain_task.cancelled():
                drain_task.result()
        for task in done:
            self._active.discard(task)
        if self._pool is not None:
            self._pool.wake()

    async def _release_held(self) -> None:
        try:
            await self._queue.release_held()
        except Exception:  # a broker blip must not stop the drain; ack_wait still returns them
            logger.warning("could not give back buffered queue messages", exc_info=True)

    def _report_busy(self) -> None:
        """Publish the busy slot count: the gauge, the pod-deletion-cost (OME-1931), and the
        slot report (OME-2133)."""
        busy = len(self._active)
        self._metrics.slots_busy.set(busy)
        # Spec D2: no write after the drain signal (the pod is in deletion; the cost has no
        # effect). Spec D3: `notify` is sync and cannot raise, so this never delays a claim.
        if self._deletion_cost is not None and not self._draining.is_set():
            self._deletion_cost.notify(busy)
        # WHY no draining check here, unlike the deletion cost: a draining runner still reports,
        # so operators see the runs on a Terminating pod (spec D2).
        if self._slot_report is not None:
            self._slot_report.notify(busy)

    def _on_task_done(self, task: asyncio.Task[None]) -> None:
        """Drop a finished supervisor task, refresh the busy-slot gauge and the pod-deletion-cost,
        and let the warm pool refill into the freed slot."""
        self._active.discard(task)
        self._report_busy()
        if self._pool is not None:
            self._pool.wake()

    async def _control_loop(self, tg: asyncio.TaskGroup) -> None:
        """Serve run-control requests: only the owner of a run replies, and it SIGTERMs
        its child (OME-1090).

        Every worker subscribes to ``url4.runctl.*``; a request for a topic this worker
        does not own is ignored — no reply — so the App's short timeout reads "not
        running here" and falls back to the tombstone. A request for an owned topic is
        answered (the App then writes nothing) and the child is SIGTERM'd; the supervisor
        classifies the death as a cancel and publishes ``Terminated(stopped)``.

        INVARIANT: the loop EXITS when the drain phase has COMPLETED — not the moment the
        drain signal arrives (review follow-up P2-12). The subscription's iterator only
        ends when the CONNECTION closes, and `run_worker` closes the control connection
        only after `Worker.run()` returns — so a loop that merely awaits the next message
        keeps the TaskGroup (and the rolling deploy behind it) alive past the drain, which
        is the deploy-interrupts-runs regression the drain exists to prevent. But exiting
        on the SIGNAL used to leave every cancel in the drain window unanswered:
        `_children_by_topic` stays populated while the drained runs drain, so up to
        `drain_grace_s` of `url4.runctl.*` requests timed out, the App tombstoned runs
        that were still executing and still billing, and the caller was told the run
        stopped when it had not. Serving until `_drained` (set when the drain phase is
        done and the pool is empty) keeps cancels answerable through the window, and the
        abandon-on-timeout shape below still ends the TaskGroup.
        """
        await self._serve_subject(f"{CONTROL_SUBJECT_PREFIX}.*", self._handle_control)

    async def _ownership_loop(self) -> None:
        """Answer cross-pod ownership probes: only a worker executing the run replies
        (OME-1089).

        A SECOND subscription rather than a payload on `url4.runctl.*` — see
        `subjects.OWNERSHIP_SUBJECT_PREFIX` for the version-skew hazard that forces it: the
        control handler SIGTERMs the child that owns the topic, so an old worker mid rolling
        deploy would read a probe as a cancel and kill a healthy run. On a new subject an old
        worker simply never subscribes, never replies, and the prober fails open.

        It shares `_serve_subject`'s `_drained`-based exit with the control loop, so this
        subscription cannot keep the `TaskGroup` — and the rolling deploy behind it — alive
        past the drain (review follow-up P2-12).
        """
        await self._serve_subject(f"{OWNERSHIP_SUBJECT_PREFIX}.*", self._handle_ownership)

    async def _serve_subject(
        self, subject: str, handle: Callable[[_ControlMessage], Awaitable[None]]
    ) -> None:
        """Serve one core-NATS subscription until the drain phase has COMPLETED.

        The `_drained` exit condition (not the drain SIGNAL) is the P2-12 invariant, and it
        belongs to every subscription the worker serves — see `_control_loop`'s docstring for
        why both halves of it are load-bearing.
        """
        control = self._control
        if control is None:
            return
        sub = await control.subscribe(subject)
        messages = sub.messages.__aiter__()
        while True:
            msg_task = asyncio.ensure_future(messages.__anext__())
            drained_task = asyncio.create_task(self._drained.wait())
            try:
                done, _ = await asyncio.wait(
                    {msg_task, drained_task}, return_when=asyncio.FIRST_COMPLETED
                )
            finally:
                drained_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await drained_task
            if msg_task not in done:
                # The drain phase finished: abandon the pending fetch and exit.
                msg_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await msg_task
                return
            await handle(msg_task.result())

    async def _handle_ownership(self, msg: _ControlMessage) -> None:
        """Answer one ownership probe: reply IFF this worker is executing the run, and NEVER
        to our own probe (OME-1089).

        INVARIANT — NO SIDE EFFECTS. This handler must never touch a child. It is the whole
        reason the probe is a separate subject from `url4.runctl.*`, whose handler kills.

        INVARIANT — silence is the negative answer. A worker that does not own the topic
        sends NO reply, so the prober's request times out rather than receiving a "no". That
        makes an old worker (which does not subscribe at all) and a new non-owner
        indistinguishable, which is what lets the prober fail open in both cases.

        The reply payload is this worker's own id, so the prober's warning names the pod that
        actually owns the run.

        WHY `_starting` counts as ownership, not just `_children_by_topic`: a run is claimed
        and registered as starting BEFORE its child exists, and a probe landing in that spawn
        window must still answer "mine" — answering from the child index alone would declare
        the run unowned for the length of a fork/exec and reopen the very race this closes.
        And WHY the self-id check rather than narrowing to `_children_by_topic`: the probing
        pod is subscribed here too, and its own claim is in `_starting` when it probes, so
        without the id it would veto its own claim and the run would execute NOWHERE.
        """
        if msg.data == self._worker_id.encode():
            return
        topic = msg.subject.removeprefix(f"{OWNERSHIP_SUBJECT_PREFIX}.")
        if topic in self._children_by_topic or topic in self._starting:
            await msg.respond(self._worker_id.encode())

    async def _handle_claim(self, msg: _ControlMessage) -> None:
        """Answer a contender for a topic this worker claimed (E5 P2 spec R3).

        INVARIANT: only the holder named in the payload answers, and only while it holds the
        claim; silence is the negative answer, as for the ownership probe. No side effects.
        """
        if msg.data != self._worker_id.encode():
            return
        topic = msg.subject.removeprefix(f"{CLAIM_SUBJECT_PREFIX}.")
        if topic in self._claimed:
            await msg.respond(self._worker_id.encode())

    async def _ended(self, topic: str) -> bool:
        """Whether the topic's stream already ends in a terminal frame."""
        return isinstance(await self._publisher.last_frame(topic), TerminatedEvent)

    async def _handle_control(self, msg: _ControlMessage) -> None:
        """Answer one control request: SIGTERM the child that owns the topic, or reply to a
        starting run's cancellation. A request for a topic this worker does not own gets no
        reply — the App's short timeout reads "not running here" and falls back to the
        tombstone.
        """
        topic = msg.subject.removeprefix(f"{CONTROL_SUBJECT_PREFIX}.")
        proc = self._children_by_topic.get(topic)
        if proc is None:
            if topic in self._starting:
                # A run this worker is STARTING: the child has not registered yet, but
                # the App must not tombstone a run this worker is about to own — that
                # is how a run ends with two terminal frames. Mark the topic cancelled
                # and reply; the supervisor enacts the cancel the moment the child
                # registers.
                #
                # WHY the mark BEFORE the reply: `respond` is real network I/O — a
                # suspension point. In the other order, the spawn could complete and
                # the supervisor's registration check (`if topic in self._cancelled`)
                # could run while `respond` was in flight, find the mark absent, and
                # let the child run to completion — while the App, already holding
                # "ok", wrote no tombstone: the caller believes the run was stopped
                # and it never was. By the time the ack is SENT, the cancellation is
                # recorded, so the registration check sees it on every schedule order.
                self._cancelled.add(topic)
                await msg.respond(b"ok")
            return
        # WHY no mark and no signal for an exited child: it stays registered until its frame
        # is published and its message acked, so a stop can land after the exit. The stop did
        # not cause that exit, and a mark would have the supervisor classify a signal death as
        # this cancel; "ok" still tells the App this worker owns the run, so it writes no
        # tombstone, and the supervisor publishes the exit's own frame.
        if proc.returncode is None:
            self._cancelled.add(topic)
            _terminate_child(proc)
        await msg.respond(b"ok")

    async def _drain(self) -> None:
        """The drain phase: let children finish naturally up to ``drain_grace_s``, then
        SIGTERM the rest so each publishes ``Terminated(stopped, worker_draining)``.

        The supervisors keep heartbeating throughout, so a draining worker never looks
        abandoned to the queue. After the grace, ``_terminating`` is set and the remaining
        children are SIGTERM'd; each supervisor classifies the death as a drain and
        publishes its named frame before acking. `_drained` is set when the phase is done
        — the control loop's exit condition (see `_control_loop`).
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._drain_grace_s

        self._metrics.drains.inc()
        # Phase 0 — TOGETHER, so neither waits for the other: idle warm children die at once
        # and no new one is warmed (WC-D7) — they hold no run, and the pod is going away; and
        # the messages the claim loop's held subscriptions buffered after their last pull go
        # back to the queue, so another pod runs them now instead of after `ack_wait` (kind K8
        # finding; `RunQueue.release_held`).
        await asyncio.gather(
            self._release_held(),
            self._pool.drain() if self._pool is not None else asyncio.sleep(0),
        )
        # Phase 1 — the grace window: let in-flight runs finish naturally. WHY the ACTIVE
        # supervisor tasks and not the CHILDREN (review follow-up P2-6): a task is
        # registered the moment its run is claimed, while its child only registers once
        # the spawn completes — a run whose spawn was still in flight when the signal
        # landed used to find `_children` EMPTY and consume ZERO grace: `_terminating`
        # was set immediately and the run was killed `kill_grace` after spawn with no
        # chance to finish on its own. Waiting on the tasks counts every claimed run.
        while self._active and loop.time() < deadline:
            await asyncio.sleep(_DRAIN_POLL_S)

        # Phase 2 — the deadline: flip `_terminating` (each remaining supervisor's kill
        # path engages) and terminate children as they appear. The old one-shot snapshot
        # pass over `_children` let a child that registered AFTER the pass reach its
        # supervisor's kill path having NEVER received a SIGTERM — hard-killed
        # `kill_grace` after spawn with no chance to publish its frames (review
        # follow-up N-2). Re-polling until the pool is empty closes that: any child is
        # SIGTERM'd within one poll of registering.
        self._terminating.set()
        while self._active:
            for proc in tuple(self._children):
                _terminate_child(proc)
            await asyncio.sleep(_DRAIN_POLL_S)
        # E5 P2 spec R6: the outcomes still being retried get what is left of the grace, and
        # at least the floor: a run killed just now queued its outcome at the deadline.
        await self._supervisor.drain_outcomes(max(deadline - loop.time(), OUTCOME_DRAIN_FLOOR_S))
        # The drain phase is complete (the pool is empty) — the control loop's exit
        # signal (see `_control_loop` and P2-12).
        self._drained.set()


def worker_composition(settings: Settings) -> tuple[RunQueue, JetStreamPublisher]:
    """The worker's queue and publisher, from Settings.

    Extracted from `run_worker` (review follow-up V-9) so the stream-wiring test can hold
    the WORKER's composition root to the same Settings the App's roots answer to — the two
    sides agreeing on the stream name is the whole P2-2 fix, and a test that only inspects
    one root cannot see the other drifting.
    """
    from screamingface_engine.adapters.factory import events_stream_config
    from screamingface_engine.adapters.jetstream import JetStreamPublisher
    from screamingface_engine.runner_queue import RunQueue

    queue = RunQueue(
        settings.nats_url,
        stream=settings.run_queue_stream,
        subject_prefix=settings.run_queue_subject_prefix,
        ack_wait_s=settings.run_queue_ack_wait_s,
        max_deliver=settings.run_queue_max_deliver,
        max_ack_pending=settings.run_queue_max_ack_pending,
        duplicate_window_s=settings.run_queue_duplicate_window_s,
        max_age_s=settings.run_queue_max_age_s,
        bucket_count=settings.run_queue_bucket_count,
        # INVARIANT: the App and the worker declare the SAME singleton stream, and
        # `ensure_stream` refuses a declaration whose properties diverge from an existing
        # one — so both halves must read this from the same setting. Omitting it here left
        # the worker on the code default regardless of configuration, which on a clustered
        # broker is a startup failure for whichever half declares second.
        replicas=settings.run_queue_replicas,
    )
    # `writer="supervisor"`: the worker's own frames are the supervisor's classifications, and
    # the publish-conflict metric is labelled by writer (C7).
    publisher = JetStreamPublisher(
        settings.nats_url, events=events_stream_config(settings), writer="supervisor"
    )
    return queue, publisher


def build_deletion_cost_publisher(
    settings: Settings,
    environ: Mapping[str, str],
    metrics: WorkerMetrics,
    *,
    build_writer: Callable[[Settings, Mapping[str, str]], PodCostWriter | None] = (
        build_pod_cost_writer
    ),
) -> DeletionCostPublisher | None:
    """The pod-deletion-cost publisher of the composition root (OME-1931), or None when the
    feature is off or a prerequisite is missing (spec D4, fail open; the builder logs why)."""
    writer = build_writer(settings, environ)
    if writer is None:
        return None
    return DeletionCostPublisher(writer, writes=metrics.deletion_cost_writes)


class _RetentionOwner(Protocol):
    """The slice of ``RunQueue`` that `apply_queue_retention` uses."""

    async def ensure_stream(self, *, update: bool = False) -> None: ...


async def apply_queue_retention(queue: _RetentionOwner) -> None:
    """Declare the run queue as the owner of its retention (OME-2085 spec C7). Never raises.

    FEATURE: the pool gives the live stream this release's `max_age`, so a run that is longer
    than the old retention keeps its message, and a lost worker is still reported.

    WHY it never raises: before this call existed, the worker met a queue it could not declare
    on its first pull, and the claim loop logged that and tried again. A failure here must not
    become a pod that cannot start (spec section 8). `CancelledError` is a `BaseException` and
    passes through, so a shutdown still lands.

    INVARIANT: a failure here does not lose the update. The queue keeps the retention as owed,
    and the claim loop's next declaration applies it (`RunQueue._retention_owed`).
    """
    try:
        await queue.ensure_stream(update=True)
    except Exception as exc:
        logger.warning(
            "the run queue could not be declared at startup (%r); the claim loop tries again "
            "and still applies the retention",
            exc,
        )


def _serve_metrics(settings: Settings, metrics: WorkerMetrics) -> None:
    if settings.worker_metrics_port > 0:
        # The worker's own scrape endpoint (OME-1092): the chart exposes this port on the
        # runner pool Deployment. The stdlib-backed server is the prometheus_client
        # convention for a process that serves nothing else.
        from prometheus_client import start_http_server

        start_http_server(settings.worker_metrics_port, registry=metrics.registry)


async def _close_in_order(*closes: Callable[[], Awaitable[None]]) -> None:
    """Await every close, first to last.

    INVARIANT: a close that raises never skips the closes after it, and its error is not
    swallowed: the last error surfaces, with an earlier one as its context.
    WHY nested `finally` and not an exit stack: on Python 3.12 `AsyncExitStack` drops the
    earlier error when a later callback raises a fresh one; a `finally` chains it implicitly.
    """
    if not closes:
        return
    try:
        await closes[0]()
    finally:
        await _close_in_order(*closes[1:])


def run_worker(settings: Settings | None = None) -> None:
    """The worker's composition root: build the queue, publisher, control channel, and
    worker from Settings.

    ``settings`` is injectable for tests; production callers leave it ``None`` and let
    ``Settings()`` read the environment.
    """
    settings = settings if settings is not None else Settings()
    from screamingface_engine.adapters.factory import (
        build_candidate_outcome_stream,
        build_topic_claims,
    )

    queue, publisher = worker_composition(settings)
    outcomes = build_candidate_outcome_stream(settings)
    # FEATURE (E5 P2 spec D7): where a driver-started run's topic is claimed.
    claims = build_topic_claims(settings)
    metrics = build_worker_metrics()
    metrics.started.inc()
    # The worker's own publish-conflict signal (uniform executor, PRD 01 §4 Observability,
    # I-EV3), labelled "supervisor" — `publisher._writer` (worker_composition sets it so).
    register_events_publish_conflicts_metrics(metrics, publisher)
    register_outcome_stream_metrics(metrics, outcomes)
    _serve_metrics(settings, metrics)

    async def _main() -> None:
        # The control channel is a core NATS client of its own, like the queue's and the
        # publisher's: each component owns its connection, and the worker closes the one it
        # created.
        nc = await nats.connect(settings.nats_url)
        try:
            # The worker owns the configured limits too; it may start before the App.
            await publisher.declare_events_stream()
            # FEATURE (OME-1785, spec R11): the outcome stream, declared with the chart's limits.
            # The consumer stays as the App made it: a runner of another release must not change it.
            await outcomes.ensure_stream(update=True, update_consumer=False)
            # FEATURE (OME-1931): built here, inside the running loop - the httpx client belongs
            # to it. `None` when the feature is off or a prerequisite is missing (fail open).
            deletion_cost = build_deletion_cost_publisher(settings, os.environ, metrics)
            # The pool owns the bucket's settings, like the event stream's.
            await claims.ensure_bucket(update=True)
            # FEATURE (OME-2085 spec C7): the pool applies the queue's `max_age` to the live
            # stream at its startup. A failure is logged, and the pool starts.
            await apply_queue_retention(queue)
            worker = Worker(
                queue=queue,
                publisher=publisher,
                # INVARIANT: the worker's slot count is `run_queue_worker_slots` — the same value
                # the queue settings derive `max_ack_pending` from — so the worker's concurrency
                # and the queue's ack-pending bound cannot disagree.
                slots=settings.run_queue_worker_slots,
                drain_grace_s=settings.worker_drain_grace_s,
                io_capacity=settings.worker_io_capacity,
                memory_budget_bytes=settings.worker_memory_budget_bytes,
                resident_budget_bytes=settings.worker_resident_budget_bytes,
                reclaim=publisher.delete_stream,
                trim_retained=publisher.trim_retained,
                warm_children=(
                    settings.run_queue_worker_slots
                    if settings.worker_warm_children is None
                    else settings.worker_warm_children
                ),
                control=nc,
                # INVARIANT: the heartbeat cadence is DERIVED from the configured `ack_wait`, not
                # left at the constant — a heartbeat slower than `ack_wait` redelivers a still-
                # running run to a second worker (double execution). `derived_heartbeat_interval_s`
                # keeps `heartbeat <= ack_wait / 3` for every legal configuration.
                heartbeat_interval_s=derived_heartbeat_interval_s(settings.run_queue_ack_wait_s),
                metrics=metrics,
                # INVARIANT (OME-1770 review): the chart mounts the world file by `subPath`, so
                # it never changes under a running pod and this one read is what every child of
                # the pod loads.
                world_digest=config_file_digest(os.environ),
                outcomes=outcomes,
                deletion_cost=deletion_cost,
                # FEATURE (OME-2133): the runner's slot report on core NATS. Always on, no
                # setting (spec D2). The runner id is minted per process.
                slot_report=SlotReportPublisher(
                    nc.publish,
                    runner_id=uuid.uuid4().hex,
                    slots=settings.run_queue_worker_slots,
                    writes=metrics.slot_report_writes,
                ),
                claims=claims,
                topic_claim_budget_s=settings.topic_claim_budget_s,
                # FEATURE (Unit 6, C14): a prepared run's begin, on the control connection.
                prepared=PreparedBegin(nc, budget_s=BEGIN_BUDGET_S),
            )
            await worker.run()
        finally:
            await _close_in_order(claims.close, outcomes.close, nc.close)

    asyncio.run(_main())


__all__ = ["PULL_TIMEOUT_S", "Worker", "build_deletion_cost_publisher", "run_worker"]
