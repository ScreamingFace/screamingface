"""The steps of a claim fence transaction over the C14 authority's rows (Unit 6).

FEATURE: Unit 6 prepared Router inputs. `runs/prepared_authority.py` composes these steps into
its begin, confirm, authorize and read transactions; nothing else imports them. The SQL is the
C14 X5 qualification's (`tests/qualification/c14_x5/x5_pg_profiles.py`) on the frozen schema.

INVARIANT (lock order): a Run's Run and Candidate rows, then the admission, slot and fence rows,
in one statement, before any decision; a read then takes its generation `FOR SHARE`, after them,
so it is serialized against the input sweep (which locks that generation `FOR UPDATE`).
INVARIANT: every step runs in the caller's transaction and reads after the locks it needs, so a
commit that won a lock first is seen (READ COMMITTED).
INVARIANT: the authority row carries the singleton ``authority_state``; with no such row, no
authority row exists and every step refuses.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Final, Literal
from uuid import UUID, uuid4

from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.runs.prepared_input_quota import SCHEMA

Row = dict[str, Any]
Operation = Literal["begin_mint", "begin_retry", "begin_confirm", "release"]

# The fields every locked authority row carries, after the kind-specific ones.
_HEAD: Final = (
    "a.admission_id, a.topic, a.intent_fingerprint, a.t_read, a.t_cleanup, "
    "a.terminal_kind AS admission_terminal_kind, a.terminal_at AS admission_terminal_at, "
    "f.slot_index, f.current_epoch, f.epoch_high_water, f.op_seq, f.current_claim_id, "
    "f.current_worker, f.terminal_reason, f.terminal_at, s.open AS authority_open, "
    "s.incarnation AS authority_incarnation, s.key_id AS authority_key_id "
    f"FROM {SCHEMA}.admission_decisions a "
)
_TAIL: Final = (
    f"JOIN {SCHEMA}.admission_slots sl ON sl.admission_id = a.admission_id "
    "AND sl.slot_index = $2 "
    f"JOIN {SCHEMA}.claim_fences f ON f.admission_id = a.admission_id AND f.slot_index = $2 "
    f"CROSS JOIN {SCHEMA}.authority_state s "
)
_LOCK_RUN: Final = (
    "SELECT 'run' AS admission_kind, r.canceled, r.stopped_by, c.state AS candidate_state, "
    f"{_HEAD}JOIN public.runs r ON r.id = a.run_id "
    f"JOIN public.run_candidates c ON c.run_id = r.id AND c.index = $2 {_TAIL}"
    "WHERE a.admission_id = $1 AND a.admission_kind = 'run' FOR UPDATE OF r, c, a, sl, f"
)
_LOCK_GET: Final = (
    "SELECT 'get' AS admission_kind, FALSE AS canceled, NULL::text AS stopped_by, "
    f"NULL::text AS candidate_state, {_HEAD}{_TAIL}"
    "WHERE a.admission_id = $1 AND a.admission_kind = 'get' AND $2 = 0 FOR UPDATE OF a, sl, f"
)
_SLOT: Final = "WHERE admission_id = $1 AND slot_index = $2"


async def _one(conn: BaseDBAsyncClient, sql: str, values: Sequence[object]) -> Row | None:
    rows = await conn.execute_query_dict(sql, list(values))
    return rows[0] if rows else None


async def slot_of_topic(conn: BaseDBAsyncClient, topic: str) -> tuple[UUID, int] | None:
    """The admission and slot a claimed topic runs: a GET's own topic, or a Run Candidate's."""
    found = await _one(
        conn,
        f"SELECT admission_id, 0 AS slot_index FROM {SCHEMA}.admission_decisions "
        "WHERE topic = $1 AND admission_kind = 'get' "
        f"UNION ALL SELECT a.admission_id, c.index FROM {SCHEMA}.admission_decisions a "
        "JOIN public.run_candidates c ON c.run_id = a.run_id "
        "WHERE c.topic = $1 AND a.admission_kind = 'run'",
        [topic],
    )
    return None if found is None else (found["admission_id"], int(found["slot_index"]))


async def lock_authority(conn: BaseDBAsyncClient, admission_id: UUID, slot: int) -> Row | None:
    """Lock the slot's authority row and return it, or None: no such slot, fence or authority."""
    kind = await _one(
        conn,
        f"SELECT admission_kind FROM {SCHEMA}.admission_decisions WHERE admission_id = $1",
        [admission_id],
    )
    if kind is None or kind["admission_kind"] not in ("run", "get"):
        return None
    sql = _LOCK_RUN if kind["admission_kind"] == "run" else _LOCK_GET
    return await _one(conn, sql, [admission_id, slot])


async def grant_record(
    conn: BaseDBAsyncClient, admission_id: UUID, slot: int, claim_id: UUID
) -> Row | None:
    """The claim's recorded grant on the slot, or None."""
    return await _one(
        conn,
        f"SELECT * FROM {SCHEMA}.claim_grants {_SLOT} AND claim_id = $3",
        [admission_id, slot, claim_id],
    )


async def any_revoked(conn: BaseDBAsyncClient, admission_id: UUID, slot: int) -> bool:
    """Whether a generation bound to the slot has been revoked."""
    found = await _one(
        conn,
        f"SELECT 1 AS revoked FROM {SCHEMA}.input_bindings b JOIN {SCHEMA}.generations g "
        "ON g.id = b.generation_id WHERE b.admission_id = $1 AND b.slot_index = $2 "
        "AND g.revoked_at IS NOT NULL LIMIT 1",
        [admission_id, slot],
    )
    return found is not None


async def released_elsewhere(
    conn: BaseDBAsyncClient, admission_id: UUID, slot: int, claim_id: UUID
) -> bool:
    """Whether a claim other than ``claim_id`` has a granted release on the slot.

    INVARIANT: read under the slot's fence lock, which every release decision also takes, so a
    release cannot land between this check and begin's mint.
    """
    found = await _one(
        conn,
        f"SELECT 1 AS released FROM {SCHEMA}.authority_decisions WHERE admission_id = $1 "
        "AND slot_index = $2 AND operation = 'release' AND decision = 'granted' "
        "AND claim_id IS DISTINCT FROM $3 LIMIT 1",
        [admission_id, slot, claim_id],
    )
    return found is not None


async def decide(
    conn: BaseDBAsyncClient,
    row: Row,
    operation: Operation,
    decision: str,
    claim_id: UUID | None,
    epoch: int | None,
    now: datetime,
) -> None:
    """Record one decision on the slot, next in its total order (``op_seq``)."""
    admission_id, slot, seq = row["admission_id"], row["slot_index"], int(row["op_seq"]) + 1
    await conn.execute_query(
        f"UPDATE {SCHEMA}.claim_fences SET op_seq = $3 {_SLOT}", [admission_id, slot, seq]
    )
    await conn.execute_query(
        f"INSERT INTO {SCHEMA}.authority_decisions (admission_id, slot_index, op_seq, operation, "
        "claim_id, epoch, decision, authority_at, incarnation, key_id) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
        [
            admission_id,
            slot,
            seq,
            operation,
            claim_id,
            epoch,
            decision,
            now,
            row["authority_incarnation"],
            row["authority_key_id"],
        ],
    )
    # WHY: a second decision in this transaction must follow this one.
    row["op_seq"] = seq


async def mint(
    conn: BaseDBAsyncClient,
    row: Row,
    claim_id: UUID,
    worker: str,
    fingerprint: str,
    now: datetime,
) -> Row:
    """Make ``claim_id`` the fence's current claim at a new epoch, and record its minted grant.

    INVARIANT: the new epoch is above every epoch the fence ever granted, so every earlier claim
    is superseded from this commit on.
    """
    admission_id, slot = row["admission_id"], row["slot_index"]
    epoch = max(int(row["current_epoch"]), int(row["epoch_high_water"])) + 1
    event_id = uuid4()
    await conn.execute_query(
        f"UPDATE {SCHEMA}.claim_fences SET current_epoch = $3, epoch_high_water = $3, "
        f"current_claim_id = $4, current_worker = $5 {_SLOT}",
        [admission_id, slot, epoch, claim_id, worker],
    )
    await conn.execute_query(
        f"INSERT INTO {SCHEMA}.claim_grants (admission_id, slot_index, claim_id, worker, "
        "capability_fingerprint, granted_epoch, incarnation, key_id, cutoff, state, "
        "authority_event_id, created_at) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'minted', $10, $11)",
        [
            admission_id,
            slot,
            claim_id,
            worker,
            fingerprint,
            epoch,
            row["authority_incarnation"],
            row["authority_key_id"],
            row["t_read"],
            event_id,
            now,
        ],
    )
    payload = json.dumps({"claim_id": str(claim_id), "epoch": epoch})
    await conn.execute_query(
        f"INSERT INTO {SCHEMA}.authority_events (event_id, admission_id, slot_index, kind, "
        "payload) VALUES ($1, $2, $3, 'begin_mint', $4::jsonb)",
        [event_id, admission_id, slot, payload],
    )
    row.update(current_epoch=epoch, epoch_high_water=epoch, current_claim_id=claim_id)
    minted = await grant_record(conn, admission_id, slot, claim_id)
    assert minted is not None
    return minted


async def set_grant_state(
    conn: BaseDBAsyncClient,
    record: Row,
    state: str,
    confirmed_at: datetime | None,
) -> None:
    """Write a recorded grant's state and confirmation stamp."""
    await conn.execute_query(
        f"UPDATE {SCHEMA}.claim_grants SET state = $2, confirmed_at = $3 WHERE id = $1",
        [record["id"], state, confirmed_at],
    )


async def bound_sources(
    conn: BaseDBAsyncClient, admission_id: UUID, slot: int, refs: Sequence[tuple[str, str]]
) -> dict[tuple[str, str], Row]:
    """Each requested (binding, kind) the slot durably binds, with its generation's digest and
    revocation."""
    if not refs:
        return {}
    rows = await conn.execute_query_dict(
        "SELECT b.router_binding, b.input_kind, b.generation_id, g.digest, g.revoked_at "
        f"FROM {SCHEMA}.input_bindings b JOIN {SCHEMA}.generations g ON g.id = b.generation_id "
        "WHERE b.admission_id = $1 AND b.slot_index = $2 "
        "AND (b.router_binding, b.input_kind) IN "
        "(SELECT * FROM unnest($3::text[], $4::text[]))",
        [admission_id, slot, [ref[0] for ref in refs], [ref[1] for ref in refs]],
    )
    return {(row["router_binding"], row["input_kind"]): row for row in rows}


async def generation_group(
    conn: BaseDBAsyncClient, admission_id: UUID, slot: int, generation_id: UUID
) -> list[Row]:
    """Every durable binding of the slot on one generation, that generation locked `FOR SHARE`.

    Each row carries the generation's stored facts and its hold's end, ``hold_until``.
    WHY no clock here: the lock may wait, so the caller reads its clock once this returns.
    """
    return await conn.execute_query_dict(
        "SELECT b.router_binding, b.input_kind, b.generation_id, g.kind, g.digest, g.codec, "
        "g.size_bytes, g.payload, g.state, g.revoked_at, h.hold_until, "
        f"EXISTS (SELECT 1 FROM {SCHEMA}.tombstones t WHERE t.generation_id = g.id) "
        f"AS tombstoned FROM {SCHEMA}.input_bindings b "
        f"JOIN {SCHEMA}.generations g ON g.id = b.generation_id "
        f"JOIN {SCHEMA}.input_holds h ON h.admission_id = b.admission_id "
        "AND h.generation_id = b.generation_id AND h.input_kind = b.input_kind "
        "WHERE b.admission_id = $1 AND b.slot_index = $2 AND b.generation_id = $3 "
        "ORDER BY b.router_binding, b.input_kind FOR SHARE OF g",
        [admission_id, slot, generation_id],
    )


__all__ = [
    "Operation",
    "Row",
    "any_revoked",
    "bound_sources",
    "decide",
    "generation_group",
    "grant_record",
    "lock_authority",
    "mint",
    "set_grant_state",
    "slot_of_topic",
]
