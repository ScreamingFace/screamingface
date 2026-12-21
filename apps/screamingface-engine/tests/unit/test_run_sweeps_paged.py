"""Run retention pages past what it cannot expire, and expires a prepared admission with its Run.

FEATURE: Unit 6 prepared Router inputs, Run retention (E5 P2 spec R7, R13; C14).
INVARIANT: one pass lists the Runs older than the cutoff in (created_at, id) order, a page at a
time, and each next page starts after the last listed row by value: a page that another sweeper
deleted, or whose Runs still hold inputs, never ends the pass early.
INVARIANT: a Run whose `run` admission still holds an input is kept, with every admission row;
an unheld one is deleted with its admission's rows in the frozen RESTRICT order.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

import asyncpg
import pytest
import pytest_asyncio
from prepared_hold_support import (
    ADMISSION_TABLES,
    SCHEMA,
    admission_rows,
    admit,
    authority_rows,
    db_now,
    stored_generation,
)
from run_registry_support import DATABASES, Clock, Registry, open_registry, postgres_server, spec

from screamingface_engine.runs import store_expiry
from screamingface_engine.runs.records import ExpiryCursor, ExpiryPage, owner_key
from screamingface_engine.runs.store import TortoiseRunStore
from screamingface_engine.runs.sweeps import RunSweeper, Sweepable

pytestmark = pytest.mark.asyncio
__all__ = ["postgres_server"]

ALICE = owner_key("alice@example.org")
PRINCIPAL = "alice@example.org"
RETENTION = timedelta(days=30)
POSTGRES_ONLY = [param for param in DATABASES if param.id == "postgres"]
# The admission tables a hold writes; an admission with no hold has no row in them.
HOLD_TABLES = ("input_bindings", "input_holds")


@pytest_asyncio.fixture(params=DATABASES)
async def registry(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Registry]:
    async for opened in open_registry(request, tmp_path):
        yield opened


@pytest_asyncio.fixture(params=POSTGRES_ONLY)
async def pg_registry(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Registry]:
    async for opened in open_registry(request, tmp_path):
        yield opened


@pytest.fixture
def small_pages(monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setattr(store_expiry, "EXPIRY_BATCH", 2)
    return 2


async def _runs(registry: Registry, count: int, prefix: str = "key") -> list[str]:
    """``count`` Runs created at the clock's one instant, in id order."""
    created = [
        (await registry.store.create(ALICE, spec("c0", client_key=f"{prefix}-{n}"))).id
        for n in range(count)
    ]
    return sorted(created)


async def _created_at(registry: Registry, run_id: str) -> datetime:
    record = await registry.store.get(ALICE, run_id)
    assert record is not None
    return record.created_at


async def _alive(registry: Registry, run_ids: Sequence[str]) -> list[str]:
    return [run_id for run_id in run_ids if await registry.store.get(ALICE, run_id) is not None]


def _sweeper(registry: Sweepable, clock: Clock) -> RunSweeper:
    return RunSweeper(registry, retention=RETENTION, clock=clock)


class _RacedStore:
    """The real store, except that another sweeper deletes the first page it lists before this
    pass can expire it."""

    def __init__(self, store: TortoiseRunStore) -> None:
        self.store = store
        self.raced: list[str] = []

    async def reconcile(self) -> int:
        return await self.store.reconcile()

    async def expiring(self, older_than: datetime) -> list[str]:
        return await self.store.expiring(older_than)

    async def expire(self, run_ids: Sequence[str]) -> int:
        return await self.store.expire(run_ids)

    async def expiring_page(self, older_than: datetime, after: ExpiryCursor | None) -> ExpiryPage:
        page = await self.store.expiring_page(older_than, after)
        if not self.raced and page.run_ids:
            self.raced = list(page.run_ids)
            assert await self.store.expire(page.run_ids) == len(page.run_ids)
        return page


# --- paging (both databases) ---------------------------------------------------------------


async def test_a_page_another_sweeper_deleted_does_not_end_the_pass(
    registry: Registry, small_pages: int
) -> None:
    run_ids = await _runs(registry, 5)
    created = {await _created_at(registry, run_id) for run_id in run_ids}
    assert len(created) == 1, "the Runs tie on created_at, so only the id orders them"
    registry.clock.advance(seconds=RETENTION.total_seconds() + 1)
    raced = _RacedStore(registry.store)

    await _sweeper(raced, registry.clock).sweep_once()

    assert raced.raced == run_ids[:small_pages]
    assert await _alive(registry, run_ids) == []


async def test_a_page_continues_after_its_last_row_by_value(
    registry: Registry, small_pages: int
) -> None:
    older = await _runs(registry, 3, prefix="older")
    registry.clock.advance(seconds=1)
    newer = await _runs(registry, 2, prefix="newer")
    cutoff = registry.clock() + timedelta(seconds=1)

    first = await registry.store.expiring_page(cutoff, None)
    assert first.run_ids == tuple(older[:2])
    assert first.after == ExpiryCursor(await _created_at(registry, older[1]), older[1])
    # WHY delete the page first: the next page must not need its last row to still exist.
    assert await registry.store.expire(first.run_ids) == 2
    second = await registry.store.expiring_page(cutoff, first.after)
    third = await registry.store.expiring_page(cutoff, second.after)
    fourth = await registry.store.expiring_page(cutoff, third.after)

    assert second.run_ids == (older[2], newer[0])
    assert third.run_ids == (newer[1],)
    assert fourth == ExpiryPage((), None)


async def test_the_pass_keeps_every_run_not_older_than_the_cutoff(
    registry: Registry, small_pages: int
) -> None:
    old = await _runs(registry, 3, prefix="old")
    registry.clock.advance(seconds=RETENTION.total_seconds() - 60)
    kept = await _runs(registry, 3, prefix="kept")
    registry.clock.advance(seconds=61)

    await _sweeper(registry.store, registry.clock).sweep_once()

    assert await _alive(registry, old) == []
    assert await _alive(registry, kept) == kept


# --- prepared admissions (PostgreSQL) -------------------------------------------------------


async def _past_generation(conn: asyncpg.Connection, name: str) -> UUID:
    """A stored generation past its own expiry, so only a hold keeps it."""
    return await stored_generation(
        conn, PRINCIPAL, name.encode(), base_expiry=await db_now(conn) - timedelta(days=1)
    )


async def test_a_page_whose_runs_hold_inputs_is_kept_and_the_pass_goes_on(
    pg_registry: Registry, small_pages: int
) -> None:
    registry = pg_registry
    run_ids = await _runs(registry, 5)
    conn = await asyncpg.connect(registry.url)
    try:
        now = await db_now(conn)
        held = run_ids[:small_pages]
        admissions = [
            await admit(
                conn,
                PRINCIPAL,
                now,
                (await _past_generation(conn, run_id),),
                run_id=run_id,
                charged=False,
            )
            for run_id in held
        ]
        registry.clock.advance(seconds=RETENTION.total_seconds() + 1)

        await _sweeper(registry.store, registry.clock).sweep_once()

        assert await _alive(registry, run_ids) == held
        for admission in admissions:
            rows = await admission_rows(conn, admission.admission_id)
            assert rows["input_holds"] == 1 and rows["admission_decisions"] == 1
    finally:
        await conn.close()


async def test_an_unheld_admission_goes_with_its_run_in_restrict_order(
    pg_registry: Registry,
) -> None:
    registry = pg_registry
    (run_id,) = await _runs(registry, 1)
    conn = await asyncpg.connect(registry.url)
    try:
        now = await db_now(conn)
        admission = await admit(conn, PRINCIPAL, now, run_id=run_id)
        await authority_rows(conn, admission.admission_id)
        standalone = await admit(conn, PRINCIPAL, now, kind="get")
        await authority_rows(conn, standalone.admission_id)
        before = await admission_rows(conn, admission.admission_id)
        assert all(before[table] == 1 for table in ADMISSION_TABLES if table not in HOLD_TABLES)
        registry.clock.advance(seconds=RETENTION.total_seconds() + 1)

        await _sweeper(registry.store, registry.clock).sweep_once()

        assert await _alive(registry, [run_id]) == []
        assert set((await admission_rows(conn, admission.admission_id)).values()) == {0}
        # A standalone GET's admission has no Run: Run retention never touches it.
        kept = await admission_rows(conn, standalone.admission_id)
        assert kept["admission_decisions"] == 1 and kept["claim_grants"] == 1
    finally:
        await conn.close()


async def test_a_hold_committed_while_expire_waits_keeps_the_run(pg_registry: Registry) -> None:
    """The sweep locks the admission before it decides: a hold that commits first is seen."""
    registry = pg_registry
    (run_id,) = await _runs(registry, 1)
    conn = await asyncpg.connect(registry.url)
    writer = await asyncpg.connect(registry.url)
    try:
        now = await db_now(conn)
        admission = await admit(conn, PRINCIPAL, now, run_id=run_id)
        generation = await _past_generation(conn, "late")
        registry.clock.advance(seconds=RETENTION.total_seconds() + 1)
        late = writer.transaction()
        await late.start()
        await writer.execute(
            f"INSERT INTO {SCHEMA}.input_holds (admission_id, generation_id, principal_key, "
            "input_kind, hold_until) VALUES ($1, $2, $3, 'question', $4)",
            admission.admission_id,
            generation,
            PRINCIPAL,
            admission.t_cleanup,
        )
        sweep = asyncio.create_task(_sweeper(registry.store, registry.clock).sweep_once())
        await asyncio.sleep(0.5)
        assert not sweep.done(), "the sweep waits on the hold's lock on the admission"
        await late.commit()
        await asyncio.wait_for(sweep, 10)

        assert await _alive(registry, [run_id]) == [run_id]
        assert (await admission_rows(conn, admission.admission_id))["input_holds"] == 1
    finally:
        await writer.close()
        await conn.close()


async def test_a_run_is_swept_once_its_holds_are_gone(pg_registry: Registry) -> None:
    registry = pg_registry
    (run_id,) = await _runs(registry, 1)
    conn = await asyncpg.connect(registry.url)
    try:
        now = await db_now(conn)
        generation = await _past_generation(conn, "gone")
        admission = await admit(conn, PRINCIPAL, now, (generation,), run_id=run_id, charged=False)
        registry.clock.advance(seconds=RETENTION.total_seconds() + 1)
        await _sweeper(registry.store, registry.clock).sweep_once()
        assert await _alive(registry, [run_id]) == [run_id]
        # What the input sweep does once the hold ends: the binding and hold go with the bytes.
        for table in HOLD_TABLES:
            await conn.execute(
                f"DELETE FROM {SCHEMA}.{table} WHERE admission_id = $1", admission.admission_id
            )

        await _sweeper(registry.store, registry.clock).sweep_once()

        assert await _alive(registry, [run_id]) == []
        assert set((await admission_rows(conn, admission.admission_id)).values()) == {0}
    finally:
        await conn.close()
