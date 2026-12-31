"""The outcome writer's stall alarm: outcomes are not being written, and since when (OME-1785).

FEATURE: first-class Runs, E5 P1 spec R4. A writer that stopped loses nothing at first, since the
broker keeps what is not acked; past the stream's `max_age` it does. So an operator has to know.

INVARIANT: it fires within `stall_s` plus one tick of a fault that lasts, and it only reports: it
never binds a pull or cancels a write.
INVARIANT: the first settlement of a prepared root GET's proposal has a limit of its own, which
comes before the ordinary one and before a writer that is full: it is several transactions and a
stop, so 40 s of it is work, not a stall.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from screamingface_engine.outcome_flow import OutcomeFlow

logger = logging.getLogger(__name__)

TICK_S = 5.0
STALL_S = 30.0
PREPARED_STALL_S = 120.0
# The part of a tick a check may come early by. WHY: a fault first seen on one tick is judged on
# later ones, and two sleeps are never exactly as long.
_EARLY = 0.1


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
        # When a probe first saw deliveries go up since the last commit.
        self._rising_since: float | None = None
        self._delivered: int | None = None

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
        self._clear()

    def _clear(self) -> None:
        self._unwritten_since = self._rising_since = None
        if self.stalled:
            logger.info("candidate outcomes are being written again")
        self.stalled = False

    def probed(self) -> None:
        """Read what the last probe found."""
        backlog = self.flow.backlog
        if backlog is not None and self.flow.failing_since is None:
            if backlog.empty and not self._writing and not self.flow.held:
                self._clear()
            elif self._delivered is not None and backlog.delivered > self._delivered:
                if self._rising_since is None:
                    self._rising_since = self.flow.clock()
            self._delivered = backlog.delivered
        self.check()

    def check(self) -> None:
        """Fire when a limit has passed. Only a commit or an empty stream ends the alarm."""
        reason = None if self.stalled else self._reason()
        if reason is not None:
            self.stalled = True
            logger.error("candidate outcomes are not being written: %s", reason)

    def _reason(self) -> str | None:
        flow = self.flow
        ordinary = self._prepared_since is None
        checks = (
            (self._over(flow.failing_since), "the broker does not answer for the consumer"),
            (self._over(flow.unbound_since), "the writer cannot pull from the stream"),
            (
                self._over(self._prepared_since, self._prepared_stall_s),
                "a prepared settlement does not end",
            ),
            (ordinary and flow.wedged, "outcomes wait on the stream and the pull returns none"),
            (ordinary and self._over(self._unwritten_since), "no write has been committed"),
            (ordinary and self._over(flow.paused_since), "the writer is full"),
            (ordinary and self._over(self._rising_since), "deliveries go up, none is written"),
        )
        return next((reason for holds, reason in checks if holds), None)

    def _over(self, since: float | None, limit: float | None = None) -> bool:
        if since is None:
            return False
        passed = self.flow.clock() - since
        return passed >= (self._stall_s if limit is None else limit) - _EARLY * self._tick_s

    async def run(self) -> None:
        """Check and probe on every tick, until cancelled.

        WHY the probe runs beside the ticks: one that hangs must not delay the alarm.
        """
        loop = asyncio.get_running_loop()
        probing: asyncio.Task[None] | None = None
        self._last_commit = self.flow.clock()
        tick = loop.time()
        try:
            while True:
                self.check()
                if probing is None or probing.done():
                    probing = asyncio.create_task(self._probe_once())
                tick = max(tick + self._tick_s, loop.time())
                await asyncio.sleep(tick - loop.time())
        finally:
            if probing is not None:
                probing.cancel()
                await asyncio.gather(probing, return_exceptions=True)

    async def _probe_once(self) -> None:
        if self._probe is None:
            return
        try:
            await self._probe()
        except Exception:
            logger.exception("the outcome stream's probe failed")
        self.probed()


__all__ = ["PREPARED_STALL_S", "STALL_S", "TICK_S", "WriterAlarm"]
