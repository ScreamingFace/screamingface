"""Migration 0005: the C14 prepared Router input authority, PostgreSQL only and dormant.

FEATURE: Unit 6 prepared Router inputs (C14).
STORY: as an operator, I migrate the Runs database before the new Engine starts, and I can still
roll back to the previous Engine on the same, expanded database.
INVARIANT: on PostgreSQL, 0005 runs the qualified SQL byte for byte (schema, writers and their
combined digest are pinned) and creates what qualification created; on SQLite it is recorded and
creates nothing.
INVARIANT: the previous Engine (migrations 0001-0004) finds nothing to migrate on the expanded
database and keeps serving ordinary Runs.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import shutil
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg
import pytest
import run_registry_support
from run_registry_support import DATABASES, ORPHAN_GRACE, PG_ENABLED, T0, Clock, make_store, spec
from tortoise.backends.base.executor import EXECUTOR_CACHE
from tortoise.context import TortoiseContext
from tortoise.migrations.executor import MigrationExecutor, MigrationTarget, PlanStep

from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.runs import db
from screamingface_engine.runs.records import owner_key

# WHY an assignment, not an import: pytest finds a fixture by its module attribute, and these
# tests ask for this module's PostgreSQL container by name.
postgres_server = run_registry_support.postgres_server

APP_DIR = Path(__file__).resolve().parents[2]
MIGRATIONS = APP_DIR / "src/screamingface_engine/runs/migrations"
NAME = "0005_prepared_input_authority"
PREVIOUS = "0004_run_source_credentials"
PREVIOUS_ENGINE = (
    "0001_initial",
    "0002_candidate_stop_owed",
    "0003_detached_run",
    "0004_run_source_credentials",
)
SCHEMA = "c14_g4_candidate_v2"
SCHEMA_FILE = "c14_g4_candidate_v2_schema.sql"
WRITERS_FILE = "c14_g4_candidate_v2_writers.sql"
# INVARIANT: the digests the qualification ran (schema with the authority-events index, writers,
# and schema + newline + writers). A changed byte is a different, unqualified schema.
SCHEMA_SHA256 = "1cec05628d0e347f451ff8fc2b3d8a0e0587b01db0c13d482d56c55db2df0d56"
WRITERS_SHA256 = "98e18f9616a7ff147757521fae526f16e8bf1d1b9950c2d1d281541d4071625f"
COMBINED_SHA256 = "0af66417078160250b4a082af35567b68f233308a343170107d40b4cdffa80d2"
TABLES = {
    "principal_guards",
    "logical_keys",
    "quota_shards",
    "generations",
    "admission_decisions",
    "admission_slots",
    "input_holds",
    "input_bindings",
    "stop_obligations",
    "authority_state",
    "claim_fences",
    "claim_grants",
    "authority_decisions",
    "authority_events",
    "journal_receipts",
    "tombstones",
}
TRIGGERS = {"c14_generation_immutable", "c14_admission_immutable", "c14_stop_obligation_immutable"}
FUNCTIONS = {
    "guard_generation_identity",
    "guard_admission_terminal_immutable",
    "guard_stop_obligation_immutable",
    "record_get_terminal",
    "complete_stop_obligation",
}
ALICE = owner_key("alice@example.org")
TOPIC = "a" * 64
WITH_POSTGRES = pytest.mark.skipif(not PG_ENABLED, reason="URL4_CLOUD_TEST_PG=1 not set")


def _migration() -> Any:
    return importlib.import_module(f"screamingface_engine.runs.migrations.{NAME}")


def _sql_bytes(name: str) -> bytes:
    return (MIGRATIONS / "sql" / name).read_bytes()


async def _migrate(url: str, target: str | None, *, migrations: str | None = None) -> None:
    """Apply the migrations up to ``target`` (all when None), from ``migrations`` if given."""
    context = TortoiseContext()
    with db.using(context):
        try:
            await context.init(config=db.build_tortoise_config(url))
            executor = MigrationExecutor(
                context.connections.get(db.CONNECTION), _apps(url, migrations)
            )
            targets = (
                None if target is None else [MigrationTarget(app_label=db.APP_LABEL, name=target)]
            )
            await executor.migrate(targets)
        finally:
            await context.close_connections()


async def _plan(url: str, migrations: str) -> list[PlanStep]:
    """What the start-up schema check of an Engine shipping ``migrations`` would still apply."""
    context = TortoiseContext()
    with db.using(context):
        try:
            await context.init(config=db.build_tortoise_config(url))
            executor = MigrationExecutor(
                context.connections.get(db.CONNECTION), _apps(url, migrations)
            )
            return await executor.plan()
        finally:
            await context.close_connections()


def _apps(url: str, migrations: str | None) -> dict[str, dict[str, Any]]:
    apps = db.apps(url)
    if migrations is not None:
        apps[db.APP_LABEL] = {**apps[db.APP_LABEL], "migrations": migrations}
    return apps


def _previous_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """The previous Engine's migrations package: every shipped migration except 0005."""
    package = tmp_path / "previous_engine_migrations"
    package.mkdir()
    (package / "__init__.py").write_text("")
    copied = []
    for source in sorted(MIGRATIONS.glob("0*.py")):
        if source.stem != NAME:
            shutil.copyfile(source, package / source.name)
            copied.append(source.stem)
    assert tuple(copied) == PREVIOUS_ENGINE
    monkeypatch.syspath_prepend(str(tmp_path))
    return package.name


def _sqlite_objects(path: Path) -> list[tuple[str, str, str | None]]:
    with sqlite3.connect(path) as conn:
        return conn.execute(
            "select type, name, sql from sqlite_master order by type, name"
        ).fetchall()


def _sqlite_applied(path: Path) -> set[str]:
    with sqlite3.connect(path) as conn:
        return {row[0] for row in conn.execute("select name from tortoise_migrations")}


@dataclass(frozen=True)
class _Catalog:
    tables: frozenset[str]
    triggers: frozenset[str]
    functions: frozenset[str]
    definitions: tuple[str, ...]


async def _catalog(url: str) -> _Catalog:
    """Everything the prepared-input schema holds, with each object's full definition."""
    conn = await asyncpg.connect(url)
    try:
        tables = await conn.fetch(
            "select table_name from information_schema.tables where table_schema = $1", SCHEMA
        )
        triggers = await conn.fetch(
            "select t.tgname, pg_get_triggerdef(t.oid) from pg_trigger t "
            "join pg_class c on c.oid = t.tgrelid join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname = $1 and not t.tgisinternal",
            SCHEMA,
        )
        functions = await conn.fetch(
            "select p.proname, pg_get_functiondef(p.oid) from pg_proc p "
            "join pg_namespace n on n.oid = p.pronamespace where n.nspname = $1",
            SCHEMA,
        )
        columns = await conn.fetch(
            "select table_name || '.' || column_name || ' ' || data_type || ' ' || is_nullable "
            "|| ' ' || coalesce(column_default, '') from information_schema.columns "
            "where table_schema = $1",
            SCHEMA,
        )
        constraints = await conn.fetch(
            "select c.conrelid::regclass::text || ' ' || c.conname || ' ' "
            "|| pg_get_constraintdef(c.oid) from pg_constraint c "
            "join pg_namespace n on n.oid = c.connamespace where n.nspname = $1",
            SCHEMA,
        )
        indexes = await conn.fetch("select indexdef from pg_indexes where schemaname = $1", SCHEMA)
    finally:
        await conn.close()
    definitions = [row[1] for row in [*triggers, *functions]]
    definitions += [row[0] for row in [*columns, *constraints, *indexes]]
    return _Catalog(
        frozenset(row[0] for row in tables),
        frozenset(row[0] for row in triggers),
        frozenset(row[0] for row in functions),
        tuple(sorted(definitions)),
    )


async def _pg_applied(url: str) -> set[str]:
    conn = await asyncpg.connect(url)
    try:
        return {row[0] for row in await conn.fetch("select name from tortoise_migrations")}
    finally:
        await conn.close()


async def _ordinary_run(url: str) -> str:
    """Create, start, settle and read one ordinary Run; return its id."""
    EXECUTOR_CACHE.clear()
    await db.init_db(url)
    try:
        store = make_store(Clock(), True, T0, ORPHAN_GRACE)
        run_id = (await store.create(ALICE, spec("alpha"))).id
        await store.bind(ALICE, run_id, 0, TOPIC)
        await store.mark_scheduled(TOPIC)
        await store.settle(TOPIC, CandidateOutcome("succeeded"))
        record = await store.get(ALICE, run_id)
    finally:
        await db.close_db()
    assert record is not None and record.state == "complete"
    return run_id


async def _expire(url: str, run_id: str) -> bool:
    """Expire the Run as the sweeper does; whether it is gone afterwards."""
    EXECUTOR_CACHE.clear()
    await db.init_db(url)
    try:
        store = make_store(Clock(), True, T0, ORPHAN_GRACE)
        deleted = await store.expire([run_id])
        return deleted == 1 and await store.get(ALICE, run_id) is None
    finally:
        await db.close_db()


def _sqlstate(error: BaseException) -> str | None:
    seen: BaseException | None = error
    while seen is not None:
        state = getattr(seen, "sqlstate", None)
        if state is not None:
            return str(state)
        seen = seen.__cause__ or seen.__context__
    return None


def test_the_shipped_sql_is_the_qualified_sql_byte_for_byte() -> None:
    schema, writers = _sql_bytes(SCHEMA_FILE), _sql_bytes(WRITERS_FILE)

    assert hashlib.sha256(schema).hexdigest() == SCHEMA_SHA256
    assert hashlib.sha256(writers).hexdigest() == WRITERS_SHA256
    assert hashlib.sha256(schema + b"\n" + writers).hexdigest() == COMBINED_SHA256
    assert schema.isascii() and writers.isascii()


def test_the_migration_reads_only_the_pinned_bytes() -> None:
    migration = _migration()

    assert migration.frozen_sql(SCHEMA_FILE, SCHEMA_SHA256).encode() == _sql_bytes(SCHEMA_FILE)
    assert migration.frozen_sql(WRITERS_FILE, WRITERS_SHA256).encode() == _sql_bytes(WRITERS_FILE)
    with pytest.raises(RuntimeError, match="not the qualified SQL"):
        migration.frozen_sql(SCHEMA_FILE, WRITERS_SHA256)


@pytest.mark.asyncio
async def test_sqlite_records_0005_and_creates_nothing(tmp_path: Path) -> None:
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
async def test_the_previous_engine_serves_ordinary_runs_on_the_expanded_database(
    database: str,
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C14 rollback: the database stays expanded and the previous Engine runs on it."""
    if database == "postgres":
        url = request.getfixturevalue("postgres_server")
        await run_registry_support._fresh_postgres(url)
    else:
        url = f"sqlite://{tmp_path}/runs.sqlite3"
    await _migrate(url, None)
    previous = _previous_engine(tmp_path, monkeypatch)

    assert await _plan(url, previous) == []
    await _migrate(url, None, migrations=previous)
    run_id = await _ordinary_run(url)

    assert await _expire(url, run_id)


@pytest.mark.asyncio
@pytest.mark.needs_postgres
@WITH_POSTGRES
async def test_postgres_creates_what_the_qualification_ran_and_reopens(
    postgres_server: str,
) -> None:
    url = postgres_server
    await run_registry_support._fresh_postgres(url)
    await _migrate(url, None)
    await _migrate(url, None)
    migrated = await _catalog(url)
    applied = await _pg_applied(url)

    await run_registry_support._fresh_postgres(url)
    await _migrate(url, PREVIOUS)
    conn = await asyncpg.connect(url)
    try:
        async with conn.transaction(isolation="serializable"):
            await conn.execute(_sql_bytes(SCHEMA_FILE).decode())
            await conn.execute(_sql_bytes(WRITERS_FILE).decode())
    finally:
        await conn.close()
    qualified = await _catalog(url)

    assert migrated == qualified
    assert (migrated.tables, migrated.triggers, migrated.functions) == (TABLES, TRIGGERS, FUNCTIONS)
    shipped = {source.stem for source in MIGRATIONS.glob("0*.py")}
    assert applied == shipped and NAME in shipped


@pytest.mark.asyncio
@pytest.mark.needs_postgres
@WITH_POSTGRES
async def test_postgres_upgrade_from_0004_keeps_existing_runs(postgres_server: str) -> None:
    url = postgres_server
    await run_registry_support._fresh_postgres(url)
    await _migrate(url, PREVIOUS)
    run_id = await _ordinary_run(url)
    assert (await _catalog(url)).tables == frozenset()

    await _migrate(url, None)

    assert (await _catalog(url)).tables == TABLES
    assert NAME in await _pg_applied(url)
    assert await _expire(url, run_id)


@pytest.mark.asyncio
@pytest.mark.needs_postgres
@WITH_POSTGRES
async def test_postgres_0005_gives_up_on_a_held_runs_lock_and_leaves_nothing(
    postgres_server: str,
) -> None:
    """INVARIANT: 0005 waits for the `runs` table lock (its foreign key) at most 3 s, then fails
    whole: no prepared-input object and no record, so the next migrate applies it cleanly."""
    url = postgres_server
    await run_registry_support._fresh_postgres(url)
    await _migrate(url, PREVIOUS)
    holder = await asyncpg.connect(url)
    lock = holder.transaction()
    await lock.start()
    try:
        await holder.execute("LOCK TABLE public.runs IN ACCESS EXCLUSIVE MODE")
        started = time.monotonic()
        with pytest.raises(Exception) as refused:
            await asyncio.wait_for(_migrate(url, None), timeout=20)
        waited = time.monotonic() - started
    finally:
        await lock.rollback()
        await holder.close()

    assert _sqlstate(refused.value) == "55P03", repr(refused.value)
    assert 2.5 <= waited < 15
    assert (await _catalog(url)).tables == frozenset()
    assert NAME not in await _pg_applied(url)
    await _migrate(url, None)
    assert (await _catalog(url)).tables == TABLES
