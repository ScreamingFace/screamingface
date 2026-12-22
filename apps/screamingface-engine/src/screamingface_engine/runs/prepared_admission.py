"""A prepared root GET's admission: one transaction on the topic's unique decision (C14, Unit 6).

FEATURE: Unit 6 prepared Router inputs. A root ``GET /?q=`` whose run reads prepared inputs is
admitted before it is queued. One transaction writes the `get` admission on the topic's unique
decision, its one slot and claim fence, one retention hold per input generation and the slot's
bindings; the queue publication follows its commit.

INVARIANT (order): the topic's decision first: an admission there, even one that ended, is a
duplicate; a stop marker is a cancellation. Only a won decision claims the topic's kind (an
ordinary owner is a duplicate, `runs.topic_owners`), then reads the DB clock, then the token's
expiry, then the authority, then the inputs, and only then the run's capacity. Every refusal
raises inside the transaction, so it leaves no row, owner, hold or charge.
INVARIANT: the duplicate check reads this decision alone, never queue or stream state.
INVARIANT: the admission row is written once: ``t0`` is its insert's DB clock, the horizons are
fixed offsets of it, and ``duplicate_until`` is the token's expiry.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID, uuid4

from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.runs.prepared_admission_holds import (
    AdmissionRefusal,
    AdmissionRefused,
    Row,
    bind,
    held_generations,
    hold,
    open_authority,
    write_slot,
)
from screamingface_engine.runs.prepared_authority import MAX_SOURCES
from screamingface_engine.runs.prepared_input_quota import SCHEMA
from screamingface_engine.runs.prepared_input_rows import db_now
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.topic_owners import READ_COMMITTED, Kind, claim_kind
from screamingface_engine.world.router_prepared_input import SourceBinding

# The `get` horizons (C14): the last read and the cleanup, after t0. Version 1, immutable.
GET_READ_SPAN: Final = timedelta(seconds=115_290)
GET_CLEANUP_SPAN: Final = timedelta(seconds=118_890)
HORIZON_VERSION: Final = 1
# A root GET runs one slot.
_SLOT: Final = 0


class AdmissionUncertain(Exception):
    """The admission's commit was sent and did not answer: it may stand, as ``admission_id``.

    INVARIANT: only that admission's own decision answers for it, never the topic's.
    """

    def __init__(self, admission_id: UUID) -> None:
        super().__init__()
        self.admission_id = admission_id


@dataclass(frozen=True, slots=True)
class GetAdmission:
    """One prepared root GET, as admission reads it.

    ``principal_key`` is the caller's owner key; ``intent_fingerprint`` is its first admission's
    fingerprint; ``expires_at`` is the capability token's ``exp``; ``sources`` are the run's.
    """

    topic: str
    principal_key: str
    intent_fingerprint: str
    expires_at: datetime
    sources: tuple[SourceBinding, ...]

    def __post_init__(self) -> None:
        # WHY: an admission that holds nothing is no prepared run; more sources than one run
        # names is no run either.
        if not 0 < len(self.sources) <= MAX_SOURCES:
            raise ValueError("a prepared admission holds 1 to 256 sources")


async def admit_get(
    store: PreparedInputStore,
    key_id: str,
    request: GetAdmission,
    *,
    reserve: Callable[[], Awaitable[None]] | None = None,
) -> UUID:
    """Admit ``request`` under the authority of grant key ``key_id``; answer its admission id.

    ``reserve`` is the run's capacity check, called once inside the transaction after every
    refusal and before any write; whatever it raises rolls the transaction back.

    Raises:
        AdmissionRefused: the decision, the clock, the authority or an input refuses it.
        AdmissionUncertain: the commit was sent and did not answer.
        TimeoutError: the store did not answer before the commit (whatever `transact` raises);
            nothing stands. Likewise whatever ``reserve`` raises.
    """
    written: UUID | None = None

    async def work(conn: BaseDBAsyncClient) -> UUID:
        nonlocal written
        admission_id = await _admit(conn, key_id, request, reserve)
        # WHY last: an error after this point is the commit's (or the bound's just before it).
        written = admission_id
        return admission_id

    try:
        return await store.transact(work)
    except AdmissionRefused:
        raise
    except Exception as exc:
        if written is not None:
            raise AdmissionUncertain(written) from exc
        raise


async def _admit(
    conn: BaseDBAsyncClient,
    key_id: str,
    request: GetAdmission,
    reserve: Callable[[], Awaitable[None]] | None,
) -> UUID:
    # WHY stated: the topic's owner claim must read with each statement's own snapshot
    # (`runs.topic_owners`), whatever isolation the database defaults to.
    await conn.execute_script(READ_COMMITTED)
    admission_id = uuid4()
    won = await _decide(conn, admission_id, request)
    if won is None:
        raise AdmissionRefused(await _lost(conn, request.topic))
    # INVARIANT (C14): the topic's kind after its decision and before anything is read or held:
    # an ordinary owner makes this a duplicate, and the refusal rolls the decision back with it.
    owner = await claim_kind(conn, request.topic, Kind.PREPARED)
    if owner.kind is not Kind.PREPARED:
        raise AdmissionRefused(AdmissionRefusal.DUPLICATE)
    # INVARIANT: the clock after the decision and the owner are won: a GET paused before them
    # never passes a marker its expiry outlived.
    now = await db_now(conn)
    if now >= request.expires_at:
        raise AdmissionRefused(AdmissionRefusal.EXPIRED)
    # WHY no withdrawal check: no withdrawn or draining state exists in this release.
    authority = await open_authority(conn, key_id)
    generations = await held_generations(conn, request.principal_key, request.sources, now)
    # INVARIANT (precedence): the capacity after every refusal, so a full queue never masks one.
    if reserve is not None:
        await reserve()
    await write_slot(conn, admission_id, "get", _SLOT, authority)
    await hold(conn, admission_id, request.principal_key, won["t_cleanup"], generations)
    await bind(conn, admission_id, _SLOT, request.sources, generations)
    return admission_id


async def _decide(conn: BaseDBAsyncClient, admission_id: UUID, request: GetAdmission) -> Row | None:
    """Write the admission on the topic's unique decision: its row when it won, else None."""
    rows = await conn.execute_query_dict(
        f"INSERT INTO {SCHEMA}.admission_decisions (topic, admission_id, admission_kind, "
        "principal_key, intent_fingerprint, t0, t_read, t_cleanup, horizon_version, "
        "duplicate_until) SELECT $1, $2, 'get', $3, $4, c.now, c.now + $5::interval, "
        # WHY GREATEST: an expired token fails the row's own check otherwise, before the expiry
        # check refuses it and rolls the row back; an unexpired one keeps its exact `exp`.
        "c.now + $6::interval, $7, GREATEST($8::timestamptz, c.now) "
        "FROM (SELECT clock_timestamp() AS now) AS c ON CONFLICT (topic) DO NOTHING "
        "RETURNING t_cleanup",
        [request.topic, admission_id, request.principal_key, request.intent_fingerprint]
        + [GET_READ_SPAN, GET_CLEANUP_SPAN, HORIZON_VERSION, request.expires_at],
    )
    return rows[0] if rows else None


async def _lost(conn: BaseDBAsyncClient, topic: str) -> AdmissionRefusal:
    """Why the topic's decision was not this GET's: the admission or the marker that holds it."""
    rows = await conn.execute_query_dict(
        f"SELECT admission_id FROM {SCHEMA}.admission_decisions WHERE topic = $1", [topic]
    )
    # WHY a duplicate when the row is gone: the admission that held it may have run and billed,
    # which a cancellation would deny.
    marker = bool(rows) and rows[0]["admission_id"] is None
    return AdmissionRefusal.CANCELED if marker else AdmissionRefusal.DUPLICATE


__all__ = [
    "GET_CLEANUP_SPAN",
    "GET_READ_SPAN",
    "HORIZON_VERSION",
    "AdmissionRefusal",
    "AdmissionRefused",
    "AdmissionUncertain",
    "GetAdmission",
    "admit_get",
]
