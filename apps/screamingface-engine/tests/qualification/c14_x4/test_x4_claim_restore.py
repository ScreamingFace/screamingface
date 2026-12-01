from __future__ import annotations

import json
import os
from typing import Any
from uuid import UUID, uuid4

import pytest
from x4_faults import (
    FreshEpochAuthority,
    HighWaterOnlyAuthority,
    OracleFailure,
    RetiredKeyMintAuthority,
    UnverifiedRetiredKeyAuthority,
    assert_advanced_fence,
    assert_reopened,
    assert_retired_claims,
)
from x4_lifecycle import X4Lifecycle
from x4_models import (
    AcceptanceRequest,
    AcceptedInput,
    PrepareRequest,
    RecoveryPolicy,
    TransactionReceipt,
)
from x4_protocol import ClaimGrant, ClaimRefusal, PreparedKind, RefusalClass, VerifiedInput
from x4_repository import X4Repository

X4_ENABLED = os.environ.get("URL4_CLOUD_TEST_PG") == "1" and os.environ.get("URL4_CLOUD_X4") == "1"


@pytest.mark.parametrize(
    "mutant_type",
    [
        FreshEpochAuthority,
        UnverifiedRetiredKeyAuthority,
        HighWaterOnlyAuthority,
        RetiredKeyMintAuthority,
    ],
)
@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_named_restore_controls_are_observed(
    x4_case: Any, x4_db: Any, mutant_type: type[Any]
) -> None:
    with pytest.raises(OracleFailure, match="case 9"):
        await _case_9(x4_case, x4_db, mutant_type=mutant_type)


async def _case_9(
    case: Any, database: Any, terminal: bool = False, mutant_type: type[Any] | None = None
) -> None:
    grants, claims, backup, maximum = await _case_9_history(case, database, terminal)
    restore = await database.restore_full_database(backup)
    repo = X4Repository(database.pool)
    fence = type(case.fence)(repo, case.journal, case.fence.keys)
    old_key = case.capability.key_id
    if mutant_type is UnverifiedRetiredKeyAuthority:
        fence.keys.pop(old_key)
    policy = RecoveryPolicy() if mutant_type is None else mutant_type.policy
    restored = await fence.reconcile_full_database_restore(restore, policy)
    if mutant_type is HighWaterOnlyAuthority:
        await HighWaterOnlyAuthority.forget_current(database.pool, grants[0].epoch)
    refusal = ClaimRefusal(RefusalClass.TERMINAL if terminal else RefusalClass.SUPERSEDED)
    await assert_retired_claims(fence, case.capability, claims, grants, refusal)
    cap = await fence.capability(case.acceptance.run_id, 0)
    if cap.key_id == old_key or cap.incarnation == case.capability.incarnation:
        raise OracleFailure("case 9 restore did not rotate signing authority")
    await assert_advanced_fence(database.pool, maximum, cap.key_id)
    await assert_reopened(case, fence, cap, restored.current_epoch, grants[1], refusal, terminal)


async def _case_9_history(case: Any, database: Any, terminal: bool) -> tuple[Any, Any, Any, int]:
    claims = [(uuid4(), worker) for worker in ("worker-1", "worker-2", "pending-worker")]
    claim_1, claim_2, pending = (claim for claim, _ in claims)
    case.journal.lose_next_ack()
    with pytest.raises(case.journal.lost_ack_error):
        await case.fence.begin(case.capability, claim_1, "worker-1")
    grant_1 = await case.fence.begin(case.capability, claim_1, "worker-1")
    backup = await database.backup_full_database()
    grant_2 = await case.fence.begin(case.capability, claim_2, "worker-2")
    assert isinstance(grant_1, ClaimGrant) and isinstance(grant_2, ClaimGrant)
    case.journal.lose_next_ack()
    with pytest.raises(case.journal.lost_ack_error):
        await case.fence.begin(case.capability, pending, "pending-worker")
    maximum = max(e.data["epoch"] for e in case.journal.events() if e.kind == "grant")
    assert maximum == grant_2.epoch + 1
    if terminal:
        await case.fence.terminal(case.acceptance.run_id, 0, "terminal-before-restore")
    return (grant_1, grant_2), [*claims, (uuid4(), "stale-redelivery")], backup, maximum


@pytest.mark.parametrize("terminal", [False, True])
@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_recovery_control_replays_grants_and_mints_fresh_epoch(
    x4_case: Any, x4_db: Any, terminal: bool
) -> None:
    await _case_9(x4_case, x4_db, terminal=terminal)


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_terminal_and_revoke_survive_local_snapshot_restore(x4_case: Any) -> None:
    case = x4_case
    grant = await case.fence.begin(case.capability, uuid4(), "worker")
    assert isinstance(grant, ClaimGrant)
    await case.fence.terminal(case.acceptance.run_id, 0, "terminal-before-restore")

    async def rewind_terminal(conn: Any, receipt: TransactionReceipt) -> None:
        await conn.execute(
            "UPDATE c14_x4.claim_fences SET terminal_reason=NULL,terminal_at=NULL,"
            "current_claim_id=NULL,current_worker=NULL"
        )

    await case.repo.run_serializable("rewind-terminal-control", rewind_terminal)
    await case.fence.reconcile_journal_recovery()

    fresh = await case.fence.capability(case.acceptance.run_id, 0)
    assert await case.fence.begin(fresh, uuid4(), "worker-new") == ClaimRefusal(
        RefusalClass.TERMINAL
    )
    assert await case.fence.release(grant, "router-a", PreparedKind.DEFINITION) == ClaimRefusal(
        RefusalClass.TERMINAL
    )


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_restore_replays_revocation_tombstone_and_quota(x4_case: Any, x4_db: Any) -> None:
    case = x4_case
    purged = await case.repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"restore-tombstone")
    )
    backup = await x4_db.backup_full_database()
    lifecycle = X4Lifecycle(case.repo, case.journal)
    revoked_id = case.acceptance.bindings[0].generation_id
    await lifecycle.revoke(revoked_id)
    await lifecycle.expire_generation(purged.generation_id)
    await lifecycle.purge(purged.generation_id)
    restore = await x4_db.restore_full_database(backup)
    repository = X4Repository(x4_db.pool)
    await repository.discover_constraints()
    fence = type(case.fence)(repository, case.journal, case.fence.keys)
    await fence.reconcile_full_database_restore(restore)
    restored = await x4_db.pool.fetchrow(
        "SELECT (SELECT revoked_at IS NOT NULL FROM c14_x4.generations WHERE id=$1) revoked,"
        "(SELECT state FROM c14_x4.generations WHERE id=$2) state,"
        "(SELECT payload FROM c14_x4.generations WHERE id=$2) payload",
        UUID(revoked_id),
        UUID(purged.generation_id),
    )
    assert tuple(restored.values()) == (True, "tombstoned", None)
    totals = await x4_db.pool.fetch(
        "SELECT scope,sum(expired_objects) objects,sum(expired_bytes) bytes "
        "FROM c14_x4.quota_shards WHERE (scope='global' AND subject='*') OR "
        "(scope='principal' AND subject='principal-a') GROUP BY scope ORDER BY scope"
    )
    assert [(row["scope"], row["objects"], row["bytes"]) for row in totals] == [
        ("global", 0, 0),
        ("principal", 0, 0),
    ]


@pytest.mark.parametrize(
    "damage",
    ["missing", "empty", "truncated", "malformed", "inconsistent", "retired-key", "pending"],
)
@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_recovery_evidence_failures_leave_authority_closed(  # noqa: C901, PLR0912, PLR0915
    x4_case: Any, damage: str
) -> None:
    case = x4_case
    grant = await case.fence.begin(case.capability, uuid4(), "evidence-worker")
    assert isinstance(grant, ClaimGrant)
    if damage == "missing":
        case.journal.path.unlink()
    elif damage == "empty":
        case.journal.path.write_text("")
    elif damage == "truncated":
        case.journal.path.write_text('{"seq":1')
    elif damage == "malformed":
        case.journal.path.write_text("{}\n")
    elif damage == "inconsistent":
        event = json.loads(case.journal.path.read_text().splitlines()[0])
        event["seq"] = 7
        case.journal.path.write_text(json.dumps(event) + "\n")
    elif damage == "retired-key":
        case.fence.keys.pop(case.capability.key_id)
    else:

        async def pending(conn: Any, receipt: TransactionReceipt) -> None:
            await conn.execute(
                "INSERT INTO c14_x4.authority_events"
                "(event_id,run_id,candidate_index,kind,payload) "
                "VALUES($1,$2,0,'grant',$3::jsonb)",
                uuid4(),
                case.acceptance.run_id,
                json.dumps({"epoch": grant.epoch + 1}),
            )

        await case.repo.run_serializable("unmatched-pending-event", pending)
    failed = False
    try:
        await case.fence.reconcile_journal_recovery()
    except Exception:
        failed = True
    assert failed, damage
    assert await case.pool.fetchval("SELECT open FROM c14_x4.authority_state") is False


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_full_database_pg_dump_restore_then_external_journal_replay(
    x4_case: Any, x4_db: Any
) -> None:
    case = x4_case
    tables = await case.pool.fetch(
        "SELECT schemaname||'.'||tablename name FROM pg_tables "
        "WHERE schemaname IN ('public','c14_x4') ORDER BY 1"
    )
    before = {
        row["name"]: await case.pool.fetchval(f"SELECT count(*) FROM {row['name']}")
        for row in tables
    }
    backup = await x4_db.backup_full_database()
    grant = await case.fence.begin(case.capability, uuid4(), "after-backup")
    assert isinstance(grant, ClaimGrant)

    async def mutate_after_backup(conn: Any, receipt: TransactionReceipt) -> None:
        await conn.execute("UPDATE public.runs SET benchmark='mutated-after-backup'")
        await conn.execute(
            "CREATE SCHEMA post_backup_extra; "
            "CREATE TABLE post_backup_extra.extra_table(id integer); "
            "CREATE SEQUENCE post_backup_extra.extra_sequence; "
            "CREATE FUNCTION post_backup_extra.extra_function() RETURNS integer "
            "LANGUAGE SQL AS 'SELECT 1'"
        )

    await case.repo.run_serializable("mutate-after-full-backup", mutate_after_backup)
    restore = await x4_db.restore_full_database(backup)
    assert backup.method == "full-database-pg-dump"
    assert restore.method == "full-database-pg-restore"
    assert backup.duration_ms > 0 and restore.duration_ms > 0
    after = {
        row["name"]: await x4_db.pool.fetchval(f"SELECT count(*) FROM {row['name']}")
        for row in tables
    }
    assert after == before
    assert (
        await x4_db.pool.fetchval("SELECT benchmark FROM public.runs WHERE id='run_x4_seed'")
        == "seed"
    )
    assert await x4_db.pool.fetchval("SELECT to_regnamespace('post_backup_extra')") is None
    repository = X4Repository(x4_db.pool)
    await repository.discover_constraints()
    fence = type(case.fence)(repository, case.journal, case.fence.keys)
    recovered = await fence.reconcile_full_database_restore(restore)
    assert recovered.method == "full-database-pg-restore+journal-replay"
    assert recovered.duration_ms >= restore.duration_ms > 0
    assert await x4_db.pool.fetchval("SELECT open FROM c14_x4.authority_state") is True


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_recovery_uses_journal_and_decision_op_seq_high_water(x4_case: Any) -> None:
    case = x4_case
    grant = await case.fence.begin(case.capability, uuid4(), "op-seq-worker")
    assert isinstance(grant, ClaimGrant)
    assert isinstance(
        await case.fence.release(grant, "router-a", PreparedKind.DEFINITION), VerifiedInput
    )
    decision_high = await case.pool.fetchval(
        "SELECT max(op_seq) FROM c14_x4.authority_decisions WHERE run_id=$1",
        case.acceptance.run_id,
    )
    journal_ops = [
        event.data["op_seq"]
        for event in case.journal.events()
        if event.kind in {"grant", "authority_order"}
    ]
    assert max(journal_ops) == decision_high

    async def rewind_op_seq(conn: Any, receipt: TransactionReceipt) -> None:
        await conn.execute(
            "UPDATE c14_x4.claim_fences SET op_seq=0 WHERE run_id=$1",
            case.acceptance.run_id,
        )

    await case.repo.run_serializable("rewind-op-seq-control", rewind_op_seq)
    await case.fence.reconcile_journal_recovery()
    assert (
        await case.pool.fetchval(
            "SELECT op_seq FROM c14_x4.claim_fences WHERE run_id=$1", case.acceptance.run_id
        )
        >= decision_high
    )


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_closed_authority_blocks_admission_and_returns_only_unavailable(x4_case: Any) -> None:
    case = x4_case
    old_grant = await case.fence.begin(case.capability, uuid4(), "closed-worker")
    assert isinstance(old_grant, ClaimGrant)
    case.journal.path.write_text('{"truncated":')
    with pytest.raises(Exception):
        await case.fence.reconcile_journal_recovery()
    assert await case.pool.fetchval("SELECT open FROM c14_x4.authority_state") is False
    prepared = await case.repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"closed-admission")
    )
    request = AcceptanceRequest(
        "run_x4_closed",
        "closed-owner",
        "closed-client",
        "closed",
        "candidate",
        (AcceptedInput.from_receipt("router", prepared),),
    )
    with pytest.raises(RuntimeError, match="authority.*closed"):
        await case.repo.accept(request)
    counts = await case.pool.fetchrow(
        "SELECT (SELECT count(*) FROM public.runs WHERE id=$1) runs,"
        "(SELECT count(*) FROM public.run_candidates WHERE run_id=$1) candidates,"
        "(SELECT count(*) FROM c14_x4.acceptances WHERE run_id=$1) acceptances,"
        "(SELECT count(*) FROM c14_x4.holds WHERE run_id=$1) holds,"
        "(SELECT count(*) FROM c14_x4.claim_fences WHERE run_id=$1) fences",
        request.run_id,
    )
    assert tuple(counts.values()) == (0, 0, 0, 0, 0)
    assert await case.fence.begin(case.capability, uuid4(), "old-worker") == ClaimRefusal(
        RefusalClass.UNAVAILABLE
    )
    refusal = await case.fence.release(old_grant, "router-a", PreparedKind.DEFINITION)
    assert refusal == ClaimRefusal(RefusalClass.UNAVAILABLE)
    assert refusal.bytes_released == 0 and refusal.data is None


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_post_backup_retry_and_refusal_op_seq_replay_above_high_water(
    x4_case: Any, x4_db: Any
) -> None:
    case = x4_case
    claim = uuid4()
    grant = await case.fence.begin(case.capability, claim, "sequence-worker")
    assert isinstance(grant, ClaimGrant)
    backup = await x4_db.backup_full_database()
    backup_high = await case.pool.fetchval(
        "SELECT max(op_seq) FROM c14_x4.authority_decisions WHERE run_id=$1",
        case.acceptance.run_id,
    )
    assert await case.fence.begin(case.capability, claim, "sequence-worker") == grant

    async def expire_after_backup(conn: Any, receipt: TransactionReceipt) -> None:
        await conn.execute(
            "UPDATE c14_x4.acceptances SET t_read=clock_timestamp()-interval '1 second' "
            "WHERE run_id=$1",
            case.acceptance.run_id,
        )

    await case.repo.run_serializable("expire-after-op-seq-backup", expire_after_backup)
    assert await case.fence.begin(case.capability, uuid4(), "refused-worker") == ClaimRefusal(
        RefusalClass.EXPIRED
    )
    journal_high = max(
        event.data["op_seq"] for event in case.journal.validated_events() if "op_seq" in event.data
    )
    assert journal_high > backup_high
    restore = await x4_db.restore_full_database(backup)
    repository = X4Repository(x4_db.pool)
    await repository.discover_constraints()
    fence = type(case.fence)(repository, case.journal, case.fence.keys)
    await fence.reconcile_full_database_restore(restore)
    restored_high = await x4_db.pool.fetchval(
        "SELECT op_seq FROM c14_x4.claim_fences WHERE run_id=$1", case.acceptance.run_id
    )
    assert restored_high >= journal_high
    capability = await fence.capability(case.acceptance.run_id, 0)
    assert isinstance(await fence.begin(capability, uuid4(), "next-sequence-worker"), ClaimGrant)
    assert (
        await x4_db.pool.fetchval(
            "SELECT max(op_seq) FROM c14_x4.authority_decisions WHERE run_id=$1",
            case.acceptance.run_id,
        )
        > journal_high
    )


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_tombstone_lost_ack_retry_confirms_exactly_once(
    x4_repo: X4Repository, x4_journal: Any
) -> None:
    prepared = await x4_repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"tombstone-lost-ack")
    )
    lifecycle = X4Lifecycle(x4_repo, x4_journal)
    await lifecycle.expire_generation(prepared.generation_id)
    x4_journal.lose_next_ack()
    with pytest.raises(x4_journal.lost_ack_error):
        await lifecycle.purge(prepared.generation_id)
    assert await x4_repo.buffer_generation(prepared.generation_id) == b"tombstone-lost-ack"
    await lifecycle.purge(prepared.generation_id)
    assert await x4_repo.buffer_generation(prepared.generation_id) is None
    assert (
        await x4_repo.pool.fetchval(
            "SELECT count(*) FROM c14_x4.tombstones WHERE generation_id=$1",
            UUID(prepared.generation_id),
        )
        == 1
    )
    assert len([event for event in x4_journal.events() if event.kind == "tombstone"]) == 1
    totals = await x4_repo.pool.fetch(
        "SELECT scope,sum(expired_objects) objects FROM c14_x4.quota_shards "
        "WHERE (scope='global' AND subject='*') OR "
        "(scope='principal' AND subject='principal-a') GROUP BY scope ORDER BY scope"
    )
    assert [(row["scope"], row["objects"]) for row in totals] == [("global", 0), ("principal", 0)]
