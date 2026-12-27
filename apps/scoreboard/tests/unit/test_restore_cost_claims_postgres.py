"""A locked corrected cost wins over a waiting operator restoration (OME-1442)."""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import asyncpg
import pytest
from tortoise import BaseDBAsyncClient, Tortoise

from scoreboard.restore_cost_claims import RestorationRefused, restore_cost_claims
from scoreboard.scores.models import Score
from scoreboard.scores.store import ScoreStore
from tests.unit.scores.test_old_sdk_cost import submission

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not os.getenv("SCOREBOARD_TEST_DATABASE_URL"), reason="requires PostgreSQL"),
]


async def _wait_until_blocked(connection: BaseDBAsyncClient, holder_pid: int) -> None:
    # Observe PostgreSQL's wait graph instead of assuming an arbitrary sleep means locked.
    async with asyncio.timeout(5):
        while not await connection.execute_query_dict(
            "SELECT pid FROM pg_stat_activity WHERE $1 = ANY(pg_blocking_pids(pid))", [holder_pid]
        ):
            await asyncio.sleep(0.01)


@asynccontextmanager
async def _lock_score(database_url: str, score_id: UUID) -> AsyncIterator[asyncpg.Connection]:
    schema = parse_qs(urlsplit(database_url).query)["schema"][0]
    connection = await asyncpg.connect(os.environ["SCOREBOARD_TEST_DATABASE_URL"])
    try:
        await connection.execute('SET search_path TO "' + schema.replace('"', '""') + '"')
        async with connection.transaction():
            await connection.fetchrow("SELECT id FROM scores WHERE id=$1 FOR UPDATE", score_id)
            yield connection
    finally:
        await connection.close()


async def test_restore_rechecks_claim_after_waiting_for_row_lock(
    tortoise_db: None,
    tortoise_database_url: str,
) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    score, _ = await store.submit(submission())
    task = None
    try:
        async with _lock_score(tortoise_database_url, score.id) as writer:
            task = asyncio.create_task(
                restore_cost_claims("demo", [score.id], expected=1, confirmed=True)
            )
            await _wait_until_blocked(Tortoise.get_connection("default"), writer.get_server_pid())
            await writer.execute(
                "UPDATE scores SET run_cost_status='complete', run_cost_usd=7, "
                "claimed_run_cost_usd=NULL, claimed_cache_saved_cost_usd=NULL, "
                "claimed_cache_saved_cost_archive_usd=NULL WHERE id=$1",
                score.id,
            )
        with pytest.raises(RestorationRefused):
            await task
        row = await Score.get(id=score.id)
        assert row.run_cost_usd == Decimal("7")
        assert row.claimed_run_cost_usd is None
    finally:
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
