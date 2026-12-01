from __future__ import annotations

import asyncio
import os
from datetime import timedelta
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from x4_claim_fence import PostgresClaimFence
from x4_journal import FsyncJsonlJournal
from x4_lifecycle import X4Lifecycle
from x4_metrics import collect_capacity_receipt, measure_runs_queries
from x4_models import AcceptanceRequest, AcceptedInput, PrepareRequest
from x4_protocol import ClaimGrant, PreparedKind, VerifiedInput
from x4_repository import X4Repository, close_pool_bounded

X4_ENABLED = os.environ.get("URL4_CLOUD_TEST_PG") == "1" and os.environ.get("URL4_CLOUD_X4") == "1"
pytestmark = [
    pytest.mark.needs_postgres,
    pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags"),
]


@pytest.mark.parametrize("max_size", [5, 20])
@pytest.mark.asyncio
async def test_buffered_readers_release_pool_and_capacity_receipt_is_measured(  # noqa: PLR0915
    x4_db: Any, x4_journal: FsyncJsonlJournal, max_size: int
) -> None:
    backup = await x4_db.backup_full_database()
    restore = await x4_db.restore_full_database(backup)
    assert backup.duration_ms > 0 and restore.duration_ms > 0
    pool = await asyncpg.create_pool(x4_db.dsn, min_size=1, max_size=max_size)
    assert pool is not None
    repo = X4Repository(pool)
    await repo.discover_constraints()
    await repo.configure_quotas(["capacity-principal"])
    prepared = await repo.prepare(
        PrepareRequest("capacity-principal", PreparedKind.DEFINITION, b"capacity-payload")
    )
    baseline = await measure_runs_queries(pool, samples=12)
    wal_before = await pool.fetchrow("SELECT wal_records,wal_fpi,wal_bytes FROM pg_stat_wal")
    assert wal_before is not None
    release = asyncio.Event()
    buffered = [asyncio.Event() for _ in range(100)]

    async def reader(index: int) -> None:
        assert await repo.buffer_generation(prepared.generation_id) == b"capacity-payload"
        buffered[index].set()
        await release.wait()

    tasks = [asyncio.create_task(reader(index)) for index in range(100)]
    try:
        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in buffered)), timeout=10)
        control = await asyncio.wait_for(
            repo.prepare(
                PrepareRequest(
                    "capacity-principal", PreparedKind.QUESTION, f"control-{max_size}".encode()
                )
            ),
            timeout=5,
        )
        assert control.size > 0
        acceptance = await repo.accept(
            AcceptanceRequest(
                f"run_x4_capacity_{max_size}",
                "capacity-owner",
                f"capacity-client-{max_size}",
                "capacity",
                "candidate",
                (AcceptedInput.from_receipt("capacity-router", prepared),),
            )
        )
        authority = await pool.fetchrow("SELECT key_id FROM c14_x4.authority_state")
        assert authority is not None
        fence = PostgresClaimFence(
            repo, x4_journal, {authority["key_id"]: b"capacity-key-material"}
        )
        capability = await fence.capability(acceptance.run_id, 0)
        grant = await fence.begin(capability, uuid4(), "capacity-worker")
        assert isinstance(grant, ClaimGrant)
        verified = await fence.release(grant, "capacity-router", PreparedKind.DEFINITION)
        assert isinstance(verified, VerifiedInput)
        await X4Lifecycle(repo, x4_journal).sweep(acceptance.t_cleanup + timedelta(seconds=1))
        release.set()
        await asyncio.gather(*tasks)
        post = await measure_runs_queries(pool, samples=12)
        receipt = await collect_capacity_receipt(
            pool,
            repo.metrics,
            pool_maxsize=max_size,
            baseline=baseline,
            post=post,
            restore_duration_ms=restore.duration_ms,
            wal_before={name: int(value) for name, value in wal_before.items()},
            workload={
                "buffered_consumers": len(buffered),
                "prepared": 2,
                "accepted": 1,
                "authority_checks": 1,
                "sweeps": 1,
            },
        )
        assert receipt.pool_maxsize == max_size
        assert receipt.restore_duration_ms > 0
        assert receipt.wal_delta["wal_records"] > 0
        assert receipt.wal_delta["wal_bytes"] > 0
        assert receipt.relations["c14_x4.generations"]["total_bytes"] > 0
        expected_relations = {
            f"c14_x4.{row['tablename']}"
            for row in await pool.fetch("SELECT tablename FROM pg_tables WHERE schemaname='c14_x4'")
        }
        assert expected_relations <= set(receipt.relations)
        assert receipt.pool["generation_lock_ms"]["max"] > 0
        assert receipt.workload == {
            "buffered_consumers": 100,
            "prepared": 2,
            "accepted": 1,
            "authority_checks": 1,
            "sweeps": 1,
        }
        assert set(receipt.baseline) == {"get", "summary", "due"}
        assert set(receipt.post) == {"get", "summary", "due"}
    finally:
        release.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await close_pool_bounded(pool)
