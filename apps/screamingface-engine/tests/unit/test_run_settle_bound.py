"""`settle` in bounded time, on at most one pooled connection (E5 P1 spec R4).

FEATURE: first-class Runs. STORY: as a researcher, my Run's outcomes are written, and my reads and
stops answer, while another Run's row is locked or its write hangs.
INVARIANT: a settle that does not end in time commits nothing and gives its connection back, so the
pool every route shares is whole again.
INVARIANT: `settle` answers True only when it moved the Candidate from live to terminal.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio
from prepared_input_support import on_postgres
from run_registry_support import (
    DATABASES,
    DEADLINE,
    LOST_AFTER,
    ORPHAN_GRACE,
    T0,
    Registry,
    open_registry,
    postgres_server,  # noqa: F401  (a fixture the Postgres parameter requests)
    start_spec,
)
from tortoise.backends.asyncpg.client import AsyncpgDBClient, TransactionWrapper
from tortoise.backends.base.client import BaseDBAsyncClient
from tortoise.connection import get_connections

from screamingface_engine.adapters.memory import InMemoryCandidateOutcomeStream
from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.outcome_flow import OutcomeFlow
from screamingface_engine.runs import store as store_module
from screamingface_engine.runs.consumer import OutcomeWriter
from screamingface_engine.runs.db import CONNECTION
from screamingface_engine.runs.models import Candidate
from screamingface_engine.runs.records import owner_key
from screamingface_engine.runs.store import TortoiseRunStore

pytestmark = pytest.mark.asyncio

ALICE = owner_key("alice@example.org")
BOUND = 0.4
DONE = CandidateOutcome("succeeded", None, Decimal("0.5"), record={"score": 1})


@pytest_asyncio.fixture(params=DATABASES)
async def registry(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Registry]:
    async for opened in open_registry(request, tmp_path):
        yield opened


@pytest_asyncio.fixture(params=DATABASES[1:])
async def on_pg(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Registry]:
    async for opened in open_registry(request, tmp_path):
        yield opened


def _bounded(registry: Registry) -> TortoiseRunStore:
    return TortoiseRunStore(
        clock=registry.clock,
        lost_after=LOST_AFTER,
        outcomes_survive_restart=True,
        started_at=T0,
        orphan_grace=ORPHAN_GRACE,
        default_deadline=DEADLINE,
        settle_within_s=BOUND,
    )


async def _run(registry: Registry, key: str, count: int = 1) -> tuple[str, list[str]]:
    """A Run whose every Candidate was started; its id and its topics."""
    names = tuple(f"{key}{n}" for n in range(count))
    run, _ = await registry.store.register(ALICE, start_spec(*names, client_key=key))
    topics = [f"{key}-{n}".ljust(64, "0") for n in range(count)]
    for index, topic in enumerate(topics):
        await registry.store.bind(ALICE, run.id, index, topic)
        assert await registry.store.mark_scheduled(topic)
    return run.id, topics


async def _assert_times_out(store: TortoiseRunStore, topic: str) -> None:
    """A settle ends on its own bound. WHY not `wait_for`: its error would pass for the store's."""
    task = asyncio.create_task(store.settle(topic, DONE))
    ended, _ = await asyncio.wait({task}, timeout=BOUND + 2)
    if not ended:
        task.cancel()
        pytest.fail("the settle outlasted its bound")
    assert isinstance(task.exception(), TimeoutError)


async def _state(topic: str) -> str:
    row = await Candidate.get(topic=topic)
    return row.state


async def _until(condition: Callable[[], object], timeout: float = 15) -> None:
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.01)


@asynccontextmanager
async def _locked(url: str, run_id: str) -> AsyncIterator[None]:
    """Hold the Run's row, in another session's open transaction."""
    conn = await asyncpg.connect(url)
    try:
        async with conn.transaction():
            await conn.execute("SELECT 1 FROM runs WHERE id = $1 FOR UPDATE", run_id)
            yield
    finally:
        await conn.close()


def _pool() -> asyncpg.Pool:
    client = get_connections().get(CONNECTION)
    assert isinstance(client, AsyncpgDBClient) and client._pool is not None
    return client._pool


async def _most_in_use(condition: Callable[[], object]) -> int:
    """The most connections checked out at once until ``condition`` holds."""
    pool, most = _pool(), 0
    async with asyncio.timeout(15):
        while not condition():
            most = max(most, pool.get_size() - pool.get_idle_size())
            await asyncio.sleep(0.005)
    return most


async def _answered[T](call: Awaitable[T]) -> T:
    async with asyncio.timeout(1):
        return await call


@asynccontextmanager
async def _writer(registry: Registry) -> AsyncIterator[InMemoryCandidateOutcomeStream]:
    """The writer at work; yields the stream it consumes."""
    outcomes = InMemoryCandidateOutcomeStream()
    writing = asyncio.create_task(OutcomeWriter(outcomes, _bounded(registry), retry_s=0.2).run())
    try:
        yield outcomes
    finally:
        writing.cancel()
        await asyncio.gather(writing, return_exceptions=True)


async def _published(outcomes: InMemoryCandidateOutcomeStream, topics: list[str]) -> OutcomeFlow:
    """Publish an outcome of each topic, the first of which cannot be written yet, and wait until
    the writer holds them all."""
    for topic in topics:
        await outcomes.publish(topic, DONE)
    await _until(lambda: outcomes.flow.held == len(topics))
    return outcomes.flow


async def _assert_whole(url: str) -> None:
    """No session idles in a transaction, and every connection of the pool checks out at once."""
    pool = _pool()
    held = await asyncio.wait_for(
        asyncio.gather(*(pool.acquire() for _ in range(pool.get_max_size()))), 5
    )
    for conn in held:
        await pool.release(conn)
    conn = await asyncpg.connect(url)
    try:
        stranded = await conn.fetchval(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
            "AND state LIKE 'idle in transaction%'"
        )
    finally:
        await conn.close()
    assert stranded == 0


# --- the answer ------------------------------------------------------------------------------


async def test_settle_answers_whether_it_ended_the_candidate(registry: Registry) -> None:
    _, (topic,) = await _run(registry, "a")

    assert await registry.store.settle(topic, CandidateOutcome("succeeded")) is True
    assert await registry.store.settle(topic, CandidateOutcome("succeeded")) is False
    assert await registry.store.settle(topic, CandidateOutcome("failed", "late")) is False
    # Filling what the first outcome left empty ends nothing.
    assert await registry.store.settle(topic, DONE) is False
    assert (await Candidate.get(topic=topic)).record == {"score": 1}
    assert await registry.store.settle("f" * 64, DONE) is False


# --- the bound -------------------------------------------------------------------------------


async def test_a_lookup_that_stalls_is_inside_the_bound(
    registry: Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, (topic,) = await _run(registry, "a")
    store, bound = _bounded(registry), store_module._bound

    async def stalled(topic: str, conn: BaseDBAsyncClient | None = None) -> Candidate | None:
        assert conn is not None, "the lookup must not take a second connection"
        await asyncio.sleep(25)
        return await bound(topic, conn)

    monkeypatch.setattr(store_module, "_bound", stalled)
    await _assert_times_out(store, topic)
    monkeypatch.setattr(store_module, "_bound", bound)

    assert await _state(topic) == "scheduled"
    assert await store.settle(topic, DONE) is True


async def test_a_write_that_stalls_after_the_candidate_ended_undoes_that_too(
    registry: Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, (topic,) = await _run(registry, "a")
    store, touch = _bounded(registry), store_module.touch

    async def stalled(*args: object) -> None:
        await asyncio.sleep(25)

    monkeypatch.setattr(store_module, "touch", stalled)
    await _assert_times_out(store, topic)
    monkeypatch.setattr(store_module, "touch", touch)

    row = await Candidate.get(topic=topic)
    assert (row.state, row.cost_usd, row.record) == ("scheduled", None, None)
    assert await store.settle(topic, DONE) is True


@on_postgres
async def test_a_deadline_inside_begin_never_costs_the_pool_a_connection(
    on_pg: Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """More times than the pool has connections: each one lost would never come back."""
    _, (topic,) = await _run(on_pg, "a")
    store, begin = _bounded(on_pg), TransactionWrapper.begin

    async def late(self: TransactionWrapper) -> None:
        await begin(self)
        await asyncio.sleep(25)

    monkeypatch.setattr(TransactionWrapper, "begin", late)
    for _ in range(_pool().get_max_size() + 1):
        await _assert_times_out(store, topic)
    monkeypatch.setattr(TransactionWrapper, "begin", begin)

    await _assert_whole(on_pg.url)
    assert await _state(topic) == "scheduled"
    assert await store.settle(topic, DONE) is True


@on_postgres
async def test_a_settle_cancelled_inside_begin_gives_its_connection_back(
    on_pg: Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, (topic,) = await _run(on_pg, "a")
    store, begin = _bounded(on_pg), TransactionWrapper.begin
    begun = asyncio.Event()

    async def late(self: TransactionWrapper) -> None:
        await begin(self)
        begun.set()
        await asyncio.sleep(25)

    monkeypatch.setattr(TransactionWrapper, "begin", late)
    for _ in range(_pool().get_max_size() + 1):
        begun.clear()
        task = asyncio.create_task(store.settle(topic, DONE))
        await asyncio.wait_for(begun.wait(), 5)
        task.cancel()
        ended, _ = await asyncio.wait({task}, timeout=5)
        assert ended == {task} and task.cancelled()
    monkeypatch.setattr(TransactionWrapper, "begin", begin)

    await _assert_whole(on_pg.url)
    assert await _state(topic) == "scheduled"


@on_postgres
async def test_a_settle_that_finds_the_pool_busy_ends_in_the_bound(on_pg: Registry) -> None:
    _, (topic,) = await _run(on_pg, "a")
    pool = _pool()
    held = [await pool.acquire() for _ in range(pool.get_max_size())]
    try:
        await _assert_times_out(_bounded(on_pg), topic)
    finally:
        for conn in held:
            await pool.release(conn)

    await _assert_whole(on_pg.url)


# --- the writer beside everyone else ----------------------------------------------------------


@on_postgres
async def test_siblings_behind_a_locked_run_leave_the_pool_to_everyone_else(
    on_pg: Registry,
) -> None:
    locked, siblings = await _run(on_pg, "a", 5)
    _, (other,) = await _run(on_pg, "b")
    stopped, _ = await _run(on_pg, "c")
    async with _writer(on_pg) as outcomes:
        async with _locked(on_pg.url, locked):
            flow = await _published(outcomes, [*siblings, other])
            assert await _most_in_use(lambda: flow.held == 5) == 1
            assert await _answered(_state(other)) == "succeeded"
            assert {await _answered(_state(topic)) for topic in siblings} == {"scheduled"}
            # A read of the locked Run and a stop of another one both answer at once.
            assert await _answered(on_pg.store.get(ALICE, locked)) is not None
            assert await _answered(on_pg.store.stop(stopped, "canceled")) is True
            # A stop of the locked Run waits for that lock, as it would with no writer.
            same = asyncio.create_task(on_pg.store.stop(locked, "canceled"))
            assert not (await asyncio.wait({same}, timeout=2 * BOUND))[0]
        assert await _answered(same) is True
        await _until(lambda: not flow.held)

    assert {await _state(topic) for topic in siblings} == {"succeeded"}
    await _assert_whole(on_pg.url)


@on_postgres
async def test_a_hung_write_holds_the_writer_no_longer_than_its_bound(
    on_pg: Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Eight topics hang; each is parked in turn, none is given up, and a ninth is written."""
    hung = [(await _run(on_pg, f"h{n}"))[1][0] for n in range(8)]
    _, (ninth,) = await _run(on_pg, "z")
    bound = store_module._bound
    stuck = set(hung)
    first_tries: list[str] = []

    async def sometimes(topic: str, conn: BaseDBAsyncClient | None = None) -> Candidate | None:
        if topic in stuck:
            first_tries.append(topic)
            await asyncio.sleep(25)
        return await bound(topic, conn)

    monkeypatch.setattr(store_module, "_bound", sometimes)
    async with _writer(on_pg) as outcomes:
        flow = await _published(outcomes, [*hung, ninth])
        await _until(lambda: flow.held == 8)
        assert first_tries[:8] == hung
        assert await _state(ninth) == "succeeded"
        stuck.clear()
        await _until(lambda: not flow.held)

    assert {await _state(topic) for topic in hung} == {"succeeded"}
    await _assert_whole(on_pg.url)
