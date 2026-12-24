"""Migration 0007 on PostgreSQL when something is in its way: a held name, a half-made table, a
lost record.

FEATURE: Unit 6 prepared Router inputs (C14, same-topic isolation of the two root GET kinds).
STORY: as an operator, a failed or interrupted 0007 leaves the Runs database as it was, or with
the exact table it creates; the next migrate finishes it, and never adopts a table it did not make.
INVARIANT: one transaction: a failure leaves neither the table nor the record.
INVARIANT: 0007 waits for a lock on its name at most 3 s, then fails whole.
INVARIANT: a rerun after the table committed and its record was lost accepts only the exact table
0007 creates, keeping its rows; any other relation of that name refuses, with nothing recorded.
"""

from __future__ import annotations

import asyncio
import time

import asyncpg
import pytest
import run_registry_support
from test_run_migration_prepared_inputs import _migrate, _pg_applied, _sqlstate
from test_run_migration_topic_owners import (
    COLUMNS,
    CONSTRAINTS,
    INDEXES,
    NAME,
    PREVIOUS,
    TABLE,
    WITH_POSTGRES,
    _table,
)

# WHY an assignment, not an import: pytest finds a fixture by its module attribute.
postgres_server = run_registry_support.postgres_server

pytestmark = [pytest.mark.asyncio, pytest.mark.needs_postgres, WITH_POSTGRES]

FORGET_RECORD = f"DELETE FROM tortoise_migrations WHERE app = 'runs' AND name = '{NAME}'"


async def _sql(url: str, *statements: str) -> None:
    conn = await asyncpg.connect(url)
    try:
        for statement in statements:
            await conn.execute(statement)
    finally:
        await conn.close()


async def _owners(url: str) -> list[tuple[str, str]]:
    conn = await asyncpg.connect(url)
    try:
        rows = await conn.fetch(f"SELECT topic, kind FROM public.{TABLE} ORDER BY topic")
    finally:
        await conn.close()
    return [(r["topic"], r["kind"]) for r in rows]


async def test_postgres_0007_gives_up_on_a_held_name_after_3_s_and_retries_cleanly(
    postgres_server: str,
) -> None:
    """Another transaction creating the same name holds the catalog entry: 0007 waits for it at
    most 3 s, then fails whole, and the next migrate applies it."""
    url = postgres_server
    await run_registry_support._fresh_postgres(url)
    await _migrate(url, PREVIOUS)
    holder = await asyncpg.connect(url)
    lock = holder.transaction()
    await lock.start()
    try:
        await holder.execute(f"CREATE TABLE public.{TABLE} (x int)")
        started = time.monotonic()
        with pytest.raises(Exception) as refused:
            await asyncio.wait_for(_migrate(url, None), timeout=20)
        waited = time.monotonic() - started
    finally:
        await lock.rollback()
        await holder.close()

    assert _sqlstate(refused.value) == "55P03", repr(refused.value)
    assert 2.5 <= waited < 15
    assert NAME not in await _pg_applied(url)
    await _migrate(url, None)
    assert await _table(url) == (COLUMNS, CONSTRAINTS, INDEXES)


async def test_postgres_0007_fails_whole_and_leaves_nothing(postgres_server: str) -> None:
    """A relation already holding the index's name fails the index after the table: the one
    transaction leaves neither, nor the record, and the next migrate applies it cleanly."""
    url = postgres_server
    await run_registry_support._fresh_postgres(url)
    await _migrate(url, PREVIOUS)
    await _sql(url, "CREATE TABLE public.c14_topic_owners_retain_until (x int)")

    with pytest.raises(Exception) as refused:
        await _migrate(url, None)

    assert _sqlstate(refused.value) == "42P07", repr(refused.value)
    assert await _table(url) == ([], [], [])
    assert NAME not in await _pg_applied(url)
    await _sql(url, "DROP TABLE public.c14_topic_owners_retain_until")
    await _migrate(url, None)
    assert await _table(url) == (COLUMNS, CONSTRAINTS, INDEXES)


async def test_postgres_0007_reconciles_a_lost_record_of_its_exact_table(
    postgres_server: str,
) -> None:
    """The table committed and the record did not (a crash between the two): the rerun finds the
    exact table, keeps its rows and records 0007."""
    url = postgres_server
    await run_registry_support._fresh_postgres(url)
    await _migrate(url, None)
    await _sql(
        url, f"INSERT INTO public.{TABLE} VALUES ('t1', 'ordinary', 'infinity')", FORGET_RECORD
    )
    assert NAME not in await _pg_applied(url)

    await _migrate(url, None)

    assert NAME in await _pg_applied(url)
    assert await _table(url) == (COLUMNS, CONSTRAINTS, INDEXES)
    assert await _owners(url) == [("t1", "ordinary")]


@pytest.mark.parametrize(
    "change",
    [
        "DROP INDEX public.c14_topic_owners_retain_until",
        f"ALTER TABLE public.{TABLE} DROP CONSTRAINT c14_topic_owners_kind",
        f"ALTER TABLE public.{TABLE} ADD COLUMN extra int",
        f"ALTER TABLE public.{TABLE} ALTER COLUMN retain_until DROP NOT NULL",
    ],
    ids=["no-index", "no-check", "extra-column", "nullable"],
)
async def test_postgres_0007_refuses_a_lost_record_of_any_other_table(
    postgres_server: str, change: str
) -> None:
    url = postgres_server
    await run_registry_support._fresh_postgres(url)
    await _migrate(url, None)
    await _sql(url, change, FORGET_RECORD)
    changed = await _table(url)

    with pytest.raises(RuntimeError, match="not the table 0007 creates"):
        await _migrate(url, None)

    assert NAME not in await _pg_applied(url)
    assert await _table(url) == changed


async def _persistence(url: str) -> str:
    conn = await asyncpg.connect(url)
    try:
        value = await conn.fetchval(
            f"SELECT relpersistence::text FROM pg_class WHERE oid = to_regclass('public.{TABLE}')"
        )
    finally:
        await conn.close()
    return str(value)


async def test_postgres_0007_refuses_a_lost_record_of_an_unlogged_table_of_the_same_shape(
    postgres_server: str,
) -> None:
    """An unlogged table matches every column, constraint and index, yet a crash empties it and a
    standby never gets its rows: 0007 refuses it, records nothing and keeps its rows; the same
    table made logged again is reconciled."""
    url = postgres_server
    await run_registry_support._fresh_postgres(url)
    await _migrate(url, None)
    await _sql(
        url,
        f"INSERT INTO public.{TABLE} VALUES ('t1', 'ordinary', 'infinity')",
        f"ALTER TABLE public.{TABLE} SET UNLOGGED",
        FORGET_RECORD,
    )
    assert await _table(url) == (COLUMNS, CONSTRAINTS, INDEXES)

    with pytest.raises(RuntimeError, match="not the table 0007 creates"):
        await _migrate(url, None)

    assert NAME not in await _pg_applied(url)
    assert await _persistence(url) == "u"
    assert await _owners(url) == [("t1", "ordinary")]
    # The control: persistence alone told the two apart.
    await _sql(url, f"ALTER TABLE public.{TABLE} SET LOGGED")
    await _migrate(url, None)
    assert NAME in await _pg_applied(url)
    assert await _persistence(url) == "p"
    assert await _owners(url) == [("t1", "ordinary")]


async def test_postgres_0007_refuses_a_view_of_its_name(postgres_server: str) -> None:
    url = postgres_server
    await run_registry_support._fresh_postgres(url)
    await _migrate(url, PREVIOUS)
    await _sql(
        url,
        f"CREATE VIEW public.{TABLE} AS SELECT 'x'::text AS topic, 'ordinary'::text AS kind, "
        "'infinity'::timestamptz AS retain_until",
    )

    with pytest.raises(RuntimeError, match="not the table 0007 creates"):
        await _migrate(url, None)

    assert NAME not in await _pg_applied(url)
