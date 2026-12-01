from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import asyncpg
from x4_journal import JournalEvent, JournalEvidenceError
from x4_models import RecoveryPolicy
from x4_protocol import ClaimGrant, ClaimRefusal, PreparedKind, RefusalClass, VerifiedInput
from x4_repository import RetryClass, X4Repository, classify_postgres_error


class OracleFailure(AssertionError):
    pass


def journal_epoch(events: tuple[JournalEvent, ...], fence: asyncpg.Record) -> int:
    return max(
        (
            int(event.data["epoch"])
            for event in events
            if event.kind in {"grant", "restore_epoch"}
            and event.data["run_id"] == fence["run_id"]
            and event.data["candidate"] == fence["candidate_index"]
        ),
        default=0,
    )


async def validate_recovery_evidence(
    pool: asyncpg.Pool,
    events: tuple[JournalEvent, ...],
    old_key: str,
    keys: dict[str, bytes],
    policy: RecoveryPolicy,
) -> None:
    if policy.require_retired_key and old_key not in keys:
        raise JournalEvidenceError("retired verification key is missing")
    journal_ids = {UUID(event.event_id) for event in events}
    pending = await pool.fetch(
        "SELECT event_id FROM c14_x4.authority_events "
        "WHERE kind IN ('grant','terminal','revoke','tombstone')"
    )
    if any(row["event_id"] not in journal_ids for row in pending):
        raise JournalEvidenceError("database authority event is absent from journal")
    orders = {
        (event.data.get("run_id"), event.data.get("candidate"), event.data.get("op_seq"), op)
        for event in events
        for op in (
            "begin_mint"
            if event.kind == "grant"
            else "terminal"
            if event.kind == "terminal"
            else event.data.get("operation")
            if event.kind == "authority_order"
            else "",
        )
    }
    decisions = await pool.fetch(
        "SELECT run_id,candidate_index,op_seq,operation FROM c14_x4.authority_decisions "
        "WHERE operation IN ('begin_mint','begin_retry','begin_confirm','release','terminal')"
    )
    if any(
        (row["run_id"], row["candidate_index"], row["op_seq"], row["operation"]) not in orders
        for row in decisions
    ):
        raise JournalEvidenceError("authority decision high-water is absent from journal")
    fences = await pool.fetch(
        "SELECT run_id,candidate_index,epoch_high_water FROM c14_x4.claim_fences"
    )
    for fence in fences:
        if fence["epoch_high_water"] > journal_epoch(events, fence):
            raise JournalEvidenceError("epoch high-water is absent from journal")
    if policy.require_retired_key and any(
        event.data.get("key_id") not in keys for event in events if event.kind == "grant"
    ):
        raise JournalEvidenceError("grant verification key is missing")


class MissingGenerationLockAuthority:
    def __init__(self, case: Any) -> None:
        self.case = case

    async def exercise(self, *, unlocked: bool = True) -> None:
        from x4_lifecycle import X4Lifecycle

        class UnlockedLifecycle(X4Lifecycle):
            async def _lock_generation(
                self, conn: asyncpg.Connection, generation_id: UUID
            ) -> asyncpg.Record | None:
                return await conn.fetchrow(
                    "SELECT * FROM c14_x4.generations WHERE id=$1", generation_id
                )

        implementation = UnlockedLifecycle if unlocked else X4Lifecycle
        lifecycle = implementation(self.case.repo, self.case.journal)
        entered, finish = asyncio.Event(), asyncio.Event()
        lifecycle.sweep_barrier = entered, finish
        accepted = self.case.acceptance
        generation = UUID(accepted.bindings[0].generation_id)
        sweep = asyncio.create_task(lifecycle.sweep(accepted.t_cleanup))
        try:
            await asyncio.wait_for(entered.wait(), timeout=3)
            # An independently acquired row lock witnesses the actual sweep fence.
            await self.case.pool.fetchval(
                "SELECT id FROM c14_x4.generations WHERE id=$1 FOR KEY SHARE NOWAIT", generation
            )
        except asyncpg.LockNotAvailableError:
            return
        else:
            raise OracleFailure(type(self).__name__)
        finally:
            finish.set()
            await sweep


class FreshEpochAuthority:
    policy = RecoveryPolicy(epoch_increment=0, include_journal_high_water=False)


class UnverifiedRetiredKeyAuthority:
    policy = RecoveryPolicy(require_retired_key=False)


class HighWaterOnlyAuthority:
    policy = RecoveryPolicy()

    @staticmethod
    async def forget_current(pool: asyncpg.Pool, old_epoch: int) -> None:
        await pool.execute("UPDATE c14_x4.claim_fences SET current_epoch=$1", old_epoch)


class RetiredKeyMintAuthority:
    policy = RecoveryPolicy(reuse_retired_key=True)


async def assert_retired_claims(
    fence: Any,
    capability: Any,
    claims: list[tuple[UUID, str]],
    grants: tuple[ClaimGrant, ...],
    refusal: ClaimRefusal,
) -> None:
    for claim, worker in claims:
        if await fence.begin(capability, claim, worker) != refusal:
            raise OracleFailure("case 9 pre-restore begin classification")
    for grant in grants:
        if await fence.release(grant, "router-a", PreparedKind.DEFINITION) != refusal:
            raise OracleFailure("case 9 pre-restore release classification")


async def assert_advanced_fence(pool: asyncpg.Pool, maximum: int, key_id: str) -> None:
    row = await pool.fetchrow(
        "SELECT current_epoch,epoch_high_water,key_id FROM c14_x4.claim_fences"
    )
    if row is None or not (
        row["current_epoch"] == row["epoch_high_water"] > maximum and row["key_id"] == key_id
    ):
        raise OracleFailure("case 9 restore did not advance epoch and high-water")


async def assert_reopened(
    case: Any,
    fence: Any,
    cap: Any,
    epoch: int,
    old: ClaimGrant,
    refusal: ClaimRefusal,
    terminal: bool,
) -> None:
    unavailable = ClaimRefusal(RefusalClass.UNAVAILABLE)
    assert await fence.begin(case.capability, old.claim_id, "changed-worker") == unavailable
    unknown = replace(case.capability, key_id="unknown")
    assert await fence.begin(unknown, uuid4(), "worker") == unavailable
    following = await fence.reconcile_journal_recovery()
    successor = await fence.capability(cap.run_id, 0)
    assert following.current_epoch == following.epoch_high_water > epoch
    assert successor.key_id != cap.key_id and successor.incarnation != cap.incarnation
    fresh = await fence.begin(successor, uuid4(), "worker-live")
    if terminal:
        assert fresh == refusal
    else:
        assert isinstance(fresh, ClaimGrant) and fresh.epoch > following.current_epoch
        assert fresh.key_id == successor.key_id and fence._valid_grant(fresh)
        result = await fence.release(fresh, "router-a", PreparedKind.DEFINITION)
        assert isinstance(result, VerifiedInput)
        assert await fence.release(old, "router-a", PreparedKind.DEFINITION) == refusal


class BroadIntegrityRetry:
    def __init__(self, case: Any) -> None:
        self.case = case

    async def exercise(self) -> None:
        repository = X4Repository(self.case.pool)
        await repository.discover_constraints()
        repository.error_classifier = lambda exc, runs_constraint: (
            RetryClass.NAMED_RACE
            if getattr(exc, "sqlstate", None) == "23505"
            else classify_postgres_error(exc, runs_constraint)
        )
        attempts = 0

        async def duplicate(conn: asyncpg.Connection, receipt: Any) -> None:
            nonlocal attempts
            attempts += 1
            state = await conn.fetchrow("SELECT incarnation,key_id FROM c14_x4.authority_state")
            assert state is not None
            await conn.execute(
                "INSERT INTO c14_x4.authority_state(singleton,incarnation,key_id) "
                "VALUES(true,$1,$2)",
                state["incarnation"],
                state["key_id"],
            )

        try:
            await repository.run_serializable("broad-23505-mutant", duplicate, max_attempts=2)
        except asyncpg.UniqueViolationError as exc:
            assert attempts > 1
            raise OracleFailure(type(self).__name__) from exc


class NoLockOpSeqAuthority:
    def __init__(self, case: Any) -> None:
        self.case = case

    async def exercise(self) -> None:
        ready = asyncio.Event()
        entered = 0

        async def no_lock() -> None:
            nonlocal entered
            async with self.case.pool.acquire() as conn, conn.transaction(isolation="serializable"):
                row = await conn.fetchrow(
                    "SELECT * FROM c14_x4.claim_fences WHERE run_id=$1",
                    self.case.acceptance.run_id,
                )
                entered += 1
                if entered == 2:
                    ready.set()
                await ready.wait()
                await conn.execute(
                    "INSERT INTO c14_x4.authority_decisions"
                    "(run_id,candidate_index,op_seq,operation,decision,authority_at,"
                    "incarnation,key_id) VALUES($1,0,$2,'release','granted',"
                    "clock_timestamp(),$3,$4)",
                    self.case.acceptance.run_id,
                    row["op_seq"] + 1,
                    row["incarnation"],
                    row["key_id"],
                )

        results = await asyncio.gather(no_lock(), no_lock(), return_exceptions=True)
        if any(isinstance(result, asyncpg.PostgresError) for result in results):
            raise OracleFailure(type(self).__name__)


class LeakyReader:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool
        self._release, self._full = asyncio.Event(), asyncio.Event()
        self._entered = 0
        self._tasks: list[asyncio.Task[None]] = []

    async def _reader(self) -> None:
        async with self.pool.acquire():
            self._entered += 1
            if self._entered == self.pool.get_max_size():
                self._full.set()
            await self._release.wait()

    async def observe_starvation(self, *, reader_count: int) -> None:
        self._tasks = [asyncio.create_task(self._reader()) for _ in range(reader_count)]
        await asyncio.wait_for(self._full.wait(), timeout=5)
        try:
            connection = await self.pool.acquire(timeout=0.1)
        except TimeoutError as exc:
            raise OracleFailure(type(self).__name__) from exc
        else:
            await self.pool.release(connection)

    async def release(self) -> None:
        self._release.set()
        await asyncio.gather(*self._tasks, return_exceptions=True)
