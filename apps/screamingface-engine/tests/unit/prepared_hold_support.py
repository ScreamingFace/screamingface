"""Admissions and input holds written straight into the C14 authority, for the sweep tests.

WHY raw rows: the sweeps are proved against the authority's own rows, so a check never depends
on the admission code that later writes them. The rows follow the frozen schema's foreign keys,
and a hold moves its generation's charge from committed to held, as admission does.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal
from uuid import UUID, uuid4

import asyncpg

SCHEMA: Final = "c14_g4_candidate_v2"
# `t_read - t0` and `t_cleanup - t0` per admission kind (C14 horizons).
READ_SPAN: Final = {"get": timedelta(seconds=115_290), "run": timedelta(seconds=230_490)}
CLEANUP_SPAN: Final = {"get": timedelta(seconds=118_890), "run": timedelta(seconds=234_090)}
# The seven tables an admission's rows live in, children first, then the decision itself.
ADMISSION_TABLES: Final = (
    "input_bindings",
    "input_holds",
    "claim_grants",
    "authority_decisions",
    "authority_events",
    "claim_fences",
    "admission_slots",
    "admission_decisions",
)

Kind = Literal["get", "run"]


@dataclass(frozen=True)
class Admission:
    admission_id: UUID
    t_cleanup: datetime


async def db_now(conn: asyncpg.Connection) -> datetime:
    now = await conn.fetchval("SELECT clock_timestamp()")
    assert isinstance(now, datetime)
    return now


async def stored_generation(
    conn: asyncpg.Connection,
    owner: str,
    data: bytes,
    *,
    base_expiry: datetime,
    kind: str = "question",
) -> UUID:
    """One committed generation and its logical key, with no quota rows: for Run sweeps only."""
    sha = "sha256:" + hashlib.sha256(data).hexdigest()
    key_id = await conn.fetchval(
        f"INSERT INTO {SCHEMA}.logical_keys (principal_key, kind, digest) "
        "VALUES ($1, $2, $3) RETURNING id",
        owner,
        kind,
        sha,
    )
    generation_id = uuid4()
    await conn.execute(
        f"INSERT INTO {SCHEMA}.generations (id, logical_key_id, generation_no, principal_key, "
        "kind, digest, size_bytes, payload, state, staged_at, base_expiry, quota_shard) "
        "VALUES ($1, $2, 1, $3, $4, $5, $6, $7, 'committed', $8, $8, $9)",
        generation_id,
        key_id,
        owner,
        kind,
        sha,
        len(data),
        data,
        base_expiry,
        generation_id.int % 16,
    )
    await conn.execute(
        f"UPDATE {SCHEMA}.logical_keys SET current_generation_id = $2 WHERE id = $1",
        key_id,
        generation_id,
    )
    return generation_id


async def admit(
    conn: asyncpg.Connection,
    owner: str,
    t0: datetime,
    holds: tuple[UUID, ...] = (),
    *,
    kind: Kind = "run",
    run_id: str | None = None,
    charged: bool = True,
) -> Admission:
    """One admission at ``t0`` holding ``holds`` on slot 0, bound to each held generation.

    ``charged``: the held generations have quota rows, whose committed charge moves to held on
    each generation's first hold.
    """
    admission_id = uuid4()
    t_cleanup = t0 + CLEANUP_SPAN[kind]
    topic = None if kind == "run" else uuid4().hex.ljust(64, "0")
    await conn.execute(
        f"INSERT INTO {SCHEMA}.admission_decisions (admission_id, admission_kind, run_id, topic, "
        "principal_key, intent_fingerprint, t0, t_read, t_cleanup, horizon_version, "
        "duplicate_until) VALUES ($1, $2, $3, $4, $5, 'fingerprint', $6, $7, $8, 1, $9)",
        admission_id,
        kind,
        run_id,
        topic,
        owner,
        t0,
        t0 + READ_SPAN[kind],
        t_cleanup,
        None if kind == "run" else t0,
    )
    await conn.execute(
        f"INSERT INTO {SCHEMA}.admission_slots (admission_id, admission_kind, slot_index) "
        "VALUES ($1, $2, 0)",
        admission_id,
        kind,
    )
    for generation_id in holds:
        await hold(conn, admission_id, owner, t_cleanup, generation_id, charged=charged)
    return Admission(admission_id, t_cleanup)


async def hold(
    conn: asyncpg.Connection,
    admission_id: UUID,
    owner: str,
    hold_until: datetime,
    generation_id: UUID,
    *,
    charged: bool = True,
) -> None:
    row = await conn.fetchrow(
        f"UPDATE {SCHEMA}.generations SET active_holds = active_holds + 1 WHERE id = $1 "
        "RETURNING kind, active_holds, size_bytes, quota_shard",
        generation_id,
    )
    assert row is not None
    await conn.execute(
        f"INSERT INTO {SCHEMA}.input_holds (admission_id, generation_id, principal_key, "
        "input_kind, hold_until) VALUES ($1, $2, $3, $4, $5)",
        admission_id,
        generation_id,
        owner,
        row["kind"],
        hold_until,
    )
    await conn.execute(
        f"INSERT INTO {SCHEMA}.input_bindings (admission_id, slot_index, router_binding, "
        "input_kind, generation_id) VALUES ($1, 0, $2, $3, $4)",
        admission_id,
        "router-" + generation_id.hex[:8],
        row["kind"],
        generation_id,
    )
    if charged and row["active_holds"] == 1:
        await conn.execute(
            f"UPDATE {SCHEMA}.quota_shards SET committed_objects = committed_objects - 1, "
            "committed_bytes = committed_bytes - $3, held_objects = held_objects + 1, "
            "held_bytes = held_bytes + $3 WHERE ((scope = 'global' AND subject = '*') "
            "OR (scope = 'principal' AND subject = $1)) AND shard = $2",
            owner,
            row["quota_shard"],
            row["size_bytes"],
        )


async def authority_rows(conn: asyncpg.Connection, admission_id: UUID) -> None:
    """A claim fence, a grant, a decision and an event on the admission's slot 0."""
    incarnation = uuid4()
    await conn.execute(
        f"INSERT INTO {SCHEMA}.claim_fences (admission_id, slot_index, current_epoch, "
        "epoch_high_water, op_seq, incarnation, key_id) VALUES ($1, 0, 1, 1, 1, $2, 'k1')",
        admission_id,
        incarnation,
    )
    await conn.execute(
        f"INSERT INTO {SCHEMA}.claim_grants (admission_id, slot_index, claim_id, worker, "
        "capability_fingerprint, granted_epoch, incarnation, key_id, cutoff, state, "
        "authority_event_id, created_at) VALUES ($1, 0, $2, 'worker-1', 'fingerprint', 1, $3, "
        "'k1', clock_timestamp(), 'active', $4, clock_timestamp())",
        admission_id,
        uuid4(),
        incarnation,
        uuid4(),
    )
    await conn.execute(
        f"INSERT INTO {SCHEMA}.authority_decisions (admission_id, slot_index, op_seq, operation, "
        "decision, authority_at, incarnation, key_id) VALUES ($1, 0, 1, 'begin', 'granted', "
        "clock_timestamp(), $2, 'k1')",
        admission_id,
        incarnation,
    )
    await conn.execute(
        f"INSERT INTO {SCHEMA}.authority_events (event_id, admission_id, slot_index, kind, "
        "payload) VALUES ($1, $2, 0, 'begin', '{}'::jsonb)",
        uuid4(),
        admission_id,
    )


async def admission_rows(conn: asyncpg.Connection, admission_id: UUID) -> dict[str, int]:
    """How many rows each admission table keeps for ``admission_id``."""
    counts: dict[str, int] = {}
    for table in ADMISSION_TABLES:
        count = await conn.fetchval(
            f"SELECT count(*) FROM {SCHEMA}.{table} WHERE admission_id = $1", admission_id
        )
        counts[table] = int(count or 0)
    return counts


__all__ = [
    "ADMISSION_TABLES",
    "CLEANUP_SPAN",
    "READ_SPAN",
    "SCHEMA",
    "Admission",
    "admission_rows",
    "admit",
    "authority_rows",
    "db_now",
    "hold",
    "stored_generation",
]
