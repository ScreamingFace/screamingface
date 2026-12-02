from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
import x4_repository as repository_module
from x4_journal import FsyncJsonlJournal
from x4_lifecycle import X4Lifecycle
from x4_models import AcceptanceRequest, AcceptedInput, PreparedReceipt, PrepareRequest
from x4_protocol import PreparedKind
from x4_repository import X4Repository
from x4_schema import QuotaExceeded

X4_ENABLED = os.environ.get("URL4_CLOUD_TEST_PG") == "1" and os.environ.get("URL4_CLOUD_X4") == "1"
pytestmark = [
    pytest.mark.needs_postgres,
    pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags"),
]


def _request(
    number: int, prepared: PreparedReceipt, principal: str = "principal-a"
) -> AcceptanceRequest:
    return AcceptanceRequest(
        run_id=f"run_x4_hot_{principal[-1]}_{number:03d}",
        owner=f"owner-{principal}",
        client_key=f"hot-{number:03d}",
        benchmark="hot-definition",
        candidate_name="candidate",
        inputs=(AcceptedInput.from_receipt("router", prepared),),
    )


@pytest.mark.asyncio
async def test_one_hundred_hot_definition_holds_charge_one_physical_object(
    x4_repo: X4Repository,
) -> None:
    repo = x4_repo
    prepared = await repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"hot-definition")
    )
    accepted = await asyncio.gather(*(repo.accept(_request(i, prepared)) for i in range(100)))
    assert len({receipt.run_id for receipt in accepted}) == 100

    generation = await repo.pool.fetchrow(
        "SELECT active_holds FROM c14_x4.generations WHERE id=$1", prepared.generation_id
    )
    assert generation["active_holds"] == 100
    assert (
        await repo.pool.fetchval(
            "SELECT count(*) FROM c14_x4.holds WHERE generation_id=$1", prepared.generation_id
        )
        == 100
    )
    charge = await repo.pool.fetchrow(
        "SELECT sum(held_objects) AS held, sum(committed_objects) AS committed "
        "FROM c14_x4.quota_shards WHERE scope='principal' AND subject='principal-a'"
    )
    assert dict(charge) == {"held": 1, "committed": 0}


@pytest.mark.asyncio
async def test_cross_principal_quota_never_overshoots_hard_total(
    x4_repo: X4Repository,
) -> None:
    repo = x4_repo
    prepared_a, prepared_b = await asyncio.gather(
        repo.prepare(PrepareRequest("principal-a", PreparedKind.DEFINITION, b"same")),
        repo.prepare(PrepareRequest("principal-b", PreparedKind.DEFINITION, b"same")),
    )
    assert prepared_a.generation_id != prepared_b.generation_id
    await asyncio.gather(repo.accept(_request(1, prepared_a)), repo.accept(_request(2, prepared_b)))
    totals = await repo.pool.fetchrow(
        "SELECT sum(staged_objects+committed_objects+held_objects) AS objects, "
        "sum(staged_bytes+committed_bytes+held_bytes) AS bytes, "
        "sum(cap_objects) AS object_cap, sum(cap_bytes) AS byte_cap "
        "FROM c14_x4.quota_shards WHERE scope='global'"
    )
    assert totals["objects"] == 2
    assert totals["objects"] <= totals["object_cap"]
    assert totals["bytes"] <= totals["byte_cap"]


@pytest.mark.asyncio
async def test_last_hold_transition_and_stale_generation_purge_are_exact(
    x4_repo: X4Repository, x4_journal: FsyncJsonlJournal
) -> None:
    repo = x4_repo
    lifecycle = X4Lifecycle(repo, x4_journal)
    first = await repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"generation-one")
    )
    acceptance = await repo.accept(_request(1, first))
    await lifecycle.sweep(acceptance.t_cleanup + timedelta(seconds=1))
    assert (
        await repo.pool.fetchval(
            "SELECT active_holds FROM c14_x4.generations WHERE id=$1", first.generation_id
        )
        == 0
    )

    second = await repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"generation-two"), replace=True
    )
    assert second.generation_id != first.generation_id
    await lifecycle.expire_generation(first.generation_id)
    await lifecycle.purge(first.generation_id)
    rows = await repo.pool.fetch(
        "SELECT id, payload FROM c14_x4.generations WHERE id=ANY($1::uuid[]) ORDER BY id",
        [first.generation_id, second.generation_id],
    )
    payloads = {str(row["id"]): row["payload"] for row in rows}
    assert payloads[first.generation_id] is None
    assert payloads[second.generation_id] == b"generation-two"


@pytest.mark.asyncio
async def test_sweep_and_admission_leave_no_unheld_acceptance(
    x4_repo: X4Repository, x4_journal: FsyncJsonlJournal
) -> None:
    repo = x4_repo
    prepared = await repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"barrier")
    )
    lifecycle = X4Lifecycle(repo, x4_journal)
    accepted = await repo.accept(_request(3, prepared))
    entered, finish = asyncio.Event(), asyncio.Event()
    lifecycle.sweep_barrier = (entered, finish)
    sweep = asyncio.create_task(lifecycle.sweep(accepted.t_cleanup + timedelta(seconds=1)))
    await asyncio.wait_for(entered.wait(), timeout=3)
    admission = asyncio.create_task(repo.accept(_request(30, prepared)))
    await asyncio.sleep(0.05)
    assert not admission.done()
    finish.set()
    await sweep
    with pytest.raises(ValueError, match="exact committed generation"):
        await admission
    state = await repo.pool.fetchrow(
        "SELECT state,active_holds,payload FROM c14_x4.generations WHERE id=$1",
        prepared.generation_id,
    )
    assert tuple(state.values()) == ("expired", 0, b"barrier")
    assert (
        await repo.pool.fetchval(
            "SELECT count(*) FROM c14_x4.acceptances WHERE run_id=$1", _request(30, prepared).run_id
        )
        == 0
    )


@pytest.mark.asyncio
async def test_revoke_and_admission_serialize_to_hold_or_refusal(
    x4_repo: X4Repository, x4_journal: FsyncJsonlJournal
) -> None:
    repo = x4_repo
    prepared = await repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"revoke-admission")
    )
    lifecycle = X4Lifecycle(repo, x4_journal)
    acceptance, _ = await asyncio.gather(
        repo.accept(_request(4, prepared)),
        lifecycle.revoke(prepared.generation_id),
        return_exceptions=True,
    )
    if isinstance(acceptance, BaseException):
        assert (
            await repo.pool.fetchval(
                "SELECT count(*) FROM c14_x4.acceptances WHERE run_id=$1",
                _request(4, prepared).run_id,
            )
            == 0
        )
    else:
        assert (
            await repo.pool.fetchval(
                "SELECT count(*) FROM c14_x4.holds WHERE run_id=$1", acceptance.run_id
            )
            == 1
        )


@pytest.mark.asyncio
async def test_expired_payload_still_consumes_hard_quota(
    x4_repo: X4Repository,
    x4_journal: FsyncJsonlJournal,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = x4_repo
    lifecycle = X4Lifecycle(repo, x4_journal)
    first = await repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"expired-charge")
    )
    await lifecycle.expire_generation(first.generation_id)

    async def shrink(conn: asyncpg.Connection, receipt: object) -> None:
        await conn.execute(
            "UPDATE c14_x4.quota_shards SET cap_objects=1,cap_bytes=$1 "
            "WHERE shard=$2 AND ((scope='global' AND subject='*') OR "
            "(scope='principal' AND subject='principal-a'))",
            first.size * 2,
            first.shard,
        )

    await repo.run_serializable("small-expired-cap", shrink)
    replacement_uuid = UUID(int=(uuid4().int // 16) * 16 + first.shard)
    monkeypatch.setattr(repository_module, "uuid4", lambda: replacement_uuid)
    with pytest.raises(QuotaExceeded):
        await repo.prepare(
            PrepareRequest("principal-a", PreparedKind.DEFINITION, b"would-overshoot")
        )


@pytest.mark.asyncio
async def test_purged_same_key_gets_fresh_uuid_and_generation(
    x4_repo: X4Repository, x4_journal: FsyncJsonlJournal
) -> None:
    request = PrepareRequest("principal-a", PreparedKind.DEFINITION, b"same-key-reprepare")
    first = await x4_repo.prepare(request)
    lifecycle = X4Lifecycle(x4_repo, x4_journal)
    await lifecycle.expire_generation(first.generation_id)
    await lifecycle.purge(first.generation_id)
    second = await x4_repo.prepare(request)
    assert second.generation_id != first.generation_id
    assert second.generation_no == first.generation_no + 1
    await lifecycle.purge(first.generation_id)
    assert await x4_repo.buffer_generation(second.generation_id) == request.payload


@pytest.mark.asyncio
async def test_tombstoned_payload_identity_cannot_be_mutated(
    x4_repo: X4Repository, x4_journal: FsyncJsonlJournal
) -> None:
    prepared = await x4_repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"immutable-tombstone")
    )
    lifecycle = X4Lifecycle(x4_repo, x4_journal)
    await lifecycle.expire_generation(prepared.generation_id)
    await lifecycle.purge(prepared.generation_id)

    async def resurrect(conn: asyncpg.Connection, receipt: object) -> None:
        await conn.execute(
            "UPDATE c14_x4.generations SET state='committed',payload=$2 WHERE id=$1",
            UUID(prepared.generation_id),
            b"resurrected",
        )

    with pytest.raises(asyncpg.PostgresError, match="immutable generation"):
        await x4_repo.run_serializable("forbidden-resurrection", resurrect)


@pytest.mark.asyncio
async def test_abandoned_stage_is_tombstoned_before_fresh_same_key_prepare(
    x4_repo: X4Repository, x4_journal: FsyncJsonlJournal
) -> None:
    request = PrepareRequest("principal-a", PreparedKind.DEFINITION, b"abandoned-stage")
    abandoned = uuid4()

    async def seed(conn: asyncpg.Connection, receipt: object) -> None:
        logical = await conn.fetchrow(
            "INSERT INTO c14_x4.logical_keys(principal_key,kind,digest,next_generation) "
            "VALUES($1,$2,$3,2) RETURNING id",
            request.principal,
            request.kind,
            request.digest,
        )
        assert logical is not None
        await conn.execute(
            "INSERT INTO c14_x4.generations"
            "(id,logical_key_id,generation_no,principal_key,kind,digest,size_bytes,state,"
            "staged_at,base_expiry,quota_shard) "
            "VALUES($1,$2,1,$3,$4,$5,$6,'staged',clock_timestamp()-interval '1 hour',"
            "clock_timestamp()-interval '1 minute',$7)",
            abandoned,
            logical["id"],
            request.principal,
            request.kind,
            request.digest,
            len(request.payload),
            abandoned.int % 16,
        )
        await conn.execute(
            "UPDATE c14_x4.logical_keys SET staged_generation_id=$2 WHERE id=$1",
            logical["id"],
            abandoned,
        )
        await conn.execute(
            "UPDATE c14_x4.quota_shards SET staged_objects=staged_objects+1,"
            "staged_bytes=staged_bytes+$1 WHERE shard=$2 AND "
            "((scope='global' AND subject='*') OR "
            "(scope='principal' AND subject='principal-a'))",
            len(request.payload),
            abandoned.int % 16,
        )

    await x4_repo.run_serializable("seed-abandoned-stage", seed)
    lifecycle = X4Lifecycle(x4_repo, x4_journal)
    await lifecycle.expire_unheld(datetime.now(UTC) + timedelta(days=1))
    assert (
        await x4_repo.pool.fetchval(
            "SELECT staged_generation_id FROM c14_x4.logical_keys WHERE id=(SELECT logical_key_id "
            "FROM c14_x4.generations WHERE id=$1)",
            abandoned,
        )
        is None
    )
    fresh = await x4_repo.prepare(request)
    assert fresh.generation_id != str(abandoned)
    assert fresh.generation_no == 2
    assert (
        await x4_repo.pool.fetchval("SELECT state FROM c14_x4.generations WHERE id=$1", abandoned)
        == "expired"
    )
    await lifecycle.purge(str(abandoned))
    assert (
        await x4_repo.pool.fetchval("SELECT state FROM c14_x4.generations WHERE id=$1", abandoned)
        == "tombstoned"
    )


@pytest.mark.asyncio
async def test_unheld_expiry_and_purge_decrement_global_and_principal(
    x4_repo: X4Repository, x4_journal: FsyncJsonlJournal
) -> None:
    request = PrepareRequest("principal-a", PreparedKind.DEFINITION, b"automatic-expiry")
    prepared = await x4_repo.prepare(request)
    lifecycle = X4Lifecycle(x4_repo, x4_journal)
    await lifecycle.expire_unheld(prepared.base_expiry + timedelta(seconds=1))
    replacement = await x4_repo.prepare(request)
    assert replacement.generation_id != prepared.generation_id
    assert replacement.generation_no == prepared.generation_no + 1
    await lifecycle.purge(prepared.generation_id)
    totals = await x4_repo.pool.fetch(
        "SELECT scope,subject,sum(expired_objects) objects,sum(expired_bytes) bytes "
        "FROM c14_x4.quota_shards WHERE (scope='global' AND subject='*') OR "
        "(scope='principal' AND subject='principal-a') GROUP BY scope,subject ORDER BY scope"
    )
    assert [(row["scope"], row["objects"], row["bytes"]) for row in totals] == [
        ("global", 0, 0),
        ("principal", 0, 0),
    ]


@pytest.mark.asyncio
async def test_purge_rejects_held_delete_even_if_counter_is_rewound(
    x4_repo: X4Repository, x4_journal: FsyncJsonlJournal
) -> None:
    prepared = await x4_repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"held-delete-guard")
    )
    accepted = await x4_repo.accept(_request(80, prepared))

    async def rewind_counter(conn: asyncpg.Connection, receipt: object) -> None:
        await conn.execute(
            "UPDATE c14_x4.generations SET state='expired',active_holds=0 WHERE id=$1",
            UUID(prepared.generation_id),
        )

    await x4_repo.run_serializable("rewind-hold-counter-control", rewind_counter)
    lifecycle = X4Lifecycle(x4_repo, x4_journal)
    with pytest.raises(ValueError, match="only expired unheld generations purge"):
        await lifecycle.purge(prepared.generation_id)
    assert (
        await x4_repo.pool.fetchval(
            "SELECT payload FROM c14_x4.generations WHERE id=$1", UUID(prepared.generation_id)
        )
        == b"held-delete-guard"
    )
    assert (
        await x4_repo.pool.fetchval(
            "SELECT count(*) FROM c14_x4.holds WHERE run_id=$1", accepted.run_id
        )
        == 1
    )


@pytest.mark.parametrize("still_live", [False, True])
@pytest.mark.asyncio
async def test_tombstone_replay_removes_only_holds_expired_by_event_cutoff(  # noqa: PLR0915
    x4_case: Any, x4_db: Any, still_live: bool
) -> None:
    case = x4_case
    prepared = await case.repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"restored-hold")
    )
    accepted = await case.repo.accept(_request(90, prepared))
    backup = await x4_db.backup_full_database()
    lifecycle = X4Lifecycle(case.repo, case.journal)
    await lifecycle.sweep(accepted.t_cleanup + timedelta(seconds=1))
    await lifecycle.purge(prepared.generation_id)
    if still_live:
        rows = [json.loads(line) for line in case.journal.path.read_text().splitlines()]
        tombstone = next(row for row in rows if row["kind"] == "tombstone")
        tombstone["data"]["cutoff"] = (accepted.t_cleanup - timedelta(seconds=1)).isoformat()
        case.journal.path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    restore = await x4_db.restore_full_database(backup)
    repository = X4Repository(x4_db.pool)
    await repository.discover_constraints()
    fence = type(case.fence)(repository, case.journal, case.fence.keys)
    if still_live:
        with pytest.raises(RuntimeError, match="live hold"):
            await fence.reconcile_full_database_restore(restore)
        assert await x4_db.pool.fetchval("SELECT open FROM c14_x4.authority_state") is False
        assert (
            await x4_db.pool.fetchval(
                "SELECT count(*) FROM c14_x4.holds WHERE generation_id=$1",
                UUID(prepared.generation_id),
            )
            == 1
        )
        assert await repository.buffer_generation(prepared.generation_id) == b"restored-hold"
    else:
        await fence.reconcile_full_database_restore(restore)
        assert (
            await x4_db.pool.fetchval(
                "SELECT count(*) FROM c14_x4.holds WHERE generation_id=$1",
                UUID(prepared.generation_id),
            )
            == 0
        )
        assert await repository.buffer_generation(prepared.generation_id) is None
        assert (
            await x4_db.pool.fetchval(
                "SELECT count(*) FROM c14_x4.tombstones WHERE generation_id=$1",
                UUID(prepared.generation_id),
            )
            == 1
        )
        await X4Lifecycle(repository, case.journal).purge(prepared.generation_id)
