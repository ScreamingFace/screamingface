"""What the consumer of the outcome stream is doing, and whether its pull has gone dead (OME-1785).

FEATURE: first-class Runs, E5 P1 spec R4. The App's one writer pulls outcomes from the broker. A
pull can stop returning anything while outcomes wait, with no error to act on; `OutcomeFlow` tells
that apart from a quiet stream and from a writer that waits for its database.

INVARIANT: only a pull that is bound, holds no delivery and is not paused is called dead. A new
pull beside held deliveries would hand them out a second time, and out of order.

LAYERING: a shared leaf. The stream adapters write it; the writer's alarm reads it. No I/O.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Protocol

from screamingface_engine.candidate_outcomes import CandidateOutcomeStream

DEFAULT_EMPTY_WINDOW_S = 15.0
"""How long a pull must have returned nothing before a probe can count against it."""
_FAILED_PROBES = 2
"""How many probes in a row may time out on a live link before the pull is bound again."""


@dataclass(frozen=True)
class OutcomeBacklog:
    """What the broker says about the writer's consumer."""

    pending: int = 0
    """Outcomes never delivered yet."""
    ack_pending: int = 0
    """Outcomes delivered and not acked."""
    redelivered: int = 0
    delivered: int = 0
    """Deliveries so far, repeated ones included."""
    ack_floor: int = 0

    @property
    def empty(self) -> bool:
        return not self.pending and not self.ack_pending


class OutcomeFlow:
    """The state of one consumer, across the pulls it binds. Times are ``clock`` seconds."""

    rebinds: int = 0
    probe_errors: int = 0
    acl_errors: int = 0
    """The permission errors the broker reported. It tells the connection, not the call."""
    wedged: bool = False
    """A pull was found dead and nothing was delivered since."""

    def __init__(
        self,
        *,
        ack_wait_s: float,
        empty_window_s: float = DEFAULT_EMPTY_WINDOW_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.clock = clock
        self.ack_wait_s = ack_wait_s
        self.limit: int | None = None
        """The most the writer may hold; None for no limit."""
        self.writing: str | None = None
        """The outcome whose write is in hand: held until that write ends, whatever else does."""
        self._empty_window_s = empty_window_s
        self.backlog: OutcomeBacklog | None = None
        self.asked_at = clock()
        """When the probe that `backlog` answers began."""
        self.failing_since: float | None = None
        """When the first probe of the current run of failed ones started."""
        self.unbound_since: float | None = None
        """Since when no pull has completed a fetch."""
        self.paused_since: float | None = None
        self._held: set[str] = set()
        self._bound = False
        self._rebind = False
        self._failures = 0
        self._quiet_since = clock()
        self._mark: tuple[int, int] | None = None
        self._pending_since: float | None = None
        self._orphans_since: float | None = None

    @property
    def held(self) -> int:
        """Outcomes fetched and neither acked nor given up, those not yet yielded included."""
        return len(self._held)

    @property
    def pulls_paused(self) -> bool:
        return self.paused_since is not None

    @property
    def rebind_wanted(self) -> bool:
        return self._rebind and self._idle

    @property
    def _idle(self) -> bool:
        return self._bound and not self._held and not self.pulls_paused

    def pause(self, paused: bool) -> None:
        """The writer is full and stops pulling, or pulls again."""
        if paused != self.pulls_paused:
            self.paused_since = self.clock() if paused else None

    def binding(self) -> None:
        """A consumer starts; it has no pull yet."""
        if self.unbound_since is None:
            self.unbound_since = self.clock()

    def bound(self) -> None:
        self._bound = True
        self._rebind = False
        self._quiet_since = self.clock()
        self._start_over()

    def room(self, wanted: int) -> int:
        """How many of ``wanted`` outcomes the writer may still take."""
        return wanted if self.limit is None else min(wanted, max(0, self.limit - self.held))

    def fetched(self, keys: Iterable[str]) -> None:
        """A fetch ended with the outcomes of ``keys``, or with none. An outcome delivered again
        has the same key, so it counts once."""
        self.unbound_since = None
        new = set(keys)
        if new:
            self._held |= new
            self.wedged = self._rebind = False
            self._quiet_since = self.clock()
            self._start_over()

    def settled(self, key: str) -> None:
        """An outcome was acked, or given up."""
        self._held.discard(key)

    def released(self) -> None:
        """The consumer ended: what it held goes back to the broker, but for a write in hand."""
        self._held &= {self.writing}
        self._bound = self._rebind = False
        self._start_over()
        self.binding()

    def probe_failed(self, started: float, *, missing: bool = False, linked: bool = True) -> None:
        """The probe begun at ``started`` failed. ``missing``: the consumer does not exist.

        WHY nothing to bind again without a link: nats-py restores the subscription itself.
        """
        self.probe_errors += 1
        if self.failing_since is None:
            self.failing_since = started
        self._failures = self._failures + 1 if linked else 0
        self._start_over()
        if self._idle and (missing or self._failures >= _FAILED_PROBES):
            self._rebind = True

    def counted(self, backlog: OutcomeBacklog, started: float | None = None) -> None:
        """The probe begun at ``started``, or just now, was answered."""
        self.backlog = backlog
        self.asked_at = self.clock() if started is None else started
        self.failing_since = None
        self._failures = 0
        if backlog.empty:
            self.wedged = False

    def probed(self, backlog: OutcomeBacklog, started: float) -> None:
        """Compare the answer to the probe begun at ``started`` with the ones before it.

        The pull is dead when outcomes waited for it across two probes and none was delivered, or
        when unacked ones were not delivered again within the broker's own `ack_wait`.
        """
        self.counted(backlog, started)
        mark = (backlog.delivered, backlog.ack_floor)
        if mark != self._mark:
            self._start_over()
        self._mark = mark
        if not self._idle or started - self._quiet_since < self._empty_window_s:
            self._pending_since = self._orphans_since = None
            return
        waited = _since(self._pending_since, started, present=backlog.pending > 0)
        orphaned = _since(self._orphans_since, started, present=backlog.ack_pending > 0)
        self._pending_since, self._orphans_since = waited, orphaned
        if (waited is not None and started > waited) or (
            orphaned is not None and started - orphaned >= self.ack_wait_s
        ):
            self._rebind = self.wedged = True

    def _start_over(self) -> None:
        self._mark = None
        self._pending_since = self._orphans_since = None


def _since(known: float | None, now: float, *, present: bool) -> float | None:
    if not present:
        return None
    return now if known is None else known


class ConsumedOutcomes(CandidateOutcomeStream, Protocol):
    """The stream as its one writer sees it."""

    @property
    def flow(self) -> OutcomeFlow: ...

    async def probe(self) -> None:
        """Ask the broker for the backlog and record the answer, or the failure, in `flow`.
        Never raises, and ends in bounded time."""
        ...


__all__ = ["DEFAULT_EMPTY_WINDOW_S", "ConsumedOutcomes", "OutcomeBacklog", "OutcomeFlow"]
