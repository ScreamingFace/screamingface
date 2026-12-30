"""Migration 0006: who stopped each unused-topic marker, beside the frozen C14 schema.

FEATURE: Unit 6 prepared Router inputs (C14 gate 3: verified caller isolation of unused-topic
markers, across Apps and restarts).
STORY: as an operator, I migrate the Runs database before the new Engine starts, and I can still
roll back to the previous Engine on the same, expanded database.
INVARIANT: on PostgreSQL, 0006 adds exactly one table in `public`, keyed by the marker's decision
row and deleted with it; the frozen C14 schema's catalog is unchanged. On SQLite it is recorded
and creates nothing.
INVARIANT: the previous Engine (migrations 0001-0005) finds nothing to migrate on the 0006
database and keeps serving ordinary Runs.
INVARIANT: 0006 waits for the decision table's lock at most 3 s, then fails whole.
"""

from __future__ import annotations

import asyncio
import shutil
import time
from pathlib import Path

import asyncpg
import pytest
import run_registry_support
from run_registry_support import DATABASES, PG_ENABLED
from test_run_migration_prepared_inputs import (
    MIGRATIONS,
    SCHEMA,
    _catalog,
    _expire,
    _migrate,
    _ordinary_run,
    _pg_applied,
    _plan,
    _sqlite_applied,
    _sqlite_objects,
    _sqlstate,
)

# WHY an assignment, not an import: pytest finds a fixture by its module attribute.
postgres_server = run_registry_support.postgres_server

NAME = "0006_marker_callers"
PREVIOUS = "0005_prepared_input_authority"
ENGINE_BEFORE = (
    "0001_initial",
    "0002_candidate_stop_owed",
    "0003_detached_run",
    "0004_run_source_credentials",
    PREVIOUS,
)
TABLE = "c14_marker_callers"
COLUMNS = ["decision_id bigint NO", "caller text NO"]
CONSTRAINTS = [
    "c14_marker_callers_marker FOREIGN KEY (decision_id) REFERENCES "
    f"{SCHEMA}.admission_decisions(decision_id) ON DELETE CASCADE",
    "c14_marker_callers_pkey PRIMARY KEY (decision_id)",
]
INDEXES = [
    f"CREATE INDEX c14_marker_callers_caller ON public.{TABLE} USING btree (caller)",
    f"CREATE UNIQUE INDEX c14_marker_callers_pkey ON public.{TABLE} USING btree (decision_id)",
]
WITH_POSTGRES = pytest.mark.skipif(not PG_ENABLED, reason="URL4_CLOUD_TEST_PG=1 not set")


def _engine_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """The previous Engine's migrations package: every shipped migration before 0006.

    WHY a package name of its own: a migrations package is imported by name and stays cached, so
    sharing the 0005 test's name would hand one test the other's migrations.
    """
    package = tmp_path / "engine_before_0006_migrations"
    package.mkdir()
    (package / "__init__.py").write_text("")
    copied = []
    for source in sorted(MIGRATIONS.glob("0*.py")):
        if source.stem < NAME:
            shutil.copyfile(source, package / source.name)
            copied.append(source.stem)
    assert tuple(copied) == ENGINE_BEFORE
    monkeypatch.syspath_prepend(str(tmp_path))
    return package.name


async def _table(url: str) -> tuple[list[str], list[str], list[str]]:
    """The attribution table's columns, constraints and indexes, each in a fixed order."""
    conn = await asyncpg.connect(url)
    try:
        columns = await conn.fetch(
            "SELECT column_name || ' ' || data_type || ' ' || is_nullable "
            "FROM information_schema.columns WHERE table_schema = 'public' AND table_name = $1 "
            "ORDER BY ordinal_position",
            TABLE,
        )
        constraints = await conn.fetch(
            "SELECT c.conname || ' ' || pg_get_constraintdef(c.oid) FROM pg_constraint c "
            "JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace "
            "WHERE n.nspname = 'public' AND t.relname = $1 ORDER BY c.conname",
            TABLE,
        )
        indexes = await conn.fetch(
            "SELECT indexdef FROM pg_indexes WHERE schemaname = 'public' AND tablename = $1 "
            "ORDER BY indexname",
            TABLE,
        )
    finally:
        await conn.close()
    return [r[0] for r in columns], [r[0] for r in constraints], [r[0] for r in indexes]


def test_the_migration_ships_after_the_frozen_authority() -> None:
    shipped = sorted(source.stem for source in MIGRATIONS.glob("0*.py"))

    assert shipped[shipped.index(PREVIOUS) + 1] == NAME


@pytest.mark.asyncio
async def test_sqlite_records_0006_and_creates_nothing(tmp_path: Path) -> None:
    path = tmp_path / "runs.sqlite3"
    url = f"sqlite://{path}"
    await _migrate(url, PREVIOUS)
    before = _sqlite_objects(path)

    await _migrate(url, None)
    await _migrate(url, None)

    assert _sqlite_objects(path) == before
    assert NAME in _sqlite_applied(path)


@pytest.mark.parametrize("database", DATABASES)
@pytest.mark.asyncio
async def test_the_previous_engine_serves_ordinary_runs_on_the_0006_database(
    database: str,
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C14 rollback: the database stays expanded and the Engine before 0006 runs on it."""
    if database == "postgres":
        url = request.getfixturevalue("postgres_server")
        await run_registry_support._fresh_postgres(url)
    else:
        url = f"sqlite://{tmp_path}/runs.sqlite3"
    await _migrate(url, None)
    previous = _engine_before(tmp_path, monkeypatch)

    assert await _plan(url, previous) == []
    await _migrate(url, None, migrations=previous)
    run_id = await _ordinary_run(url)

    assert await _expire(url, run_id)


@pytest.mark.asyncio
@pytest.mark.needs_postgres
@WITH_POSTGRES
async def test_postgres_0006_adds_only_the_attribution_table_and_reopens(
    postgres_server: str,
) -> None:
    url = postgres_server
    await run_registry_support._fresh_postgres(url)
    await _migrate(url, PREVIOUS)
    frozen = await _catalog(url)
    assert await _table(url) == ([], [], [])

    await _migrate(url, None)
    await _migrate(url, None)

    assert await _catalog(url) == frozen, "the frozen C14 schema is untouched"
    assert await _table(url) == (COLUMNS, CONSTRAINTS, INDEXES)
    assert NAME in await _pg_applied(url)


@pytest.mark.asyncio
@pytest.mark.needs_postgres
@WITH_POSTGRES
async def test_postgres_0006_gives_up_on_a_held_decision_table_lock_and_leaves_nothing(
    postgres_server: str,
) -> None:
    """INVARIANT: the foreign key locks the decision table against writes while it is added, so
    0006 waits for that table at most 3 s, then fails whole: no table and no record, and the next
    migrate applies it cleanly."""
    url = postgres_server
    await run_registry_support._fresh_postgres(url)
    await _migrate(url, PREVIOUS)
    holder = await asyncpg.connect(url)
    lock = holder.transaction()
    await lock.start()
    try:
        # WHY this mode: a transaction writing a decision row holds it, and it conflicts with
        # the share row exclusive lock that adding the foreign key takes.
        await holder.execute(f"LOCK TABLE {SCHEMA}.admission_decisions IN ROW EXCLUSIVE MODE")
        started = time.monotonic()
        with pytest.raises(Exception) as refused:
            await asyncio.wait_for(_migrate(url, None), timeout=20)
        waited = time.monotonic() - started
    finally:
        await lock.rollback()
        await holder.close()

    assert _sqlstate(refused.value) == "55P03", repr(refused.value)
    assert 2.5 <= waited < 15
    assert await _table(url) == ([], [], [])
    assert NAME not in await _pg_applied(url)
    await _migrate(url, None)
    assert await _table(url) == (COLUMNS, CONSTRAINTS, INDEXES)
