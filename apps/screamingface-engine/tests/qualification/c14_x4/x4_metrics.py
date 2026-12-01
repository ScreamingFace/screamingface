from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast
from uuid import UUID

import asyncpg
from x4_journal import JournalEvent
from x4_models import RepositoryMetrics, TransactionReceipt


async def close_pool_bounded(pool: asyncpg.Pool) -> None:
    try:
        await asyncio.wait_for(pool.close(), timeout=5)
    except TimeoutError:
        pool.terminate()


async def discover_runs_constraint(pool: asyncpg.Pool) -> str:
    rows = await pool.fetch(
        "SELECT c.conname,array_agg(a.attname ORDER BY u.ord) columns FROM pg_constraint c "
        "JOIN pg_class t ON t.oid=c.conrelid "
        "JOIN unnest(c.conkey) WITH ORDINALITY u(attnum,ord) ON TRUE "
        "JOIN pg_attribute a ON a.attrelid=t.oid AND a.attnum=u.attnum "
        "WHERE t.oid='public.runs'::regclass AND c.contype='u' GROUP BY c.conname"
    )
    return next(row["conname"] for row in rows if list(row["columns"]) == ["owner", "client_key"])


async def buffered_generation(
    pool: asyncpg.Pool, generation_id: str, metrics: RepositoryMetrics
) -> bytes | None:
    started = time.perf_counter()
    async with pool.acquire() as conn:
        metrics.acquire_ms.append((time.perf_counter() - started) * 1000)
        payload = await conn.fetchval(
            "SELECT payload FROM c14_x4.generations WHERE id=$1", UUID(generation_id)
        )
        return None if payload is None else bytes(payload)


async def replay_authority_decisions(
    conn: asyncpg.Connection, events: list[JournalEvent], incarnation: UUID, key_id: str
) -> None:
    for event in events:
        operation = (
            "begin_mint"
            if event.kind == "grant"
            else "terminal"
            if event.kind == "terminal"
            else event.data.get("operation")
            if event.kind == "authority_order"
            else None
        )
        if operation is None:
            continue
        if event.kind == "terminal":
            await conn.execute(
                "INSERT INTO c14_x4.authority_events"
                "(event_id,run_id,candidate_index,kind,payload,journaled_at) "
                "VALUES($1,$2,$3,'terminal',$4::jsonb,clock_timestamp()) "
                "ON CONFLICT (event_id) DO NOTHING",
                UUID(event.event_id),
                event.data["run_id"],
                event.data["candidate"],
                json.dumps(event.data),
            )
        await conn.execute(
            "INSERT INTO c14_x4.authority_decisions"
            "(run_id,candidate_index,op_seq,operation,claim_id,epoch,decision,authority_at,"
            "incarnation,key_id) VALUES($1,$2,$3,$4,$5,$6,$7,clock_timestamp(),$8,$9) "
            "ON CONFLICT ON CONSTRAINT x4_authority_order_uq DO NOTHING",
            event.data["run_id"],
            event.data["candidate"],
            event.data["op_seq"],
            operation,
            UUID(event.data["claim_id"]) if event.kind == "grant" else None,
            event.data.get("epoch"),
            "terminal" if event.kind == "terminal" else event.data.get("decision", "granted"),
            incarnation,
            key_id,
        )


async def sweep_claim_grants(repository: Any, now: datetime) -> None:
    async def close_expired(conn: asyncpg.Connection, receipt: TransactionReceipt) -> None:
        await conn.execute(
            "UPDATE c14_x4.claim_grants g SET state='denied' FROM c14_x4.acceptances a "
            "WHERE g.run_id=a.run_id AND a.t_read<=$1 AND g.state='minted'",
            now,
        )

    await repository.run_serializable("claim-sweep", close_expired)


async def wait_barrier(barrier: tuple[asyncio.Event, asyncio.Event] | None) -> None:
    if barrier is not None:
        barrier[0].set()
        await barrier[1].wait()


@dataclass(frozen=True, slots=True)
class CapacityReceipt:
    pool_maxsize: int
    pool: dict[str, dict[str, float]]
    retries: dict[str, int]
    wal_before: dict[str, int]
    wal_after: dict[str, int]
    wal_delta: dict[str, int]
    relations: dict[str, dict[str, int]]
    vacuum_ms: dict[str, float]
    baseline: dict[str, dict[str, float]]
    post: dict[str, dict[str, float]]
    restore_duration_ms: float
    workload: dict[str, int]


def _summary(values: list[float]) -> dict[str, float]:
    ordered = sorted(values or [0.0])

    def percentile(value: float) -> float:
        return ordered[min(len(ordered) - 1, int((len(ordered) - 1) * value))]

    quantiles = (("p50", 0.5), ("p95", 0.95), ("p99", 0.99))
    return {name: percentile(value) for name, value in quantiles} | {"max": ordered[-1]}


async def measure_runs_queries(pool: asyncpg.Pool, *, samples: int) -> dict[str, dict[str, float]]:
    queries = {
        "get": "SELECT * FROM public.runs WHERE id='run_x4_seed'",
        "summary": (
            "SELECT r.id,r.owner,r.client_key,count(c.id) FROM public.runs r "
            "LEFT JOIN public.run_candidates c ON c.run_id=r.id "
            "WHERE r.id='run_x4_seed' GROUP BY r.id"
        ),
        "due": (
            "SELECT id FROM public.runs WHERE deadline_at<=clock_timestamp() "
            "AND stopped_by IS NULL ORDER BY deadline_at LIMIT 100"
        ),
    }
    measurements: dict[str, list[float]] = {name: [] for name in queries}
    async with pool.acquire() as conn:
        for name, query in queries.items():
            for _ in range(samples):
                started = time.perf_counter()
                await conn.fetch(query)
                measurements[name].append((time.perf_counter() - started) * 1000)
    return {name: _summary(values) for name, values in measurements.items()}


async def _relation_stats(conn: asyncpg.Connection, relation: str) -> dict[str, int]:
    row = await conn.fetchrow(
        "SELECT pg_relation_size($1::regclass) AS heap_bytes,"
        "pg_indexes_size($1::regclass) AS index_bytes,"
        "pg_total_relation_size($1::regclass) AS total_bytes,"
        "CASE WHEN c.reltoastrelid=0 THEN 0 ELSE pg_total_relation_size(c.reltoastrelid) END "
        "AS toast_bytes,COALESCE(s.n_dead_tup,0) AS dead_tuples "
        "FROM pg_class c LEFT JOIN pg_stat_user_tables s ON s.relid=c.oid "
        "WHERE c.oid=$1::regclass",
        relation,
    )
    assert row is not None
    return {str(name): int(value) for name, value in row.items()}


async def collect_capacity_receipt(
    pool: asyncpg.Pool,
    metrics: RepositoryMetrics,
    *,
    pool_maxsize: int,
    baseline: dict[str, dict[str, float]],
    post: dict[str, dict[str, float]],
    restore_duration_ms: float,
    wal_before: dict[str, int],
    workload: dict[str, int],
) -> CapacityReceipt:
    vacuum_ms: dict[str, float] = {}
    async with pool.acquire() as conn:
        connection = cast(asyncpg.Connection, conn)
        relation_names = [
            row["name"]
            for row in await connection.fetch(
                "SELECT schemaname||'.'||tablename name FROM pg_tables "
                "WHERE schemaname='c14_x4' OR "
                "(schemaname='public' AND tablename IN ('runs','run_candidates')) ORDER BY 1"
            )
        ]
        await connection.execute("SELECT pg_stat_force_next_flush()")
        wal_row = await connection.fetchrow("SELECT wal_records,wal_fpi,wal_bytes FROM pg_stat_wal")
        for _ in range(20):
            if wal_row is not None and int(wal_row["wal_records"]) > wal_before["wal_records"]:
                break
            await asyncio.sleep(0.05)
            wal_row = await connection.fetchrow(
                "SELECT wal_records,wal_fpi,wal_bytes FROM pg_stat_wal"
            )
        archive = await connection.fetchrow(
            "SELECT archived_count,current_setting('wal_segment_size') AS segment "
            "FROM pg_stat_archiver"
        )
        background = await connection.fetchrow(
            "SELECT checkpoints_timed,checkpoints_req FROM pg_stat_bgwriter"
        )
        assert wal_row is not None and archive is not None and background is not None
        relations = {
            relation: await _relation_stats(connection, relation) for relation in relation_names
        }
        for relation in relation_names:
            started = time.perf_counter()
            await connection.execute(f"VACUUM (ANALYZE) {relation}")
            vacuum_ms[relation] = (time.perf_counter() - started) * 1000
            post_vacuum = await _relation_stats(connection, relation)
            relations[relation].update(
                {f"post_vacuum_{name}": value for name, value in post_vacuum.items()}
            )
    segment_bytes = int(str(archive["segment"]).split("MB")[0]) * 1024 * 1024
    wal_after: dict[str, int] = {
        **{name: int(value) for name, value in dict(wal_row).items()},
        "archived_bytes": int(archive["archived_count"]) * segment_bytes,
        **{name: int(value) for name, value in dict(background).items()},
    }
    wal_delta = {
        name: wal_after[name] - wal_before.get(name, 0)
        for name in ("wal_records", "wal_fpi", "wal_bytes")
    }
    pool_metrics = {
        "acquire_ms": _summary(metrics.acquire_ms),
        "transaction_ms": _summary(metrics.transaction_ms),
        "generation_lock_ms": _summary(metrics.lock_ms),
    }
    return CapacityReceipt(
        pool_maxsize,
        pool_metrics,
        dict(metrics.retries),
        wal_before,
        wal_after,
        wal_delta,
        relations,
        vacuum_ms,
        baseline,
        post,
        restore_duration_ms,
        workload,
    )
