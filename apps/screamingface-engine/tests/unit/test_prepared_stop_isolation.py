"""Unused-topic marker work at its full share stops nothing else (Unit 6, C14 gate 3).

FEATURE: Unit 6 prepared Router inputs. One App's marker transactions are bounded by its
`MarkerBudget`: two in flight per verified caller and the Runs pool less its reserved fifth, both
on this App alone (never fleet-wide); the global cap is the database's.
INVARIANT: while marker work holds every connection of its share (one transaction holding the
marker lock, the rest waiting on it), a stop of an admitted GET and a stop of live ordinary work
still decide on the reserved connection, uncharged; one more marker is refused at once with
`BUSY_RETRY_AFTER_S` and writes nothing.
INVARIANT: the same holds while the App's commit signals listen, which hold one connection of that
pool for good: the wired budget shares out only the rest.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from uuid import uuid4

from orm_cache_support import orm_cache_cleared
from prepared_claim_support import QUESTION, open_authority, slot, stored
from prepared_input_support import POSTGRES, World, world
from run_registry_support import postgres_server
from test_prepared_signals import _listening
from test_prepared_stop_markers import _markers
from test_prepared_stops import Log, _Runner
from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.config import Settings
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_marker_budget import (
    BUSY_RETRY_AFTER_S,
    MarkerBudget,
    MarkerRefused,
    marker_share,
)
from screamingface_engine.runs.prepared_stops import PreparedStops, StopAnswer, Stopper
from screamingface_engine.runs.prepared_terminals import PreparedTerminals
from screamingface_engine.runs.prepared_wiring import open_prepared

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

LOST_AFTER = timedelta(hours=48)
LIVE = "live-ordinary-topic"
# WHY two callers: each may hold two marker transactions; together they fill a share of 4.
MARKING = ["alice", "alice", "bob", "bob"]
BOUND_S = 10


async def _holds_marker_lock(conn: BaseDBAsyncClient) -> bool:
    (row,) = await conn.execute_query_dict(
        "SELECT count(*) AS held FROM pg_locks WHERE locktype = 'advisory' "
        "AND pid = pg_backend_pid() AND granted"
    )
    return bool(row["held"])


class _MarkersHeld(PreparedInputStore):
    """The store, holding open each transaction that took the marker lock until ``go`` is set."""

    def __init__(self, world: World) -> None:
        super().__init__(context=world.context)
        self.go = asyncio.Event()

    async def transact[T](self, work: Callable[[BaseDBAsyncClient], Awaitable[T]]) -> T:
        async def held(conn: BaseDBAsyncClient) -> T:
            answer = await work(conn)
            if await _holds_marker_lock(conn):
                await self.go.wait()
            return answer

        return await super().transact(held)


class _LiveRunner(_Runner):
    """The queue runner, running live ordinary work on `LIVE` alone."""

    async def exists(self, topic: str) -> bool:
        return topic == LIVE


async def _waiting(world: World) -> int:
    """How many transactions wait for an advisory lock: here, the marker lock."""
    row = await world.conn.fetchrow(
        "SELECT count(*) AS waiting FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
    )
    assert row is not None
    return int(row["waiting"])


async def _waiting_for_the_marker_lock(world: World, count: int) -> None:
    while await _waiting(world) < count:
        await asyncio.sleep(0.02)


async def _other_stops(
    stops: PreparedStops, admitted: str, exp: datetime
) -> tuple[int | None, StopAnswer, StopAnswer]:
    """One more unused-topic stop, then a live ordinary and an admitted one, by a third caller:
    the refused marker's ``Retry-After`` (None if it was not refused) and the two answers."""
    carol = Stopper("carol", exp)
    try:
        await stops.stop(uuid4().hex, carol)
        retry_after = None
    except MarkerRefused as busy:
        retry_after = busy.retry_after_s
    return retry_after, await stops.stop(LIVE, carol), await stops.stop(admitted, carol)


async def test_marker_work_at_its_full_share_leaves_admitted_and_live_stops_a_connection(
    world: World,
) -> None:
    await open_authority(world.conn)
    target = await slot(world, {"question": await stored(world.conn, QUESTION, "question")})
    held, log = _MarkersHeld(world), Log()
    runner, budget = _LiveRunner(log), MarkerBudget(held.pool_size())
    exp = await world.db_now() + timedelta(hours=1)
    marking = PreparedStops(PreparedTerminals(held, lost_after=LOST_AFTER), runner, budget)
    stops = PreparedStops(PreparedTerminals(world.store(), lost_after=LOST_AFTER), runner, budget)
    unused = [uuid4().hex for _ in MARKING]
    tasks = [
        asyncio.create_task(marking.stop(topic, Stopper(caller, exp)))
        for topic, caller in zip(unused, MARKING, strict=True)
    ]

    try:
        async with asyncio.timeout(BOUND_S):
            await _waiting_for_the_marker_lock(world, len(MARKING) - 1)
            answers = await _other_stops(stops, target.topic, exp)
    finally:
        held.go.set()
        marked = await asyncio.gather(*tasks, return_exceptions=True)

    assert answers == (BUSY_RETRY_AFTER_S, StopAnswer.ORDINARY, StopAnswer.STOPPED)
    assert ("bound stop", target.topic) in log
    assert marked == [StopAnswer.ORDINARY] * len(MARKING)
    assert set(await _markers(world)) == set(unused)


# --- with the App's commit signals listening on the same pool -----------------------------------


async def test_the_wired_budget_leaves_the_reserved_connection_while_the_signals_listen(
    world: World,
) -> None:
    """WHY the wired stops and a real listen: the listen holds one connection of the same pool
    for the App's life, which neither marker work nor any stop can take."""
    await open_authority(world.conn)
    target = await slot(world, {"question": await stored(world.conn, QUESTION, "question")})
    held, log = _MarkersHeld(world), Log()
    settings = Settings(jwt_secret="prepared-stop-isolation-secret-0123456789")
    parts = open_prepared(settings, held, world.context, job_runner=_LiveRunner(log))
    assert parts.stops is not None
    assert parts.signals is not None
    exp = await world.db_now() + timedelta(hours=1)
    share = marker_share(held.pool_size() - 1)

    async with _listening(parts.signals):
        tasks = [
            asyncio.create_task(parts.stops.stop(uuid4().hex, Stopper(caller, exp)))
            for caller in MARKING
        ]
        try:
            async with asyncio.timeout(BOUND_S):
                await _waiting_for_the_marker_lock(world, share - 1)
                answers = await _other_stops(parts.stops, target.topic, exp)
        finally:
            held.go.set()
            marked = await asyncio.gather(*tasks, return_exceptions=True)

    assert answers == (BUSY_RETRY_AFTER_S, StopAnswer.ORDINARY, StopAnswer.STOPPED)
    assert ("bound stop", target.topic) in log
    assert marked.count(StopAnswer.ORDINARY) == share
    refused = [each.retry_after_s for each in marked if isinstance(each, MarkerRefused)]
    assert refused == [BUSY_RETRY_AFTER_S] * (len(MARKING) - share)
