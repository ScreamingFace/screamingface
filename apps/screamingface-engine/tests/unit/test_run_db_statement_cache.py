"""Every Run registry context starts without the SQL an earlier context compiled.

FEATURE: first-class Runs, one code path on SQLite and PostgreSQL (`runs/db.py`).

WHY: Tortoise keeps each model's compiled INSERT, DELETE and UPDATE in one process-wide dict,
keyed by connection name, schema and table, and every Run registry context names its connection
`runs` whichever database it points at. So a context opened after another one, on the other
dialect, would reuse that context's placeholders. INVARIANT: a context `runs/db.py` opens drops
what an earlier context left under that name, and only that: aigateway shares the process.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
import run_registry_support
from run_registry_support import PG_ENABLED
from tortoise.backends.base.executor import EXECUTOR_CACHE

from screamingface_engine.runs import db
from screamingface_engine.runs.models import Candidate, Run

# WHY an assignment, not an import: pytest finds a fixture by its module attribute.
postgres_server = run_registry_support.postgres_server

T0 = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
RUNS_KEY = (db.CONNECTION, Run._meta.schema, Run._meta.db_table)
CANDIDATES_KEY = (db.CONNECTION, Candidate._meta.schema, Candidate._meta.db_table)
# WHY the same table name: only the connection name tells another app's entry from the Engine's
# (the Run table is named like the connection).
OTHER_KEY = ("default", None, Run._meta.db_table)
STALE_SQL = "INSERT INTO stale_statement"
# WHY an error: SQLite reads PostgreSQL's `$1` as a named parameter and Python 3.12 and 3.13 only
# warn when it is bound by position (3.14 raises), so a SQLite context that reuses PostgreSQL's
# statements would otherwise pass unnoticed.
NAMED_PARAMETER_REUSE = "error:Binding .* is a named parameter:DeprecationWarning"


def _stale() -> tuple[list[str], str, list[str], str, str, dict[str, str]]:
    """An entry no database accepts: a context that reuses it fails its first INSERT."""
    return ([], STALE_SQL, [], STALE_SQL, "DELETE FROM stale_statement", {})


def _sqlite(tmp_path: Path, name: str = "runs") -> str:
    return f"sqlite://{tmp_path}/{name}.sqlite3"


def _run_id(number: int) -> str:
    return f"run_{number:032x}"


async def _create(run_id: str) -> Run:
    return await Run.create(
        id=run_id,
        owner="0" * 64,
        client_key=run_id,
        benchmark="gsm8k",
        case_count=1,
        client_version="1.0.0",
        created_at=T0,
        last_activity_at=T0,
    )


async def _round_trip(run_id: str) -> None:
    """Create, update and delete one Run: each of the three statements the cache holds."""
    run = await _create(run_id)
    run.canceled = True
    await run.save(update_fields=["canceled"])
    assert (await Run.get(id=run_id)).canceled is True
    await run.delete()
    assert not await Run.filter(id=run_id).exists()


@pytest.mark.asyncio
async def test_migrate_drops_the_statements_an_earlier_context_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stale = _stale()
    monkeypatch.setitem(EXECUTOR_CACHE, RUNS_KEY, stale)

    await db.migrate(_sqlite(tmp_path))

    assert EXECUTOR_CACHE.get(RUNS_KEY) is not stale


@pytest.mark.asyncio
async def test_a_context_from_open_context_compiles_its_own_statements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = _sqlite(tmp_path)
    await db.migrate(url)
    stale = _stale()
    monkeypatch.setitem(EXECUTOR_CACHE, RUNS_KEY, stale)

    context = await db.open_context(url)
    try:
        assert EXECUTOR_CACHE.get(RUNS_KEY) is not stale
        with db.using(context):
            await _round_trip(_run_id(1))
    finally:
        await context.close_connections()


@pytest.mark.asyncio
async def test_init_db_compiles_its_own_statements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = _sqlite(tmp_path)
    await db.migrate(url)
    stale = _stale()
    monkeypatch.setitem(EXECUTOR_CACHE, RUNS_KEY, stale)

    await db.init_db(url)
    try:
        assert EXECUTOR_CACHE.get(RUNS_KEY) is not stale
        await _round_trip(_run_id(2))
    finally:
        await db.close_db()


@pytest.mark.asyncio
async def test_another_connections_statements_are_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """INVARIANT: never Tortoise's process-wide state beyond the Engine's own connection; the
    Client's local runtime runs aigateway in the same process."""
    url = _sqlite(tmp_path)
    await db.migrate(url)
    other = _stale()
    monkeypatch.setitem(EXECUTOR_CACHE, OTHER_KEY, other)
    monkeypatch.setitem(EXECUTOR_CACHE, RUNS_KEY, _stale())
    monkeypatch.setitem(EXECUTOR_CACHE, CANDIDATES_KEY, _stale())

    context = await db.open_context(url)
    await context.close_connections()

    assert EXECUTOR_CACHE.get(OTHER_KEY) is other
    assert RUNS_KEY not in EXECUTOR_CACHE
    assert CANDIDATES_KEY not in EXECUTOR_CACHE


@pytest.mark.asyncio
async def test_a_live_context_keeps_writing_after_a_second_one_opens(tmp_path: Path) -> None:
    """WHY: the App opens a context for its writer while others are live on the same database;
    dropping the cache only makes the live one compile its statements again."""
    url = _sqlite(tmp_path)
    await db.migrate(url)
    first = await db.open_context(url)
    second = None
    try:
        with db.using(first):
            kept = await _create(_run_id(3))
        second = await db.open_context(url)
        with db.using(first):
            await _round_trip(_run_id(4))
            kept.canceled = True
            await kept.save(update_fields=["canceled"])
        with db.using(second):
            assert [run.id for run in await Run.filter(canceled=True)] == [_run_id(3)]
    finally:
        await first.close_connections()
        if second is not None:
            await second.close_connections()


@pytest.mark.needs_postgres
@pytest.mark.skipif(not PG_ENABLED, reason="URL4_CLOUD_TEST_PG=1 not set")
@pytest.mark.filterwarnings(NAMED_PARAMETER_REUSE)
@pytest.mark.asyncio
async def test_sqlite_postgres_sqlite_contexts_never_share_statements(
    postgres_server: str, tmp_path: Path
) -> None:
    """STORY: a test process opens the registry on SQLite, then PostgreSQL, then SQLite again,
    through `migrate` and `open_context`, and never clears Tortoise's cache itself."""
    await run_registry_support._fresh_postgres(postgres_server)
    sqlite = _sqlite(tmp_path)
    for number, url in enumerate((sqlite, postgres_server, sqlite), start=10):
        await db.migrate(url)
        context = await db.open_context(url)
        try:
            with db.using(context):
                await _round_trip(_run_id(number))
        finally:
            await context.close_connections()


@pytest.mark.needs_postgres
@pytest.mark.skipif(not PG_ENABLED, reason="URL4_CLOUD_TEST_PG=1 not set")
@pytest.mark.filterwarnings(NAMED_PARAMETER_REUSE)
@pytest.mark.asyncio
async def test_postgres_then_sqlite_through_init_db_never_share_statements(
    postgres_server: str, tmp_path: Path
) -> None:
    """The other direction, through the process-wide context `init_db` and `close_db` manage:
    the SQLite context after PostgreSQL is the one a reused statement would not fail loudly."""
    await run_registry_support._fresh_postgres(postgres_server)
    for number, url in enumerate((postgres_server, _sqlite(tmp_path)), start=20):
        await db.migrate(url)
        await db.init_db(url)
        try:
            await _round_trip(_run_id(number))
        finally:
            await db.close_db()
