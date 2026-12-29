"""A locked corrected cost wins over a waiting operator restoration (OME-1442)."""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import copy_context
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import asyncpg
import pytest
from tortoise import BaseDBAsyncClient, Tortoise
from tortoise.transactions import in_transaction

from scoreboard.db import DEFAULT_CONNECTION
from scoreboard.export_private_submissions import collect_submissions
from scoreboard.purge_private_benchmark import PurgeRefused, export_sha256, purge_private_benchmark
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


async def test_purge_rejects_stale_export_after_waiting_for_restore(tortoise_db: None) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo", visibility="private")
    score, _ = await store.submit(submission(), identity_verified=True)
    digest = export_sha256(await collect_submissions("demo"))

    # WHY: hold the restore open until PostgreSQL shows the purge waiting. Give the purge
    # its own transaction by copying the task context before opening the restore transaction.
    outside_restore = copy_context()
    observer = Tortoise.get_connection(DEFAULT_CONNECTION)
    purge = None
    try:
        async with in_transaction(DEFAULT_CONNECTION) as writer:
            await restore_cost_claims("demo", [score.id], expected=1, confirmed=True)
            [holder] = await writer.execute_query_dict("SELECT pg_backend_pid() AS pid")
            purge = asyncio.create_task(
                purge_private_benchmark("demo", digest, confirmed=True), context=outside_restore
            )
            await _wait_until_blocked(observer, holder["pid"])

        with pytest.raises(PurgeRefused):
            await purge
        assert export_sha256(await collect_submissions("demo")) != digest
        row = await Score.get(id=score.id)
        assert row.run_cost_status == "complete"
        assert row.run_cost_usd == Decimal("0")
        assert row.cache_saved_cost_usd == Decimal("2")
        assert row.cache_saved_cost_archive_usd == Decimal("3")
    finally:
        if purge is not None and not purge.done():
            purge.cancel()
            await asyncio.gather(purge, return_exceptions=True)


async def _regrade_during_cost_change(store: ScoreStore, source: Score, change: str) -> Score:
    replay = submission("0.1.2").model_copy(update={"benchmark_revision": "new"})

    # WHY: the route already fetched source. Force the regrade to wait while another
    # transaction changes the source snapshot, including whether it has a claim at all.
    outside_writer = copy_context()
    observer = Tortoise.get_connection(DEFAULT_CONNECTION)
    async with asyncio.TaskGroup() as tasks:
        async with in_transaction(DEFAULT_CONNECTION) as writer:
            if change == "restore":
                await restore_cost_claims("demo", [source.id], expected=1, confirmed=True)
            elif change == "correction":
                await store.submit(
                    submission("0.1.2").model_copy(
                        update={"benchmark_revision": "old", "run_cost_usd": Decimal("15")}
                    )
                )
            else:
                await store.submit(submission().model_copy(update={"benchmark_revision": "old"}))
            [holder] = await writer.execute_query_dict("SELECT pg_backend_pid() AS pid")
            regrade = tasks.create_task(
                store.regrade(source, replay, regraded_by="operator@example.test"),
                context=outside_writer,
            )
            await _wait_until_blocked(observer, holder["pid"])

    result = regrade.result()
    assert result is not None
    return await Score.get(id=result.id)


@pytest.mark.parametrize("change", ["correction", "restore", "new_claim"])
async def test_regrade_copies_source_cost_after_waiting_for_benchmark_lock(
    tortoise_db: None, change: str
) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo", revision="new")
    initial = submission().model_copy(update={"benchmark_revision": "old"})
    if change == "new_claim":
        initial = initial.model_copy(
            update={
                "run_cost_status": None,
                "run_cost_usd": None,
                "cache_saved_cost_usd": None,
                "cache_saved_cost_archive_usd": None,
            }
        )
    original, _ = await store.submit(initial)
    source = await Score.get(id=original.id)
    row = await _regrade_during_cost_change(store, source, change)
    current = await Score.get(id=source.id)
    assert row.run_cost_status == current.run_cost_status
    assert row.run_cost_usd == current.run_cost_usd
    assert row.cache_saved_cost_usd == current.cache_saved_cost_usd
    assert row.cache_saved_cost_archive_usd == current.cache_saved_cost_archive_usd
    assert row.claimed_run_cost_usd == current.claimed_run_cost_usd
    assert row.claimed_cache_saved_cost_usd == current.claimed_cache_saved_cost_usd
    assert row.claimed_cache_saved_cost_archive_usd == current.claimed_cache_saved_cost_archive_usd
    assert row.enriched_at == current.enriched_at
    if change == "new_claim":
        preview = await restore_cost_claims("demo", [row.id], expected=1)
        assert preview.rows[0]["run_cost_usd"] == "0.000000"
    else:
        assert row.run_cost_usd == (Decimal("15") if change == "correction" else Decimal("0"))
        with pytest.raises(RestorationRefused):
            await restore_cost_claims("demo", [row.id], expected=1)


async def test_regrade_reports_missing_source_when_cost_snapshot_is_gone(tortoise_db: None) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo", revision="new")
    original, _ = await store.submit(submission().model_copy(update={"benchmark_revision": "old"}))
    source = await Score.get(id=original.id)
    await Score.filter(id=source.id).delete()
    replay = submission().model_copy(update={"benchmark_revision": "new"})

    result = await store.regrade(source, replay, regraded_by="operator@example.test")

    assert result is None
    assert not await Score.filter(benchmark_id="demo").exists()


async def test_restore_preview_waits_for_benchmark_before_locking_scores(tortoise_db: None) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    score, _ = await store.submit(submission())
    before = await Score.filter(id=score.id).values()
    outside_writer = copy_context()
    observer = Tortoise.get_connection(DEFAULT_CONNECTION)
    async with asyncio.TaskGroup() as tasks:
        async with in_transaction(DEFAULT_CONNECTION) as writer:
            # WHY: delete_scores takes this lock before visiting scores in submission order.
            await store.visibility_query("demo", connection=writer, lock=True).first()
            [holder] = await writer.execute_query_dict("SELECT pg_backend_pid() AS pid")
            preview = tasks.create_task(
                restore_cost_claims("demo", [score.id], expected=1), context=outside_writer
            )
            await _wait_until_blocked(observer, holder["pid"])
            await Score.filter(id=score.id).using_db(writer).select_for_update(nowait=True).first()

    assert not preview.result().restored
    assert await Score.filter(id=score.id).values() == before
