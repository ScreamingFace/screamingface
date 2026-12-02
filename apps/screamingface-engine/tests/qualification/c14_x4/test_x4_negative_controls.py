from __future__ import annotations

import asyncio
import os
from collections.abc import Coroutine
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from x4_faults import (
    BroadIntegrityRetry,
    LeakyReader,
    MissingGenerationLockAuthority,
    NoLockOpSeqAuthority,
    OracleFailure,
)
from x4_lifecycle import X4Lifecycle
from x4_models import AcceptanceRequest, AcceptedInput, PrepareRequest, UnknownCommitOutcome
from x4_protocol import ClaimGrant, ClaimRefusal, PreparedKind, RefusalClass, VerifiedInput
from x4_repository import IsolationViolation, X4Repository, close_pool_bounded

X4_ENABLED = os.environ.get("URL4_CLOUD_TEST_PG") == "1" and os.environ.get("URL4_CLOUD_X4") == "1"


class ReadCommittedAuthority(X4Repository):
    isolation_sql = "SET TRANSACTION ISOLATION LEVEL READ COMMITTED"


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_read_committed_control_fails_before_writes(x4_db: Any) -> None:
    authority = ReadCommittedAuthority(x4_db.pool)
    touched = False

    async def forbidden_write(conn: asyncpg.Connection, receipt: object) -> None:
        nonlocal touched
        touched = True
        await conn.execute("INSERT INTO c14_x4.principal_guards(principal_key) VALUES('bad')")

    with pytest.raises(IsolationViolation, match="read committed"):
        await authority.run_serializable("read-committed-control", forbidden_write)
    assert not touched
    assert (
        await x4_db.pool.fetchval(
            "SELECT count(*) FROM c14_x4.principal_guards WHERE principal_key='bad'"
        )
        == 0
    )


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_one_hundred_leaky_readers_starve_both_pool_sizes(x4_db: Any) -> None:
    for max_size in (5, 20):
        pool = await asyncpg.create_pool(x4_db.dsn, min_size=1, max_size=max_size)
        assert pool is not None
        control = LeakyReader(pool)
        try:
            with pytest.raises(OracleFailure, match="LeakyReader"):
                await control.observe_starvation(reader_count=100)
        finally:
            await control.release()
            await asyncio.sleep(0)
            await close_pool_bounded(pool)


@pytest.mark.parametrize(
    "mutant_type",
    [
        MissingGenerationLockAuthority,
        BroadIntegrityRetry,
        NoLockOpSeqAuthority,
    ],
)
@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_missing_generation_lock_and_broad_integrity_controls_are_caught(
    x4_case: Any, mutant_type: type[Any]
) -> None:
    mutant = mutant_type(x4_case)
    with pytest.raises(OracleFailure, match=mutant_type.__name__):
        await mutant.exercise()


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_prepare_accept_and_sweep_lock_order(
    x4_case: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = x4_case
    original = case.repo.run_serializable
    commands: dict[str, list[str]] = {}

    async def trace(label: str, work: Any, **kwargs: Any) -> Any:
        async def record(conn: Any, receipt: Any) -> Any:
            class Connection:
                def __getattr__(self, attr: str) -> Any:
                    call = getattr(conn, attr)

                    async def observed(sql: str, *args: Any, **options: Any) -> Any:
                        commands.setdefault(label, []).append(sql)
                        return await call(sql, *args, **options)

                    return observed if attr.startswith("fetch") or attr == "execute" else call

            return await work(Connection(), receipt)

        return await original(label, record, **kwargs)

    monkeypatch.setattr(case.repo, "run_serializable", trace)
    requests = [
        PrepareRequest("principal-a", PreparedKind.DEFINITION, body)
        for body in (b"lock-a", b"lock-b")
    ]
    prepared = [await case.repo.prepare(request) for request in requests]
    inputs = tuple(AcceptedInput.from_receipt(f"router-{n}", r) for n, r in enumerate(prepared))
    request = AcceptanceRequest("lock-order", "owner", "lock-order", "x4", "candidate", inputs)
    accepted = await case.repo.accept(request)
    await X4Lifecycle(case.repo, case.journal).sweep(accepted.t_cleanup)

    def first(label: str, *terms: str) -> int:
        return next(i for i, sql in enumerate(commands[label]) if all(t in sql for t in terms))

    assert first("prepare-commit", "logical_keys", "FOR UPDATE") < first(
        "prepare-commit", "SELECT * FROM c14_x4.generations", "FOR UPDATE"
    )
    assert first("accept", "quota_shards", "ORDER BY", "FOR UPDATE") < first(
        "accept", "INSERT INTO public.runs"
    )
    quota = first("hold-sweep", "quota_shards", "FOR UPDATE")
    locks = [
        i
        for i, sql in enumerate(commands["hold-sweep"])
        if "generations" in sql and "FOR UPDATE" in sql
    ]
    assert len(locks) >= 2 and max(locks) < quota


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_sweep_holds_generation_lock_until_holder_removal_commits(x4_case: Any) -> None:
    await MissingGenerationLockAuthority(x4_case).exercise(unlocked=False)


async def _witness_lock_order(
    repo: X4Repository,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
    work: Coroutine[Any, Any, Any],
    first: tuple[str, Any],
    later: tuple[str, Any],
) -> Any:
    started: asyncio.Queue[int] = asyncio.Queue()
    original = repo.run_serializable

    async def trace(label: str, transact: Any, **kwargs: Any) -> Any:
        async def identify(conn: Any, receipt: Any) -> Any:
            if label == operation:
                started.put_nowait(conn.get_server_pid())
            return await transact(conn, receipt)

        return await original(label, identify, **kwargs)

    monkeypatch.setattr(repo, "run_serializable", trace)
    async with repo.pool.acquire() as blocker, repo.pool.acquire() as witness:
        task = None
        try:
            async with blocker.transaction():
                assert await blocker.fetchval(*first) is not None
                task = asyncio.create_task(work)
                async with asyncio.timeout(10):
                    backend = await started.get()
                    while not await witness.fetchval(
                        "SELECT $1::integer=ANY(pg_blocking_pids($2))",
                        blocker.get_server_pid(),
                        backend,
                    ):
                        assert not task.done(), f"{operation} never waited for the first row"
                        await asyncio.sleep(0.01)
                # INVARIANT: Once blocked on the earlier row, the operation must not hold
                # the later row. A separate backend proves this with a conflicting NOWAIT read.
                assert await witness.fetchval(*later) is not None
        finally:
            if task is None:
                work.close()
            else:
                await asyncio.wait_for(task, timeout=10)
    assert task is not None
    return task.result()


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_admission_waits_for_global_before_locking_principal_quota(
    x4_repo: X4Repository, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepared = await x4_repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"rank")
    )
    shard = UUID(prepared.generation_id).int % 16
    request = AcceptanceRequest(
        "quota-rank",
        "owner",
        "quota-rank",
        "x4",
        "candidate",
        (AcceptedInput.from_receipt("router-a", prepared),),
    )
    select = "SELECT shard FROM c14_x4.quota_shards WHERE shard=$1 AND "
    result = await _witness_lock_order(
        x4_repo,
        monkeypatch,
        "accept",
        x4_repo.accept(request),
        (select + "scope='global' AND subject='*' FOR UPDATE", shard),
        (select + "scope='principal' AND subject='principal-a' FOR UPDATE NOWAIT", shard),
    )
    assert result.run_id == request.run_id
    assert x4_repo.metrics.retries.get("40P01", 0) == 0


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_unheld_expiry_waits_for_logical_key_before_locking_staged_generation(
    x4_repo: X4Repository, x4_journal: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged: list[UUID] = []

    def lose_stage_ack(operation: str, result: Any) -> None:
        assert operation == "prepare-stage"
        staged.append(UUID(result.generation_id))
        raise UnknownCommitOutcome("stage committed before its acknowledgement was lost")

    request = PrepareRequest("principal-a", PreparedKind.DEFINITION, b"expiry-rank")
    with monkeypatch.context() as inject:
        inject.setattr(x4_repo, "commit_ack_hook", lose_stage_ack)
        with pytest.raises(UnknownCommitOutcome, match="stage committed"):
            await x4_repo.prepare(request)
    (generation,) = staged
    deadline = await x4_repo.pool.fetchval(
        "SELECT base_expiry FROM c14_x4.generations WHERE id=$1 AND state='staged'", generation
    )
    assert deadline is not None
    expiry = X4Lifecycle(x4_repo, x4_journal)
    await _witness_lock_order(
        x4_repo,
        monkeypatch,
        "expire-unheld",
        expiry.expire_unheld(deadline),
        ("SELECT id FROM c14_x4.logical_keys WHERE staged_generation_id=$1 FOR UPDATE", generation),
        ("SELECT id FROM c14_x4.generations WHERE id=$1 FOR KEY SHARE NOWAIT", generation),
    )
    state = await x4_repo.pool.fetchval(
        "SELECT state FROM c14_x4.generations WHERE id=$1", generation
    )
    assert state == "expired"
    assert x4_repo.metrics.retries.get("40P01", 0) == 0


def _interleave_close(case: Any, monkeypatch: pytest.MonkeyPatch, phase: str) -> list[ClaimGrant]:
    known_grants: list[ClaimGrant] = []
    original = case.repo.run_serializable
    record = case.fence.decision_recorder

    async def close() -> None:
        await case.pool.execute("UPDATE c14_x4.authority_state SET open=false", timeout=5)

    async def record_then_close(conn: Any, row: Any, operation: str, *args: Any) -> int:
        sequence = await record(conn, row, operation, *args)
        if operation == "begin_confirm" and phase == "inside-confirm":
            await close()
        return sequence

    async def transact(operation: str, work: Any, **kwargs: Any) -> Any:
        result = await original(operation, work, **kwargs)
        if operation == "claim-begin" and phase in {"retry", "before-confirm"}:
            await close()
        if operation == "claim-confirm" and isinstance(result[0], ClaimGrant):
            known_grants.append(result[0])
            if phase == "after-confirm":
                await close()
        return result

    monkeypatch.setattr(case.fence, "decision_recorder", record_then_close)
    monkeypatch.setattr(case.repo, "run_serializable", transact)
    return known_grants


@pytest.mark.parametrize(
    "phase", ["open", "retry", "before-confirm", "inside-confirm", "after-confirm"]
)
@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_begin_rechecks_authority_before_exposing_grant(
    x4_case: Any, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    case = x4_case
    claim = uuid4()
    prior = await case.fence.begin(case.capability, claim, "worker") if phase == "retry" else None
    known_grants = _interleave_close(case, monkeypatch, phase)
    result = await case.fence.begin(case.capability, claim, "worker")
    assert await case.pool.fetchval("SELECT open FROM c14_x4.authority_state") is (phase == "open")
    if phase == "open":
        assert isinstance(result, ClaimGrant)
        assert result == known_grants[0]
        released = await case.fence.release(result, "router-a", PreparedKind.DEFINITION)
        assert isinstance(released, VerifiedInput)
    else:
        assert result == ClaimRefusal(RefusalClass.UNAVAILABLE)
        state = await case.pool.fetchval(
            "SELECT state FROM c14_x4.claim_grants WHERE claim_id=$1", claim
        )
        # WHY: Closure inside TX2 orders after the authority snapshot. Its durable grant
        # remains journaled, but the closed authority must expose neither grant nor bytes.
        assert state == ("minted" if phase == "before-confirm" else "active")
        if phase != "before-confirm":
            grant = prior if phase == "retry" else known_grants[0]
            assert isinstance(grant, ClaimGrant)
            released = await case.fence.release(grant, "router-a", PreparedKind.DEFINITION)
            assert released == ClaimRefusal(RefusalClass.UNAVAILABLE)
