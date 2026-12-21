"""The prepared Router input store's transaction bound, under lock contention (C14).

FEATURE: Unit 6 prepared Router inputs, explicit preparation.
STORY: as an SDK caller whose PUT meets a store that cannot finish a transaction in time, I get a
503 with Retry-After 5 in bounded time, and my retry converges on one receipt and one charge.
INVARIANT: each store transaction, its pool wait included, ends within `TRANSACTION_S`. Past it
the transaction rolled back or its commit went unacknowledged; it never commits later.
INVARIANT: the release of a refused or cancelled PUT is bounded too. When it gives up, it logs the
error's type only and leaves the staged row for the reclaim.
WHY a second session holding row locks: that is the wait the bound ends, and it needs no fault
injected into the code under test.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import anyio
import asyncpg
import pytest
from prepared_input_support import POSTGRES, SCHEMA, Gate, World, body, digest, no_body, world
from router_inputs_support import ALICE, HEX, QUESTION, Upload, engine, head, is_private, path, put
from run_registry_support import postgres_server
from tortoise.backends.asyncpg.client import AsyncpgDBClient, TransactionWrapper
from tortoise.connection import get_connections

from screamingface_engine.runs import prepared_inputs
from screamingface_engine.runs.db import CONNECTION, using
from screamingface_engine.runs.prepared_input_quota import CapacityRefused, Ceiling, QuotaLimits
from screamingface_engine.runs.prepared_inputs import (
    PreparedInputStore,
    Reservation,
    StoredInput,
    StoreUnavailable,
)
from screamingface_engine.runs.records import owner_key

pytestmark = POSTGRES
__all__ = ["postgres_server", "world"]

BOUND = 0.5
LOGGER = "screamingface_engine.runs.prepared_inputs"
LEFT = "a prepared input reservation was left for the reclaim (TimeoutError)"
OWNER = owner_key(ALICE)


@pytest.fixture(autouse=True)
def short_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prepared_inputs, "TRANSACTION_S", BOUND)
    monkeypatch.setattr(prepared_inputs, "CLEANUP_S", BOUND)


@asynccontextmanager
async def holding(url: str, query: str) -> AsyncIterator[None]:
    """Hold the row locks ``query`` takes, in another session's open transaction."""
    conn = await asyncpg.connect(url)
    try:
        async with conn.transaction():
            await conn.execute(query)
            yield
    finally:
        await conn.close()


class Held(Upload):
    """An `Upload` that holds its last chunk until ``go``; ``held`` is set once it is asked for."""

    def __init__(self, *chunks: bytes) -> None:
        super().__init__(*chunks)
        self.held = asyncio.Event()
        self.go = asyncio.Event()

    async def __aiter__(self) -> AsyncIterator[bytes]:
        *first, last = self.chunks
        for chunk in first:
            self.pulled += 1
            yield chunk
        self.held.set()
        await self.go.wait()
        self.pulled += 1
        yield last


def pool_of(world: World) -> asyncpg.Pool:
    """The pool the store checks its connections out of."""
    with using(world.context):
        client = get_connections().get(CONNECTION)
    assert isinstance(client, AsyncpgDBClient) and client._pool is not None
    return client._pool


async def assert_whole(world: World) -> None:
    """No session idles in a transaction, and every connection of the pool checks out at once."""
    stranded = await world.conn.fetchval(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
        "AND state LIKE 'idle in transaction%'"
    )
    assert stranded == 0
    pool = pool_of(world)
    held = await asyncio.wait_for(
        asyncio.gather(*(pool.acquire() for _ in range(pool.get_max_size()))), 4 * BOUND
    )
    for conn in held:
        await pool.release(conn)


async def test_a_reservation_that_waits_past_the_bound_is_unavailable_and_leaves_nothing(
    world: World,
) -> None:
    store = world.store()
    # A first object gives the owner the guard row that every later reservation locks first.
    first = b"Which other branch answers this?"
    await store.put_question(OWNER, digest(first), len(first), body(first))
    usage = await world.usage("principal", OWNER)

    async with holding(world.url, f"SELECT 1 FROM {SCHEMA}.principal_guards FOR UPDATE"):
        with pytest.raises(StoreUnavailable) as caught:
            await asyncio.wait_for(
                store.put_question(OWNER, HEX, len(QUESTION), no_body()), 10 * BOUND
            )

    assert isinstance(caught.value.__cause__, TimeoutError)
    assert len(await world.generations()) == 1
    assert await world.usage("principal", OWNER) == usage
    # The bounded transaction gave its pooled connection back: the next PUT stores.
    stored = await store.put_question(OWNER, HEX, len(QUESTION), body(QUESTION))
    assert stored.size_bytes == len(QUESTION)


async def test_a_commit_that_waits_on_its_key_past_the_bound_is_a_503_and_never_lands(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    app = engine(world.store())
    upload = Held(QUESTION[:5], QUESTION[5:])
    request = asyncio.create_task(put(app, path(), head(), upload))
    # The reservation is committed before the body is read, so its key is free to lock now.
    await asyncio.wait_for(upload.held.wait(), 10 * BOUND)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        async with holding(world.url, f"SELECT 1 FROM {SCHEMA}.logical_keys FOR UPDATE"):
            upload.go.set()
            # WHY wait, not wait_for: a cancel would leave the PUT's shielded release waiting
            # on this very lock, so a missing bound would hang the test instead of failing it.
            answered, _ = await asyncio.wait({request}, timeout=10 * BOUND)
        response = await request

    # Answered while the key was still locked: the bound ended the wait, not the lock.
    assert answered == {request}
    assert response.status_code == 503 and "code" not in response.json()
    assert response.headers["retry-after"] == "5" and is_private(response)
    # The release met the same lock and gave up within its own bound, naming the type only.
    assert LEFT in caplog.text
    assert ALICE not in caplog.text and OWNER not in caplog.text and HEX not in caplog.text
    await asyncio.sleep(2 * BOUND)
    (left,) = await world.generations()
    assert left["state"] == "staged" and left["payload"] is None

    again = await put(app, path(), head())

    assert again.status_code == 200
    assert sorted(row["state"] for row in await world.generations()) == ["committed", "staged"]
    usage = await world.usage("principal", OWNER)
    # One object and one charge; the row the release left keeps its staged charge until reclaim.
    assert (usage["committed_objects"], usage["staged_objects"]) == (1, 1)
    assert (await put(app, path(), head())).content == again.content


async def test_a_commit_that_applied_but_went_unacknowledged_converges_on_one_receipt(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY a wrapper: a deadline that lands during COMMIT may leave it applied. The PUT then
    # answers the retryable 503, and its release must leave the committed row alone.
    store = world.store()
    commit = store.commit

    async def applied_then_lost(reservation: Reservation, data: bytes) -> StoredInput:
        await commit(reservation, data)
        raise TimeoutError

    monkeypatch.setattr(store, "commit", applied_then_lost)
    app = engine(store)

    lost = await put(app, path(), head())

    assert lost.status_code == 503 and lost.headers["retry-after"] == "5"
    (row,) = await world.generations()
    assert row["state"] == "committed"

    again = await put(app, path(), head())

    # The retry is answered at the identity lookup, from that row: one object, one charge.
    assert again.status_code == 200 and again.json()["size_bytes"] == len(QUESTION)
    assert len(await world.generations()) == 1
    usage = await world.usage("principal", OWNER)
    assert (usage["committed_objects"], usage["staged_objects"]) == (1, 0)


async def test_a_cancelled_put_whose_release_waits_past_the_bound_still_ends(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    # WHY an anyio scope: it cancels at every await until it ends, as a request's task group
    # does, so this checks that the release under the store's shield still ends at its bound.
    gate = Gate(QUESTION)
    store = world.store()
    scope = anyio.CancelScope()

    async def cancelled() -> None:
        with scope:
            await store.put_question(OWNER, HEX, len(QUESTION), gate.read)

    task = asyncio.create_task(cancelled())
    await asyncio.wait_for(gate.reading.wait(), 10 * BOUND)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        async with holding(world.url, f"SELECT 1 FROM {SCHEMA}.logical_keys FOR UPDATE"):
            scope.cancel()
            ended, _ = await asyncio.wait({task}, timeout=10 * BOUND)
        await task

    # Ended while the key was still locked, and the cancel stayed a cancel.
    assert ended == {task} and scope.cancelled_caught
    assert LEFT in caplog.text
    (row,) = await world.generations()
    assert row["state"] == "staged"


def late_commit_begin(
    store: PreparedInputStore, monkeypatch: pytest.MonkeyPatch
) -> list[TransactionWrapper]:
    """Let the first commit's BEGIN run, then outlast the bound; the list names its transaction."""
    commit, begin = store.commit, TransactionWrapper.begin
    stuck: list[TransactionWrapper] = []
    committing = False

    async def entered(reservation: Reservation, data: bytes) -> StoredInput:
        nonlocal committing
        committing = True
        return await commit(reservation, data)

    async def begun_then_late(self: TransactionWrapper) -> None:
        await begin(self)
        if committing and not stuck:
            stuck.append(self)
            await asyncio.sleep(4 * BOUND)

    monkeypatch.setattr(store, "commit", entered)
    monkeypatch.setattr(TransactionWrapper, "begin", begun_then_late)
    return stuck


def stalled(monkeypatch: pytest.MonkeyPatch) -> asyncio.Event:
    """Make every ROLLBACK wait for the returned event first, as a stalled server would."""
    resume = asyncio.Event()
    rollback = TransactionWrapper.rollback

    async def stalled_rollback(self: TransactionWrapper) -> None:
        await resume.wait()
        await rollback(self)

    monkeypatch.setattr(TransactionWrapper, "rollback", stalled_rollback)
    return resume


async def test_a_deadline_inside_begin_leaves_the_release_a_transaction_of_its_own(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY BEGIN: Tortoise enters a transaction in steps, with no cleanup between them. A deadline
    # that lands once BEGIN has run leaves that transaction open and never committed, on a
    # connection the pool does not get back. The release that follows must not run inside it.
    store = world.store()
    stuck = late_commit_begin(store, monkeypatch)
    with pytest.raises(StoreUnavailable) as caught:
        await asyncio.wait_for(
            store.put_question(OWNER, HEX, len(QUESTION), body(QUESTION)), 10 * BOUND
        )

    assert isinstance(caught.value.__cause__, TimeoutError) and len(stuck) == 1
    # The release committed in a transaction of its own: no row and no charge are left.
    assert await world.generations() == []
    usage = await world.usage("principal", OWNER)
    assert (usage["committed_objects"], usage["staged_objects"]) == (0, 0)
    stored = await store.put_question(OWNER, HEX, len(QUESTION), body(QUESTION))
    assert stored.size_bytes == len(QUESTION)


async def test_a_deadline_inside_begin_gives_the_pool_its_connection_back(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY: the pool is shared by every Engine route. A connection a deadline kept out of it, or
    # a transaction left open on one, is lost for good, and a few of them stop the Engine.
    store = world.store()
    stuck = late_commit_begin(store, monkeypatch)

    with pytest.raises(StoreUnavailable):
        await asyncio.wait_for(
            store.put_question(OWNER, HEX, len(QUESTION), body(QUESTION)), 10 * BOUND
        )

    assert len(stuck) == 1
    await assert_whole(world)


async def test_a_stalled_rollback_holds_neither_the_answer_nor_the_pool(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    store = world.store()
    first = b"Which other branch answers this?"
    await store.put_question(OWNER, digest(first), len(first), body(first))
    usage = await world.usage("principal", OWNER)
    resume = stalled(monkeypatch)
    try:
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            async with holding(world.url, f"SELECT 1 FROM {SCHEMA}.principal_guards FOR UPDATE"):
                task = asyncio.create_task(store.put_question(OWNER, HEX, len(QUESTION), no_body()))
                ended, _ = await asyncio.wait({task}, timeout=6 * BOUND)

        # Answered while the ROLLBACK was still stalled: its own bound ended the wait.
        assert ended == {task} and isinstance(task.exception(), StoreUnavailable)
    finally:
        resume.set()

    assert "TimeoutError" in caplog.text and OWNER not in caplog.text and HEX not in caplog.text
    assert len(await world.generations()) == 1
    assert await world.usage("principal", OWNER) == usage
    await assert_whole(world)
    stored = await store.put_question(OWNER, HEX, len(QUESTION), body(QUESTION))
    assert stored.size_bytes == len(QUESTION)


async def test_a_stalled_rollback_of_a_commit_and_its_release_still_answers_503(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # WHY the route: the commit's ROLLBACK stalls, then so does the shielded release's. Each is
    # bounded on its own, so the 503 comes within both bounds and the retry still converges.
    app = engine(world.store())
    upload = Held(QUESTION[:5], QUESTION[5:])
    request = asyncio.create_task(put(app, path(), head(), upload))
    await asyncio.wait_for(upload.held.wait(), 10 * BOUND)
    resume = stalled(monkeypatch)
    try:
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            async with holding(world.url, f"SELECT 1 FROM {SCHEMA}.logical_keys FOR UPDATE"):
                upload.go.set()
                answered, _ = await asyncio.wait({request}, timeout=10 * BOUND)

        assert answered == {request}
    finally:
        resume.set()
    response = await request

    assert response.status_code == 503 and "code" not in response.json()
    assert response.headers["retry-after"] == "5" and is_private(response)
    assert LEFT in caplog.text
    (left,) = await world.generations()
    assert left["state"] == "staged" and left["payload"] is None
    await assert_whole(world)
    again = await put(app, path(), head())
    assert again.status_code == 200
    assert (await put(app, path(), head())).content == again.content


async def test_a_stalled_connection_reset_after_a_commit_still_answers_the_receipt(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY a reset: the pool rolls back and resets each connection it gets back. When that stalls
    # after a COMMIT, the data is stored: the answer is the receipt, and the pool still recovers.
    resume = asyncio.Event()
    reset = asyncpg.Connection.reset

    async def stalled_reset(self: asyncpg.Connection, *, timeout: float | None = None) -> None:
        async with asyncio.timeout(timeout):
            await resume.wait()
        await reset(self, timeout=timeout)

    monkeypatch.setattr(asyncpg.Connection, "reset", stalled_reset)
    app = engine(world.store())
    try:
        request = asyncio.create_task(put(app, path(), head()))
        answered, _ = await asyncio.wait({request}, timeout=10 * BOUND)

        assert answered == {request}
    finally:
        resume.set()
    response = await request

    assert response.status_code == 200 and response.json()["size_bytes"] == len(QUESTION)
    (row,) = await world.generations()
    assert row["state"] == "committed"
    await assert_whole(world)


async def test_a_put_that_waits_for_a_pool_connection_past_the_bound_is_unavailable(
    world: World,
) -> None:
    store = world.store()
    first = b"Which other branch answers this?"
    await store.put_question(OWNER, digest(first), len(first), body(first))
    pool = pool_of(world)
    held = [await pool.acquire() for _ in range(pool.get_max_size())]
    try:
        with pytest.raises(StoreUnavailable) as caught:
            await asyncio.wait_for(
                store.put_question(OWNER, HEX, len(QUESTION), body(QUESTION)), 10 * BOUND
            )
    finally:
        for conn in held:
            await pool.release(conn)

    assert isinstance(caught.value.__cause__, TimeoutError)
    assert len(await world.generations()) == 1
    await assert_whole(world)


async def test_a_refusal_is_answered_as_itself_even_when_its_rollback_stalls(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # WHY: a refusal raises inside its transaction. Its own ROLLBACK keeps the pool's reset quiet,
    # and a ROLLBACK that stalls must not turn the refusal into an unavailable store.
    store = world.store(QuotaLimits(principal=Ceiling(1, 1 << 30)))
    first = b"Which other branch answers this?"
    await store.put_question(OWNER, digest(first), len(first), body(first))
    with caplog.at_level(logging.WARNING), pytest.raises(CapacityRefused):
        await store.put_question(OWNER, HEX, len(QUESTION), body(QUESTION))
    assert "active transaction" not in caplog.text
    resume = stalled(monkeypatch)
    try:
        with pytest.raises(CapacityRefused):
            await asyncio.wait_for(
                store.put_question(OWNER, HEX, len(QUESTION), body(QUESTION)), 10 * BOUND
            )
    finally:
        resume.set()

    assert len(await world.generations()) == 1
    await assert_whole(world)
