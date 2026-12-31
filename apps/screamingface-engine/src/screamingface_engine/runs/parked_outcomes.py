"""The outcomes the App's writer holds, and which of them it writes next (OME-1785, spec R4).

FEATURE: first-class Runs. The writer keeps reading while a write fails or waits, so one Run whose
row is locked does not hold back every other Run's Candidates.

INVARIANT: a topic's outcomes are written in the order they came: only its first one is ever ready.
A Candidate's state is first-wins, so a later outcome must not pass a failed earlier one.
INVARIANT: waiting never counts against an outcome. Its age starts at its own first failure, and is
read only right after a failure, so neither a long queue nor one long write makes it give up.
LAYERING: control plane (`runs`). No I/O.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from screamingface_engine.outcome_delivery import OutcomeDelivery

IN_PLACE_TRIES = 12
"""How many times one outcome is tried before it goes back to the stream (about a minute at the
writer's default delay)."""
MAX_PARK_AGE_S = 60.0
"""How long after its first failure an outcome may still be tried."""


@dataclass(slots=True, eq=False)
class Parked:
    """One outcome the writer holds."""

    delivery: OutcomeDelivery
    number: int
    due: float
    tries: int = 0
    failing_since: float | None = None


class ParkedOutcomes:
    """What the writer holds, by topic. Times are ``clock`` seconds."""

    def __init__(self, *, retry_s: float, max_age_s: float, clock: Callable[[], float]) -> None:
        self._retry_s = retry_s
        self._max_age_s = max_age_s
        self._clock = clock
        self._topics: dict[str, deque[Parked]] = {}
        self._numbers = itertools.count()
        self._changed = asyncio.Event()
        self._freed = asyncio.Event()
        self.closed = False

    def __len__(self) -> int:
        return sum(len(entries) for entries in self._topics.values())

    def deliveries(self) -> list[OutcomeDelivery]:
        return [entry.delivery for entries in self._topics.values() for entry in entries]

    def add(self, delivery: OutcomeDelivery) -> None:
        """Hold ``delivery``. INVARIANT: one held already keeps its place and its tries; the new
        delivery only replaces the old one, whose ack may have expired."""
        entries = self._topics.setdefault(delivery.topic, deque())
        for entry in entries:
            if delivery.key and entry.delivery.key == delivery.key:
                entry.delivery = delivery
                return
        entries.append(Parked(delivery, next(self._numbers), self._clock()))
        self._changed.set()

    def next(self) -> Parked | None:
        """The outcome to write now: of those due, the one due first, then the oldest."""
        now = self._clock()
        due = [head for head in self._heads() if head.due <= now]
        return min(due, key=lambda head: (head.due, head.number), default=None)

    def due_in(self) -> float | None:
        """Seconds until an outcome is due; None when nothing is held."""
        first = min((head.due for head in self._heads()), default=None)
        return None if first is None else max(0.0, first - self._clock())

    def failed(self, entry: Parked) -> bool:
        """The write of ``entry`` failed; whether it is given up, and so no longer held.

        WHY one shared moment: topics that fail together (the database is down) are then tried
        again together, oldest first, so what was published first is also written first.
        """
        now = self._clock()
        entry.tries += 1
        if entry.failing_since is None:
            entry.failing_since = now
        if entry.tries >= IN_PLACE_TRIES or now - entry.failing_since >= self._max_age_s:
            self.remove(entry)
            return True
        waiting = [head.due for head in self._heads() if head.tries and head.due > now]
        entry.due = min([now + self._retry_s, *waiting])
        return False

    def remove(self, entry: Parked) -> None:
        """``entry`` is no longer held; the next outcome of its topic is ready."""
        entries = self._topics[entry.delivery.topic]
        entries.remove(entry)
        if not entries:
            del self._topics[entry.delivery.topic]
        self._freed.set()

    def close(self) -> None:
        """Let the writer end after the write in hand."""
        self.closed = True
        self._changed.set()

    async def wait(self) -> None:
        """Until an outcome is due, one arrives, or `close`. INVARIANT: the clock alone is enough:
        an outcome that failed is tried again with no further traffic."""
        self._changed.clear()
        if self.closed:
            return
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(self.due_in()):
                await self._changed.wait()

    async def wait_for_room(self, limit: int) -> None:
        while len(self) >= limit:
            self._freed.clear()
            await self._freed.wait()

    def _heads(self) -> list[Parked]:
        return [entries[0] for entries in self._topics.values()]


__all__ = ["IN_PLACE_TRIES", "MAX_PARK_AGE_S", "Parked", "ParkedOutcomes"]
