"""A driver-started run's outcome, published again until the stream takes it (E5 P2 spec R6).

FEATURE: a detached Run (OME-1837). A Candidate whose outcome is lost stays `scheduled`, holding
one of its owner's slots (the runner's per-caller cap), until the driver settles it from its
terminal frame `run_outcome_grace_s` later, with no cost and no record (R7). For a run the
Engine's driver started, the worker retries a publish the stream refused because its broker was
unreachable or it was full (`OutcomeNotAccepted`), with backoff, until it lands or the worker
drains. Any other refusal is logged and dropped, as before.

INVARIANT: a retry is a task of its own, apart from the run's queue message, which is acked as
before, so it holds no worker slot. The drain awaits it.

INVARIANT: no outcome is dropped to make room for another. The backlog is bounded by the runs this
worker finishes during one outage, at a few KiB each; an operator sees it grow (a warning, and
`outcome_retries_pending`).

LAYERING: the worker's.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
from typing import Protocol

from screamingface_engine.candidate_outcomes import (
    CandidateOutcome,
    OutcomeNotAccepted,
    within_cap,
)
from screamingface_engine.worker.metrics import WorkerMetrics, build_worker_metrics

logger = logging.getLogger(__name__)

FIRST_DELAY_S = 1.0
MAX_DELAY_S = 30.0
# How many retries publish at once, so a broker that is back is not met by the whole backlog.
MAX_CONCURRENT_RETRIES = 4
# The backlog above which an operator is warned.
WARN_PENDING = 256


class _Publishes(Protocol):
    async def publish(self, topic: str, outcome: CandidateOutcome) -> None: ...


class OutcomeRetries:
    """Publishes outcomes, retrying the ones the stream could not take now."""

    def __init__(
        self,
        stream: _Publishes,
        *,
        first_delay_s: float = FIRST_DELAY_S,
        max_delay_s: float = MAX_DELAY_S,
        metrics: WorkerMetrics | None = None,
    ) -> None:
        self._stream = stream
        self._first_delay_s = first_delay_s
        self._max_delay_s = max_delay_s
        # Each retry, and the topic it is for.
        self._tasks: dict[asyncio.Task[None], str] = {}
        self._turns = asyncio.Semaphore(MAX_CONCURRENT_RETRIES)
        self._draining = asyncio.Event()
        metrics = metrics if metrics is not None else build_worker_metrics()
        metrics.outcome_retries_pending.set_function(lambda: self.pending)
        self._dropped = metrics.outcome_publish_dropped

    @property
    def pending(self) -> int:
        """How many outcomes are still being retried."""
        return len(self._tasks)

    async def publish(self, topic: str, outcome: CandidateOutcome) -> None:
        """Publish ``outcome`` now; if the stream cannot take it now, keep trying apart."""
        outcome = within_cap(topic, outcome)
        refusal = await self._attempt(topic, outcome)
        if refusal is None:
            return
        logger.warning("the outcome of %s was not taken (%r); retrying it", topic, refusal)
        task = asyncio.create_task(self._retry(topic, outcome))
        self._tasks[task] = topic
        task.add_done_callback(self._tasks.pop)
        if self.pending == WARN_PENDING + 1:
            logger.warning("%d outcomes wait for the stream to take them", self.pending)

    async def _attempt(self, topic: str, outcome: CandidateOutcome) -> OutcomeNotAccepted | None:
        """Publish once. Returns why the stream could not take it now, or `None` when there is
        nothing left to try: it landed, or it was refused for good."""
        try:
            await self._stream.publish(topic, outcome)
        except OutcomeNotAccepted as exc:
            return exc
        except Exception:
            logger.exception("could not publish the candidate outcome of %s", topic)
            self._dropped.inc()
        return None

    async def _retry(self, topic: str, outcome: CandidateOutcome) -> None:
        delay = self._first_delay_s
        woken = False
        while True:
            if woken:
                # The drain is short: try at the first pace until it ends.
                await asyncio.sleep(self._first_delay_s)
            else:
                woken = await self._drain_starts_within(random.uniform(self._first_delay_s, delay))
            async with self._turns:
                if await self._attempt(topic, outcome) is None:
                    return
            delay = min(delay * 2, self._max_delay_s)

    async def _drain_starts_within(self, delay_s: float) -> bool:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._draining.wait(), delay_s)
        return self._draining.is_set()

    async def drain(self, grace_s: float) -> None:
        """Try every waiting outcome at once, give them up to ``grace_s`` to land, then stop the
        rest: the worker exits."""
        # WHY wake them: a backoff can be longer than the whole drain, so an outcome would be lost
        # with the broker already back.
        self._draining.set()
        if self._tasks:
            await asyncio.wait(set(self._tasks), timeout=max(grace_s, 0))
        left = dict(self._tasks)
        for task in left:
            task.cancel()
        await asyncio.gather(*left, return_exceptions=True)
        for task, topic in left.items():
            if task.cancelled():
                logger.error("the outcome of %s was not published before the worker stopped", topic)
                self._dropped.inc()


__all__ = ["OutcomeRetries"]
