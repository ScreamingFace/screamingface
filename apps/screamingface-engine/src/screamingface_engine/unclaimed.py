"""Warns a run's attached client, once, when its queued run has not started past a grace.

FEATURE: warn the client about an unclaimed queued run (under OME-1086; the residual gap of
OME-1059 and OME-948, both closed as superseded by the queue design).

STORY: as a researcher whose evaluation was accepted while the runner pool is saturated or down,
I am told my run is queued and has not started, instead of watching heartbeats on a silent
socket for up to 16 hours until the queue finally expires it.

WHY this module exists: a run the App admitted but no worker claims reads `scheduled` for the
whole capability lifetime (`capability_lifetime_s`, ~16h20m). The WS bridge heartbeats, the
stream stays empty, and the only terminal frame (`queue_expired`) is written by a worker that
claims the run AFTER that lifetime. A run that was accepted and is not being honoured yet is
what `notices.warn` exists for — advisory, never a nack.

WHY it fires only on a REAL wait (the lesson of `14982d83`, PR #822): the queue-position notice
told every run on a healthy stack "the queue holds N run(s)" and was removed as noise. A healthy
claim takes seconds (the publish sends a wake-up nudge an idle pull answers at once), so a grace
of minutes means a pool that is saturated or absent — and the text is true for both.

INVARIANTS:

- ADVISORY ONLY. The warner never stops, fails or reschedules a run. A wrong verdict costs a
  missing, early or late WARNING and nothing else. Failing an unclaimed run fast is an OPEN
  owner question (see the spec), deliberately not answered here.
- GENERIC TEXT. Symptom, not cause: no queue depth, pod, bucket, subject or broker name.
- AT MOST ONCE PER RUN. A topic is DECIDED — warned, or seen not `scheduled` — the first time
  its status is read past the grace, and never read again. The decided set is pruned against the
  runner's own record, so it is bounded by the runs accepted within one capability lifetime.
- UNKNOWN IS NOT A VERDICT. An unreadable tail (`QueueReadError`) and a topic with no audience
  decide nothing; the next sweep asks again.

AIDEV-NOTE: POLICY ONLY — no FastAPI, no task ownership, and deliberately no import from `ws`,
like `reaper.py`. The sweep loop lives in `app.py::_install_unclaimed_run_warner`. The registry's
single `AudienceListener` slot stays the reaper's: this module POLLS `has_subscriber` instead.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Protocol, runtime_checkable

from screamingface_engine import notices
from screamingface_engine.adapters.jetstream import QueueReadError
from screamingface_engine.reaper import tick_for_grace
from screamingface_engine.runner_demand import RunnerDemand
from url4.streaming.interfaces import JobStatus
from url4.streaming.protocol import OutboundFrame

_logger = logging.getLogger(__name__)

# `RunnerDemandSampler.fresh`: (demand, sampled_at, age_s) of a fresh sample, or None.
type DemandReader = Callable[[], tuple[RunnerDemand, datetime, float] | None]

UNCLAIMED_MESSAGE = "the runner service is at capacity; your run is queued and has not started yet"
"""The user-facing notice body. INVARIANT: no internals — see the module docstring."""


@runtime_checkable
class QueuedRuns(Protocol):
    """The two runner questions the warner needs, and deliberately nothing else.

    `QueueJobRunner` satisfies this structurally. The in-process runner does not (it has no
    queue to wait in), which is how the composition root knows not to install the warner.
    """

    def accepted_ages(self) -> dict[str, float]: ...

    async def status(self, topic: str) -> JobStatus: ...


class NoticeAudience(Protocol):
    """The registry-shaped collaborator: who is listening, and where a notice goes.

    INVARIANT: the REAL `ConnectionRegistry`, never the `interest` DI seam — same rule as the
    reaper. A notice can only reach a connection the registry holds anyway.
    """

    async def has_subscriber(self, topic: str) -> bool: ...

    def notify(self, topic: str, frame: OutboundFrame) -> None: ...


class UnclaimedRunWarner:
    """Sends one WARN to each attached topic whose run is still `scheduled` past the grace."""

    def __init__(
        self,
        runs: QueuedRuns,
        audience: NoticeAudience,
        *,
        grace_s: float,
        frame_clock: notices.Clock,
        demand: DemandReader | None = None,
    ) -> None:
        self._runs = runs
        self._audience = audience
        self._grace_s = grace_s
        # FEATURE: queue visibility in the logs (OME-1924). Optional on purpose: the warner's
        # policy tests and an App without the demand sampler run without it, and an unknown
        # count is logged `-`, never a made-up 0.
        self._demand = demand
        # WHY the App's clock (`create_app(clock=...)`): the notice's `time` is a wire value,
        # stamped by the same clock every other App-built frame uses.
        self._frame_clock = frame_clock
        self._tick_s = tick_for_grace(grace_s)
        self._decided: set[str] = set()

    @property
    def tick_s(self) -> float:
        """Seconds between sweeps. The loop in `app.py` reads its cadence from here."""
        return self._tick_s

    async def sweep(self) -> None:
        """Warn every undecided, attached topic whose run is still `scheduled` past the grace.

        Split from the loop that calls it so tests drive the policy with no sleeps.
        """
        ages = self._runs.accepted_ages()
        # Bounded by the runner's record: a topic the runner forgot (its record expired) is
        # forgotten here too.
        self._decided &= ages.keys()
        for topic, age in ages.items():
            if age >= self._grace_s and topic not in self._decided:
                await self._warn_if_unclaimed(topic, age)

    async def _status_if_heard(self, topic: str) -> JobStatus | None:
        """The run's status, or ``None`` when the answer would decide nothing: nobody is
        attached, or the stream tail is unreadable (UNKNOWN, not a verdict)."""
        # WHY the audience first: it is an in-process dict read, and a topic nobody is
        # watching costs no broker read. It is NOT decided — a reconnect may still need telling.
        if not await self._audience.has_subscriber(topic):
            return None
        try:
            return await self._runs.status(topic)
        except QueueReadError:
            _logger.warning("unclaimed-run check: stream tail unreadable topic=%s", topic)
            return None

    async def _warn_if_unclaimed(self, topic: str, age: float) -> None:
        """Decide one topic past the grace, and warn it if it is still unclaimed."""
        status = await self._status_if_heard(topic)
        if status is None:
            return
        # INVARIANT: decided BEFORE the notify, and for every readable answer. Any frame on the
        # stream reads non-`scheduled` (the run started), and that verdict is final.
        self._decided.add(topic)
        if status != "scheduled":
            return
        # AIDEV-NOTE: accepted race — a run claimed between the read above and this notify gets
        # the notice just before its StartedEvent. The window is one broker round trip.
        waiting, running = await self._counts()
        attributes: dict[str, str | int | float | bool | None] = {"run.wait_s": int(age)}
        if waiting is not None:
            # The user's frame: how many runs wait fleet-wide — a count, not a position, and
            # not a word of internals (the TEXT stays `UNCLAIMED_MESSAGE`, see the invariant).
            attributes["run.queue_waiting"] = waiting
        self._audience.notify(
            topic, notices.warn(topic, self._frame_clock, UNCLAIMED_MESSAGE, attributes)
        )
        _logger.info(
            "unclaimed run warned topic=%s wait_s=%.0f waiting=%s running=%s",
            topic,
            age,
            "-" if waiting is None else waiting,
            "-" if running is None else running,
        )

    async def _counts(self) -> tuple[int | None, int | None]:
        """(runs waiting unclaimed, runs executing) as far as this App can see; None = unknown.

        WHY no slot total: `slots_total` is a worker-side gauge the App never sees, and a
        per-bucket cap is not a fleet count — so the line says what is true and nothing more.
        WHY a fresh read first (`unclaimed_now`): the cached `queue_snapshot` depth can omit the
        warned run itself and say `waiting=0` (HupBaHa, #1840). The snapshot stays the fallback
        for a runner without the fresh read.
        """
        fresh = getattr(self._runs, "unclaimed_now", None)
        if fresh is not None:
            # INVARIANT (HupBaHa, #1840 round 2): a runner with the fresh read never falls back
            # to the snapshot, whose pre-publish depth can be the stale 0. A failed fresh read
            # reports `-`, not a guess.
            waiting = await self._fresh_waiting(fresh)
        else:
            reader = getattr(self._runs, "queue_snapshot", None)
            waiting = None if reader is None else reader()[0]
        fresh = self._demand() if self._demand is not None else None
        running = None if fresh is None else fresh[0].running
        return waiting, running

    async def _fresh_waiting(self, fresh: Callable[[], Awaitable[int]]) -> int | None:
        """The runner's fresh unclaimed count, or None when the read fails.

        WHY catch everything: this is a diagnostic on a notice already decided; a broker hiccup
        here must never stop the notice, it only turns the count into `-`.
        """
        try:
            return await fresh()
        except Exception:
            _logger.debug("unclaimed-run check: fresh queue depth unreadable", exc_info=True)
            return None


__all__ = ["UNCLAIMED_MESSAGE", "NoticeAudience", "QueuedRuns", "UnclaimedRunWarner"]
