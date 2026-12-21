"""The prepared Router input sweep: staged reclaim, physical cleanup and empty keys (C14, Unit 6).

FEATURE: Unit 6 prepared Router inputs, hosted maintenance on PostgreSQL. One pass reclaims
abandoned reservations, deletes the stored generations no hold protects any more, then drops
the logical keys left empty; it sleeps `PASS_INTERVAL_S` after each pass.

INVARIANT: every eligibility reads the database's ``clock_timestamp()``, once per batch.
INVARIANT: a staged reservation is reclaimed when that clock reaches ``staged_at`` +
`RECLAIM_AFTER`, never before; a commit against it then refuses (`ReservationLost`).
INVARIANT: a committed or expired generation goes once the clock is at or past its own
expiry and past the latest ``t_cleanup`` of every hold on it, with its holds, its bindings and
its charge (held while it has holds, else its state's bucket). Nothing else deletes stored bytes.
INVARIANT: a logical key goes only when no generation and no pointer is left on it.
INVARIANT (lock order): principal guard -> logical key -> generation -> quota shard rows, as in
every store transaction, each kind in sorted order; a batch decides only after its locks, in a
statement of its own, so a hold or a commit that won a lock first is seen.
INVARIANT: listing and the locked recheck use one predicate and one instant, so a listed row is
either acted on or not listed again; a pass ends at the first batch that lists nothing.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final, Protocol

from tortoise.backends.base.client import BaseDBAsyncClient
from tortoise.context import TortoiseContext

from screamingface_engine.runs.db import CONNECTION
from screamingface_engine.runs.prepared_input_quota import (
    SCHEMA,
    Bucket,
    Charge,
    lock_charges,
    release_charges,
)
from screamingface_engine.runs.prepared_input_rows import Row, db_now
from screamingface_engine.runs.prepared_inputs import RECLAIM_AFTER, PreparedInputStore

logger = logging.getLogger(__name__)

# Rows one batch acts on, each batch one transaction within the store's `TRANSACTION_S`.
BATCH = 500
# The sleep after each pass ends.
PASS_INTERVAL_S: Final = 900.0

_RECLAIMABLE: Final = (
    "g.state = 'staged' AND g.payload IS NULL AND g.staged_at + $2::interval <= $1::timestamptz"
)
# WHY no tombstoned row, nor one a tombstone names: revocation's rows are not this sweep's.
_UNPROTECTED: Final = (
    "g.state IN ('committed', 'expired') AND g.base_expiry <= $1::timestamptz "
    f"AND NOT EXISTS (SELECT 1 FROM {SCHEMA}.input_holds h WHERE h.generation_id = g.id "
    "AND h.hold_until > $1::timestamptz) "
    f"AND NOT EXISTS (SELECT 1 FROM {SCHEMA}.tombstones t WHERE t.generation_id = g.id)"
)
_EMPTY_KEY: Final = (
    "k.current_generation_id IS NULL AND k.staged_generation_id IS NULL "
    f"AND NOT EXISTS (SELECT 1 FROM {SCHEMA}.generations g WHERE g.logical_key_id = k.id)"
)


class SweepStore(Protocol):
    """What the sweep needs of the prepared input store: one bounded transaction per batch."""

    def transact[T](self, work: Callable[[BaseDBAsyncClient], Awaitable[T]]) -> Awaitable[T]: ...


@dataclass(frozen=True, slots=True)
class SweepPass:
    """What one pass did: reservations reclaimed, generations removed and their bytes, and
    empty logical keys dropped."""

    reclaimed: int = 0
    removed: int = 0
    removed_bytes: int = 0
    keys: int = 0


@dataclass(frozen=True, slots=True)
class _Batch:
    listed: int
    count: int = 0
    size: int = 0


class PreparedInputSweeper:
    """Runs passes over the authority's rows through ``store``'s bounded transactions."""

    def __init__(self, store: SweepStore) -> None:
        self._store = store

    async def sweep_once(self) -> SweepPass:
        reclaimed, _ = await self._drain(_reclaim_batch)
        removed, removed_bytes = await self._drain(_cleanup_batch)
        keys, _ = await self._drain(_empty_key_batch)
        done = SweepPass(reclaimed, removed, removed_bytes, keys)
        if done != SweepPass():
            logger.info(
                "prepared input sweep: %d reservations reclaimed, %d inputs removed (%d bytes), "
                "%d keys dropped",
                reclaimed,
                removed,
                removed_bytes,
                keys,
            )
        return done

    async def run(self, *, interval_s: float = PASS_INTERVAL_S) -> None:
        """Sweep now, then again `interval_s` after each pass ends, until cancelled."""
        while True:
            # INVARIANT: one failed pass never ends the loop; the type only is logged, as a
            # driver's text could carry an owner or a digest.
            try:
                await self.sweep_once()
            except Exception as exc:
                logger.warning(
                    "prepared input sweep failed (%s); retrying next interval", type(exc).__name__
                )
            await asyncio.sleep(interval_s)

    async def _drain(
        self, batch: Callable[[BaseDBAsyncClient], Awaitable[_Batch]]
    ) -> tuple[int, int]:
        """Run ``batch`` back to back until one lists nothing; the count and bytes it acted on."""
        count = size = 0
        while (done := await self._store.transact(batch)).listed:
            count += done.count
            size += done.size
        return count, size


async def _reclaim_batch(conn: BaseDBAsyncClient) -> _Batch:
    """Delete reclaimable staged rows, their keys' staged pointers and staged charges."""
    now = await db_now(conn)
    values = [now, RECLAIM_AFTER]
    listed = await _list(conn, _RECLAIMABLE, values)
    if not listed:
        return _Batch(0)
    rows = await _lock_and_recheck(conn, listed, _RECLAIMABLE, values)
    ids = [row["id"] for row in rows]
    await conn.execute_query(
        f"UPDATE {SCHEMA}.logical_keys SET staged_generation_id = NULL "
        "WHERE staged_generation_id = ANY($1::uuid[])",
        [ids],
    )
    await _delete_and_release(conn, rows, lambda _: "staged")
    return _Batch(len(listed), len(rows), sum(row["size_bytes"] for row in rows))


async def _cleanup_batch(conn: BaseDBAsyncClient) -> _Batch:
    """Delete unprotected generations with their holds, bindings, pointers and charges."""
    now = await db_now(conn)
    listed = await _list(conn, _UNPROTECTED, [now])
    if not listed:
        return _Batch(0)
    rows = await _lock_and_recheck(conn, listed, _UNPROTECTED, [now])
    ids = [row["id"] for row in rows]
    for table in ("input_bindings", "input_holds"):
        await conn.execute_query(
            f"DELETE FROM {SCHEMA}.{table} WHERE generation_id = ANY($1::uuid[])", [ids]
        )
    await conn.execute_query(
        f"UPDATE {SCHEMA}.logical_keys SET current_generation_id = NULL "
        "WHERE current_generation_id = ANY($1::uuid[])",
        [ids],
    )
    await _delete_and_release(conn, rows, _bucket)
    return _Batch(len(listed), len(rows), sum(row["size_bytes"] for row in rows))


async def _empty_key_batch(conn: BaseDBAsyncClient) -> _Batch:
    """Delete logical keys with no generation and no pointer, under their owners' guards."""
    listed = await conn.execute_query_dict(
        f"SELECT k.id, k.principal_key FROM {SCHEMA}.logical_keys k WHERE {_EMPTY_KEY} "
        "ORDER BY k.id LIMIT $1",
        [BATCH],
    )
    if not listed:
        return _Batch(0)
    # WHY the guards first: a PUT takes its owner's guard before it finds or creates its key,
    # so a key is never deleted between that PUT's insert and its lock of the same key.
    await conn.execute_query(
        f"SELECT 1 FROM {SCHEMA}.principal_guards WHERE principal_key = ANY($1::text[]) "
        "ORDER BY principal_key FOR UPDATE",
        [sorted({row["principal_key"] for row in listed})],
    )
    ids = [row["id"] for row in listed]
    await conn.execute_query(
        f"SELECT 1 FROM {SCHEMA}.logical_keys WHERE id = ANY($1::bigint[]) ORDER BY id FOR UPDATE",
        [ids],
    )
    deleted = await conn.execute_query_dict(
        f"DELETE FROM {SCHEMA}.logical_keys k WHERE k.id = ANY($1::bigint[]) AND {_EMPTY_KEY} "
        "RETURNING k.id",
        [ids],
    )
    return _Batch(len(listed), len(deleted))


async def _list(conn: BaseDBAsyncClient, predicate: str, values: list[object]) -> list[Row]:
    return await conn.execute_query_dict(
        f"SELECT g.id, g.logical_key_id FROM {SCHEMA}.generations g WHERE {predicate} "
        f"ORDER BY g.id LIMIT {BATCH:d}",
        values,
    )


async def _lock_and_recheck(
    conn: BaseDBAsyncClient, listed: list[Row], predicate: str, values: list[object]
) -> list[Row]:
    """Lock the listed rows' keys, then the rows, then reread which still match ``predicate``."""
    keys = sorted({row["logical_key_id"] for row in listed})
    await conn.execute_query(
        f"SELECT 1 FROM {SCHEMA}.logical_keys WHERE id = ANY($1::bigint[]) ORDER BY id FOR UPDATE",
        [keys],
    )
    ids = [row["id"] for row in listed]
    await conn.execute_query(
        f"SELECT 1 FROM {SCHEMA}.generations WHERE id = ANY($1::uuid[]) ORDER BY id FOR UPDATE",
        [ids],
    )
    at = len(values) + 1
    return await conn.execute_query_dict(
        "SELECT g.id, g.principal_key, g.quota_shard, g.size_bytes, g.state, g.active_holds "
        f"FROM {SCHEMA}.generations g WHERE g.id = ANY(${at}::uuid[]) AND {predicate}",
        [*values, ids],
    )


async def _delete_and_release(
    conn: BaseDBAsyncClient, rows: list[Row], bucket_of: Callable[[Row], Bucket]
) -> None:
    if not rows:
        return
    await conn.execute_query(
        f"DELETE FROM {SCHEMA}.generations WHERE id = ANY($1::uuid[])", [[r["id"] for r in rows]]
    )
    charges = {row["id"]: _charge(row) for row in rows}
    await lock_charges(conn, list(charges.values()))
    buckets: dict[Bucket, list[Charge]] = {}
    for row in rows:
        buckets.setdefault(bucket_of(row), []).append(charges[row["id"]])
    for bucket, charged in buckets.items():
        await release_charges(conn, bucket, charged)


def _bucket(row: Row) -> Bucket:
    """Where a stored generation is charged: held while it has holds, else by its state."""
    if row["active_holds"] > 0:
        return "held"
    return "expired" if row["state"] == "expired" else "committed"


def _charge(row: Row) -> Charge:
    return (row["principal_key"], row["quota_shard"], row["size_bytes"])


def prepared_input_sweeper(
    context: TortoiseContext | None, *, local: bool
) -> PreparedInputSweeper | None:
    """The sweep of a hosted node on PostgreSQL, whatever it advertises; None elsewhere.

    WHY not gated on ``router-input-ref-v1``: a node that stopped advertising it still has
    reservations to reclaim and stored bytes to delete on time (C14). It never accepts a PUT.
    """
    if local or context is None:
        return None
    if context.connections.get(CONNECTION).capabilities.dialect != "postgres":
        return None
    return PreparedInputSweeper(PreparedInputStore(context=context))


__all__ = [
    "BATCH",
    "PASS_INTERVAL_S",
    "PreparedInputSweeper",
    "SweepPass",
    "SweepStore",
    "prepared_input_sweeper",
]
