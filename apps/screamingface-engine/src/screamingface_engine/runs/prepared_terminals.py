"""A prepared root GET's terminal decision and stop obligation, one store transaction each (Unit 6).

FEATURE: Unit 6 prepared Router inputs (C14). Runs owns one decision per prepared GET: the stop
entries, the App's outcome consumer, the lost settlement and the delivery repair all commit
through `commit` or `stop`, and read what stands with `decision`. A stop of a topic nothing holds
marks it with `mark`, within the global marker cap and its verified caller's.

INVARIANT: a commit whose COMMIT was sent and whose answer was lost is read again on a new
transaction: a kind that stands is answered as not won (its writer's own code is unknown), and
an unset row raises the commit's error, so the caller tries again. Nothing is inferred.
INVARIANT (stop completion, C14): an obligation completes only on proof that no paid work can
start or continue (no granted release, or the one granted claim's end report), or by the time
release at ``t0`` plus the lost threshold. Callers complete only after their own bound stop was
sent.
INVARIANT (skew): a commit or a completion stamped by an App clock behind the row it is checked
against raises (SQLSTATE 23514) and writes nothing; it is an error like any database error, never
an answer, and the caller's next try, with a later clock, writes it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from uuid import UUID

from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.runs import prepared_terminal_rows as rows
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_marker_budget import (
    CALLER_MARKERS,
    MARKER_GRACE,
    SWEEP_LAG,
    MarkerRefused,
)
from screamingface_engine.runs.prepared_terminal_rows import (
    Committed,
    Decision,
    Due,
    Kind,
    Position,
)


@dataclass(frozen=True, slots=True)
class StopDecision:
    """What a stop decided: ``committed`` for a GET's admission, None when a marker stands."""

    committed: Committed | None


class PreparedTerminals:
    """The terminal decisions of prepared root GETs in the prepared input store.

    Raises (every method): whatever `PreparedInputStore.transact` raises when the store cannot
    answer (``TimeoutError``, a database error): an outage, never an answer.
    """

    def __init__(
        self,
        store: PreparedInputStore,
        *,
        lost_after: timedelta,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._store = store
        self._lost_after = lost_after
        self._clock = clock

    @property
    def lost_after(self) -> timedelta:
        """The lost threshold: an unsettled GET is lost, and a stop released by time, past it."""
        return self._lost_after

    async def decision(self, topic: str) -> Decision | None:
        """The topic's admission or marker, None for neither."""
        return await self._store.transact(lambda conn: rows.decision_of(conn, topic))

    async def kind(self, admission_id: UUID) -> Kind | None:
        """The kind that stands for the GET, None while none does."""
        return await committed_kind_in(self._store, admission_id)

    async def stop(self, topic: str) -> StopDecision | None:
        """Decide a stop of ``topic`` on what holds it: ``stopped`` on its GET's admission, nothing
        on a marker; None when nothing holds it, and nothing is written."""

        async def work(conn: BaseDBAsyncClient) -> StopDecision | None:
            return await self._decide(conn, await rows.decision_of(conn, topic))

        return await self._sent(work, partial(self._reread, topic))

    async def mark(
        self,
        topic: str,
        expires_at: datetime,
        cap: int,
        *,
        caller: str | None = None,
        caller_cap: int = CALLER_MARKERS,
    ) -> StopDecision:
        """Mark ``topic`` stopped, so a prepared GET started on it later is refused: kept for the
        stop token's signed ``expires_at`` plus `MARKER_GRACE`. When an admission or a marker
        holds the topic by then, decide on it as `stop` does instead.

        ``caller``: the verified caller a new marker is charged to, of whom at most
        ``caller_cap`` markers stand. None charges no caller; the marker still counts against
        ``cap``.

        Raises:
            MarkerRefused: ``cap`` markers or more stand, or ``caller_cap`` of ``caller``'s; its
                wait is the latest of the refusing scopes'. Nothing was written.
        """

        async def work(conn: BaseDBAsyncClient) -> StopDecision:
            await rows.lock_markers(conn)
            found = await rows.decision_of(conn, topic)
            if found is None:
                # INVARIANT: the budget only for a new marker; what holds the topic is decided.
                await _room_for_marker(conn, cap, caller, caller_cap)
                if await rows.mark_stopped(conn, topic, expires_at, MARKER_GRACE, caller):
                    return StopDecision(None)
                # WHY again: a GET's admission took the topic after the read above.
                found = await rows.decision_of(conn, topic)
            # WHY nothing for no row: a sweep deleted the marker the insert met; it was spent.
            return await self._decide(conn, found) or StopDecision(None)

        return await self._sent(work, partial(self._reread, topic))

    async def commit(self, admission_id: UUID, kind: Kind) -> Committed | None:
        """Commit ``kind`` as the GET's terminal unless one stands; None for no such GET."""

        async def reread() -> Committed | None:
            stands = await self.kind(admission_id)
            return None if stands is None else Committed(admission_id, False, stands)

        return await self._sent(
            lambda conn: rows.compare_and_set(conn, admission_id, kind, self._clock()), reread
        )

    async def stop_pending(self, admission_id: UUID) -> bool:
        """Whether the GET's stop is still owed to the worker."""
        return await self._store.transact(lambda conn: rows.stop_pending(conn, admission_id))

    async def complete_unreleased(self, admission_id: UUID) -> bool:
        """Complete the GET's pending stop when no release of its inputs was ever granted.

        WHY the check holds at any time after the stop: every release after it is refused.
        """

        async def work(conn: BaseDBAsyncClient) -> bool:
            if await rows.granted_pairs(conn, admission_id):
                return False
            return await rows.complete(conn, admission_id, self._clock())

        return await self._store.transact(work)

    async def complete_ended(self, admission_id: UUID, claim_id: UUID, epoch: int) -> bool:
        """Complete the GET's pending stop when the one granted release is ``(claim_id, epoch)``,
        whose end was reported."""

        async def work(conn: BaseDBAsyncClient) -> bool:
            if await rows.granted_pairs(conn, admission_id) != {(claim_id, epoch)}:
                return False
            return await rows.complete(conn, admission_id, self._clock())

        return await self._store.transact(work)

    async def release_by_time(self, admission_id: UUID) -> bool:
        """Release the GET's pending stop once ``t0`` plus the lost threshold has passed.

        WHY only then: it is a policy, not proof that the worker stopped.
        """

        async def work(conn: BaseDBAsyncClient) -> bool:
            if not await rows.past_lost(conn, admission_id, self._lost_after):
                return False
            return await rows.complete(conn, admission_id, self._clock())

        return await self._store.transact(work)

    async def lost(self, limit: int, after: Position | None = None) -> list[Due]:
        """GETs still unsettled past the lost threshold, oldest first, after ``after``."""
        return await self._store.transact(
            lambda conn: rows.unset_since(conn, self._lost_after, limit, after)
        )

    async def settled_within(
        self, after: timedelta, window: timedelta, limit: int, since: Position | None = None
    ) -> list[Due]:
        """GETs whose terminal committed between ``window`` and ``after`` ago on this App's
        clock, after ``since``."""
        now = self._clock()
        return await self._store.transact(
            lambda conn: rows.settled_within(conn, now, after, window, limit, since)
        )

    async def pending_stops(self, limit: int, after: Position | None = None) -> list[Due]:
        """GETs whose stop is still owed to the worker, after ``after``."""
        return await self._store.transact(lambda conn: rows.pending_stops(conn, limit, after))

    async def newest_lost(self) -> Position | None:
        """Where `lost` would list its newest GET now; None when it would list none."""
        return _newest(
            await self._store.transact(
                lambda conn: rows.unset_since(conn, self._lost_after, 1, newest=True)
            )
        )

    async def newest_settled(self, after: timedelta, window: timedelta) -> Position | None:
        """Where `settled_within` would list its newest GET now; None when it would list none."""
        now = self._clock()
        return _newest(
            await self._store.transact(
                lambda conn: rows.settled_within(conn, now, after, window, 1, newest=True)
            )
        )

    async def newest_pending_stop(self) -> Position | None:
        """Where `pending_stops` would list its newest stop now; None when it would list none."""
        return _newest(
            await self._store.transact(lambda conn: rows.pending_stops(conn, 1, newest=True))
        )

    async def delete_spent_markers(self, limit: int) -> int:
        """Delete stop markers no GET can pass any more; how many."""
        return await self._store.transact(lambda conn: rows.delete_spent_markers(conn, limit))

    async def _decide(self, conn: BaseDBAsyncClient, found: Decision | None) -> StopDecision | None:
        if found is None:
            return None
        if found.admission_id is None:
            return StopDecision(None)
        return StopDecision(
            await rows.compare_and_set(conn, found.admission_id, "stopped", self._clock())
        )

    async def _reread(self, topic: str) -> StopDecision | None:
        """What a stop whose commit's answer was lost decided; None for unknown."""
        found = await self.decision(topic)
        if found is not None and found.admission_id is None:
            return StopDecision(None)
        if found is None or found.admission_id is None or found.kind is None:
            return None
        return StopDecision(Committed(found.admission_id, False, found.kind))

    async def _sent[T](
        self,
        work: Callable[[BaseDBAsyncClient], Awaitable[T]],
        reread: Callable[[], Awaitable[T | None]],
    ) -> T:
        """Run ``work``; when its commit's answer is lost, ``reread`` decides what stands."""
        reached = False

        async def tracked(conn: BaseDBAsyncClient) -> T:
            nonlocal reached
            answer = await work(conn)
            # WHY last: an error after this point is the commit's (or its bound's).
            reached = True
            return answer

        try:
            return await self._store.transact(tracked)
        except Exception:
            if not reached:
                raise
            stands = await reread()
            if stands is None:
                # Not applied, or no such row: the caller tries the whole step again.
                raise
            return stands


async def committed_kind_in(store: PreparedInputStore, admission_id: UUID) -> Kind | None:
    """The kind that stands for the GET in ``store``, None while none does: one statement with no
    lock, how a pending GET reads it on every wake."""
    return await store.transact(lambda conn: rows.committed_kind(conn, admission_id))


async def _room_for_marker(
    conn: BaseDBAsyncClient, cap: int, caller: str | None, caller_cap: int
) -> None:
    """Raise `MarkerRefused` unless one more marker fits every scope: all markers within ``cap``
    and, when charged, ``caller``'s within ``caller_cap``; under the marker lock.

    WHY the latest wait: a retry before it is still refused by the scope that set it.
    """
    waits = [await rows.marker_wait(conn, cap, SWEEP_LAG)]
    if caller is not None:
        waits.append(await rows.marker_wait(conn, caller_cap, SWEEP_LAG, caller=caller))
    refusing = [wait for wait in waits if wait is not None]
    if refusing:
        raise MarkerRefused(max(refusing))


def _newest(listed: list[Due]) -> Position | None:
    return listed[0].position if listed else None


__all__ = ["Kind", "PreparedTerminals", "StopDecision", "committed_kind_in"]
