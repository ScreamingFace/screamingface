from __future__ import annotations

import asyncio
import os
from dataclasses import replace
from typing import Any
from uuid import UUID

import asyncpg
import pytest
import x4_repository as repository_module
from x4_models import (
    AcceptanceRequest,
    AcceptedInput,
    PrepareRequest,
    QuotaPolicy,
    UnknownCommitOutcome,
)
from x4_protocol import PreparedKind
from x4_repository import (
    ClientKeyConflict,
    RetryClass,
    X4Repository,
    classify_postgres_error,
    close_pool_bounded,
)
from x4_schema import QuotaExceeded

X4_ENABLED = os.environ.get("URL4_CLOUD_TEST_PG") == "1" and os.environ.get("URL4_CLOUD_X4") == "1"
pytestmark = [
    pytest.mark.needs_postgres,
    pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags"),
]


def _acceptance(run_id: str, client_key: str, *inputs: AcceptedInput) -> AcceptanceRequest:
    return AcceptanceRequest(
        run_id=run_id,
        owner="owner-a",
        client_key=client_key,
        benchmark="x4-qualification",
        candidate_name="candidate-a",
        inputs=tuple(inputs),
    )


@pytest.mark.asyncio
async def test_real_migrations_schema_prepare_and_atomic_accept_retry(
    x4_repo: X4Repository,
) -> None:
    repo = x4_repo
    seed = await repo.pool.fetchrow(
        "SELECT r.id, c.name FROM public.runs r JOIN public.run_candidates c ON c.run_id=r.id "
        "WHERE r.client_key='x4-seed'"
    )
    assert dict(seed) == {"id": "run_x4_seed", "name": "seed-candidate"}

    prepared_a = await repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"definition-a")
    )
    assert (
        await repo.prepare(PrepareRequest("principal-a", PreparedKind.DEFINITION, b"definition-a"))
        == prepared_a
    )
    prepared_other = await repo.prepare(
        PrepareRequest("principal-b", PreparedKind.DEFINITION, b"definition-a")
    )
    assert prepared_other.generation_id != prepared_a.generation_id
    assert prepared_other.base_expiry == prepared_a.base_expiry

    second = await repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"definition-b")
    )
    request = _acceptance(
        "run_x4_atomic",
        "client-atomic",
        AcceptedInput.from_receipt("router-a", prepared_a),
        AcceptedInput.from_receipt("router-b", second),
    )
    accepted = await repo.accept(request)
    assert await repo.accept(request) == accepted
    assert accepted.epoch == 0
    assert len(accepted.bindings) == 2
    assert len(accepted.holds) == 2
    assert accepted.t0 < accepted.t_read < accepted.t_cleanup

    counts = await repo.pool.fetchrow(
        "SELECT (SELECT count(*) FROM public.runs WHERE id=$1) AS runs, "
        "(SELECT count(*) FROM public.run_candidates WHERE run_id=$1) AS candidates, "
        "(SELECT count(*) FROM c14_x4.acceptances WHERE run_id=$1) AS acceptances, "
        "(SELECT count(*) FROM c14_x4.bindings WHERE run_id=$1) AS bindings, "
        "(SELECT count(*) FROM c14_x4.holds WHERE run_id=$1) AS holds, "
        "(SELECT count(*) FROM c14_x4.claim_fences WHERE run_id=$1) AS fences",
        accepted.run_id,
    )
    assert tuple(counts.values()) == (1, 1, 1, 2, 2, 1)
    assert repo.transaction_receipts
    assert all(
        r.isolation == "serializable" and r.backend_pid > 0 for r in repo.transaction_receipts
    )


@pytest.mark.asyncio
async def test_run_client_key_reconciles_exact_fingerprint_only(x4_repo: X4Repository) -> None:
    repo = x4_repo
    receipt = await repo.prepare(PrepareRequest("principal-a", PreparedKind.QUESTION, b"question"))
    request = _acceptance(
        "run_x4_idempotent",
        "same-client-key",
        AcceptedInput.from_receipt("question-router", receipt),
    )
    original = await repo.accept(request)
    assert await repo.reconcile_acceptance(request) == original
    with pytest.raises(ClientKeyConflict):
        await repo.accept(replace(request, benchmark="different"))

    assert repo.runs_owner_client_constraint
    fault = repo.fake_pg_error("23505", repo.runs_owner_client_constraint)
    assert classify_postgres_error(fault, repo.runs_owner_client_constraint) is RetryClass.RUNS_RACE


@pytest.mark.asyncio
async def test_error_classification_is_cycle_safe_and_constraint_specific(
    x4_repo: X4Repository,
) -> None:
    repo = x4_repo
    for sqlstate in ("40001", "40P01"):
        fault = repo.fake_pg_error(sqlstate, None)
        fault.__cause__ = fault
        assert classify_postgres_error(fault, repo.runs_owner_client_constraint).retryable

    for constraint in (
        "x4_logical_key_uq",
        "x4_principal_guard_uq",
        "x4_claim_grant_uq",
    ):
        assert (
            classify_postgres_error(
                repo.fake_pg_error("23505", constraint), repo.runs_owner_client_constraint
            )
            is RetryClass.NAMED_RACE
        )
    assert (
        classify_postgres_error(
            repo.fake_pg_error("23505", "unrelated_unique"), repo.runs_owner_client_constraint
        )
        is RetryClass.DEFECT
    )


@pytest.mark.asyncio
async def test_whole_transaction_retries_and_unrelated_integrity_is_a_defect(
    x4_repo: X4Repository,
) -> None:
    repo = x4_repo
    for sqlstate in ("40001", "40P01"):
        attempts = 0

        async def transient(conn: asyncpg.Connection, receipt: object) -> int:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise repo.fake_pg_error(sqlstate, None)
            value = await conn.fetchval("SELECT 7")
            assert isinstance(value, int)
            return value

        assert await repo.run_serializable(f"fault-{sqlstate}", transient) == 7
        assert attempts == 2

    unrelated_attempts = 0

    async def unrelated(conn: asyncpg.Connection, receipt: object) -> None:
        nonlocal unrelated_attempts
        unrelated_attempts += 1
        state = await conn.fetchrow("SELECT incarnation,key_id FROM c14_x4.authority_state")
        assert state is not None
        await conn.execute(
            "INSERT INTO c14_x4.authority_state(singleton,incarnation,key_id) VALUES(true,$1,$2)",
            state["incarnation"],
            state["key_id"],
        )

    with pytest.raises(asyncpg.UniqueViolationError) as caught:
        await repo.run_serializable("unrelated-23505", unrelated)
    assert getattr(caught.value, "constraint_name", None) == "authority_state_pkey"
    assert unrelated_attempts == 1


@pytest.mark.asyncio
async def test_run_winner_and_unknown_ack_reconcile_by_exact_fingerprint(  # noqa: PLR0915
    x4_repo: X4Repository,
) -> None:
    repo = x4_repo
    prepared = await repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"run-race")
    )
    original = _acceptance(
        "run_x4_race_a", "client-race", AcceptedInput.from_receipt("router", prepared)
    )
    contender = replace(original, run_id="run_x4_race_b")
    first, second = await asyncio.gather(repo.accept(original), repo.accept(contender))
    assert first == second
    assert first.run_id in {original.run_id, contender.run_id}
    assert await repo.reconcile_unknown_acceptance(contender) == first
    missing = replace(original, run_id="run_x4_unknown_missing", client_key="missing")
    with pytest.raises(UnknownCommitOutcome):
        await repo.reconcile_unknown_acceptance(missing)
    assert (
        await repo.pool.fetchval("SELECT count(*) FROM public.runs WHERE client_key='missing'") == 0
    )
    unknown = replace(original, run_id="run_x4_unknown_ack", client_key="unknown-ack")

    def lose_commit_ack(operation: str, result: object) -> None:
        if operation == "accept":
            raise UnknownCommitOutcome("injected post-commit acknowledgement loss")

    repo.commit_ack_hook = lose_commit_ack
    with pytest.raises(UnknownCommitOutcome):
        await repo.accept(unknown)
    repo.commit_ack_hook = None
    losing_caller = replace(unknown, run_id="run_x4_unknown_ack_loser")
    reconciled = await repo.reconcile_unknown_acceptance(losing_caller)
    assert reconciled.run_id == unknown.run_id
    canceled = replace(original, run_id="run_x4_cancel_ack", client_key="cancel-ack")

    def cancel_commit_ack(operation: str, result: object) -> None:
        if operation == "accept":
            raise asyncio.CancelledError

    repo.commit_ack_hook = cancel_commit_ack
    with pytest.raises(asyncio.CancelledError):
        await repo.accept(canceled)
    repo.commit_ack_hook = None
    assert (await repo.reconcile_unknown_acceptance(canceled)).run_id == canceled.run_id


@pytest.mark.asyncio
async def test_real_serialization_and_deadlock_failures_retry_fresh(  # noqa: PLR0915
    x4_repo: X4Repository,
) -> None:
    repo = x4_repo
    rendezvous = asyncio.Event()
    first_attempts = 0

    async def serialization(conn: asyncpg.Connection, receipt: object) -> None:
        nonlocal first_attempts
        await conn.fetchval("SELECT recovered_seq FROM c14_x4.authority_state")
        if getattr(receipt, "attempt") == 1:
            first_attempts += 1
            if first_attempts == 2:
                rendezvous.set()
            await rendezvous.wait()
        await conn.execute("UPDATE c14_x4.authority_state SET recovered_seq=recovered_seq+1")

    await asyncio.gather(
        repo.run_serializable("real-40001-a", serialization),
        repo.run_serializable("real-40001-b", serialization),
    )
    assert repo.metrics.retries["40001"] >= 1

    deadlock_rendezvous = asyncio.Event()
    deadlock_firsts = 0

    async def lock_pair(conn: asyncpg.Connection, receipt: object, first: str, second: str) -> None:
        nonlocal deadlock_firsts
        await conn.fetchval(
            "SELECT id FROM c14_x4.principal_guards WHERE principal_key=$1 FOR UPDATE", first
        )
        if getattr(receipt, "attempt") == 1:
            deadlock_firsts += 1
            if deadlock_firsts == 2:
                deadlock_rendezvous.set()
            await deadlock_rendezvous.wait()
        await conn.fetchval(
            "SELECT id FROM c14_x4.principal_guards WHERE principal_key=$1 FOR UPDATE", second
        )

    await asyncio.gather(
        repo.run_serializable(
            "real-40p01-a",
            lambda conn, receipt: lock_pair(conn, receipt, "principal-a", "principal-b"),
        ),
        repo.run_serializable(
            "real-40p01-b",
            lambda conn, receipt: lock_pair(conn, receipt, "principal-b", "principal-a"),
        ),
    )
    assert repo.metrics.retries["40P01"] >= 1


@pytest.mark.asyncio
async def test_lost_prepare_and_accept_ack_resume_after_direct_pool_reopen(
    x4_repo: X4Repository,
    x4_db: Any,
) -> None:
    original = x4_repo
    prepare = PrepareRequest("principal-a", PreparedKind.DEFINITION, b"restart")
    prepared = await original.prepare(prepare)
    request = _acceptance(
        "run_x4_restart", "restart-client", AcceptedInput.from_receipt("router", prepared)
    )
    accepted = await original.accept(request)
    pool = await asyncpg.create_pool(x4_db.dsn, min_size=1, max_size=5)
    assert pool is not None
    reopened = X4Repository(pool)
    try:
        await reopened.discover_constraints()
        assert await reopened.prepare(prepare) == prepared
        assert await reopened.accept(request) == accepted
    finally:
        await close_pool_bounded(pool)


def test_positive_quota_policy_has_all_shards_and_exact_hard_totals() -> None:
    policy = QuotaPolicy(objects=32, bytes=32 * 65_536)
    caps = policy.shard_caps()
    assert len(caps) == 16
    assert all(cap.objects > 0 for cap in caps)
    assert sum(cap.objects for cap in caps) == policy.objects
    assert sum(cap.bytes for cap in caps) == policy.bytes


def test_missing_constraint_metadata_is_never_a_runs_race() -> None:
    missing = X4Repository.fake_pg_error("23505", None)
    wrapper = RuntimeError("wrapped")
    wrapper.__cause__ = missing
    missing.__context__ = wrapper
    assert classify_postgres_error(missing, None) is RetryClass.DEFECT
    assert classify_postgres_error(wrapper, None) is RetryClass.DEFECT


@pytest.mark.asyncio
async def test_two_principals_same_global_shard_get_conservative_refusal(
    x4_repo: X4Repository, monkeypatch: pytest.MonkeyPatch
) -> None:
    shard = 7
    ids = iter([UUID(int=16_000 + shard), UUID(int=32_000 + shard)])
    monkeypatch.setattr(repository_module, "uuid4", lambda: next(ids))

    async def one_per_shard(conn: asyncpg.Connection, receipt: object) -> None:
        await conn.execute("UPDATE c14_x4.quota_shards SET cap_objects=1,cap_bytes=65536")

    await x4_repo.run_serializable("one-object-per-shard", one_per_shard)
    first = await x4_repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"global-shard-first")
    )
    assert first.shard == shard
    with pytest.raises(QuotaExceeded, match=rf"global:\*:{shard}"):
        await x4_repo.prepare(
            PrepareRequest("principal-b", PreparedKind.DEFINITION, b"global-shard-second")
        )
    rows = await x4_repo.pool.fetch(
        "SELECT scope,subject,staged_objects+committed_objects+held_objects+expired_objects used "
        "FROM c14_x4.quota_shards WHERE shard=$1 AND "
        "((scope='global' AND subject='*') OR scope='principal') ORDER BY scope,subject",
        shard,
    )
    usage = {(row["scope"], row["subject"]): row["used"] for row in rows}
    assert usage[("global", "*")] == 1
    assert usage[("principal", "principal-a")] == 1
    assert usage[("principal", "principal-b")] == 0
    assert (
        sum(
            row["used"]
            for row in await x4_repo.pool.fetch(
                "SELECT staged_objects+committed_objects+held_objects+expired_objects used "
                "FROM c14_x4.quota_shards WHERE scope='global'"
            )
        )
        == 1
    )
