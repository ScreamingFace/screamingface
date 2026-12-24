"""The Engine's driver: it starts each Run's Candidates, and stops a Run when it should stop.

FEATURE: a detached Run (OME-1837), E5 P2 spec R1 to R4 and R7 to R11. The Client sends a Run once
with every Candidate's start; from then on the Engine starts them, with at most `inflight` of the
owner's in flight across their Runs, whether or not anyone is following, and stops the Run on a
cancel or at its deadline: a detached Run's is fixed, and a follower holds an attached Run's
`orphan_grace_s` ahead (R10).

INVARIANT (R4): one driver per Run. Each Run is driven under its lease in the registry, taken and
renewed by a conditional write, so of two App processes only one starts its Candidates, and a
driver that lost its lease stops.

INVARIANT (D6): a Candidate keeps one topic, and one trace, for its whole life. A start whose fate
is unknown is sent again under the same topic; the queue, or a worker's claim, drops a repeat. A
marked Candidate's publish is not, once it reserved capacity (`runs.prepared_dispatch`).

LAYERING: control plane (`runs`).
"""

from __future__ import annotations

import asyncio
import contextlib
import enum
import logging
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import Protocol, cast
from uuid import UUID

from screamingface_engine.artifacts.run_results import result_prefix
from screamingface_engine.auth.token import new_topic
from screamingface_engine.candidate_outcomes import (
    OUTCOME_STATUSES,
    CandidateOutcome,
    OutcomeStatus,
    storable_error_code,
)
from screamingface_engine.catalog.admission import RunModelAdmission
from screamingface_engine.config import Settings
from screamingface_engine.ports import IdentityAwareJobRunner, QueueReadError, StoppedBeforeSchedule
from screamingface_engine.runner_queue import RunQueueUnavailable
from screamingface_engine.runs.db import UNAVAILABLE_ERRORS
from screamingface_engine.runs.prepared_dispatch import prepared_start, schedule_prepared_candidate
from screamingface_engine.runs.records import (
    P1_PENDING_GRACE,
    CandidateStart,
    DueRun,
    OwnerKey,
    PendingStart,
    StartPlan,
    StopReason,
)
from screamingface_engine.runs.registry import RunCanceled
from screamingface_engine.runs.scan_pool import ScanBusy
from screamingface_engine.runs.stopping import make_stops
from screamingface_engine.scheduling import schedule_run
from screamingface_engine.stopping import stop_topic
from url4.streaming.interfaces import EventConsumer, JobAlreadyExists, JobRunnerAtCapacity
from url4.streaming.protocol import CachePolicy, OutboundFrame, TerminatedEvent
from url4.streaming.trace import format_traceparent

logger = logging.getLogger(__name__)

# The verified identity a start carries (`job_env.IDENTITY_HEADER_ENV`): the Run's owner (R1).
_OWNER_HEADER = "X-User-Email"
# A start that failed on one of these sent nothing, or nothing known: the queue or the Run
# registry could not be reached, and the same start goes again.
_UNREACHABLE: tuple[type[Exception], ...] = (RunQueueUnavailable, *UNAVAILABLE_ERRORS)
# The code of a refusal that names none.
_REFUSED = "start_refused"
# WHY 4 ticks (OME-2085 spec C11): the worker's limit is a backstop that must come after the
# driver's own stop at the Run's deadline, so the Run records `stopped_by = "deadline"`. One
# lease covers an App that takes the Run over, and four ticks cover the passes after it.
_BACKSTOP_TICKS = 4


class OwnerUnreadable(Exception):  # noqa: N818 - a refusal, read by its `code`
    """The Run's sealed email cannot be opened with this App's key (R16), so no start can say
    whose it is: its Candidate fails, before anything is sent."""

    code = "owner_unreadable"


@dataclass(frozen=True)
class DriverSettings:
    """The driver's timings. ``retry_s`` is the fixed backoff when the runner gives no delay
    (R14: the in-process runner never does)."""

    inflight: int = 24
    lease_s: float = 60.0
    tick_s: float = 15.0
    outcome_grace_s: float = 120.0
    orphan_grace_s: float = 120.0
    job_deadline_s: int = 57_600
    retry_s: float = 5.0

    @classmethod
    def from_settings(cls, settings: Settings, job_runner: object) -> DriverSettings:
        """``inflight`` is the per-caller cap the runner enforces (OME-1314), or the setting it
        is built from when the runner states none: a Run's owner is one caller, so the driver
        starts as many of the owner's Candidates as the queue admits for that caller."""
        cap = getattr(job_runner, "caller_inflight_cap", None)
        return cls(
            inflight=cap if isinstance(cap, int) else settings.run_queue_caller_inflight_cap,
            lease_s=settings.run_driver_lease_s,
            tick_s=settings.run_driver_tick_s,
            outcome_grace_s=settings.run_outcome_grace_s,
            orphan_grace_s=settings.orphan_grace_s,
            job_deadline_s=settings.job_deadline_s,
        )


class DriverRegistry(Protocol):
    """The part of the Run registry the driver uses (`runs.store_driver`, `runs.store`)."""

    def lease_run(
        self, run_id: str, held_until: datetime | None, until: datetime
    ) -> Awaitable[bool]: ...
    def release_run(self, run_id: str, held_until: datetime) -> Awaitable[None]: ...
    def due_runs(self, now: datetime) -> Awaitable[list[DueRun]]: ...
    def pending_starts(
        self, run_id: str, *, inflight: int | None = None
    ) -> Awaitable[StartPlan | None]: ...
    def overdue(self, run_id: str, before: datetime) -> Awaitable[list[str]]: ...
    def stop(
        self, run_id: str, reason: StopReason, *, past_deadline_at: datetime | None = None
    ) -> Awaitable[bool]: ...
    def settle_startless(self) -> Awaitable[int]: ...
    def bind(
        self, owner: OwnerKey, run_id: str, candidate: int, topic: str, *, trace_id: str | None
    ) -> Awaitable[None]: ...
    def mark_scheduled(self, topic: str) -> Awaitable[bool]: ...
    def settle(self, topic: str, outcome: CandidateOutcome) -> Awaitable[None]: ...
    def stop_done(self, topic: str) -> Awaitable[None]: ...
    def prepared_slot(self, run_id: str, index: int) -> Awaitable[UUID]: ...


class _Start(enum.Enum):
    STARTED = enum.auto()
    # Nothing was started; try again after a delay (at capacity, the queue unreachable).
    RETRY = enum.auto()
    # Settled or left to a stop; nothing more to do for this Candidate now.
    DONE = enum.auto()


class RunDrivers:
    """Every Run this App process drives: one task per Run it holds the lease of, and the tick."""

    def __init__(
        self,
        registry: DriverRegistry,
        job_runner: IdentityAwareJobRunner,
        *,
        stream: EventConsumer,
        settings: DriverSettings,
        clock: Callable[[], datetime],
        model_admission: RunModelAdmission | None = None,
    ) -> None:
        self._registry = registry
        self._job_runner = job_runner
        self._stream = stream
        self._settings = settings
        self._clock = clock
        self._model_admission = model_admission
        self._leases: dict[str, datetime] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        # The runner's last asked-for delay per Run (an at-capacity `Retry-After`).
        self._delays: dict[str, float] = {}
        self._woken = asyncio.Event()
        # INVARIANT (R10): the start of the current run of good ticks. No attached Run is stopped
        # at its deadline until it is `orphan_grace_s` old, so neither a restart nor a registry
        # outage, during
        # which no follow could be recorded, stops a followed Run.
        self._healthy_since: datetime | None = None
        # Per Run, when to read each overdue topic's last frame again (R7).
        self._next_looks: dict[str, dict[str, datetime]] = {}
        # When this process last settled startless Candidates (R11). WHY not every tick: only
        # Runs a Client from before P2 registered have them, so the pass runs once per P1 grace.
        self._startless_at: datetime | None = None
        # The Runs whose last pass started nothing and settled nothing: their slots are full, so
        # the next pass only re-reads counts, and waits a third of the lease (review round 4).
        self._idle: set[str] = set()

    # --- the loop ------------------------------------------------------------------------------

    async def run(self) -> None:
        """Tick every `tick_s`, or at once when woken, and drive each Run the tick hands out."""
        while True:
            # WHY cleared before the tick: a wake that lands during it then brings the next one
            # at once, instead of being lost until `tick_s` passes.
            self._woken.clear()
            for run_id in await self.tick():
                self._spawn(run_id)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._woken.wait(), self._settings.tick_s)

    def wake(self) -> None:
        """Tick now: a Run was just registered (`POST /runs`)."""
        self._woken.set()

    async def aclose(self) -> None:
        """Stop driving, and give every lease up so another process may take the Runs at once."""
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for run_id in list(self._leases):
            await self._release(run_id)

    def _spawn(self, run_id: str) -> None:
        task = self._tasks.get(run_id)
        if task is not None and not task.done():
            return
        task = asyncio.get_running_loop().create_task(self._drive(run_id), name=f"drive:{run_id}")
        self._tasks[run_id] = task
        task.add_done_callback(lambda done: self._forget(run_id, done))

    def _forget(self, run_id: str, task: asyncio.Task[None]) -> None:
        if self._tasks.get(run_id) is task:
            del self._tasks[run_id]
        if not task.cancelled() and task.exception() is not None:
            logger.error("driving %s failed", run_id, exc_info=task.exception())

    async def _drive(self, run_id: str) -> None:
        try:
            while await self.drive_once(run_id):
                await asyncio.sleep(self._pause(run_id))
        finally:
            await self._release(run_id)

    def _pause(self, run_id: str) -> float:
        """The wait before the next pass: the runner's delay or the fixed backoff, and never
        longer than a third of the lease, so the lease is renewed in time (R4)."""
        idle = self._settings.lease_s / 3 if run_id in self._idle else None
        delay = self._delays.pop(run_id, None) or idle or self._settings.retry_s
        return max(1.0, min(delay, self._settings.lease_s / 3))

    # --- the tick (R9 to R11) ------------------------------------------------------------------

    async def tick(self) -> list[str]:
        """One pass over the registry: stop Runs past their deadline, make owed stops, settle
        Candidates nothing will start, and return the Runs that need a driver.

        INVARIANT (R10, review round 4): only a tick that cannot read the due Runs returns none
        and restarts the clock attached Runs' stops wait on. A later step that fails (one Run's
        stop, the startless pass) is logged and the rest of the tick goes on, so one failing
        statement never stops every Run from being driven.
        """
        now = self._clock()
        try:
            due = await self._registry.due_runs(now)
        except Exception:
            self._healthy_since = None
            logger.exception("the Run driver's tick failed; no attached Run stops until it is back")
            return []
        if self._healthy_since is None:
            self._healthy_since = now
        if await self._stop_due(due, now):
            due = await self._step("read the due Runs again", self._registry.due_runs(now), due)
        for run in due:
            if run.owed:
                await self._step("make the owed stops", self._make_stops(run.owed), None)
        if self._startless_at is None or now - self._startless_at >= P1_PENDING_GRACE:
            # A failed pass is made again on the next tick.
            if await self._step("settle startless Candidates", self._startless(), False):
                self._startless_at = now
        return [run.run_id for run in due if run.drive]

    async def _startless(self) -> bool:
        await self._registry.settle_startless()
        return True

    async def _step[T](self, what: str, step: Awaitable[T], otherwise: T) -> T:
        try:
            return await step
        except Exception:
            logger.exception("the Run driver's tick could not %s; the rest of it goes on", what)
            return otherwise

    async def _stop_due(self, due: list[DueRun], now: datetime) -> bool:
        grace = timedelta(seconds=self._settings.orphan_grace_s)
        assert self._healthy_since is not None
        holds_recorded = now - self._healthy_since >= grace
        stopped = False
        for run in due:
            # WHY a detached Run at once: no follower moves its deadline, so an outage hides
            # nothing from it (R10). WHY a flagged Run at once (review round 5): its stop is a
            # cancel, which no follower undoes (R12).
            if run.past_deadline and (run.detached or run.flagged or holds_recorded):
                # The stop reads the deadline again in its own transaction: a follower that came
                # back since this read keeps the Run (R11).
                reason: StopReason = "deadline" if run.detached else "orphaned"
                stopped |= await self._step(
                    f"stop {run.run_id}",
                    self._registry.stop(run.run_id, reason, past_deadline_at=now),
                    False,
                )
        return stopped

    async def _make_stops(self, topics: tuple[str, ...] | list[str]) -> None:
        for topic, exc in await make_stops(
            self._registry, self._stop, list(topics), landed=self._job_runner.stop_landed
        ):
            # It stays owed, and the next tick makes it again (R9).
            logger.warning("stopping %s failed; the next tick tries again: %r", topic, exc)

    async def _stop(self, topic: str) -> None:
        await stop_topic(self._job_runner, self._stream, topic, bound=True)

    # --- one Run (R1, R2, R4, R7) --------------------------------------------------------------

    async def drive_once(self, run_id: str) -> bool:
        """One pass over a Run: renew its lease, settle Candidates whose outcome never came, and
        start pending ones while there is room. Whether the Run still needs driving."""
        now = self._clock()
        if not await self._renew(run_id, now):
            return False
        live = await self._drive_held(run_id, now)
        if not live:
            await self._release(run_id)
        return live

    async def _drive_held(self, run_id: str, now: datetime) -> bool:
        plan = await self._registry.pending_starts(run_id, inflight=self._settings.inflight)
        if plan is None:
            return False
        settled = await self._settle_overdue(run_id, now)
        if settled or (plan.pending and not plan.stopped):
            self._idle.discard(run_id)
        else:
            self._idle.add(run_id)
        if not plan.stopped:
            for pending in plan.pending:
                if not await self._still_held(run_id):
                    return False  # another App drives the Run now (R4)
                if await self._start(plan, pending) is _Start.RETRY:
                    break
        return plan.waiting > 0 or plan.in_flight > 0

    async def _still_held(self, run_id: str) -> bool:
        """Whether this driver still holds the Run's lease, renewing it once a third of it has
        passed. WHY within a pass: one that starts many Candidates through a slow gateway could
        outlast the lease, and another App's tick would then drive the same Run (R4)."""
        held = self._leases.get(run_id)
        if held is None:
            return False
        now = self._clock()
        if held - now > timedelta(seconds=self._settings.lease_s * 2 / 3):
            return True
        return await self._renew(run_id, now)

    async def _renew(self, run_id: str, now: datetime) -> bool:
        until = now + timedelta(seconds=self._settings.lease_s)
        if await self._registry.lease_run(run_id, self._leases.get(run_id), until):
            self._leases[run_id] = until
            return True
        # Another process holds the Run, or took it over: this driver stops.
        self._leases.pop(run_id, None)
        return False

    async def _release(self, run_id: str) -> None:
        self._next_looks.pop(run_id, None)
        self._idle.discard(run_id)
        held = self._leases.pop(run_id, None)
        if held is None:
            return
        try:
            await self._registry.release_run(run_id, held)
        except Exception:
            # It expires on its own after `lease_s`.
            logger.warning("could not release the lease of %s", run_id, exc_info=True)

    async def _start(self, plan: StartPlan, pending: PendingStart) -> _Start:
        """Bind the Candidate's topic, schedule its start and mark it scheduled (R1)."""
        try:
            # Unit 6 (C14): read before anything is bound, and only once per attempt.
            prepared = await prepared_start(pending.start.url4)
        except ScanBusy:
            # WHY a retry: nothing proved the start ordinary, and nothing was bound or sent.
            logger.warning("a start of %s waits for a free scan slot", plan.run_id)
            return _Start.RETRY
        topic = pending.topic or new_topic()
        trace_id = pending.trace_id or secrets.token_hex(16)
        result = await self._send(plan, pending, topic, trace_id, prepared=prepared)
        if result is _Start.STARTED and not await self._registry.mark_scheduled(topic):
            # A stop landed during the start and owes it a stop (R9).
            await self._make_stops([topic])
        return result

    async def _send(
        self, plan: StartPlan, pending: PendingStart, topic: str, trace_id: str, *, prepared: bool
    ) -> _Start:
        try:
            with self._job_runner.start_attempt(topic):
                await self._registry.bind(
                    plan.owner, plan.run_id, pending.index, topic, trace_id=trace_id
                )
                await self._schedule(plan, pending, topic, trace_id, prepared=prepared)
        except (RunCanceled, StoppedBeforeSchedule):
            result = _Start.DONE  # the stop settles it (R9)
        except JobRunnerAtCapacity as exc:
            if exc.retry_after_s is not None:
                self._delays[plan.run_id] = float(exc.retry_after_s)
            result = _Start.RETRY
        except _UNREACHABLE:
            # Nothing is known to have started; the same start goes again (D6).
            logger.warning("the queue or the registry is down; %s is retried", topic, exc_info=True)
            result = _Start.RETRY
        except JobAlreadyExists:
            result = _Start.STARTED  # R14: the in-process runner holds a task for it
        except Exception as exc:
            result = await self._refused(topic, exc)
        else:
            result = _Start.STARTED
        return result

    def _worker_deadline(self, plan: StartPlan) -> datetime | None:
        """When a detached Run's Candidate must end on its worker (OME-2085 spec C1, C11): the
        Run's `deadline_at` plus the backstop. None for a Candidate of an attached Run, which
        keeps `job_deadline_s`."""
        if not plan.detached or plan.deadline_at is None:
            return None
        backstop = self._settings.lease_s + _BACKSTOP_TICKS * self._settings.tick_s
        return plan.deadline_at + timedelta(seconds=backstop)

    async def _schedule(
        self, plan: StartPlan, pending: PendingStart, topic: str, trace_id: str, *, prepared: bool
    ) -> None:
        if plan.owner_unreadable:
            raise OwnerUnreadable  # `_refused` fails the Candidate; nothing is sent (R16)
        start: CandidateStart = pending.start
        cache = CachePolicy() if start.use_cache else CachePolicy(participate=False)
        # Unit 6 (C14): a Candidate goes through its admission slot unless its start is proven
        # ordinary; a refusal fails it as `_refused` says, and no uncertain publish is sent again.
        slotted = partial(schedule_prepared_candidate, self._registry.prepared_slot)
        schedule = partial(slotted, plan.run_id, pending.index) if prepared else schedule_run
        await schedule(
            self._job_runner,
            self._model_admission,
            topic,
            start.url4,
            self._settings.job_deadline_s,
            cache=cache,
            traceparent=format_traceparent(trace_id, secrets.token_hex(8)),
            identity=None if plan.owner_email is None else {_OWNER_HEADER: plan.owner_email},
            answer_seed=start.answer_seed,
            client_version=plan.client_version,
            # SyftHub route (PD10): the Run's source credential, for each Candidate.
            source_credentials=plan.source_credentials or None,
            capture=start.capture,
            replay_frozen_copy=start.replay_frozen_copy,
            result_prefix=result_prefix(plan.run_id, pending.index),
            exclusive=True,
            deadline_at=self._worker_deadline(plan),
        )
        # FEATURE: queue visibility in the logs (OME-1924), the start route's line for a Run's
        # own starts: `run`/`candidate` join it to `run created`. INVARIANT: `owner` is the
        # sha256 owner key, never the email; the url4 is the caller's, so only its length.
        logger.info(
            "run scheduled topic=%s url4_chars=%d cache=%s owner=%s run=%s candidate=%d",
            topic,
            len(start.url4),
            cache,
            plan.owner,
            plan.run_id,
            pending.index,
        )

    async def _refused(self, topic: str, exc: Exception) -> _Start:
        """A start refused for a reason the runner does not name as transient settles the
        Candidate `failed`, with the refusal's code when it has one (R1).

        WHY failed and not retried: the runner raises `JobRunnerAtCapacity` and
        `RunQueueUnavailable` for what a retry can cure, and lets through what would fail the
        same way again (a message the broker will never take). Retried, such a start would hold
        its Run until the deadline. A refusal that says it is not permanent is still retried.
        """
        if getattr(exc, "permanent", None) is False:
            logger.warning("starting %s failed; it is retried", topic, exc_info=exc)
            return _Start.RETRY
        code = getattr(exc, "code", None)
        error_code = storable_error_code(code if isinstance(code, str) and code else _REFUSED)
        # WHY the type alone: the error's text may quote the start, which carries prompts.
        logger.warning(
            "starting %s was refused (%s, %s); its Candidate fails",
            topic,
            type(exc).__name__,
            error_code,
        )
        await self._registry.settle(topic, CandidateOutcome("failed", error_code))
        return _Start.DONE

    async def _settle_overdue(self, run_id: str, now: datetime) -> int:
        """R7: a Candidate whose run ended but whose outcome never arrived settles from its
        terminal frame, once the frame is older than `outcome_grace_s`: state and error code, no
        cost and no record, which the runner's own outcome fills if it lands later. Returns how many
        it settled."""
        grace = timedelta(seconds=self._settings.outcome_grace_s)
        looked = self._next_looks.get(run_id, {})
        next_looks: dict[str, datetime] = {}
        settled = 0
        for topic in await self._registry.overdue(run_id, now - grace):
            if looked.get(topic, now) > now:
                next_looks[topic] = looked[topic]
                continue
            try:
                frame = await self._job_runner.last_frame(topic)
            except QueueReadError:
                continue
            ended, later = _read_frame(frame, now, grace)
            if ended is None:
                next_looks[topic] = later
                continue
            error = ended.data.error
            outcome = CandidateOutcome(
                cast(OutcomeStatus, ended.data.status),
                storable_error_code(None if error is None else error.code),
                finished_at=later,
            )
            await self._registry.settle(topic, outcome)
            settled += 1
        self._next_looks[run_id] = next_looks
        return settled


def _read_frame(
    frame: OutboundFrame | None, now: datetime, grace: timedelta
) -> tuple[TerminatedEvent | None, datetime]:
    """The terminal frame that settles its Candidate now, with its time; else None, with when
    to read the topic's last frame again. WHY not on every pass (review round 3): a Candidate
    can run for hours past the grace, and its Run's driver passes every few seconds."""
    if (
        isinstance(frame, TerminatedEvent)
        and frame.time is not None
        and frame.data.status in OUTCOME_STATUSES
    ):
        settles = frame.time + grace <= now
        return (frame if settles else None), (frame.time if settles else frame.time + grace)
    return None, now + grace  # still running, or nothing to read: look a grace later


__all__ = ["DriverRegistry", "DriverSettings", "RunDrivers"]
