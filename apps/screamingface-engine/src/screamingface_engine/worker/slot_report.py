"""The worker's slot-report publisher (OME-2133, spec D2): the runner says how many of its slots are
busy, so the App can count the runs that execute on live runners.

INVARIANT (spec D2, the same as the pod-deletion-cost publisher's D3): a report never stops or
delays a run. `notify` and `set_draining` are synchronous, do no I/O and cannot raise. `run` lives
in its own task, outside the supervisors' TaskGroup, and only `CancelledError` leaves it.

LAYERING: worker mode. It imports `runner_slots` and `subjects` from the package only.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable

from prometheus_client import Counter

from screamingface_engine.runner_slots import REPORT_INTERVAL_S, SlotReport, encode_report
from screamingface_engine.subjects import slot_report_subject_for

logger = logging.getLogger(__name__)

# Spec D2: a report does not go out less than 1 s after the previous attempt.
MIN_PUBLISH_INTERVAL_S = 1.0
# Spec D2: after a failed publish, the next try is 5 s later.
RETRY_S = 5.0

Publish = Callable[[str, bytes], Awaitable[None]]  # (subject, payload); nats `Client.publish` fits


class SlotReportPublisher:
    """Publishes the busy slot count of this runner.

    A change goes out at once, but at least `min_interval_s` after the previous attempt, and a
    burst of changes gives one report of the latest count. With no change the report repeats
    every `interval_s`. A failed publish is retried after `retry_s`.
    """

    def __init__(
        self,
        publish: Publish,
        *,
        runner_id: str,
        slots: int,
        writes: Counter,
        interval_s: float = REPORT_INTERVAL_S,
        min_interval_s: float = MIN_PUBLISH_INTERVAL_S,
        retry_s: float = RETRY_S,
    ) -> None:
        self._publish = publish
        self._runner_id = runner_id
        self._slots = slots
        self._writes = writes
        self._interval_s = interval_s
        self._min_interval_s = min_interval_s
        self._retry_s = retry_s
        self._subject = slot_report_subject_for(runner_id)
        # None until the first `notify`: nothing is published before the first count.
        self._busy: int | None = None
        self._draining = False
        self._wake = asyncio.Event()
        # Loop time of the last publish ATTEMPT (good or failed); None before the first one.
        self._last_attempt: float | None = None
        # True while the last attempt failed. WHY: only the FIRST failure of a streak logs at
        # WARNING. With no route to the broker every retry fails, and one WARNING per retry
        # would be a line every few seconds per runner with no end. The error counter has the rate.
        self._failing = False

    def notify(self, busy: int) -> None:
        """Store the latest busy count and wake `run`. Sync, no I/O, cannot raise."""
        if busy == self._busy:
            return
        self._busy = busy
        self._wake.set()

    def set_draining(self) -> None:
        """Mark the runner as draining and wake `run`. Sync, no I/O, cannot raise."""
        if self._draining:
            return
        self._draining = True
        self._wake.set()

    async def run(self) -> None:
        """Publish the report until cancelled. Only `CancelledError` leaves it."""
        await self._wake.wait()
        while True:
            await self._pace()
            # Read AFTER the pause: a burst during it gives ONE publish of the latest state.
            self._wake.clear()
            ok = await self._attempt()
            await self._wait_for_wake(self._interval_s if ok else self._retry_s)

    async def aclose(self) -> None:
        """Publish the last report, with `gone`. Never raises: the worker is exiting."""
        report = SlotReport(
            self._runner_id,
            busy=self._busy or 0,
            slots=self._slots,
            draining=self._draining,
            gone=True,
        )
        with contextlib.suppress(Exception):
            await self._publish(self._subject, encode_report(report))

    async def _pace(self) -> None:
        """Sleep until `min_interval_s` after the last attempt (spec D2)."""
        if self._last_attempt is None:
            return
        delay = self._last_attempt + self._min_interval_s - asyncio.get_running_loop().time()
        if delay > 0:
            await asyncio.sleep(delay)

    async def _attempt(self) -> bool:
        self._last_attempt = asyncio.get_running_loop().time()
        report = SlotReport(
            self._runner_id,
            busy=self._busy or 0,
            slots=self._slots,
            draining=self._draining,
        )
        try:
            await self._publish(self._subject, encode_report(report))
        except Exception as exc:  # CancelledError is a BaseException: a shutdown passes through
            self._writes.labels(outcome="error").inc()
            logger.log(
                logging.DEBUG if self._failing else logging.WARNING,
                "slot report publish failed with %r; retry in %.0fs "
                "(more failures of this streak log at DEBUG)",
                exc,
                self._retry_s,
            )
            self._failing = True
            return False
        self._writes.labels(outcome="ok").inc()
        if self._failing:
            self._failing = False
            logger.info("runner slot reports work again")
        return True

    async def _wait_for_wake(self, timeout_s: float) -> None:
        """Wait for a change OR the timeout, whichever is first. The event is not cleared here:
        `run` clears it after the pause, so a change during an attempt is not lost."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._wake.wait(), timeout_s)


__all__ = [
    "MIN_PUBLISH_INTERVAL_S",
    "RETRY_S",
    "Publish",
    "SlotReportPublisher",
]
