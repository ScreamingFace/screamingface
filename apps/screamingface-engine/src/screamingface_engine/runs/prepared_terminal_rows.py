"""The statements of a prepared root GET's terminal decision on the C14 rows (Unit 6).

FEATURE: Unit 6 prepared Router inputs. A prepared GET ends once: the first writer whose
compare-and-set (`record_get_terminal`) commits names its kind, and every later one reads that
kind. A stop that finds no admission on its topic records a stop marker instead. A committed stop
owes the worker a bound stop until its obligation completes. `runs/prepared_terminals.py` composes
these steps into transactions; nothing else imports them.

INVARIANT (lock order): the admission, slot and fence rows, in one statement, before the
compare-and-set: the order a worker's begin and release take them (`prepared_claim_rows`), so a
begin or a release either commits first and is seen, or waits and reads the terminal. A marker
write takes `MARKER_LOCK` before any row; no other transaction takes it, so no cycle forms.
INVARIANT (clocks): ``terminal_at`` and ``completed_at`` are the writing App's clock, passed to the
frozen writers; ``t0`` and every threshold on it are the database's. A writer whose clock is
behind ``t0``, or behind the ``terminal_at`` another App wrote, gets the CHECK's SQLSTATE 23514 and
writes nothing; its caller tries again later. A skewed clock delays a commit or a completion and
never fakes one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final, Literal, cast
from uuid import UUID

from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.runs.prepared_input_quota import SCHEMA

Kind = Literal["succeeded", "failed", "stopped"]
KINDS: Final = frozenset({"succeeded", "failed", "stopped"})
Row = dict[str, Any]
type Position = tuple[datetime, UUID]
"""Where a listing stands: the time it orders by, then the admission id. A listing given one
answers only the rows after it."""

SIGNAL_CHANNEL: Final = "c14_get_terminal"
"""The notification channel a GET's winning terminal commit signals, with its admission id as the
payload: how a pending GET on any App learns of it before its next poll."""
MARKER_LOCK: Final = 0x4331_344D_4B52
"""The transaction-scoped advisory lock every marker write takes (`lock_markers`); no other lock
uses this key."""
MARKER_CALLERS: Final = "public.c14_marker_callers"
"""The caller each attributed marker is charged to (migration 0006); a marker's row goes with it.
A marker without one (written by an Engine before 0006) counts against the global cap only."""

_LOCK: Final = (
    f"SELECT a.admission_id FROM {SCHEMA}.admission_decisions a "
    f"JOIN {SCHEMA}.admission_slots sl ON sl.admission_id = a.admission_id AND sl.slot_index = 0 "
    f"JOIN {SCHEMA}.claim_fences f ON f.admission_id = a.admission_id AND f.slot_index = 0 "
    "WHERE a.admission_id = $1 AND a.admission_kind = 'get' FOR UPDATE OF a, sl, f"
)
_GRANTED_RELEASES: Final = (
    f"SELECT DISTINCT claim_id, epoch FROM {SCHEMA}.authority_decisions "
    "WHERE admission_id = $1 AND operation = 'release' AND decision = 'granted'"
)


@dataclass(frozen=True, slots=True)
class Decision:
    """A topic's row on the decision table: a prepared GET's admission, or a stop marker.

    ``admission_id`` is None for a marker. ``kind`` is the committed terminal kind, None while
    none committed.
    """

    admission_id: UUID | None
    kind: Kind | None
    t0: datetime | None


@dataclass(frozen=True, slots=True)
class Committed:
    """The compare-and-set's answer: whether this writer won, and the kind that stands."""

    admission_id: UUID
    won: bool
    kind: Kind


@dataclass(frozen=True, slots=True)
class Due:
    """A GET a sweep acts on: its admission, topic and ``t0``, with its kind when one stands, and
    its listing's position."""

    admission_id: UUID
    topic: str
    t0: datetime
    kind: Kind | None
    position: Position


def _kind(value: object) -> Kind | None:
    return cast(Kind, value) if value in KINDS else None


def _decision(row: Row) -> Decision:
    return Decision(row["admission_id"], _kind(row["terminal_kind"]), row["t0"])


async def decision_of(conn: BaseDBAsyncClient, topic: str) -> Decision | None:
    """The topic's decision row, unlocked; None when the topic has neither admission nor marker.

    A Run's admission has no topic, so a Run's Candidate topic answers None too.
    """
    rows = await conn.execute_query_dict(
        f"SELECT admission_id, terminal_kind, t0 FROM {SCHEMA}.admission_decisions "
        "WHERE topic = $1",
        [topic],
    )
    return _decision(rows[0]) if rows else None


async def mark_stopped(
    conn: BaseDBAsyncClient,
    topic: str,
    expires_at: datetime,
    grace: timedelta,
    caller: str | None = None,
) -> bool:
    """Record a stop marker on a topic no decision holds yet: the stop token's signed
    ``expires_at``, kept to ``grace`` past it, charged to ``caller`` when one is given; True
    when this one was written.

    WHY ON CONFLICT: the topic's one decision row is the arbiter; a GET's admission that
    commits first keeps it, and this stop then decides on that admission instead.
    WHY the token's own expiry: no token for the topic passes an admission past it, and the
    admission checks it, as the cleanup checks the marker's, on the database clock.
    INVARIANT: the marker and its caller are one statement: a marker this returns True for is
    charged, and a conflict charges nothing.
    """
    insert = (
        f"INSERT INTO {SCHEMA}.admission_decisions (topic, marker_token_expires_at, "
        "marker_keep_until) VALUES ($1, $2::timestamptz, $2::timestamptz + $3::interval) "
        "ON CONFLICT (topic) DO NOTHING RETURNING decision_id"
    )
    if caller is None:
        rows = await conn.execute_query_dict(insert, [topic, expires_at, grace])
    else:
        rows = await conn.execute_query_dict(
            f"WITH m AS ({insert}) INSERT INTO {MARKER_CALLERS} (decision_id, caller) "
            "SELECT decision_id, $4::text FROM m RETURNING decision_id",
            [topic, expires_at, grace, caller],
        )
    return bool(rows)


async def lock_markers(conn: BaseDBAsyncClient) -> None:
    """Serialize this transaction's marker write with every App's until it ends, so a count of
    the markers that stand holds until its insert."""
    await conn.execute_query("SELECT pg_advisory_xact_lock($1)", [MARKER_LOCK])


async def marker_wait(
    conn: BaseDBAsyncClient, cap: int, lag: timedelta, *, caller: str | None = None
) -> int | None:
    """None while fewer than ``cap`` markers stand; else the whole seconds, at least 1, until
    enough of them are released for one more. ``caller``: count only the markers charged to
    that caller; None counts every marker, charged or not.

    A marker is released by its keep-until plus the sweep's ``lag``; one whose release is
    already past (an overdue sweep) by ``lag`` from now. With ``used`` standing, room for one
    more needs the ``used - cap + 1``-th release, on the database clock.
    """
    scope = [] if caller is None else [caller]
    (row,) = await conn.execute_query_dict(
        f"SELECT count(*) AS used FROM {_standing(caller, 1)}", scope
    )
    used = int(row["used"])
    if used < cap:
        return None
    rows = await conn.execute_query_dict(
        "WITH c AS (SELECT clock_timestamp() AS now) "
        "SELECT GREATEST(1, ceil(extract(epoch FROM r.released - c.now)))::bigint AS wait "
        "FROM (SELECT CASE WHEN m.marker_keep_until + $1::interval > c.now "
        "THEN m.marker_keep_until + $1::interval ELSE c.now + $1::interval END AS released "
        f"FROM c, {_standing(caller, 3)}) AS r, c "
        "ORDER BY r.released OFFSET $2 LIMIT 1",
        [lag, used - cap, *scope],
    )
    # WHY the lag when no row answers: a sweep deleted markers since the count; one lag is
    # the longest any of them could still take.
    return int(rows[0]["wait"]) if rows else int(lag.total_seconds())


async def compare_and_set(
    conn: BaseDBAsyncClient, admission_id: UUID, kind: Kind, at: datetime
) -> Committed | None:
    """Commit ``kind`` at ``at`` as the GET's terminal unless one stands; None for no such GET.

    INVARIANT: a ``stopped`` that wins writes its pending stop obligation in the same statement.
    """
    if not await conn.execute_query_dict(_LOCK, [admission_id]):
        return None
    (row,) = await conn.execute_query_dict(
        f"SELECT {SCHEMA}.record_get_terminal($1::uuid, $2::text, $3::timestamptz) AS won",
        [admission_id, kind, at],
    )
    if row["won"]:
        # WHY in this transaction: the notification is delivered at its COMMIT, and never for a
        # commit that rolled back.
        await conn.execute_query("SELECT pg_notify($1, $2)", [SIGNAL_CHANNEL, str(admission_id)])
    (stands,) = await conn.execute_query_dict(
        f"SELECT terminal_kind FROM {SCHEMA}.admission_decisions WHERE admission_id = $1",
        [admission_id],
    )
    committed = _kind(stands["terminal_kind"])
    if committed is None:
        # Unreachable while the frozen writer holds: it either set a kind or found one set.
        raise RuntimeError("no terminal stands after the GET's compare-and-set")
    return Committed(admission_id, bool(row["won"]), committed)


async def committed_kind(conn: BaseDBAsyncClient, admission_id: UUID) -> Kind | None:
    """The kind that stands for the GET, None while none does (or for no such GET)."""
    rows = await conn.execute_query_dict(
        f"SELECT terminal_kind FROM {SCHEMA}.admission_decisions "
        "WHERE admission_id = $1 AND admission_kind = 'get'",
        [admission_id],
    )
    return _kind(rows[0]["terminal_kind"]) if rows else None


async def granted_pairs(conn: BaseDBAsyncClient, admission_id: UUID) -> set[tuple[UUID, int]]:
    """Every distinct (claim id, epoch) whose release of the GET's inputs was granted."""
    rows = await conn.execute_query_dict(_GRANTED_RELEASES, [admission_id])
    return {(row["claim_id"], int(row["epoch"])) for row in rows}


async def stop_pending(conn: BaseDBAsyncClient, admission_id: UUID) -> bool:
    """Whether the GET's stop obligation is still pending (False with none, or completed)."""
    rows = await conn.execute_query_dict(
        f"SELECT 1 FROM {SCHEMA}.stop_obligations WHERE admission_id = $1 AND completed_at IS NULL",
        [admission_id],
    )
    return bool(rows)


async def complete(conn: BaseDBAsyncClient, admission_id: UUID, at: datetime) -> bool:
    """Complete the GET's pending stop obligation at ``at``; True when this call completed it."""
    (row,) = await conn.execute_query_dict(
        f"SELECT {SCHEMA}.complete_stop_obligation($1::uuid, $2::timestamptz) AS completed",
        [admission_id, at],
    )
    return bool(row["completed"])


async def past_lost(conn: BaseDBAsyncClient, admission_id: UUID, lost_after: timedelta) -> bool:
    """Whether the database clock has reached the GET's ``t0`` plus ``lost_after``."""
    rows = await conn.execute_query_dict(
        f"SELECT clock_timestamp() >= t0 + $2::interval AS past FROM {SCHEMA}.admission_decisions "
        "WHERE admission_id = $1",
        [admission_id, lost_after],
    )
    return bool(rows and rows[0]["past"])


async def unset_since(
    conn: BaseDBAsyncClient,
    lost_after: timedelta,
    limit: int,
    after: Position | None = None,
    *,
    newest: bool = False,
) -> list[Due]:
    """GETs no terminal settled by ``t0`` plus ``lost_after``, oldest first (newest first when
    ``newest``), at most ``limit``, after ``after`` when given (ordered by ``t0``)."""
    rows = await conn.execute_query_dict(
        "SELECT admission_id, topic, t0, terminal_kind, t0 AS position "
        f"FROM {SCHEMA}.admission_decisions "
        "WHERE admission_kind = 'get' AND terminal_kind IS NULL "
        f"AND t0 + $1::interval <= clock_timestamp() AND {_after('t0', 'admission_id', 3)} "
        f"{_order('t0', 'admission_id', newest)} LIMIT $2",
        [lost_after, limit, *_position(after)],
    )
    return [_due(row) for row in rows]


async def settled_within(
    conn: BaseDBAsyncClient,
    now: datetime,
    after: timedelta,
    window: timedelta,
    limit: int,
    since: Position | None = None,
    *,
    newest: bool = False,
) -> list[Due]:
    """GETs whose ``terminal_at`` lies between ``now - window`` and ``now - after``, oldest first
    (newest first when ``newest``), after ``since`` when given (ordered by ``terminal_at``).

    The delivery repair reads these: a terminal committed long enough ago that its own writer's
    append has had its turn, and recently enough that it is still repaired.
    WHY ``now`` from the caller: ``terminal_at`` is an App's clock, so the window is measured on
    the sweeping App's clock; skew between Apps shifts it.
    """
    rows = await conn.execute_query_dict(
        "SELECT admission_id, topic, t0, terminal_kind, terminal_at AS position "
        f"FROM {SCHEMA}.admission_decisions "
        "WHERE admission_kind = 'get' AND terminal_kind IS NOT NULL "
        "AND terminal_at BETWEEN $1::timestamptz - $3::interval "
        "AND $1::timestamptz - $2::interval "
        f"AND {_after('terminal_at', 'admission_id', 5)} "
        f"{_order('terminal_at', 'admission_id', newest)} LIMIT $4",
        [now, after, window, limit, *_position(since)],
    )
    return [_due(row) for row in rows]


async def pending_stops(
    conn: BaseDBAsyncClient, limit: int, after: Position | None = None, *, newest: bool = False
) -> list[Due]:
    """GETs whose stop obligation is still pending, the oldest stop first (the newest first when
    ``newest``), at most ``limit``, after ``after`` when given (ordered by the stop's
    ``terminal_at``)."""
    rows = await conn.execute_query_dict(
        "SELECT a.admission_id, a.topic, a.t0, a.terminal_kind, o.terminal_at AS position "
        f"FROM {SCHEMA}.stop_obligations o "
        f"JOIN {SCHEMA}.admission_decisions a ON a.admission_id = o.admission_id "
        "WHERE o.completed_at IS NULL "
        f"AND {_after('o.terminal_at', 'o.admission_id', 2)} "
        f"{_order('o.terminal_at', 'o.admission_id', newest)} LIMIT $1",
        [limit, *_position(after)],
    )
    return [_due(row) for row in rows]


async def delete_spent_markers(
    conn: BaseDBAsyncClient, limit: int, at: datetime | None = None
) -> int:
    """Delete up to ``limit`` stop markers no GET can pass any more; how many were deleted.

    ``at``: the instant the sweep decides at; None (every sweep) is the database clock. WHY a
    pinned one at all: the boundary is a single instant, checkable only when it can be named.

    INVARIANT: a marker is kept past its token's expiry on the database clock, the clock the
    admission checks that expiry on, so no GET paused before its decision can pass it; it is
    eligible exactly at its keep-until.
    """
    rows = await conn.execute_query_dict(
        f"DELETE FROM {SCHEMA}.admission_decisions WHERE decision_id IN ("
        f"SELECT decision_id FROM {SCHEMA}.admission_decisions WHERE admission_id IS NULL "
        "AND marker_keep_until <= COALESCE($2::timestamptz, clock_timestamp()) "
        "ORDER BY marker_keep_until LIMIT $1 FOR UPDATE SKIP LOCKED) RETURNING decision_id",
        [limit, at],
    )
    return len(rows)


def _standing(caller: str | None, at: int) -> str:
    """The markers a cap counts, as ``m``: every one, or, with a ``caller``, those charged to
    the caller the parameter ``at`` holds."""
    markers = f"{SCHEMA}.admission_decisions m"
    if caller is None:
        return f"{markers} WHERE m.admission_id IS NULL"
    return (
        f"{markers} JOIN {MARKER_CALLERS} o ON o.decision_id = m.decision_id "
        f"WHERE m.admission_id IS NULL AND o.caller = ${at}::text"
    )


def _after(at: str, key: str, first: int) -> str:
    """The keyset filter: every row after the position the parameters ``first`` and ``first + 1``
    hold, or every row when they are NULL."""
    stamp, admission = f"${first}::timestamptz", f"${first + 1}::uuid"
    return f"({stamp} IS NULL OR ({at}, {key}) > ({stamp}, {admission}))"


def _order(at: str, key: str, newest: bool) -> str:
    """The order a listing reads in: oldest first, or newest first when ``newest``."""
    way = " DESC" if newest else ""
    return f"ORDER BY {at}{way}, {key}{way}"


def _position(position: Position | None) -> list[object]:
    return [None, None] if position is None else [position[0], position[1]]


def _due(row: Row) -> Due:
    position = (row["position"], row["admission_id"])
    return Due(row["admission_id"], row["topic"], row["t0"], _kind(row["terminal_kind"]), position)


__all__ = [
    "KINDS",
    "MARKER_CALLERS",
    "MARKER_LOCK",
    "SIGNAL_CHANNEL",
    "Committed",
    "Decision",
    "Due",
    "Kind",
    "Position",
    "committed_kind",
    "compare_and_set",
    "complete",
    "decision_of",
    "delete_spent_markers",
    "granted_pairs",
    "lock_markers",
    "mark_stopped",
    "marker_wait",
    "past_lost",
    "pending_stops",
    "settled_within",
    "stop_pending",
    "unset_since",
]
