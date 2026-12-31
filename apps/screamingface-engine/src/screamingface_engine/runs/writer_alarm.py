"""The outcome writer's stall alarm: outcomes are not being written, and since when (OME-1785).

FEATURE: first-class Runs, E5 P1 spec R4. A writer that stopped loses nothing at first, since the
broker keeps what is not acked; past the stream's `max_age` it does. So an operator has to know.

INVARIANT: it fires within `stall_s` plus one tick of a fault that lasts, while the broker answers
its probes, and it only reports: it never binds a pull or cancels a write.
INVARIANT: the first settlement of a prepared root GET's proposal has a limit of its own, which
comes before the ordinary one and before a writer that is full: it is several transactions and a
stop, so 40 s of it is work, not a stall.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterator

from screamingface_engine.outcome_flow import OutcomeBacklog, OutcomeFlow

logger = logging.getLogger(__name__)

TICK_S = 5.0
STALL_S = 30.0
PREPARED_STALL_S = 120.0


class WriterAlarm:
    """Told by the writer what it does, and by the flow what the broker says."""

    def __init__(
        self,
        flow: OutcomeFlow,
        *,
        probe: Callable[[], Awaitable[None]] | None = None,
        tick_s: float = TICK_S,
        stall_s: float = STALL_S,
        prepared_stall_s: float = PREPARED_STALL_S,
    ) -> None:
        self.flow = flow
        self.stalled = False
        self._probe = probe
        self._tick_s = tick_s
        self._stall_s = stall_s
        self._prepared_stall_s = prepared_stall_s
        self._last_commit = flow.clock()
        self._writing = False
        self._prepared_since: float | None = None
        # When the first write tried since the last commit began to count.
        self._unwritten_since: float | None = None
        # From when deliveries that go up without a commit count.
        self._rising_since: float | None = None
        self._delivered: int | None = None
        # When the last probe answered was sent: what it did not tell yet came after.
        self._seen_at = self._last_commit
        # Whether a probe failed since the last one answered.
        self._unanswered = False

    @property
    def last_commit_age_s(self) -> float:
        """Seconds since the last commit, or since the writer started when there is none."""
        return self.flow.clock() - self._last_commit

    def writing(self, *, prepared: bool = False) -> None:
        """A write starts. ``prepared``: the first settlement of a prepared root GET's proposal."""
        now = self.flow.clock()
        self._writing = True
        self._prepared_since = now if prepared else None
        if not prepared and self._unwritten_since is None:
            self._unwritten_since = now

    def failed(self) -> None:
        self._writing = False
        self._prepared_since = None
        if self._unwritten_since is None:
            self._unwritten_since = self.flow.clock()

    def committed(self) -> None:
        self._writing = False
        self._prepared_since = None
        self._last_commit = self.flow.clock()
        self._recover()

    def _recover(self) -> None:
        """An outcome was committed, or none waits: the alarm ends, unless another cause lasts.

        INVARIANT: it never ends to begin again: a pull not bound yet, or any limit still passed,
        keeps it.
        """
        self._unwritten_since = self._rising_since = None
        if self.stalled and self.flow.unbound_since is None and self._reason() is None:
            logger.info("candidate outcomes are being written again")
            self.stalled = False

    def probed(self) -> None:
        """Read what the last probe found."""
        if self.flow.failing_since is not None:
            self._unanswered = True
        elif self.flow.backlog is not None:
            self._answered(self.flow.backlog)
        self.check()

    def _answered(self, backlog: OutcomeBacklog) -> None:
        flow = self.flow
        if self._unanswered:
            # WHY: what happened in the silence has no date, so it counts from this probe.
            self._unanswered = False
            self._seen_at = flow.asked_at - self._tick_s
        if backlog.empty and not self._writing and not flow.held:
            self._recover()
        elif self._delivered is not None and backlog.delivered > self._delivered:
            self._rises()
        # WHY not when the first answer shows more deliveries than outcomes nobody acked: they may
        # be a part of what a later one finds going up. With one each, that began after this probe.
        repeated = backlog.delivered - backlog.ack_floor > backlog.ack_pending
        if self._delivered is not None or not repeated:
            self._seen_at = flow.asked_at
        self._delivered = backlog.delivered

    def _rises(self) -> None:
        """Deliveries went up since the probe before this one.

        When that began is an estimate: after that probe was sent, or after the last commit, and a
        tick later at most is soon enough for `stall_s` plus one tick. So the alarm may come before
        `stall_s`, by the time an answer takes. After probes that were not answered it may come
        late instead, by as long as they were not.
        WHY not from now: a slow answer would add its own time to that. WHY also while a write is
        tried: that one may have started later, and would put the alarm off.
        """
        if self._rising_since is None:
            self._rising_since = max(self._seen_at, self._last_commit) + self._tick_s

    def check(self) -> None:
        """Fire when a limit has passed. Only a commit or an empty stream ends the alarm."""
        reason = None if self.stalled else self._reason()
        if reason is not None:
            self.stalled = True
            logger.error("candidate outcomes are not being written: %s", reason)

    def _reason(self) -> str | None:
        now = self.flow.clock()
        return next((reason for due, reason in self._limits() if now >= due), None)

    def _limits(self) -> Iterator[tuple[float, str]]:
        """When each thing that is wrong now becomes a stall, and why."""
        flow, stall_s = self.flow, self._stall_s
        if flow.failing_since is not None:
            yield flow.failing_since + stall_s, "the broker does not answer for the consumer"
        if flow.unbound_since is not None:
            yield flow.unbound_since + stall_s, "the writer cannot pull from the stream"
        if self._prepared_since is not None:
            due = self._prepared_since + self._prepared_stall_s
            yield due, "a prepared settlement does not end"
            return
        if flow.wedged:
            yield flow.asked_at, "outcomes wait on the stream and the pull returns none"
        if self._unwritten_since is not None:
            yield self._unwritten_since + stall_s, "no write has been committed"
        if flow.paused_since is not None:
            # WHY the commit too: a writer that is full and drains is not stalled.
            yield max(flow.paused_since, self._last_commit) + stall_s, "the writer is full"
        if self._rising_since is not None:
            yield self._rising_since + stall_s, "deliveries go up, none is written"

    async def run(self) -> None:
        """Check and probe on every tick, and check when a limit passes, until cancelled.

        WHY the probe runs beside the ticks: one that hangs must not delay the alarm.
        """
        loop = asyncio.get_running_loop()
        probing: asyncio.Task[None] | None = None
        self._last_commit = self._seen_at = self.flow.clock()
        tick = loop.time()
        try:
            while True:
                self.check()
                if loop.time() >= tick:
                    if probing is None or probing.done():
                        probing = asyncio.create_task(self._probe_once())
                    tick = max(tick + self._tick_s, loop.time())
                await asyncio.sleep(self._until_a_limit(tick - loop.time()))
        finally:
            if probing is not None:
                probing.cancel()
                await asyncio.gather(probing, return_exceptions=True)

    def _until_a_limit(self, tick_s: float) -> float:
        """``tick_s``, or less when a limit passes sooner. WHY: a limit is a minimum, so a check
        a moment before one does not fire, and the next tick could be too late."""
        now = self.flow.clock()
        return max(0.0, min([tick_s, *(due - now for due, _ in self._limits() if due > now)]))

    async def _probe_once(self) -> None:
        if self._probe is None:
            return
        try:
            await self._probe()
        except Exception:
            logger.exception("the outcome stream's probe failed")
        self.probed()


__all__ = ["PREPARED_STALL_S", "STALL_S", "TICK_S", "WriterAlarm"]
