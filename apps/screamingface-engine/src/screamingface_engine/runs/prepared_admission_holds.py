"""The rows every prepared admission writes, a root GET's or a Run's (C14, Unit 6).

FEATURE: Unit 6 prepared Router inputs. An admission reads the authority, locks the current
generation of each source its caller holds, writes a slot with its claim fence for each run that
reads prepared inputs, one retention hold per generation, and each slot's bindings.
INVARIANT: no request opens the authority. It is seeded and recovered under control; a missing or
closed one, or one under another key, refuses as an outage.
INVARIANT (lock order): logical keys, then generations, each by id, then quota shards in their own
order, as the sweep takes them.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.runs.prepared_input_quota import SCHEMA, lock_shards, shift
from screamingface_engine.runs.prepared_input_rows import digest
from screamingface_engine.world.router_prepared_input import SourceBinding

Row = dict[str, Any]
# The held generation of each source, by kind and digest.
type Generations = dict[tuple[str, str], Row]


class AdmissionRefusal(StrEnum):
    """Why an admission was not written; nothing it would have written stands."""

    DUPLICATE = "duplicate"
    CANCELED = "canceled"
    EXPIRED = "expired"
    AUTHORITY_UNAVAILABLE = "authority_unavailable"
    INPUT_UNAVAILABLE = "input_unavailable"


class AdmissionRefused(Exception):
    def __init__(self, refusal: AdmissionRefusal) -> None:
        super().__init__(f"the prepared admission was refused: {refusal}")
        self.refusal = refusal


async def open_authority(conn: BaseDBAsyncClient, key_id: str) -> Row:
    """The authority, shared-locked, when it is open under ``key_id``; it is never written here."""
    rows = await conn.execute_query_dict(
        f"SELECT incarnation, key_id, open FROM {SCHEMA}.authority_state FOR SHARE"
    )
    if not rows or not rows[0]["open"] or rows[0]["key_id"] != key_id:
        raise AdmissionRefused(AdmissionRefusal.AUTHORITY_UNAVAILABLE)
    return rows[0]


async def held_generations(
    conn: BaseDBAsyncClient, principal_key: str, sources: Iterable[SourceBinding], now: datetime
) -> Generations:
    """The current generation of each source, by kind and digest, locked for its hold.

    Raises:
        AdmissionRefused: ``INPUT_UNAVAILABLE``: a source the caller has no committed, unexpired
            and unrevoked generation of.
    """
    wanted = sorted({(source.kind, source.sha256) for source in sources})
    keys = await conn.execute_query_dict(
        f"SELECT current_generation_id FROM {SCHEMA}.logical_keys WHERE principal_key = $1 "
        "AND (kind, digest) IN (SELECT * FROM unnest($2::text[], $3::text[])) "
        "ORDER BY id FOR SHARE",
        [principal_key, [kind for kind, _ in wanted], [digest(h) for _, h in wanted]],
    )
    rows = await conn.execute_query_dict(
        "SELECT id, kind, digest, state, base_expiry, revoked_at "
        f"FROM {SCHEMA}.generations WHERE id = ANY($1::uuid[]) ORDER BY id FOR UPDATE",
        [[key["current_generation_id"] for key in keys]],
    )
    held = {
        (row["kind"], row["digest"].removeprefix("sha256:")): row
        for row in rows
        if row["state"] == "committed" and now < row["base_expiry"] and row["revoked_at"] is None
    }
    if sorted(held) != wanted:
        raise AdmissionRefused(AdmissionRefusal.INPUT_UNAVAILABLE)
    return held


async def write_slot(
    conn: BaseDBAsyncClient,
    admission_id: UUID,
    kind: Literal["get", "run"],
    slot: int,
    authority: Row,
) -> None:
    """One slot of the admission, with its claim fence under the authority it was admitted by."""
    await conn.execute_query(
        f"INSERT INTO {SCHEMA}.admission_slots (admission_id, admission_kind, slot_index) "
        "VALUES ($1, $2, $3)",
        [admission_id, kind, slot],
    )
    await conn.execute_query(
        f"INSERT INTO {SCHEMA}.claim_fences (admission_id, slot_index, incarnation, key_id) "
        "VALUES ($1, $2, $3, $4)",
        [admission_id, slot, authority["incarnation"], authority["key_id"]],
    )


async def hold(
    conn: BaseDBAsyncClient,
    admission_id: UUID,
    owner: str,
    hold_until: datetime,
    generations: Generations,
) -> None:
    """One hold per generation until the cleanup; a first hold moves its charge to held."""
    first: list[Row] = []
    for generation in sorted(generations.values(), key=lambda row: row["id"]):
        (counted,) = await conn.execute_query_dict(
            f"UPDATE {SCHEMA}.generations SET active_holds = active_holds + 1 WHERE id = $1 "
            "RETURNING active_holds, size_bytes, quota_shard",
            [generation["id"]],
        )
        await conn.execute_query(
            f"INSERT INTO {SCHEMA}.input_holds (admission_id, generation_id, principal_key, "
            "input_kind, hold_until) VALUES ($1, $2, $3, $4, $5)",
            [admission_id, generation["id"], owner, generation["kind"], hold_until],
        )
        if counted["active_holds"] == 1:
            first.append(counted)
    if first:
        await lock_shards(conn, owner, {row["quota_shard"] for row in first})
    for row in first:
        await shift(
            conn, owner, row["quota_shard"], row["size_bytes"], source="committed", target="held"
        )


async def bind(
    conn: BaseDBAsyncClient,
    admission_id: UUID,
    slot: int,
    sources: Iterable[SourceBinding],
    generations: Generations,
) -> None:
    """Each source of the slot, bound to its held generation."""
    for source in sources:
        await conn.execute_query(
            f"INSERT INTO {SCHEMA}.input_bindings (admission_id, slot_index, router_binding, "
            "input_kind, generation_id) VALUES ($1, $2, $3, $4, $5)",
            [admission_id, slot, source.binding, source.kind]
            + [generations[source.kind, source.sha256]["id"]],
        )


__all__ = [
    "AdmissionRefusal",
    "AdmissionRefused",
    "Generations",
    "Row",
    "bind",
    "held_generations",
    "hold",
    "open_authority",
    "write_slot",
]
