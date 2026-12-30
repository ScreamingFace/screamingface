"""Migration 0007: one execution kind per root topic, beside the frozen C14 schema.

FEATURE: Unit 6 prepared Router inputs (C14, same-topic isolation of the two root GET kinds).
STORY: as an operator, I migrate the Runs database before the new Engine starts, and I can still
run the previous Engine on the same, expanded database.
INVARIANT: on PostgreSQL, 0007 adds exactly one table in `public`, its key, its kind check and one
partial index; the frozen C14 schema and the 0006 table keep their catalogs. On SQLite it is
recorded and creates nothing.
INVARIANT: the previous Engine (migrations 0001-0006) finds nothing to migrate on the 0007
database and keeps serving ordinary Runs.
Recovery on PostgreSQL (a held name, a failed run, a lost record) and the one-transaction and
exact-table invariants: `test_run_migration_topic_owners_recovery_pg.py`.
"""

from __future__ import annotations

import importlib
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import asyncpg
import pytest
import run_registry_support
from run_registry_support import DATABASES, PG_ENABLED
from test_run_migration_marker_callers import COLUMNS as CALLER_COLUMNS
from test_run_migration_marker_callers import CONSTRAINTS as CALLER_CONSTRAINTS
from test_run_migration_marker_callers import INDEXES as CALLER_INDEXES
from test_run_migration_marker_callers import _table as _caller_table
from test_run_migration_prepared_inputs import (
    MIGRATIONS,
    _catalog,
    _expire,
    _migrate,
    _ordinary_run,
    _pg_applied,
    _plan,
    _sqlite_applied,
    _sqlite_objects,
)

# WHY an assignment, not an import: pytest finds a fixture by its module attribute.
postgres_server = run_registry_support.postgres_server

NAME = "0007_topic_owners"
PREVIOUS = "0006_marker_callers"
SHIPPED = "screamingface_engine.runs.migrations"
ENGINE_BEFORE = (
    "0001_initial",
    "0002_candidate_stop_owed",
    "0003_detached_run",
    "0004_run_source_credentials",
    "0005_prepared_input_authority",
    PREVIOUS,
)
TABLE = "c14_topic_owners"
# WHY literals here, not the migration's constants: the test is the independent oracle of the
# catalog PostgreSQL 16 reports for the table 0007 creates.
COLUMNS = [
    "topic text NO",
    "kind text NO",
    "retain_until timestamp with time zone NO",
]
CONSTRAINTS = [
    "c14_topic_owners_kind CHECK ((kind = ANY (ARRAY['ordinary'::text, 'prepared'::text])))",
    "c14_topic_owners_pkey PRIMARY KEY (topic)",
]
INDEXES = [
    f"CREATE UNIQUE INDEX c14_topic_owners_pkey ON public.{TABLE} USING btree (topic)",
    f"CREATE INDEX c14_topic_owners_retain_until ON public.{TABLE} USING btree (retain_until) "
    "WHERE (retain_until < 'infinity'::timestamp with time zone)",
]
LOCK_TIMEOUT = "SET LOCAL lock_timeout = '3000ms'"
WITH_POSTGRES = pytest.mark.skipif(not PG_ENABLED, reason="URL4_CLOUD_TEST_PG=1 not set")

Rows = list[dict[str, Any]]


def _migration() -> Any:
    return importlib.import_module(f"screamingface_engine.runs.migrations.{NAME}")


def _engine_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """The previous Engine's migrations package: every shipped migration before 0007.

    WHY a package name of its own: a migrations package is imported by name and stays cached, so
    sharing another test's name would hand one test the other's migrations.
    """
    package = tmp_path / "engine_before_0007_migrations"
    package.mkdir()
    (package / "__init__.py").write_text("")
    copied = []
    for source in sorted(MIGRATIONS.glob("0*.py")):
        if source.stem < NAME:
            (package / source.name).write_bytes(source.read_bytes())
            copied.append(source.stem)
    assert tuple(copied) == ENGINE_BEFORE
    monkeypatch.syspath_prepend(str(tmp_path))
    return package.name


async def _table(url: str) -> tuple[list[str], list[str], list[str]]:
    """The owner table's columns, constraints and indexes, each in a fixed order."""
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


async def _recorded(url: str) -> list[str]:
    """The Runs migrations in the order the executor recorded them."""
    if url.startswith("sqlite://"):
        with sqlite3.connect(url.removeprefix("sqlite://")) as conn:
            rows = conn.execute(
                "SELECT name FROM tortoise_migrations WHERE app = 'runs' ORDER BY id"
            ).fetchall()
        return [row[0] for row in rows]
    conn = await asyncpg.connect(url)
    try:
        fetched = await conn.fetch(
            "SELECT name FROM tortoise_migrations WHERE app = 'runs' ORDER BY id"
        )
    finally:
        await conn.close()
    return [row["name"] for row in fetched]


class _Client:
    """A schema editor's client: records each script and answers the catalog reads from
    ``found``, a relation already named like the table (None: no such relation)."""

    def __init__(self, found: dict[str, Rows] | None = None) -> None:
        self.scripts: list[str] = []
        self.found = found

    async def execute_script(self, query: str) -> None:
        self.scripts.append(query)

    async def execute_query_dict(self, query: str, values: list[Any] | None = None) -> Rows:
        del values
        if "relkind" in query:
            return [] if self.found is None else self.found["relkind"]
        assert self.found is not None, f"catalog read with no relation: {query}"
        for key in ("pg_indexes", "pg_get_constraintdef", "information_schema.columns"):
            if key in query:
                return self.found[key]
        raise AssertionError(f"unexpected catalog read: {query}")


def _editor(dialect: str, client: _Client) -> Any:
    return SimpleNamespace(DIALECT=dialect, client=client)


def _shapes(shapes: list[str]) -> Rows:
    return [{"shape": shape} for shape in shapes]


def _found(changes: dict[str, Rows] | None = None) -> dict[str, Rows]:
    """The catalog of the exact table 0007 creates, with ``changes`` applied."""
    exact = {
        "relkind": [{"relkind": "r", "persistence": "p"}],
        "information_schema.columns": _shapes(COLUMNS),
        "pg_get_constraintdef": _shapes(CONSTRAINTS),
        "pg_indexes": _shapes(INDEXES),
    }
    return {**exact, **(changes or {})}


def test_the_migration_ships_right_after_0006() -> None:
    shipped = sorted(source.stem for source in MIGRATIONS.glob("0*.py"))

    assert shipped[shipped.index(PREVIOUS) + 1] == NAME
    assert _migration().Migration.dependencies == [("runs", PREVIOUS)]


@pytest.mark.asyncio
async def test_postgres_0007_bounds_its_lock_wait_before_creating_the_table() -> None:
    client = _Client()

    await _migration().create_topic_owners(None, _editor("postgres", client))

    assert client.scripts == [LOCK_TIMEOUT, _migration().TOPIC_OWNERS]


@pytest.mark.asyncio
async def test_sqlite_0007_sends_nothing() -> None:
    client = _Client()

    await _migration().create_topic_owners(None, _editor("sqlite", client))

    assert client.scripts == []


@pytest.mark.asyncio
async def test_a_lost_record_of_the_exact_table_is_accepted_without_ddl() -> None:
    client = _Client(_found())

    await _migration().create_topic_owners(None, _editor("postgres", client))

    assert client.scripts == [LOCK_TIMEOUT]


@pytest.mark.parametrize(
    "changes",
    [
        {"relkind": [{"relkind": "v", "persistence": "p"}]},
        {"relkind": [{"relkind": "r", "persistence": "u"}]},
        {"information_schema.columns": _shapes(COLUMNS[:2])},
        {"information_schema.columns": _shapes([*COLUMNS, "extra integer YES"])},
        {"information_schema.columns": _shapes(COLUMNS[::-1])},
        {"pg_get_constraintdef": _shapes(CONSTRAINTS[1:])},
        {"pg_indexes": _shapes(INDEXES[:1])},
        {"pg_indexes": _shapes([*INDEXES, "CREATE INDEX x ON public.c14_topic_owners (kind)"])},
    ],
    ids=[
        "view",
        "unlogged",
        "missing-column",
        "extra-column",
        "column-order",
        "no-check",
        "no-index",
        "extra-index",
    ],
)
@pytest.mark.asyncio
async def test_any_other_relation_of_that_name_refuses_without_ddl(
    changes: dict[str, Rows],
) -> None:
    client = _Client(_found(changes))

    with pytest.raises(RuntimeError, match="not the table 0007 creates"):
        await _migration().create_topic_owners(None, _editor("postgres", client))

    assert client.scripts == [LOCK_TIMEOUT]


@pytest.mark.asyncio
async def test_sqlite_records_0007_and_creates_nothing(tmp_path: Path) -> None:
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
async def test_an_upgrade_from_0005_runs_0006_then_0007(
    database: str, request: pytest.FixtureRequest, tmp_path: Path
) -> None:
    """The executor's own order, not the file names': 0007 runs only after 0006 is applied."""
    if database == "postgres":
        url = request.getfixturevalue("postgres_server")
        await run_registry_support._fresh_postgres(url)
    else:
        url = f"sqlite://{tmp_path}/runs.sqlite3"
    await _migrate(url, "0005_prepared_input_authority")

    plan = await _plan(url, SHIPPED)
    await _migrate(url, None)

    assert [(step.migration.name, step.backward) for step in plan] == [
        (PREVIOUS, False),
        (NAME, False),
    ]
    assert (await _recorded(url))[-2:] == [PREVIOUS, NAME]


@pytest.mark.parametrize("database", DATABASES)
@pytest.mark.asyncio
async def test_the_previous_engine_serves_ordinary_runs_on_the_0007_database(
    database: str,
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C14 rollback: the database stays expanded and the Engine before 0007 runs on it."""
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
async def test_postgres_0007_adds_only_the_owner_table_and_reapplies_as_nothing(
    postgres_server: str,
) -> None:
    url = postgres_server
    await run_registry_support._fresh_postgres(url)
    await _migrate(url, PREVIOUS)
    frozen = await _catalog(url)
    callers = await _caller_table(url)
    assert callers == (CALLER_COLUMNS, CALLER_CONSTRAINTS, CALLER_INDEXES)
    assert await _table(url) == ([], [], [])

    await _migrate(url, None)
    await _migrate(url, None)

    assert await _catalog(url) == frozen, "the frozen C14 schema is untouched"
    assert await _caller_table(url) == callers, "the 0006 table is untouched"
    assert await _table(url) == (COLUMNS, CONSTRAINTS, INDEXES)
    assert NAME in await _pg_applied(url)


@pytest.mark.asyncio
@pytest.mark.needs_postgres
@WITH_POSTGRES
async def test_postgres_upgrade_from_0006_keeps_existing_runs(postgres_server: str) -> None:
    url = postgres_server
    await run_registry_support._fresh_postgres(url)
    await _migrate(url, PREVIOUS)
    run_id = await _ordinary_run(url)

    await _migrate(url, None)

    assert await _table(url) == (COLUMNS, CONSTRAINTS, INDEXES)
    assert await _expire(url, run_id)
