"""Prepared Router input capacity: the aggregate ceilings and the ``Retry-After`` estimate (C14).

FEATURE: Unit 6 prepared Router inputs, explicit preparation (``PUT /v1/router-inputs``).

INVARIANT: a ceiling binds on the SUM of its scope's 16 ``quota_shards`` rows, read under row
locks. A shard row's own cap is never a limit: cap/16 would refuse below the ceiling, and a
per-shard check would admit above it, whenever generation ids fall on shards unevenly.
INVARIANT: counted usage is staged + committed + held + expired-awaiting-sweep; the staged
ceilings count staged reservations only.
INVARIANT: lock order is scope, subject, shard ('global' sorts before 'principal'), in every
transaction that locks shard rows, so two writers never wait on each other in a cycle.
WHY ``Retry-After`` is an estimate: room for this request is expected when enough counted rows
are released; a constant would tell a principal at its object ceiling to retry in seconds when
room comes only from expiry and the sweep, hours away. It promises nothing and reserves nothing.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal

from tortoise.backends.base.client import BaseDBAsyncClient

SCHEMA: Final = "c14_g4_candidate_v2"
GLOBAL_SUBJECT: Final = "*"
SHARDS: Final = 16
# The sweep's hard lag bound.
SWEEP_LAG: Final = timedelta(seconds=3_600)

Bucket = Literal["staged", "committed", "held", "expired"]
# WHY a fixed table: column names cannot be bound parameters, so only these ever reach the SQL.
_COLUMNS: Final[dict[Bucket, tuple[str, str]]] = {
    "staged": ("staged_objects", "staged_bytes"),
    "committed": ("committed_objects", "committed_bytes"),
    "held": ("held_objects", "held_bytes"),
    "expired": ("expired_objects", "expired_bytes"),
}
_BOTH_SCOPES: Final = (
    f"((scope = 'global' AND subject = '{GLOBAL_SUBJECT}') "
    "OR (scope = 'principal' AND subject = $1))"
)


@dataclass(frozen=True, slots=True)
class Ceiling:
    """One scope's limit: objects and bytes."""

    objects: int
    bytes: int


@dataclass(frozen=True, slots=True)
class QuotaLimits:
    """The object and byte ceilings: each caller's own, the shared ones, and the staged ones."""

    principal: Ceiling = Ceiling(4_096, 134_217_728)
    shared: Ceiling = Ceiling(100_000, 2_147_483_648)
    principal_staged: Ceiling = Ceiling(8, 524_288)
    shared_staged: Ceiling = Ceiling(256, 16_777_216)


class CapacityRefused(Exception):
    """A ceiling refuses this request before any body byte.

    ``principal`` is true when a ceiling of the caller's own refuses (``429``), false when only
    a shared one does (``503``); ``retry_after`` is whole seconds, at least 1.
    """

    def __init__(self, *, principal: bool, retry_after: int) -> None:
        super().__init__("prepared input capacity is full")
        self.principal = principal
        self.retry_after = retry_after


@dataclass(frozen=True, slots=True)
class _Usage:
    objects: int
    bytes: int
    staged_objects: int
    staged_bytes: int


@dataclass(frozen=True, slots=True)
class _Refusal:
    """One refusing dimension: whose, which rows release room, and how much must be released."""

    principal: bool
    staged: bool
    by_bytes: bool
    excess: int


# Release instant rho of a counted source object: eligibility (its expiry, or the latest cleanup
# of a hold on it) + the sweep lag. Of a staged reservation: its stamp + 60 s while a live App
# can still end it (the 30 s body bound + the 30 s `TRANSACTION_S`), else the reclaim at + 120 s
# + the sweep lag.
# A rho that is not after now is an overdue sweep: now + the lag. ($1 now, $2 lag, $3 principal or
# NULL for the global scope, $4 the excess to release.)
_COUNTED_RHO: Final = (
    "GREATEST(g.base_expiry, COALESCE((SELECT max(h.hold_until) FROM "
    f"{SCHEMA}.input_holds h WHERE h.generation_id = g.id), g.base_expiry)) + $2::interval"
)
_STAGED_RHO: Final = (
    "CASE WHEN $1::timestamptz < g.staged_at + interval '60 seconds' "
    "THEN g.staged_at + interval '60 seconds' "
    "ELSE g.staged_at + interval '120 seconds' + $2::interval END"
)


def _release_sql(*, staged: bool, by_bytes: bool) -> str:
    rho = _STAGED_RHO if staged else _COUNTED_RHO
    states = "= 'staged'" if staged else "IN ('committed', 'expired')"
    measure = "g.size_bytes" if by_bytes else "1"
    return (
        "SELECT min(rho) AS t FROM ("
        "SELECT rho, sum(m) OVER (ORDER BY rho ROWS UNBOUNDED PRECEDING) AS freed FROM ("
        "SELECT CASE WHEN r > $1::timestamptz THEN r ELSE $1::timestamptz + $2::interval END"
        " AS rho, m FROM ("
        f"SELECT {rho} AS r, {measure}::bigint AS m FROM {SCHEMA}.generations g "
        f"WHERE g.state {states} AND ($3::text IS NULL OR g.principal_key = $3::text)"
        ") AS counted) AS dated) AS released WHERE freed >= $4::bigint"
    )


_RELEASES: Final = {
    (staged, by_bytes): _release_sql(staged=staged, by_bytes=by_bytes)
    for staged in (False, True)
    for by_bytes in (False, True)
}


async def ensure_shards(conn: BaseDBAsyncClient, owner: str, limits: QuotaLimits) -> None:
    """Create the global and the owner's 16 shard rows that are missing.

    WHY a row's cap is the whole ceiling: the frozen DDL requires a positive cap; it is never
    the limit (module INVARIANT).
    """

    await conn.execute_query(
        f"INSERT INTO {SCHEMA}.quota_shards (scope, subject, shard, cap_objects, cap_bytes) "
        "SELECT c.scope, c.subject, s.shard, c.cap_objects, c.cap_bytes FROM (VALUES "
        f"('global', '{GLOBAL_SUBJECT}', $2::bigint, $3::bigint), "
        "('principal', $1::text, $4::bigint, $5::bigint)) "
        "AS c (scope, subject, cap_objects, cap_bytes) "
        f"CROSS JOIN generate_series(0, {SHARDS - 1}) AS s (shard) "
        "ON CONFLICT ON CONSTRAINT c14_quota_shard_uq DO NOTHING",
        [owner, limits.shared.objects, limits.shared.bytes]
        + [limits.principal.objects, limits.principal.bytes],
    )


async def lock_shards(conn: BaseDBAsyncClient, owner: str, shards: set[int] | None = None) -> None:
    """Lock the global and the owner's rows of ``shards`` (all 16 when None), in lock order."""

    which = "" if shards is None else " AND shard = ANY($2::smallint[])"
    values: list[object] = [owner] if shards is None else [owner, sorted(shards)]
    await conn.execute_query(
        f"SELECT 1 FROM {SCHEMA}.quota_shards WHERE {_BOTH_SCOPES}{which} "
        "ORDER BY scope, subject, shard FOR UPDATE",
        values,
    )


async def shift(
    conn: BaseDBAsyncClient,
    owner: str,
    shard: int,
    size: int,
    *,
    source: Bucket | None = None,
    target: Bucket | None = None,
) -> None:
    """Move one object of ``size`` bytes out of ``source`` and into ``target`` on one shard of
    both scopes. The caller holds the rows' locks."""

    changes: list[str] = []
    moves: tuple[tuple[Bucket | None, str], ...] = ((source, "-"), (target, "+"))
    for bucket, sign in moves:
        if bucket is not None:
            objects, size_column = _COLUMNS[bucket]
            changes += [
                f"{objects} = {objects} {sign} 1",
                f"{size_column} = {size_column} {sign} $3",
            ]
    await conn.execute_query(
        f"UPDATE {SCHEMA}.quota_shards SET {', '.join(changes)} WHERE {_BOTH_SCOPES} "
        "AND shard = $2::smallint",
        [owner, shard, size],
    )


Charge = tuple[str, int, int]
"""One stored object's charge: its owner, its quota shard and its size in bytes (the sweep)."""


async def lock_charges(conn: BaseDBAsyncClient, charges: Sequence[Charge]) -> None:
    """Lock the global and owner shard rows ``charges`` name, in lock order, in one statement.

    WHY one statement: rows locked owner by owner would take a global shard after a principal
    one, out of the order every writer keeps.
    """
    await conn.execute_query(
        f"SELECT 1 FROM {SCHEMA}.quota_shards WHERE (scope = 'global' AND subject = "
        f"'{GLOBAL_SUBJECT}' AND shard = ANY($2::smallint[])) OR (scope = 'principal' AND "
        "(subject, shard) IN (SELECT * FROM unnest($1::text[], $2::smallint[]))) "
        "ORDER BY scope, subject, shard FOR UPDATE",
        [[owner for owner, _, _ in charges], [shard for _, shard, _ in charges]],
    )


async def release_charges(
    conn: BaseDBAsyncClient, bucket: Bucket, charges: Sequence[Charge]
) -> None:
    """Take each charge's object out of ``bucket`` on both scopes. The caller holds the rows'
    locks (`lock_charges`)."""
    if not charges:
        return
    objects, size_column = _COLUMNS[bucket]
    await conn.execute_query(
        f"UPDATE {SCHEMA}.quota_shards AS q SET {objects} = q.{objects} - d.n, "
        f"{size_column} = q.{size_column} - d.b FROM (SELECT scope, subject, shard, "
        "count(*)::bigint AS n, sum(size)::bigint AS b FROM ("
        f"SELECT 'global' AS scope, '{GLOBAL_SUBJECT}' AS subject, s AS shard, z AS size "
        "FROM unnest($2::smallint[], $3::bigint[]) AS u (s, z) UNION ALL "
        "SELECT 'principal', o, s, z FROM unnest($1::text[], $2::smallint[], $3::bigint[]) "
        "AS u (o, s, z)) AS c GROUP BY scope, subject, shard) AS d "
        "WHERE q.scope = d.scope AND q.subject = d.subject AND q.shard = d.shard",
        [
            [owner for owner, _, _ in charges],
            [shard for _, shard, _ in charges],
            [size for _, _, size in charges],
        ],
    )


async def check_capacity(
    conn: BaseDBAsyncClient, owner: str, need: int, limits: QuotaLimits, now: datetime
) -> None:
    """Refuse unless one more object of ``need`` bytes fits every ceiling.

    The caller's transaction holds every shard row of both scopes (`lock_shards`), so the sums
    stay true until it ends.

    Raises:
        CapacityRefused: the narrowest refusing scope, and the latest estimate of them all.
    """

    usage = await _usage(conn, owner)
    refusals = [
        refusal
        for principal in (True, False)
        for refusal in _refusals(
            principal,
            usage[principal],
            need,
            limits.principal if principal else limits.shared,
            limits.principal_staged if principal else limits.shared_staged,
        )
    ]
    if not refusals:
        return
    latest = now
    for refusal in refusals:
        rows = await conn.execute_query_dict(
            _RELEASES[(refusal.staged, refusal.by_bytes)],
            [now, SWEEP_LAG, owner if refusal.principal else None, refusal.excess],
        )
        # WHY the lag when no counted row releases enough: room then waits on staged rows,
        # whose outcome the Engine cannot predict (for objects and bytes alike).
        estimate = rows[0]["t"] if rows and rows[0]["t"] is not None else now + SWEEP_LAG
        latest = max(latest, estimate)
    seconds = max(1, math.ceil((latest - now).total_seconds()))
    raise CapacityRefused(
        principal=any(refusal.principal for refusal in refusals), retry_after=seconds
    )


async def _usage(conn: BaseDBAsyncClient, owner: str) -> dict[bool, _Usage]:
    """Each scope's counted and staged usage, summed over its 16 rows (True: the principal)."""
    objects = " + ".join(columns[0] for columns in _COLUMNS.values())
    sizes = " + ".join(columns[1] for columns in _COLUMNS.values())
    rows = await conn.execute_query_dict(
        f"SELECT scope, sum({objects})::bigint AS objects, sum({sizes})::bigint AS bytes, "
        "sum(staged_objects)::bigint AS staged_objects, "
        "sum(staged_bytes)::bigint AS staged_bytes "
        f"FROM {SCHEMA}.quota_shards WHERE {_BOTH_SCOPES} GROUP BY scope",
        [owner],
    )
    by_scope = {
        row["scope"] == "principal": _Usage(
            row["objects"], row["bytes"], row["staged_objects"], row["staged_bytes"]
        )
        for row in rows
    }
    return {principal: by_scope.get(principal, _Usage(0, 0, 0, 0)) for principal in (True, False)}


def _refusals(
    principal: bool, usage: _Usage, need: int, counted: Ceiling, staged: Ceiling
) -> list[_Refusal]:
    """The dimensions of one scope that refuse one more object of ``need`` bytes."""

    dimensions = (
        (False, False, usage.objects + 1 - counted.objects),
        (False, True, usage.bytes + need - counted.bytes),
        (True, False, usage.staged_objects + 1 - staged.objects),
        (True, True, usage.staged_bytes + need - staged.bytes),
    )
    return [
        _Refusal(principal, is_staged, by_bytes, excess)
        for is_staged, by_bytes, excess in dimensions
        if excess > 0
    ]


__all__ = [
    "GLOBAL_SUBJECT",
    "SCHEMA",
    "SHARDS",
    "SWEEP_LAG",
    "Bucket",
    "CapacityRefused",
    "Ceiling",
    "Charge",
    "QuotaLimits",
    "check_capacity",
    "ensure_shards",
    "lock_charges",
    "lock_shards",
    "release_charges",
    "shift",
]
