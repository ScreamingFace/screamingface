"""The credential lane, part 6: the Run row keeps the caller's source credential, and the driver
starts each Candidate with it (SyftHub route, plan U2, PD10, SC-12, SC-13, SC-14, SC-17).
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import pytest
import pytest_asyncio
from run_driver_support import DriverRunner, drivers
from run_registry_support import (
    DATABASES,
    LOST_AFTER,
    T0,
    Registry,
    open_registry,
    postgres_server,  # noqa: F401  (a fixture the Postgres parameter requests)
    start_spec,
)

from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.runs import db
from screamingface_engine.runs.models import Run
from screamingface_engine.runs.records import StartPlan, owner_key

ALICE = owner_key("alice@example.org")
TOKEN = "syfthub-pat-SECRET-7f3a"
CREDS = {"hub.test": TOKEN}
COMPACT = '{"hub.test":"syfthub-pat-SECRET-7f3a"}'
RUN_ID = "run_" + "e" * 32


@pytest_asyncio.fixture(params=DATABASES)
async def registry(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Registry]:
    async for opened in open_registry(request, tmp_path):
        yield opened


@pytest.mark.asyncio
async def test_the_run_row_keeps_the_credential_as_plain_json_text(registry: Registry) -> None:
    """PD10: the column holds the compact JSON text, and the driver reads the mapping back."""
    run, _ = await registry.store.register(
        ALICE, replace(start_spec("a"), source_credentials=CREDS)
    )

    assert (await Run.get(id=run.id)).source_credentials == COMPACT
    plan = await registry.store.pending_starts(run.id)
    assert plan is not None and plan.source_credentials == CREDS


@pytest.mark.asyncio
async def test_a_run_without_a_credential_has_a_null_column(registry: Registry) -> None:
    """PD10: no header, no credential: the column is NULL and the plan holds an empty mapping."""
    run, _ = await registry.store.register(ALICE, start_spec("a"))

    assert (await Run.get(id=run.id)).source_credentials is None
    plan = await registry.store.pending_starts(run.id)
    assert plan is not None and plan.source_credentials == {}


@pytest.mark.asyncio
async def test_a_second_register_with_the_same_client_key_keeps_the_first_credential(
    registry: Registry,
) -> None:
    """SC-12: a repeat of `POST /runs` is the same Run, so its header does not change the row."""
    run, _ = await registry.store.register(
        ALICE, replace(start_spec("a"), source_credentials=CREDS)
    )

    _, created = await registry.store.register(
        ALICE, replace(start_spec("a"), source_credentials={"hub.test": "other-token"})
    )

    assert created is False
    assert (await Run.get(id=run.id)).source_credentials == COMPACT


@pytest.mark.asyncio
async def test_the_driver_starts_each_candidate_with_the_credential_of_the_row(
    registry: Registry,
) -> None:
    """SC-13: every Candidate of the Run starts with the credential the row holds."""
    run, _ = await registry.store.register(
        ALICE, replace(start_spec("a", "b"), source_credentials=CREDS)
    )
    runner = DriverRunner()

    await drivers(registry.store, runner, registry.clock).drive_once(run.id)

    assert [start["source_credentials"] for start in runner.starts] == [CREDS, CREDS]


@pytest.mark.asyncio
async def test_the_driver_starts_a_run_without_a_credential_with_none(registry: Registry) -> None:
    """SC-13: a Run without a credential starts its Candidate with None, as before the route."""
    run, _ = await registry.store.register(ALICE, start_spec("a"))
    runner = DriverRunner()

    await drivers(registry.store, runner, registry.clock).drive_once(run.id)

    assert [start["source_credentials"] for start in runner.starts] == [None]


@pytest.mark.asyncio
async def test_an_unreadable_stored_credential_starts_without_one_and_logs_no_value(
    registry: Registry, caplog: pytest.LogCaptureFixture
) -> None:
    """Decision of the build: a stored value that cannot be read starts the Candidates without
    a credential, and the log names the Run but never the value."""
    run, _ = await registry.store.register(
        ALICE, replace(start_spec("a"), source_credentials=CREDS)
    )
    await Run.filter(id=run.id).update(source_credentials="not json " + TOKEN)
    caplog.set_level(logging.DEBUG)

    plan = await registry.store.pending_starts(run.id)

    assert plan is not None and plan.source_credentials == {}
    assert TOKEN not in caplog.text
    assert run.id in caplog.text


def test_the_repr_of_a_run_spec_and_a_start_plan_does_not_show_the_token() -> None:
    """SC-17: a logged spec or plan never shows the token, and the token is not compared."""
    spec = replace(start_spec("a"), source_credentials=CREDS)
    plan = StartPlan(
        run_id="run_" + "a" * 32,
        owner=ALICE,
        owner_email=None,
        client_version="1",
        owner_unreadable=False,
        stopped=False,
        in_flight=0,
        source_credentials=CREDS,
    )

    assert TOKEN not in repr(spec)
    assert TOKEN not in repr(plan)
    assert spec == replace(start_spec("a"), source_credentials={})


async def _migrate_to(url: str, name: str | None) -> None:
    from tortoise.context import TortoiseContext
    from tortoise.migrations.executor import MigrationExecutor, MigrationTarget

    context = TortoiseContext()
    with db.using(context):
        try:
            await context.init(config=db.build_tortoise_config(url))
            executor = MigrationExecutor(context.connections.get(db.CONNECTION), db.apps(url))
            targets = None if name is None else [MigrationTarget(app_label=db.APP_LABEL, name=name)]
            await executor.migrate(targets)
        finally:
            await context.close_connections()


@pytest.mark.asyncio
async def test_the_migration_adds_the_column_to_a_database_at_0003(tmp_path: Path) -> None:
    """SC-14: the migration adds the column, and a Run of 0003 reads NULL in it.

    The second half of SC-14 (the autodetector proposes no change) is
    tests/unit/test_run_migrations.py::test_the_autodetector_proposes_no_change, which runs over
    every shipped migration.
    """
    path = tmp_path / "runs.sqlite3"
    url = f"sqlite://{path}"
    await _migrate_to(url, "0003_detached_run")
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO runs (id, owner, client_key, benchmark, case_count, client_version,"
            " canceled, created_at, last_activity_at, detached) VALUES (?, ?, 'k', 'gsm8k', 1,"
            " '1.0', 0, ?, ?, 0)",
            (RUN_ID, ALICE, T0.isoformat(), T0.isoformat()),
        )

    await _migrate_to(url, None)

    with sqlite3.connect(path) as conn:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(runs)")]
        stored = conn.execute(
            "SELECT source_credentials FROM runs WHERE id = ?", (RUN_ID,)
        ).fetchone()
    assert "source_credentials" in columns
    assert stored == (None,)


# --- review round of 2026-12-15: the token leaves the row when the Run ends ---
#
# FEATURE: only the start of a Candidate reads the column, and a terminal Candidate never moves
# again. So a Run with no live Candidate cannot use the token again, and its row must not keep
# the token for the retention period. The token stays plain text while it is there (N5).

TOPIC_A = "a" * 64
TOPIC_B = "b" * 64


async def _column(run_id: str) -> str | None:
    return (await Run.get(id=run_id)).source_credentials


@pytest.mark.asyncio
async def test_the_credential_leaves_the_row_when_the_last_candidate_ends(
    registry: Registry,
) -> None:
    run, _ = await registry.store.register(
        ALICE, replace(start_spec("a", "b"), source_credentials=CREDS)
    )
    await registry.store.bind(ALICE, run.id, 0, TOPIC_A)
    await registry.store.bind(ALICE, run.id, 1, TOPIC_B)

    await registry.store.settle(TOPIC_A, CandidateOutcome("succeeded"))
    # The second Candidate is live: a driver that takes the Run over reads the column again.
    assert await _column(run.id) == COMPACT

    await registry.store.settle(TOPIC_B, CandidateOutcome("failed", "boom"))
    assert await _column(run.id) is None


@pytest.mark.asyncio
async def test_the_credential_leaves_the_row_when_a_cancel_ends_the_run(registry: Registry) -> None:
    """No start was sent, so the cancel settles each Candidate and the Run ends at once."""
    run, _ = await registry.store.register(
        ALICE, replace(start_spec("a", "b"), source_credentials=CREDS)
    )

    await registry.store.cancel(ALICE, run.id)

    assert await _column(run.id) is None


@pytest.mark.asyncio
async def test_a_cancel_keeps_the_credential_while_a_candidate_is_live(registry: Registry) -> None:
    """A Candidate whose start was sent is owed a stop and stays live until its outcome."""
    run, _ = await registry.store.register(
        ALICE, replace(start_spec("a"), source_credentials=CREDS)
    )
    await registry.store.bind(ALICE, run.id, 0, TOPIC_A)
    await registry.store.mark_scheduled(TOPIC_A)

    await registry.store.cancel(ALICE, run.id)
    assert await _column(run.id) == COMPACT

    await registry.store.settle(TOPIC_A, CandidateOutcome("stopped"))
    assert await _column(run.id) is None


@pytest.mark.asyncio
async def test_the_sweep_removes_the_credential_of_a_run_that_ended_as_lost(
    registry: Registry,
) -> None:
    """A Candidate that reconcile settles `lost` gets no outcome, so the sweep removes the token.
    A Run with a live Candidate keeps its token."""
    ended, _ = await registry.store.register(
        ALICE, replace(start_spec("a"), source_credentials=CREDS)
    )
    await registry.store.bind(ALICE, ended.id, 0, TOPIC_A)
    await registry.store.mark_scheduled(TOPIC_A)
    registry.clock.advance(seconds=LOST_AFTER.total_seconds() + 1)
    live, _ = await registry.store.register(
        ALICE, replace(start_spec("b", client_key="key-2"), source_credentials=CREDS)
    )

    assert await registry.store.reconcile() == 1

    assert await _column(ended.id) is None
    assert await _column(live.id) == COMPACT
