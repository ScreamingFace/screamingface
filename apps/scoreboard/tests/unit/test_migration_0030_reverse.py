"""Reversing migration 0030 loses nothing the operator has not agreed to lose.

FEATURE: OME-1728 — owner withdrawal. Spec: docs/spec/2026-12-14-owner-submission-management.md.
STORY: as an operator rolling back below 0030, my scores' retry keys, edit history and
reproductions survive, and stored variant notes go only if I say so.

INVARIANT: on SQLite the reverse keeps the nullable columns. Dropping one rebuilds `scores`, and
dropping the old table cascades deletes to every child table.
WHY in process, not `python -m tortoise`: the refusal is checked by its exception type.
"""

from __future__ import annotations

import asyncio
import importlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from tortoise import Tortoise
from tortoise.context import TortoiseContext
from tortoise.migrations.api import migrate

from scoreboard.db import build_tortoise_config
from scoreboard.scores.models import (
    Benchmark,
    IdempotencyKey,
    Score,
    ScoreMetadataEvent,
    ScoreReproduction,
)

OWNER = "models.0030_owner_submission_management"
BEFORE = "models.0029_benchmark_overview"
MIGRATION = importlib.import_module("scoreboard.scores.migrations.0030_owner_submission_management")
CHILD_TABLES = ("idempotency_keys", "score_metadata_events", "score_reproductions")


@pytest.fixture
def url(tmp_path: Path, tortoise_database_url: str) -> str:
    if tortoise_database_url.startswith("postgres"):
        return tortoise_database_url
    return f"sqlite://{tmp_path / 'reverse.sqlite3'}"


async def _migrate(url: str, target: str) -> None:
    async with TortoiseContext() as ctx:
        await ctx.init(config=build_tortoise_config(url))
        await migrate(config=build_tortoise_config(url), app_labels=["models"], target=target)


async def _seed(url: str, *, note: str | None = None, withdrawn: bool = False) -> UUID:
    async with TortoiseContext() as ctx:
        await ctx.init(config=build_tortoise_config(url))
        await Benchmark.create(id="board", display_name="Board")
        row = await Score.create(
            benchmark_id="board",
            spec_id="run",
            url4_expression="recipe",
            score=1.0,
            total_questions=1,
            ran_with_providers=[],
            variant_note=note,
            withdrawn_at=datetime.now(UTC) if withdrawn else None,
        )
        await IdempotencyKey.create(
            key="k", score=row, expires_at=datetime.now(UTC) + timedelta(days=1)
        )
        await ScoreMetadataEvent.create(
            score=row, edited_by="alice", source="patch", new_variant_note=note
        )
        await ScoreReproduction.create(score=row, reproduced_by="carol", run_id="run-1")
        return row.id


async def _child_counts(url: str) -> dict[str, int]:
    async with TortoiseContext() as ctx:
        await ctx.init(config=build_tortoise_config(url))
        db = Tortoise.get_connection("default")
        return {
            table: (await db.execute_query_dict(f'SELECT COUNT(*) AS n FROM "{table}"'))[0]["n"]
            for table in CHILD_TABLES
        }


async def _note(url: str, score_id: UUID) -> str | None:
    async with TortoiseContext() as ctx:
        await ctx.init(config=build_tortoise_config(url))
        return (await Score.get(id=score_id)).variant_note


def test_the_reverse_keeps_every_child_row(url: str) -> None:
    asyncio.run(_migrate(url, OWNER))
    asyncio.run(_seed(url))

    asyncio.run(_migrate(url, BEFORE))

    assert asyncio.run(_child_counts(url)) == dict.fromkeys(CHILD_TABLES, 1)
    asyncio.run(_migrate(url, OWNER))
    assert asyncio.run(_child_counts(url)) == dict.fromkeys(CHILD_TABLES, 1)


@pytest.mark.parametrize("kind", ["note", "withdrawn"])
def test_the_reverse_is_refused_while_owner_data_exists(url: str, kind: str) -> None:
    asyncio.run(_migrate(url, OWNER))
    score_id = asyncio.run(_seed(url, note="Vote", withdrawn=kind == "withdrawn"))

    with pytest.raises(MIGRATION.MigrationRefused):
        asyncio.run(_migrate(url, BEFORE))

    assert asyncio.run(_note(url, score_id)) == "Vote"


def test_the_override_drops_the_notes(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    asyncio.run(_migrate(url, OWNER))
    score_id = asyncio.run(_seed(url, note="Vote"))
    monkeypatch.setenv(MIGRATION.NOTES_OVERRIDE, "1")

    asyncio.run(_migrate(url, BEFORE))
    asyncio.run(_migrate(url, OWNER))

    assert asyncio.run(_note(url, score_id)) is None
    assert asyncio.run(_child_counts(url)) == dict.fromkeys(CHILD_TABLES, 1)


def test_the_override_never_covers_a_withdrawal(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    asyncio.run(_migrate(url, OWNER))
    asyncio.run(_seed(url, withdrawn=True))
    monkeypatch.setenv(MIGRATION.NOTES_OVERRIDE, "1")

    with pytest.raises(MIGRATION.MigrationRefused):
        asyncio.run(_migrate(url, BEFORE))


def test_the_preflight_and_the_migration_read_one_override() -> None:
    from scoreboard import check_rollback_safety

    assert check_rollback_safety.NOTES_OVERRIDE == MIGRATION.NOTES_OVERRIDE


@pytest.mark.asyncio
async def test_the_override_clears_a_preflight_refused_only_by_notes(
    tortoise_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scoreboard.scores.store import ScoreStore
    from tests.unit.test_check_rollback_safety import (
        _register,
        _run_against_the_test_database,
        _submission,
    )

    store = ScoreStore()
    await _register(store, "board", "public")
    stored = await store.submit(_submission("board", "spec"), identity_verified=True)
    await Score.filter(id=stored.score.id).update(variant_note="Vote")
    _, refused = await _run_against_the_test_database(monkeypatch)
    monkeypatch.setenv(MIGRATION.NOTES_OVERRIDE, "1")

    _, allowed = await _run_against_the_test_database(monkeypatch)

    assert (refused, allowed) == (1, 0)


async def _record_a_cleared_note(url: str) -> None:
    """The owner set a note, then cleared it: only the edit history still holds the text."""
    async with TortoiseContext() as ctx:
        await ctx.init(config=build_tortoise_config(url))
        await ScoreMetadataEvent.all().update(old_variant_note="Vote", new_variant_note=None)


def test_the_reverse_is_refused_while_only_the_note_history_exists(url: str) -> None:
    asyncio.run(_migrate(url, OWNER))
    asyncio.run(_seed(url))
    asyncio.run(_record_a_cleared_note(url))

    with pytest.raises(MIGRATION.MigrationRefused):
        asyncio.run(_migrate(url, BEFORE))


def test_the_override_drops_the_note_history(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    asyncio.run(_migrate(url, OWNER))
    asyncio.run(_seed(url))
    asyncio.run(_record_a_cleared_note(url))
    monkeypatch.setenv(MIGRATION.NOTES_OVERRIDE, "1")

    asyncio.run(_migrate(url, BEFORE))

    assert asyncio.run(_child_counts(url)) == dict.fromkeys(CHILD_TABLES, 1)


async def _has_released_hash_index(url: str) -> bool:
    async with TortoiseContext() as ctx:
        await ctx.init(config=build_tortoise_config(url))
        db = Tortoise.get_connection("default")
        if url.startswith("postgres"):
            query = "SELECT 1 FROM pg_indexes WHERE tablename = 'scores' AND indexname = $1"
        else:
            query = "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ?"
        return bool(await db.execute_query_dict(query, [MIGRATION.RELEASED_HASH_INDEX]))


def test_the_migrated_schema_indexes_the_released_hash(url: str) -> None:
    """The withdrawn-identity lookup runs on every verified insert; `AddField` adds no index."""
    asyncio.run(_migrate(url, OWNER))

    assert asyncio.run(_has_released_hash_index(url))
