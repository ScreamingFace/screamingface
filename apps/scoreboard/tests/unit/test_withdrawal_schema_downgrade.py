"""Run real Tortoise reverse operations on SQLite or the isolated PostgreSQL fixture."""

import asyncio
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from tortoise import Tortoise
from tortoise.context import TortoiseContext

from scoreboard.db import build_tortoise_config
from scoreboard.scores.models import Benchmark, Score

BEFORE = "0029_benchmark_overview"
OWNER = "0030_owner_submission_management"


def _migrate(url: str, target: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "tortoise",
            "-c",
            "scoreboard.db.TORTOISE_CONFIG",
            "migrate",
            "models",
            target,
        ],
        env={**os.environ, "SCOREBOARD_DATABASE_URL": url},
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=180,
    )


async def _seed(url: str, withdrawn: bool) -> UUID:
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
            withdrawn_at=datetime.now(UTC) if withdrawn else None,
        )
        return row.id


async def _withdrawn(url: str, score_id: UUID) -> datetime | None:
    async with TortoiseContext() as ctx:
        await ctx.init(config=build_tortoise_config(url))
        return (await Score.get(id=score_id)).withdrawn_at


async def _columns_and_record(url: str) -> tuple[set[str], bool]:
    async with TortoiseContext() as ctx:
        await ctx.init(config=build_tortoise_config(url))
        db = Tortoise.get_connection("default")
        columns = await db.execute_query_dict(
            "SELECT name FROM pragma_table_info('scores')"
            if url.startswith("sqlite")
            else "SELECT column_name AS name FROM information_schema.columns "
            "WHERE table_schema=current_schema() AND table_name='scores'"
        )
        applied = await db.execute_query_dict(
            "SELECT name FROM tortoise_migrations WHERE name='0030_owner_submission_management'"
        )
        return {r["name"] for r in columns}, bool(applied)


@pytest.mark.parametrize("kind", ["empty", "active", "withdrawn"])
def test_schema_downgrade_respects_retained_scores(
    tmp_path: Path, tortoise_database_url: str, kind: str
) -> None:
    url = (
        tortoise_database_url
        if tortoise_database_url.startswith("postgres")
        else f"sqlite://{tmp_path / 'downgrade.sqlite3'}"
    )
    first = _migrate(url, OWNER)
    assert first.returncode == 0, first.stderr
    score_id = None if kind == "empty" else asyncio.run(_seed(url, kind == "withdrawn"))
    original = asyncio.run(_withdrawn(url, score_id)) if score_id is not None else None
    reversal = _migrate(url, BEFORE)
    columns, applied = asyncio.run(_columns_and_record(url))
    if kind == "withdrawn":
        # The refusal's exception type is checked in process, in test_migration_0030_reverse.py.
        assert reversal.returncode != 0
        assert {"withdrawn_at", "variant_note"} <= columns and applied
    else:
        assert reversal.returncode == 0, reversal.stderr
        assert not applied
        # SQLite keeps the nullable columns: dropping one rebuilds `scores` and cascades deletes.
        if url.startswith("sqlite"):
            assert {"withdrawn_at", "variant_note"} <= columns
        else:
            assert {"withdrawn_at", "variant_note"}.isdisjoint(columns)
    upgrade = _migrate(url, OWNER)
    assert upgrade.returncode == 0, upgrade.stderr
    if score_id is not None:
        assert asyncio.run(_withdrawn(url, score_id)) == original
