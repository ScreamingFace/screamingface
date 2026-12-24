"""The steps of a prepared Router input transaction over the C14 authority's rows (Unit 6).

FEATURE: Unit 6 prepared Router inputs. `runs/prepared_inputs.py` composes these steps into its
reserve, commit and abort transactions; nothing else imports them.

INVARIANT: every step runs inside the caller's transaction and keeps one lock order: principal
guard -> logical key -> generation -> quota shard rows.
INVARIANT: no step deletes a committed generation. The only DELETEs remove one exact
still-staged row that never held a byte: this request's own reservation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.runs.prepared_input_quota import SCHEMA, SHARDS, lock_shards, shift
from screamingface_engine.world.router_prepared_input import InputKind

Row = dict[str, Any]


@dataclass(frozen=True, slots=True)
class StoredInput:
    """One valid stored object: what its receipt shows, and the stored expiry ``A`` itself."""

    kind: InputKind
    sha256: str
    size_bytes: int
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class Reservation:
    """This request's staged reservation: its own row, and what it charged.

    WHY ``declared``: without a ``Content-Length`` the reservation charges the kind cap.
    """

    generation_id: UUID
    logical_key_id: int
    owner: str
    kind: InputKind
    sha256: str
    size_bytes: int
    declared: bool
    quota_shard: int
    staged_at: datetime


def digest(sha256: str) -> str:
    """The stored digest of a bare 64-hex SHA-256 (the frozen ``digest`` CHECK)."""
    return "sha256:" + sha256


async def lock_key(conn: BaseDBAsyncClient, owner: str, kind: InputKind, sha256: str) -> Row:
    """Lock the owner's guard, then the logical key, creating either when missing."""

    await conn.execute_query(
        f"INSERT INTO {SCHEMA}.principal_guards (principal_key) VALUES ($1) "
        "ON CONFLICT (principal_key) DO NOTHING",
        [owner],
    )
    await conn.execute_query(
        f"SELECT id FROM {SCHEMA}.principal_guards WHERE principal_key = $1 FOR UPDATE", [owner]
    )
    identity = [owner, kind, digest(sha256)]
    await conn.execute_query(
        f"INSERT INTO {SCHEMA}.logical_keys (principal_key, kind, digest) VALUES ($1, $2, $3) "
        "ON CONFLICT ON CONSTRAINT c14_logical_key_uq DO NOTHING",
        identity,
    )
    (key,) = await conn.execute_query_dict(
        f"SELECT id, current_generation_id, next_generation FROM {SCHEMA}.logical_keys "
        "WHERE principal_key = $1 AND kind = $2 AND digest = $3 FOR UPDATE",
        identity,
    )
    return key


async def key_row(conn: BaseDBAsyncClient, key_id: int) -> Row | None:
    """Lock a logical key by id; None once the sweep dropped it as empty."""
    rows = await conn.execute_query_dict(
        f"SELECT id, current_generation_id, next_generation FROM {SCHEMA}.logical_keys "
        "WHERE id = $1 FOR UPDATE",
        [key_id],
    )
    return rows[0] if rows else None


async def generation_row(
    conn: BaseDBAsyncClient, generation_id: UUID | None, *, lock: bool = False
) -> Row | None:
    if generation_id is None:
        return None
    rows = await conn.execute_query_dict(
        "SELECT id, state, size_bytes, base_expiry, active_holds, quota_shard "
        f"FROM {SCHEMA}.generations WHERE id = $1" + (" FOR UPDATE" if lock else ""),
        [generation_id],
    )
    return rows[0] if rows else None


async def db_now(conn: BaseDBAsyncClient) -> datetime:
    """The decision clock: the database's ``clock_timestamp()``, never the App's."""
    (row,) = await conn.execute_query_dict("SELECT clock_timestamp() AS now")
    return row["now"]


def valid(generation: Row, now: datetime) -> bool:
    """Committed and before its expiry: only then does the identity lookup answer."""
    return generation["state"] == "committed" and now < generation["base_expiry"]


def stored(kind: InputKind, sha256: str, generation: Row) -> StoredInput:
    return StoredInput(kind, sha256, generation["size_bytes"], generation["base_expiry"])


async def release(conn: BaseDBAsyncClient, reservation: Reservation) -> bool:
    """Roll back this reservation: its pointer, its still-staged row and its staged charge.

    Returns False, changing nothing, when the row is no longer staged (committed or reclaimed).
    """
    await _clear_staged(conn, reservation)
    removed = await conn.execute_query_dict(
        f"DELETE FROM {SCHEMA}.generations WHERE id = $1 AND state = 'staged' "
        "AND payload IS NULL RETURNING size_bytes, quota_shard",
        [reservation.generation_id],
    )
    if not removed:
        return False
    (row,) = removed
    await lock_shards(conn, reservation.owner, {row["quota_shard"]})
    await shift(conn, reservation.owner, row["quota_shard"], row["size_bytes"], source="staged")
    return True


async def write_commit(
    conn: BaseDBAsyncClient,
    reservation: Reservation,
    key: Row,
    current: Row | None,
    committed_id: UUID,
    data: bytes,
    expires_at: datetime,
) -> None:
    """Commit ``data`` as ``committed_id`` and make it the key's current generation.

    INVARIANT: an unheld current generation past its expiry moves committed -> expired,
    still charged; a held one stays committed, charged as held; neither is deleted.
    """
    r = reservation
    retiring = None
    if current is not None and current["state"] == "committed" and current["active_holds"] == 0:
        retiring = current
    shards = {r.quota_shard, committed_id.int % SHARDS}
    if retiring is not None:
        shards.add(retiring["quota_shard"])
    await lock_shards(conn, r.owner, shards)
    if retiring is not None:
        await conn.execute_query(
            f"UPDATE {SCHEMA}.generations SET state = 'expired' WHERE id = $1", [retiring["id"]]
        )
        await shift(
            conn,
            r.owner,
            retiring["quota_shard"],
            retiring["size_bytes"],
            source="committed",
            target="expired",
        )
    await _clear_staged(conn, r)
    if committed_id == r.generation_id:
        await conn.execute_query(
            f"UPDATE {SCHEMA}.generations SET payload = $2, state = 'committed', "
            "base_expiry = $3 WHERE id = $1",
            [r.generation_id, data, expires_at],
        )
        await shift(conn, r.owner, r.quota_shard, len(data), source="staged", target="committed")
    else:
        await _commit_smaller(conn, r, key, committed_id, data, expires_at)
    await conn.execute_query(
        f"UPDATE {SCHEMA}.logical_keys SET current_generation_id = $2 WHERE id = $1",
        [r.logical_key_id, committed_id],
    )


async def _clear_staged(conn: BaseDBAsyncClient, reservation: Reservation) -> None:
    """Clear the key's staged pointer when it names this reservation, and only then.

    WHY first: the pointer's foreign key would refuse the DELETE of the row it names.
    """
    await conn.execute_query(
        f"UPDATE {SCHEMA}.logical_keys SET staged_generation_id = NULL "
        "WHERE id = $1 AND staged_generation_id = $2",
        [reservation.logical_key_id, reservation.generation_id],
    )


async def _commit_smaller(
    conn: BaseDBAsyncClient,
    reservation: Reservation,
    key: Row,
    committed_id: UUID,
    data: bytes,
    expires_at: datetime,
) -> None:
    """An undeclared body shorter than the kind cap it reserved: in the one commit
    transaction, the staged row is replaced by a committed row of the actual size, under a new id
    and the key's next generation number; the charge moves from the cap to the actual size.

    WHY not a resize: the frozen generation guard forbids changing ``size_bytes``.
    """
    r = reservation
    await conn.execute_query(
        f"DELETE FROM {SCHEMA}.generations WHERE id = $1 AND state = 'staged' AND payload IS NULL",
        [r.generation_id],
    )
    await conn.execute_query(
        f"INSERT INTO {SCHEMA}.generations (id, logical_key_id, generation_no, principal_key, "
        "kind, digest, size_bytes, payload, state, staged_at, base_expiry, quota_shard) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, 'committed', $9, $10, $11)",
        [committed_id, r.logical_key_id, key["next_generation"], r.owner, r.kind]
        + [digest(r.sha256), len(data), data, r.staged_at, expires_at]
        + [committed_id.int % SHARDS],
    )
    await conn.execute_query(
        f"UPDATE {SCHEMA}.logical_keys SET next_generation = next_generation + 1 WHERE id = $1",
        [r.logical_key_id],
    )
    await shift(conn, r.owner, r.quota_shard, r.size_bytes, source="staged")
    await shift(conn, r.owner, committed_id.int % SHARDS, len(data), target="committed")


__all__ = [
    "Reservation",
    "Row",
    "StoredInput",
    "db_now",
    "digest",
    "generation_row",
    "key_row",
    "lock_key",
    "release",
    "stored",
    "valid",
    "write_commit",
]
