"""A Run store transaction whose connection is lost leaves the task that ran it able to go on.

FEATURE: first-class Runs. STORY: as a researcher, my Run's outcomes are written after the database
drops one connection, with no restart of the App.
INVARIANT: no Run store transaction makes itself its task's current connection. Tortoise's own
does, before BEGIN, and takes it back only after the pool's release: when either fails, each later
query of a task that lives on goes to a connection the pool has already closed.
WHY a pool of stand-ins: the two faults land at an exact step, and the pool sees every checkout. The
stand-in refuses each call after its release, as asyncpg's own proxy does.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import asyncpg
import pytest
from run_registry_support import ORPHAN_GRACE, T0, Clock, make_store, start_spec
from tortoise.backends.asyncpg.client import AsyncpgDBClient, TransactionWrapper
from tortoise.backends.base.client import BaseDBAsyncClient
from tortoise.connection import get_connections

import screamingface_engine.runs as runs_package
from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.runs import db, store_driver, store_expiry
from screamingface_engine.runs import store as store_module
from screamingface_engine.runs.bounded_transaction import bounded_transaction
from screamingface_engine.runs.db import CONNECTION, UNAVAILABLE_ERRORS
from screamingface_engine.runs.models import Candidate
from screamingface_engine.runs.prepared_admission_rows import PreparedSlotRefused
from screamingface_engine.runs.records import owner_key
from screamingface_engine.runs.store import TortoiseRunStore

ALICE = owner_key("alice@example.org")
RUN = "run_1"
TOPIC = "a" * 64
BOUND = 0.1


class Transaction:
    def __init__(self, link: Link) -> None:
        self._link = link

    async def start(self) -> None:
        self._link.check()
        pool = self._link.pool
        pool.begun += 1
        self._link.began = True
        if pool.fault == "begin":
            pool.fault = None
            self._link.closed = True
            raise asyncpg.ConnectionDoesNotExistError("connection was closed")
        if pool.fault == "hang":
            await asyncio.Event().wait()

    async def commit(self) -> None:
        self._link.check()

    async def rollback(self) -> None:
        self._link.check()


class Link:
    """One checkout of a connection. By default each write changes one row, so every write after it
    runs too, and a read finds none, but for the live Candidate a hold locks."""

    def __init__(self, pool: Pool) -> None:
        self.pool = pool
        self.closed = False
        self.began = False

    def check(self) -> None:
        if self.closed:
            raise asyncpg.InterfaceError("connection has been released back to the pool")

    def transaction(self) -> Transaction:
        self.check()
        return Transaction(self)

    async def fetch(self, query: str, *_: object) -> list[Any]:
        self.check()
        held = '"run_candidates"' in query and "FOR UPDATE" in query
        return [{"id": 1}] if held or self.pool.found else []

    async def fetchrow(self, *_: object) -> None:
        self.check()

    async def execute(self, *_: object) -> str:
        self.check()
        return f"UPDATE {self.pool.changed}"

    async def executemany(self, *_: object) -> None:
        self.check()


class Pool:
    def __init__(self) -> None:
        self.fault: str | None = None
        self.begun = 0
        self.found = False
        self.changed = 1
        self.out: list[Link] = []

    async def acquire(self) -> Link:
        # INVARIANT: a transaction's queries are all on its own connection; one that is not would
        # wait for a second connection, and see none of the transaction's writes.
        assert not self.out, "a second connection was checked out"
        link = Link(self)
        self.out.append(link)
        return link

    async def release(self, link: Link, *, timeout: float | None = None) -> None:
        self.out.remove(link)
        link.closed = True
        if self.fault == "release" and link.began:
            self.fault = None
            raise asyncpg.ConnectionDoesNotExistError("connection was closed")

    async def close(self) -> None:
        assert not self.out


@contextlib.asynccontextmanager
async def _database() -> AsyncIterator[tuple[AsyncpgDBClient, Pool]]:
    """The Runs connection of this task, on a pool of stand-ins."""
    context = await db.open_context("postgres://user:pass@localhost:1/runs")
    with db.using(context):
        client = get_connections().get(CONNECTION)
        assert isinstance(client, AsyncpgDBClient)
        pool = Pool()
        client._pool = cast(asyncpg.Pool, pool)
        try:
            yield client, pool
        finally:
            await context.close_connections()


async def _expire(store: TortoiseRunStore) -> object:
    return await store.expire([RUN])


async def _startless(_: TortoiseRunStore) -> object:
    return await store_driver._settle_startless_of(RUN, [(1, None), (2, TOPIC)], T0)


WRITES: dict[str, Callable[[TortoiseRunStore], Awaitable[object]]] = {
    "register": lambda store: store.register(ALICE, start_spec()),
    "bind": lambda store: store.bind(ALICE, RUN, 0, TOPIC),
    "mark_scheduled": lambda store: store.mark_scheduled(TOPIC),
    "settle": lambda store: store.settle(TOPIC, CandidateOutcome("succeeded")),
    "prepared_slot": lambda store: store.prepared_slot(RUN, 0),
    "hold": lambda store: store.hold(RUN),
    "stop": lambda store: store.stop(RUN, "canceled"),
    "settle_startless": _startless,
    "expire": _expire,
}


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> TortoiseRunStore:
    """A store whose reads before a transaction find what lets each write begin one."""
    made = make_store(Clock(), True, T0, ORPHAN_GRACE)

    async def none(*_: object) -> None:
        return None

    async def row(*_: object) -> Candidate:
        return Candidate(id=1, run_id=RUN)

    async def registered(*_: object) -> object:
        return object()

    async def stoppable(*_: object) -> bool:
        return True

    monkeypatch.setattr(made, "_by_client_key", none)
    monkeypatch.setattr(made, "_unbound_candidate", row)
    monkeypatch.setattr(made, "summary", registered)
    monkeypatch.setattr(store_module, "_bound", row)
    monkeypatch.setattr(store_driver, "_may_stop", stoppable)
    return made


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["begin", "release"])
@pytest.mark.parametrize("write", WRITES.values(), ids=WRITES.keys())
async def test_a_lost_connection_never_stays_the_tasks_own(
    store: TortoiseRunStore, write: Callable[[TortoiseRunStore], Awaitable[object]], fault: str
) -> None:
    async with _database() as (client, pool):
        pool.fault = fault
        with contextlib.suppress(PreparedSlotRefused, *UNAVAILABLE_ERRORS):
            await write(store)

        assert (pool.fault, pool.begun, pool.out) == (None, 1, [])
        assert get_connections().get(CONNECTION) is client
        assert await get_connections().get(CONNECTION).execute_query("SELECT 1") == (0, [])
        # The same write, in the same task, reaches the database again.
        with contextlib.suppress(PreparedSlotRefused):
            await write(store)
        assert (pool.begun, pool.out) == (2, [])


@pytest.mark.asyncio
@pytest.mark.parametrize("write", WRITES.values(), ids=WRITES.keys())
async def test_a_write_whose_begin_hangs_ends_and_gives_its_connection_back(
    store: TortoiseRunStore,
    write: Callable[[TortoiseRunStore], Awaitable[object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(store, "_settle_within_s", BOUND)
    monkeypatch.setattr(store_module, "WRITE_S", BOUND)
    monkeypatch.setattr(store_driver, "WRITE_S", BOUND)
    monkeypatch.setattr(store_expiry, "EXPIRE_S", BOUND)
    async with _database() as (client, pool):
        pool.fault = "hang"
        task = asyncio.ensure_future(write(store))
        # WHY not `wait_for`: its own TimeoutError would pass for the store's.
        ended, _ = await asyncio.wait({task}, timeout=BOUND + 5)
        if not ended:
            task.cancel()
            pytest.fail("the write outlasted its bound")

        assert isinstance(task.exception(), TimeoutError)
        assert pool.out == []
        assert get_connections().get(CONNECTION) is client


@pytest.mark.asyncio
async def test_mark_scheduled_looks_its_candidate_up_on_the_transactions_connection(
    store: TortoiseRunStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[BaseDBAsyncClient | None] = []

    async def unbound(topic: str, conn: BaseDBAsyncClient | None = None) -> None:
        seen.append(conn)

    monkeypatch.setattr(store_module, "_bound", unbound)
    async with _database():
        assert await store.mark_scheduled(TOPIC) is True

    assert [type(conn) for conn in seen] == [TransactionWrapper]


@pytest.mark.asyncio
async def test_the_lookups_of_a_transaction_are_on_its_connection() -> None:
    async def look(conn: BaseDBAsyncClient) -> tuple[Candidate | None, bool]:
        bound = await store_module._bound(TOPIC, conn)
        return bound, await store_driver._may_stop(RUN, None, conn)

    async with _database() as (_, pool):
        pool.found = True
        bound, live = await bounded_transaction(look, within_s=BOUND + 5, name="lookups")

    assert bound is not None and bound.id == 1
    assert live is True


@pytest.mark.asyncio
async def test_a_late_outcomes_cost_and_record_are_written_on_its_connection(
    store: TortoiseRunStore,
) -> None:
    late = CandidateOutcome("succeeded", cost_usd=Decimal("0.5"), record={"answer": "a"})
    async with _database() as (_, pool):
        pool.changed = 0
        assert await store.settle(TOPIC, late) is False


# --- the package -------------------------------------------------------------------------------

# WHY the last two: Tortoise opens an `in_transaction` of its own inside each.
_CONTEXT_SETTERS = {"in_transaction", "atomic", "get_or_create", "update_or_create"}


def _context_setters(source: str) -> set[str]:
    """The names in ``source`` that would make a transaction its task's current connection."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.alias):
            names.add(node.name)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.Name):
            names.add(node.id)
    return names & _CONTEXT_SETTERS


@pytest.mark.parametrize(
    "source",
    [
        "from tortoise.transactions import in_transaction as begin",
        "from tortoise import transactions\ntransactions.in_transaction('runs')",
        "@atomic('runs')\nasync def write(): ...",
        "async def write():\n    await Run.get_or_create(id='a')",
    ],
)
def test_the_scan_sees_each_way_to_set_the_current_connection(source: str) -> None:
    assert _context_setters(source)


def test_only_the_bounded_transaction_uses_tortoises_own() -> None:
    package = Path(runs_package.__file__).parent
    users = {
        str(path.relative_to(package))
        for path in package.rglob("*.py")
        if _context_setters(path.read_text(encoding="utf-8"))
    }

    # On SQLite only: one connection, no pool.
    assert users == {"bounded_transaction.py"}
