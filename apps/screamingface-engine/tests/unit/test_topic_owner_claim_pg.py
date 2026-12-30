"""One execution kind per root topic, claimed on PostgreSQL by both root GET kinds (C14).

FEATURE: Unit 6 prepared Router inputs. The ordinary claim and the prepared admission on one
database, as two Apps sharing it run them: in turn, and with one in flight while the other runs.
STORY: as the Engine, whichever kind commits a topic first keeps it; the other kind is refused
before it holds, queues or charges anything, and nothing it wrote stands.

INVARIANT: the first committed owner fixes the kind for good; a refused or rolled-back claim
leaves no owner. A prepared GET takes the topic's decision first (a duplicate, a marker's
cancellation, even on an ordinary topic), then the owner; the ordinary claim takes the owner only.
INVARIANT: each claim inserts, then locks with a separate statement at READ COMMITTED, stated by
the claim whatever the database's default; an owner removed between the two is lost, never won.
INVARIANT: the ordinary claim waits at most 3 s for the owner's lock; a new ordinary reservation
rechecks the token's expiry on the database clock.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any, cast

import asyncpg
import pytest
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import KEY, QUESTION, open_authority
from prepared_input_support import POSTGRES, World, world
from run_registry_support import postgres_server
from test_prepared_get_admission import _counts, _current, _marker, _request
from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.runs import db, prepared_admission
from screamingface_engine.runs.prepared_admission import (
    AdmissionRefusal,
    AdmissionRefused,
    admit_get,
)
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.topic_owners import (
    OWNERS,
    Kind,
    OrdinaryClaim,
    OwnerLost,
    TopicOwners,
    claim_kind,
)

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

TOPIC = "c" * 64
# Long enough to tell a claim that waits from one that answered at once.
STILL_WAITING_S = 0.5


async def _ready(world: World) -> None:
    """An open authority and a committed question generation ALICE can hold."""
    await open_authority(world.conn, key_id=KEY.key_id)
    await _current(world.conn, QUESTION, "question")


async def _owner(conn: asyncpg.Connection, topic: str = TOPIC) -> tuple[str, bool] | None:
    """The topic's owner kind and whether it is retained for good, or None."""
    row = await conn.fetchrow(
        f"SELECT kind, retain_until = 'infinity' AS forever FROM {OWNERS} WHERE topic = $1", topic
    )
    return None if row is None else (row["kind"], row["forever"])


async def _ordinary(
    world: World, *, exp_in: float | None = 3_600, store: PreparedInputStore | None = None
) -> OrdinaryClaim:
    now = await world.db_now()
    expires_at = None if exp_in is None else now + timedelta(seconds=exp_in)
    return await TopicOwners(store or world.store()).claim_ordinary(TOPIC, expires_at)


async def _prepared(
    world: World,
    *,
    store: PreparedInputStore | None = None,
    exp_in: float = 3_600,
    reserve: Callable[[], Awaitable[None]] | None = None,
) -> Any:
    request = _request(topic=TOPIC, exp_in=exp_in)(await world.db_now())
    return await admit_get(store or world.store(), KEY.key_id, request, reserve=reserve)


async def _refused(world: World, **kwargs: Any) -> AdmissionRefusal:
    with pytest.raises(AdmissionRefused) as refused:
        await _prepared(world, **kwargs)
    return refused.value.refusal


async def _nothing_admitted(world: World) -> None:
    assert set((await _counts(world.conn)).values()) == {0}


async def _still_waiting(task: asyncio.Task[Any]) -> bool:
    await asyncio.sleep(STILL_WAITING_S)
    return not task.done()


# --- in turn ------------------------------------------------------------------------------------


async def test_the_first_ordinary_claim_owns_the_topic_for_good_and_ordinary_reclaims(
    world: World,
) -> None:
    assert await _ordinary(world) is OrdinaryClaim.OWNED
    assert await _ordinary(world) is OrdinaryClaim.OWNED

    assert await _owner(world.conn) == ("ordinary", True)


async def test_a_prepared_get_on_an_ordinary_topic_is_a_duplicate_that_leaves_nothing(
    world: World,
) -> None:
    await _ready(world)
    await _ordinary(world)

    assert await _refused(world) is AdmissionRefusal.DUPLICATE

    await _nothing_admitted(world)
    assert await _owner(world.conn) == ("ordinary", True)


async def test_an_ordinary_start_on_an_admitted_topic_is_refused_and_writes_nothing(
    world: World,
) -> None:
    await _ready(world)
    await _prepared(world)
    before = await _counts(world.conn)

    assert await _ordinary(world) is OrdinaryClaim.PREPARED

    assert await _owner(world.conn) == ("prepared", True)
    assert await _counts(world.conn) == before


async def test_a_marker_cancels_a_prepared_get_on_an_ordinary_topic_first(world: World) -> None:
    """Decision first: the marker's cancellation answers, never the ordinary owner."""
    await _ready(world)
    await _ordinary(world)
    await _marker(world.conn, TOPIC)

    assert await _refused(world) is AdmissionRefusal.CANCELED

    assert await _owner(world.conn) == ("ordinary", True)


async def test_a_marker_alone_owns_no_kind_and_lets_an_ordinary_start_claim(world: World) -> None:
    await _marker(world.conn, TOPIC)

    assert await _ordinary(world) is OrdinaryClaim.OWNED
    assert await _owner(world.conn) == ("ordinary", True)


async def test_a_prepared_get_refused_after_its_claim_leaves_no_owner(world: World) -> None:
    """The expiry is read after the owner, and the refusal rolls the claim back with the rest."""
    await _ready(world)

    assert await _refused(world, exp_in=-1) is AdmissionRefusal.EXPIRED

    assert await _owner(world.conn) is None
    assert await _ordinary(world) is OrdinaryClaim.OWNED


async def test_a_new_ordinary_reservation_past_expiry_on_the_db_clock_leaves_no_owner(
    world: World,
) -> None:
    """A request paused after authentication: its token expired before it reserved."""
    assert await _ordinary(world, exp_in=-1) is OrdinaryClaim.EXPIRED

    assert await _owner(world.conn) is None


async def test_an_ordinary_owner_keeps_the_topic_for_a_late_ordinary_start(world: World) -> None:
    """Sticky ordinary: the owner is exclusion, not a second expiry check."""
    await _ordinary(world)

    assert await _ordinary(world, exp_in=-1) is OrdinaryClaim.OWNED
    assert await _ordinary(world, exp_in=None) is OrdinaryClaim.OWNED


# --- one in flight while the other runs ---------------------------------------------------------


@pytest.mark.parametrize("commits", [True, False], ids=["admitted", "refused at capacity"])
async def test_an_ordinary_claim_waits_for_a_prepared_admission_in_flight(
    world: World, commits: bool
) -> None:
    await _ready(world)
    reserving, go = asyncio.Event(), asyncio.Event()

    async def reserve() -> None:
        reserving.set()
        await go.wait()
        if not commits:
            raise RuntimeError("at capacity")

    admission = asyncio.create_task(_prepared(world, reserve=reserve))
    await asyncio.wait_for(reserving.wait(), 10)
    ordinary = asyncio.create_task(_ordinary(world))
    assert await _still_waiting(ordinary), "the ordinary claim waits on the prepared owner"
    go.set()
    if commits:
        await admission
    else:
        with pytest.raises(RuntimeError):
            await admission

    expected = OrdinaryClaim.PREPARED if commits else OrdinaryClaim.OWNED
    assert await asyncio.wait_for(ordinary, 10) is expected
    assert await _owner(world.conn) == ("prepared" if commits else "ordinary", True)


@pytest.mark.parametrize("commits", [True, False], ids=["committed", "rolled back"])
async def test_a_prepared_admission_waits_for_an_ordinary_claim_in_flight(
    world: World, commits: bool
) -> None:
    await _ready(world)
    holder = await asyncpg.connect(world.url)
    claim = holder.transaction()
    await claim.start()
    try:
        await holder.execute(
            f"INSERT INTO {OWNERS} (topic, kind, retain_until) VALUES ($1, 'ordinary', 'infinity')",
            TOPIC,
        )
        admission = asyncio.create_task(_prepared(world))
        assert await _still_waiting(admission), "the prepared claim waits on the ordinary owner"
        await (claim.commit() if commits else claim.rollback())
    finally:
        await holder.close()

    if commits:
        with pytest.raises(AdmissionRefused) as refused:
            await asyncio.wait_for(admission, 10)
        assert refused.value.refusal is AdmissionRefusal.DUPLICATE
        await _nothing_admitted(world)
        assert await _owner(world.conn) == ("ordinary", True)
    else:
        await asyncio.wait_for(admission, 10)
        assert await _owner(world.conn) == ("prepared", True)


async def test_an_ordinary_claim_gives_up_on_a_held_owner_after_3_s(world: World) -> None:
    holder = await asyncpg.connect(world.url)
    claim = holder.transaction()
    await claim.start()
    try:
        await holder.execute(
            f"INSERT INTO {OWNERS} (topic, kind, retain_until) VALUES ($1, 'prepared', 'infinity')",
            TOPIC,
        )
        started = time.monotonic()
        with pytest.raises(asyncpg.LockNotAvailableError):
            await asyncio.wait_for(_ordinary(world), 20)
        waited = time.monotonic() - started
    finally:
        await claim.rollback()
        await holder.close()

    assert 2.5 <= waited < 15
    assert await _owner(world.conn) is None


class _Removing:
    """A claim's connection on which the topic's committed owner is removed by another session
    right after the claim's insert found it: the window a removal could fall in."""

    def __init__(self, conn: BaseDBAsyncClient, other: asyncpg.Connection) -> None:
        self.conn = conn
        self.other = other

    async def execute_query_dict(self, sql: str, values: list[Any] | None = None) -> Any:
        rows = await self.conn.execute_query_dict(sql, values)
        if sql.startswith(f"INSERT INTO {OWNERS}") and not rows:
            await self.other.execute(f"DELETE FROM {OWNERS} WHERE topic = $1", TOPIC)
        return rows

    async def execute_script(self, sql: str) -> None:
        await self.conn.execute_script(sql)


def _removing(conn: BaseDBAsyncClient, other: asyncpg.Connection) -> BaseDBAsyncClient:
    return cast(BaseDBAsyncClient, _Removing(conn, other))


async def test_an_ordinary_owner_removed_under_the_claim_is_lost_never_won(world: World) -> None:
    await _ordinary(world)

    async def work(conn: BaseDBAsyncClient) -> Any:
        return await claim_kind(_removing(conn, world.conn), TOPIC, Kind.PREPARED)

    with pytest.raises(OwnerLost):
        await world.store().transact(work)

    assert await _owner(world.conn) is None


async def test_a_prepared_get_whose_owner_is_removed_under_it_admits_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _ready(world)
    await _ordinary(world)

    async def removed(conn: BaseDBAsyncClient, topic: str, kind: Kind) -> Any:
        return await claim_kind(_removing(conn, world.conn), topic, kind)

    monkeypatch.setattr(prepared_admission, "claim_kind", removed)

    with pytest.raises(OwnerLost):
        await _prepared(world)

    await _nothing_admitted(world)


async def test_a_removal_waits_for_a_claim_that_holds_the_owner(world: World) -> None:
    """A future retention sweep serializes with claims: it cannot remove a row under a claim."""
    await _ordinary(world)
    held, go = asyncio.Event(), asyncio.Event()

    async def work(conn: BaseDBAsyncClient) -> None:
        await claim_kind(conn, TOPIC, Kind.ORDINARY)
        held.set()
        await go.wait()

    claim = asyncio.create_task(world.store().transact(work))
    await asyncio.wait_for(held.wait(), 10)
    try:
        await world.conn.execute("SET lock_timeout = '500ms'")
        with pytest.raises(asyncpg.LockNotAvailableError):
            await world.conn.execute(f"DELETE FROM {OWNERS} WHERE topic = $1", TOPIC)
    finally:
        await world.conn.execute("RESET lock_timeout")
        go.set()
        await claim

    assert await _owner(world.conn) == ("ordinary", True)


@asynccontextmanager
async def _serializable_default(world: World) -> AsyncIterator[PreparedInputStore]:
    """A store on new sessions that default to SERIALIZABLE, as a database may be configured."""
    name = await world.conn.fetchval("SELECT current_database()")
    await world.conn.execute(
        f"ALTER DATABASE \"{name}\" SET default_transaction_isolation = 'serializable'"
    )
    context = await db.open_context(world.url)
    try:
        store = PreparedInputStore(context=context)

        async def isolation(conn: BaseDBAsyncClient) -> Any:
            return (await conn.execute_query_dict("SHOW transaction_isolation"))[0]

        assert (await store.transact(isolation))["transaction_isolation"] == "serializable"
        yield store
    finally:
        await context.close_connections()
        await world.conn.execute(f'ALTER DATABASE "{name}" RESET default_transaction_isolation')


async def test_a_serializable_database_default_still_claims_at_read_committed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ordinary owner commits after the prepared GET's decision took its snapshot. Stated
    READ COMMITTED reads it with the lock's own snapshot: the duplicate, not a serialization
    failure the database default would raise."""
    await _ready(world)

    async def after_an_ordinary_commit(conn: BaseDBAsyncClient, topic: str, kind: Kind) -> Any:
        await world.conn.execute(
            f"INSERT INTO {OWNERS} (topic, kind, retain_until) VALUES ($1, 'ordinary', 'infinity')",
            topic,
        )
        return await claim_kind(conn, topic, kind)

    monkeypatch.setattr(prepared_admission, "claim_kind", after_an_ordinary_commit)

    async with _serializable_default(world) as store:
        assert await _refused(world, store=store) is AdmissionRefusal.DUPLICATE

    await _nothing_admitted(world)
    assert await _owner(world.conn) == ("ordinary", True)


async def test_a_serializable_database_default_still_claims_the_ordinary_topic_at_read_committed(
    world: World,
) -> None:
    """A prepared owner commits while the ordinary claim's insert waits on it. Stated READ
    COMMITTED reads that owner: the code-less refusal, not the serialization failure the
    database default raises for a conflicting row its snapshot cannot see."""
    async with _serializable_default(world) as store:
        holder = await asyncpg.connect(world.url)
        admission = holder.transaction(isolation="read_committed")
        await admission.start()
        try:
            await holder.execute(
                f"INSERT INTO {OWNERS} (topic, kind, retain_until) "
                "VALUES ($1, 'prepared', 'infinity')",
                TOPIC,
            )
            ordinary = asyncio.create_task(_ordinary(world, store=store))
            assert await _still_waiting(ordinary), "the ordinary claim waits on the prepared owner"
            await admission.commit()
        finally:
            await holder.close()
        assert await asyncio.wait_for(ordinary, 10) is OrdinaryClaim.PREPARED

    assert await _owner(world.conn) == ("prepared", True)
