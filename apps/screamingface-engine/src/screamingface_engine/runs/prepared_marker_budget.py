"""The budget of unused-topic stop markers (Unit 6, C14 gate 3).

FEATURE: Unit 6 prepared Router inputs. A stop of a topic that no prepared GET holds and that runs
no live ordinary work leaves a marker, so a prepared GET started on the topic later is refused.
Markers are bounded storage: this module holds the qualified values and one App's share of the
work that writes them. Stops of admitted executions and of live ordinary work never reach it.

INVARIANT: marker work never holds more than the Runs pool less its reserved fifth (rounded up),
so a stop of admitted or live work always finds a connection; and never more than
`IN_FLIGHT_PER_CALLER` transactions for one verified caller.
INVARIANT: every refusal is `MarkerRefused`, raised before anything is written.
INVARIANT: at most `CALLER_MARKERS` live markers are charged to one verified caller and at most
`GLOBAL_MARKERS` stand in all, whichever App wrote them.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Final

MARKER_GRACE: Final = timedelta(seconds=3600)
"""How long past its token's signed ``exp`` a marker is kept: it is eligible for deletion exactly
then, on the database clock."""
SWEEP_LAG: Final = timedelta(seconds=3600)
"""The sweep's hard lag: an eligible marker is deleted within it. The release estimate's term."""
GLOBAL_MARKERS: Final = 4096
"""Live unused-topic markers across every App."""
CALLER_MARKERS: Final = 256
"""Live unused-topic markers charged to one verified caller across every App and restart: what
keeps one caller's markers from taking another's room (C14 gate 3)."""
IN_FLIGHT_PER_CALLER: Final = 2
"""Marker transactions one verified caller may have in flight on one App."""
BUSY_RETRY_AFTER_S: Final = 30
"""``Retry-After`` for an in-flight or pool-share refusal: one transaction's bound."""
DEFAULT_POOL: Final = 5
"""Tortoise's asyncpg pool size when the database URL sets none."""
_RESERVED_FIFTHS: Final = 5


class MarkerRefused(Exception):
    """The budget refused a needed new marker; nothing was written.

    ``retry_after_s``: the whole seconds after which room is expected, at least 1.
    """

    def __init__(self, retry_after_s: int) -> None:
        super().__init__(retry_after_s)
        self.retry_after_s = retry_after_s


def marker_share(pool_size: int) -> int:
    """The connections of a Runs pool of ``pool_size`` that marker work may hold.

    WHY integer arithmetic: a float fifth of 15 rounds up to 4, not 3.
    """
    reserved = -(-pool_size // _RESERVED_FIFTHS)
    return max(0, pool_size - reserved)


class MarkerBudget:
    """One App's marker work: its in-flight transactions per caller and its pool share, with the
    global and per-caller caps that each marker transaction checks in the database.

    WHY in the App and not the database: both bounds are on this App's own pool and requests.
    INVARIANT (scope): both bounds are this App's memory alone. They bound no other App, start
    empty after a restart, and count a caller's transactions in flight, never its live markers.
    The caps are not: the database counts the live markers of every App, and of each caller.
    """

    def __init__(
        self,
        pool_size: int,
        *,
        cap: int = GLOBAL_MARKERS,
        caller_cap: int = CALLER_MARKERS,
        in_flight: int = IN_FLIGHT_PER_CALLER,
    ) -> None:
        self.cap = cap
        self.caller_cap = caller_cap
        self._share = marker_share(pool_size)
        self._in_flight = in_flight
        self._held = 0
        self._callers: dict[str, int] = {}

    @contextmanager
    def slot(self, caller: str) -> Iterator[None]:
        """Hold one marker transaction for ``caller`` while the block runs.

        Raises:
            MarkerRefused: ``caller`` already has its transactions in flight, or the share is
                held (``Retry-After`` `BUSY_RETRY_AFTER_S`). Nothing waits.
        """
        held = self._callers.get(caller, 0)
        # WHY refuse, not wait: a waiting stop would hold its request for an unbounded time.
        if held >= self._in_flight or self._held >= self._share:
            raise MarkerRefused(BUSY_RETRY_AFTER_S)
        self._callers[caller] = held + 1
        self._held += 1
        try:
            yield
        finally:
            self._held -= 1
            left = self._callers[caller] - 1
            if left:
                self._callers[caller] = left
            else:
                del self._callers[caller]


__all__ = [
    "BUSY_RETRY_AFTER_S",
    "CALLER_MARKERS",
    "DEFAULT_POOL",
    "GLOBAL_MARKERS",
    "IN_FLIGHT_PER_CALLER",
    "MARKER_GRACE",
    "SWEEP_LAG",
    "MarkerBudget",
    "MarkerRefused",
    "marker_share",
]
