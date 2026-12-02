from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterable
from typing import TypeVar, cast
from uuid import UUID, uuid4

import asyncpg
from x4_metrics import buffered_generation, close_pool_bounded, discover_runs_constraint
from x4_models import (
    AcceptanceReceipt,
    AcceptanceRequest,
    FakePostgresError,
    PreparedReceipt,
    PrepareRequest,
    QuotaPolicy,
    RepositoryMetrics,
    RetryClass,
    TransactionReceipt,
    UnknownCommitOutcome,
    acceptance_receipt,
    classify_postgres_error,
)
from x4_protocol import PreparedKind
from x4_schema import quota_add, quota_move

__all__ = ["RetryClass", "classify_postgres_error", "close_pool_bounded"]

T = TypeVar("T")
TransactionWork = Callable[[asyncpg.Connection, TransactionReceipt], Awaitable[T]]


class IsolationViolation(RuntimeError):
    pass


class ClientKeyConflict(RuntimeError):
    pass


async def lock_quota_rows(conn: asyncpg.Connection, keys: list[tuple[str, int]]) -> None:
    if keys:
        # Acquire all global rows before any principal rows, then by ascending shard.
        await conn.fetch(
            "SELECT scope,subject,shard FROM c14_x4.quota_shards "
            "WHERE (scope='global' AND shard=ANY($1::int[])) OR "
            "(scope='principal' AND (subject,shard) IN (SELECT * FROM unnest($2::text[],$1))) "
            "ORDER BY scope,shard,subject FOR UPDATE",
            [shard for _, shard in keys],
            [principal for principal, _ in keys],
        )


async def move_quota_rows(
    conn: asyncpg.Connection, moves: list[tuple[asyncpg.Record, str, str]]
) -> None:
    await lock_quota_rows(conn, [(r["principal_key"], r["quota_shard"]) for r, _, _ in moves])
    for row, source, target in moves:
        quota = row["principal_key"], row["quota_shard"], row["size_bytes"]
        await quota_move(conn, *quota, source, target)


class X4Repository:
    isolation_sql = "SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"

    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool
        self.runs_owner_client_constraint: str | None = None
        self.transaction_receipts: list[TransactionReceipt] = []
        self.metrics = RepositoryMetrics()
        self.commit_ack_hook: Callable[[str, object], None] | None = None
        self.error_classifier = classify_postgres_error

    async def discover_constraints(self) -> None:
        self.runs_owner_client_constraint = await discover_runs_constraint(self.pool)

    async def run_serializable(  # noqa: PLR0915
        self, operation: str, work: TransactionWork[T], *, max_attempts: int = 128
    ) -> T:
        deadline = time.monotonic() + 30
        for attempt in range(1, max_attempts + 1):
            acquire_started = time.perf_counter()
            try:
                async with self.pool.acquire() as conn:
                    connection = cast(asyncpg.Connection, conn)
                    self.metrics.acquire_ms.append((time.perf_counter() - acquire_started) * 1000)
                    transaction_started = time.perf_counter()
                    async with connection.transaction():
                        await connection.execute(self.isolation_sql)
                        isolation = await connection.fetchval("SHOW transaction_isolation")
                        if isolation != "serializable":
                            raise IsolationViolation(str(isolation))
                        backend_pid = await connection.fetchval("SELECT pg_backend_pid()")
                        assert isinstance(backend_pid, int)
                        receipt = TransactionReceipt(
                            operation,
                            attempt,
                            backend_pid,
                            isolation,
                        )
                        result = await work(connection, receipt)
                    if self.commit_ack_hook is not None:
                        self.commit_ack_hook(operation, result)
                    self.metrics.transaction_ms.append(
                        (time.perf_counter() - transaction_started) * 1000
                    )
                    self.transaction_receipts.append(receipt)
                    return result
            except IsolationViolation:
                raise
            except Exception as exc:
                retry = self.error_classifier(exc, self.runs_owner_client_constraint)
                if not retry.retryable or attempt == max_attempts or time.monotonic() >= deadline:
                    raise
                self.metrics.retries[retry.metric] = self.metrics.retries.get(retry.metric, 0) + 1
                await asyncio.sleep(min(attempt / 1000, 0.02))
        raise AssertionError("bounded retry loop exhausted")

    async def configure_quotas(
        self, principals: Iterable[str], policy: QuotaPolicy = QuotaPolicy()
    ) -> None:
        caps = policy.shard_caps()

        async def configure(conn: asyncpg.Connection, receipt: TransactionReceipt) -> None:
            for principal in principals:
                await conn.execute(
                    "INSERT INTO c14_x4.principal_guards(principal_key) VALUES($1) "
                    "ON CONFLICT ON CONSTRAINT x4_principal_guard_uq DO NOTHING",
                    principal,
                )
                for scope, subject in (("global", "*"), ("principal", principal)):
                    await conn.executemany(
                        "INSERT INTO c14_x4.quota_shards"
                        "(scope,subject,shard,cap_objects,cap_bytes) VALUES($1,$2,$3,$4,$5) "
                        "ON CONFLICT ON CONSTRAINT x4_quota_shard_uq DO NOTHING",
                        [(scope, subject, cap.shard, cap.objects, cap.bytes) for cap in caps],
                    )

        await self.run_serializable("configure-quotas", configure)

    async def prepare(  # noqa: C901, PLR0915
        self, request: PrepareRequest, *, replace: bool = False
    ) -> PreparedReceipt:
        limit = 65_536 if request.kind is PreparedKind.DEFINITION else 16_384
        if not request.payload or len(request.payload) > limit:
            raise ValueError("prepared input size outside qualification bound")
        generation_id = uuid4()

        async def stage(conn: asyncpg.Connection, receipt: TransactionReceipt) -> PreparedReceipt:
            await conn.fetchrow(
                "SELECT id FROM c14_x4.principal_guards WHERE principal_key=$1 FOR UPDATE",
                request.principal,
            )
            logical = await conn.fetchrow(
                "SELECT * FROM c14_x4.logical_keys WHERE principal_key=$1 AND kind=$2 "
                "AND digest=$3 FOR UPDATE",
                request.principal,
                request.kind,
                request.digest,
            )
            if logical is None:
                logical = await conn.fetchrow(
                    "INSERT INTO c14_x4.logical_keys(principal_key,kind,digest) "
                    "VALUES($1,$2,$3) RETURNING *",
                    request.principal,
                    request.kind,
                    request.digest,
                )
            assert logical is not None
            current = logical["current_generation_id"]
            staged = logical["staged_generation_id"]
            generation_no, shard = logical["next_generation"], generation_id.int % 16
            if current is not None and not replace:
                current_row = await conn.fetchrow(
                    "SELECT state,payload FROM c14_x4.generations WHERE id=$1", current
                )
                if (
                    current_row is not None
                    and current_row["state"] == "committed"
                    and current_row["payload"] is not None
                ):
                    return await self._prepared(conn, current)
            if staged is not None:
                staged_row = await conn.fetchrow(
                    "SELECT * FROM c14_x4.generations WHERE id=$1 FOR UPDATE", staged
                )
                now = await conn.fetchval("SELECT clock_timestamp()")
                assert staged_row is not None and now is not None
                if staged_row["state"] == "staged" and staged_row["base_expiry"] > now:
                    return await self._prepared(conn, staged)
                if staged_row["state"] == "staged":
                    shards = shard, staged_row["quota_shard"]
                    await lock_quota_rows(conn, [(request.principal, s) for s in shards])
                    await move_quota_rows(conn, [(staged_row, "staged", "expired")])
                    await conn.execute(
                        "UPDATE c14_x4.generations SET state='expired',payload=NULL WHERE id=$1",
                        staged,
                    )
            await quota_add(conn, request.principal, shard, len(request.payload), "staged")
            base_expiry = await conn.fetchval(
                "SELECT date_trunc('hour', clock_timestamp()) + interval '48 hours'"
            )
            assert base_expiry is not None
            await conn.execute(
                "INSERT INTO c14_x4.generations"
                "(id,logical_key_id,generation_no,principal_key,kind,digest,size_bytes,state,"
                "staged_at,base_expiry,quota_shard) "
                "VALUES($1,$2,$3,$4,$5,$6,$7,'staged',clock_timestamp(),$8,$9)",
                generation_id,
                logical["id"],
                generation_no,
                request.principal,
                request.kind,
                request.digest,
                len(request.payload),
                base_expiry,
                shard,
            )
            await conn.execute(
                "UPDATE c14_x4.logical_keys SET staged_generation_id=$2,next_generation=$3 "
                "WHERE id=$1",
                logical["id"],
                generation_id,
                generation_no + 1,
            )
            return PreparedReceipt(
                request.principal,
                request.kind,
                request.digest,
                len(request.payload),
                base_expiry,
                str(generation_id),
                generation_no,
                shard,
            )

        staged_receipt = await self.run_serializable("prepare-stage", stage)
        if await self.buffer_generation(staged_receipt.generation_id) is not None:
            return staged_receipt

        async def commit(conn: asyncpg.Connection, receipt: TransactionReceipt) -> PreparedReceipt:
            generation = UUID(staged_receipt.generation_id)
            await conn.fetchval(
                "SELECT id FROM c14_x4.logical_keys WHERE id=(SELECT logical_key_id FROM "
                "c14_x4.generations WHERE id=$1) FOR UPDATE",
                generation,
            )
            row = await conn.fetchrow(
                "SELECT * FROM c14_x4.generations WHERE id=$1 FOR UPDATE", generation
            )
            assert row is not None
            if row["state"] == "committed":
                return await self._prepared(conn, row["id"])
            if (
                row["state"] != "staged"
                or row["digest"] != request.digest
                or row["size_bytes"] != len(request.payload)
            ):
                raise ValueError("staged generation identity changed")
            await move_quota_rows(conn, [(row, "staged", "committed")])
            await conn.execute(
                "UPDATE c14_x4.generations SET payload=$2,state='committed' WHERE id=$1",
                row["id"],
                request.payload,
            )
            await conn.execute(
                "UPDATE c14_x4.logical_keys SET current_generation_id=$2,staged_generation_id=NULL "
                "WHERE id=$1",
                row["logical_key_id"],
                row["id"],
            )
            return staged_receipt

        return await self.run_serializable("prepare-commit", commit)

    async def _prepared(self, conn: asyncpg.Connection, generation_id: UUID) -> PreparedReceipt:
        row = await conn.fetchrow("SELECT * FROM c14_x4.generations WHERE id=$1", generation_id)
        assert row is not None
        return PreparedReceipt(
            row["principal_key"],
            PreparedKind(row["kind"]),
            row["digest"],
            row["size_bytes"],
            row["base_expiry"],
            str(row["id"]),
            row["generation_no"],
            row["quota_shard"],
        )

    async def accept(  # noqa: C901, PLR0915
        self, request: AcceptanceRequest
    ) -> AcceptanceReceipt:
        async def write(  # noqa: C901, PLR0912, PLR0915
            conn: asyncpg.Connection, receipt: TransactionReceipt
        ) -> AcceptanceReceipt:
            if not await conn.fetchval("SELECT open FROM c14_x4.authority_state"):
                raise RuntimeError("authority is closed")
            existing = await conn.fetchrow(
                "SELECT id FROM public.runs WHERE owner=$1 AND client_key=$2",
                request.owner,
                request.client_key,
            )
            if existing is not None:
                old = await self._acceptance(conn, existing["id"])
                fingerprint = await conn.fetchval(
                    "SELECT intent_fingerprint FROM c14_x4.acceptances WHERE run_id=$1",
                    existing["id"],
                )
                if old is None or fingerprint != request.fingerprint:
                    raise ClientKeyConflict(request.client_key)
                return old
            lock_started = time.perf_counter()
            locked = await conn.fetch(
                "SELECT * FROM c14_x4.generations WHERE id=ANY($1::uuid[]) ORDER BY id FOR UPDATE",
                [UUID(item.generation_id) for item in request.inputs],
            )
            self.metrics.lock_ms.append((time.perf_counter() - lock_started) * 1000)
            if len(locked) != len({item.generation_id for item in request.inputs}):
                raise ValueError("missing generation")
            by_id = {str(row["id"]): row for row in locked}
            if any(
                by_id[item.generation_id]["state"] != "committed"
                or by_id[item.generation_id]["revoked_at"] is not None
                or by_id[item.generation_id]["digest"] != item.digest
                or by_id[item.generation_id]["size_bytes"] != item.size
                for item in request.inputs
            ):
                raise ValueError("accepted input is not the exact committed generation")
            moved = [(r, "committed", "held") for r in locked if not r["active_holds"]]
            await move_quota_rows(conn, moved)
            t0 = await conn.fetchval("SELECT clock_timestamp()")
            await conn.execute(
                "INSERT INTO public.runs(id,owner,client_key,benchmark,case_count,client_version,"
                "canceled,created_at,last_activity_at,detached) "
                "VALUES($1,$2,$3,$4,1,'x4',false,$5,$5,false)",
                request.run_id,
                request.owner,
                request.client_key,
                request.benchmark,
                t0,
            )
            await conn.execute(
                "INSERT INTO public.run_candidates(run_id,index,name,state,stop_owed) "
                "VALUES($1,0,$2,'pending',false)",
                request.run_id,
                request.candidate_name,
            )
            t_read = t0 + __import__("datetime").timedelta(seconds=57_690)
            t_cleanup = t0 + __import__("datetime").timedelta(hours=48)
            await conn.execute(
                "INSERT INTO c14_x4.acceptances VALUES($1,$2,$3,$4,$5,$6,1)",
                request.run_id,
                request.owner,
                request.fingerprint,
                t0,
                t_read,
                t_cleanup,
            )
            authority = await conn.fetchrow("SELECT * FROM c14_x4.authority_state")
            assert authority is not None
            await conn.execute(
                "INSERT INTO c14_x4.claim_fences(run_id,candidate_index,incarnation,key_id) "
                "VALUES($1,0,$2,$3)",
                request.run_id,
                authority["incarnation"],
                authority["key_id"],
            )
            for item in sorted(request.inputs, key=lambda item: (item.router_binding, item.kind)):
                await conn.execute(
                    "INSERT INTO c14_x4.bindings"
                    "(run_id,candidate_index,router_binding,kind,generation_id,digest,size_bytes) "
                    "VALUES($1,0,$2,$3,$4,$5,$6)",
                    request.run_id,
                    item.router_binding,
                    item.kind,
                    UUID(item.generation_id),
                    item.digest,
                    item.size,
                )
            for row in locked:
                await conn.execute(
                    "INSERT INTO c14_x4.holds(run_id,generation_id,hold_until) VALUES($1,$2,$3)",
                    request.run_id,
                    row["id"],
                    t_cleanup,
                )
                await conn.execute(
                    "UPDATE c14_x4.generations SET active_holds=active_holds+1 WHERE id=$1",
                    row["id"],
                )
            result = await self._acceptance(conn, request.run_id)
            assert result is not None
            return result

        return await self.run_serializable("accept", write)

    async def reconcile_acceptance(self, request: AcceptanceRequest) -> AcceptanceReceipt | None:
        async def read(
            conn: asyncpg.Connection, receipt: TransactionReceipt
        ) -> AcceptanceReceipt | None:
            winner = await conn.fetchrow(
                "SELECT id FROM public.runs WHERE owner=$1 AND client_key=$2",
                request.owner,
                request.client_key,
            )
            if winner is None:
                return None
            fingerprint = await conn.fetchval(
                "SELECT intent_fingerprint FROM c14_x4.acceptances WHERE run_id=$1", winner["id"]
            )
            if fingerprint is None:
                return None
            if fingerprint != request.fingerprint:
                raise ClientKeyConflict(request.client_key)
            return await self._acceptance(conn, winner["id"])

        return await self.run_serializable("reconcile-acceptance", read)

    async def reconcile_unknown_acceptance(
        self, request: AcceptanceRequest, *, attempts: int = 3
    ) -> AcceptanceReceipt:
        for attempt in range(attempts):
            receipt = await self.reconcile_acceptance(request)
            if receipt is not None:
                return receipt
            if attempt + 1 < attempts:
                await asyncio.sleep(0)
        raise UnknownCommitOutcome(request.client_key)

    async def _acceptance(self, conn: asyncpg.Connection, run_id: str) -> AcceptanceReceipt | None:
        row = await conn.fetchrow("SELECT * FROM c14_x4.acceptances WHERE run_id=$1", run_id)
        if row is None:
            return None
        bindings = await conn.fetch(
            "SELECT * FROM c14_x4.bindings WHERE run_id=$1 ORDER BY id", run_id
        )
        holds = await conn.fetch("SELECT * FROM c14_x4.holds WHERE run_id=$1 ORDER BY id", run_id)
        epoch = await conn.fetchval(
            "SELECT current_epoch FROM c14_x4.claim_fences WHERE run_id=$1 AND candidate_index=0",
            run_id,
        )
        assert epoch is not None
        return acceptance_receipt(run_id, row, bindings, holds, epoch)

    async def buffer_generation(self, generation_id: str) -> bytes | None:
        return await buffered_generation(self.pool, generation_id, self.metrics)

    fake_pg_error = staticmethod(FakePostgresError)
