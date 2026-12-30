"""The App's claim fence over prepared Router inputs: begin, confirm, authorize, read (C14, Unit 6).

FEATURE: Unit 6 prepared Router inputs. A claimed slot's begin binds the claim to the slot's
durable claim fence at a new epoch (``minted``); confirm makes that grant ``active`` and answers
its token; the run then maps its sources to generations and reads each generation's bytes with
it. The decisions are `prepared_authority_rules`; the row steps are `prepared_claim_rows`.

INVARIANT: no key, no authority row, a closed authority, or an authority under another key id
opens nothing: every step refuses ``unavailable`` and writes nothing.
INVARIANT: a token is verified before any row is read; one this key did not sign reads nothing.
INVARIANT: the epoch the newest begin mints fences every older claim of the slot. Neither a
repeated begin (it answers the same grant) nor a recheck outside this transaction can make a
second claim current.
INVARIANT: bytes leave only from the transaction that rechecked the fence, after it locked their
generation `FOR SHARE`, for exactly the group of sources the slot binds to that generation.
INVARIANT (cutoff): a release stands only if the database's clock, read once its ``granted``
decision is written, is still before the cutoff; the bytes then carry the cutoff on the App's
clock.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from types import MappingProxyType
from typing import Any, Final
from uuid import UUID

from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.runs import prepared_claim_rows as rows
from screamingface_engine.runs.prepared_authority_rules import (
    BeginFacts,
    Refusal,
    Released,
    ReleaseFacts,
    begin_refusal,
    confirm_outcome,
    record_current,
    release_refusal,
    same_instant,
    same_pair,
    terminal_state,
)
from screamingface_engine.runs.prepared_grant import MAX_WORKER_CHARS, ClaimGrant, GrantKey
from screamingface_engine.runs.prepared_input_rows import db_now
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.world.router_prepared_input import SourceBinding

Row = Mapping[str, Any]

# The most sources one run names (C14): every Router binding of a Fusion and its question.
MAX_SOURCES: Final = 256
# The generation states whose held bytes a read may release (an expired one is still held).
_READABLE_STATES: Final = frozenset({"committed", "expired"})
# The savepoint a release's `granted` decision is written under, undone when it ends too late.
_RELEASING: Final = "prepared_release"


@dataclass(frozen=True, slots=True)
class Minted:
    """A begin's outcome for confirm: the claim and the grant row its transaction committed.

    WHY no token: a grant is answered only by the confirm that made it active.
    """

    admission_id: UUID
    slot_index: int
    claim_id: UUID
    worker: str
    snapshot: Mapping[str, Any]


class ClaimAuthority:
    """The claim fence's four steps, each one transaction of the prepared input store.

    Raises (every step): whatever `PreparedInputStore.transact` raises when the store cannot
    answer (``TimeoutError``, a database error): an outage, never a refusal.

    ``clock`` is the App's monotonic clock a read's `Released.leave_by` is on.
    """

    def __init__(
        self,
        store: PreparedInputStore,
        key: GrantKey | None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._store = store
        self._key = key
        self._clock = clock

    async def begin(self, topic: str, worker: str, claim_id: UUID) -> Minted | Refusal:
        """Bind ``claim_id`` of ``worker`` to the claim fence of the slot ``topic`` runs."""
        key = self._key
        if key is None or not 0 < len(worker) <= MAX_WORKER_CHARS:
            return Refusal.UNAVAILABLE
        return await self._store.transact(lambda conn: _begin(conn, key, topic, worker, claim_id))

    async def confirm(self, minted: Minted) -> str | Refusal:
        """Make the begun grant active and answer its token, unless the fence moved on."""
        key = self._key
        if key is None:
            return Refusal.UNAVAILABLE
        return await self._store.transact(lambda conn: _confirm(conn, key, minted))

    async def authorize(
        self, token: str, refs: Sequence[SourceBinding]
    ) -> tuple[UUID, ...] | Refusal:
        """The generation the slot binds each of ``refs`` to, in order."""
        grant = self._grant(token, refs)
        if grant is None:
            return Refusal.UNAVAILABLE
        return await self._store.transact(lambda conn: _authorize(conn, grant, refs))

    async def read(
        self, token: str, generation_id: UUID, refs: Sequence[SourceBinding]
    ) -> Released | Refusal:
        """The bytes of ``generation_id`` when ``refs`` are exactly the sources bound to it."""
        grant = self._grant(token, refs)
        if grant is None:
            return Refusal.UNAVAILABLE
        clock = self._clock
        return await self._store.transact(
            lambda conn: _read(conn, grant, generation_id, refs, clock)
        )

    def _grant(self, token: str, refs: Sequence[SourceBinding]) -> ClaimGrant | None:
        if self._key is None or not 0 < len(refs) <= MAX_SOURCES:
            return None
        return self._key.verify(token)


async def _locked(
    conn: BaseDBAsyncClient, key_id: str, admission_id: UUID, slot: int
) -> rows.Row | None:
    """The slot's locked authority row when the authority is open under ``key_id``, else None."""
    row = await rows.lock_authority(conn, admission_id, slot)
    if row is None or not row["authority_open"] or row["authority_key_id"] != key_id:
        return None
    return row


async def _topic_row(conn: BaseDBAsyncClient, key_id: str, topic: str) -> rows.Row | None:
    """The locked authority row of the slot ``topic`` runs, as `_locked`, else None."""
    found = await rows.slot_of_topic(conn, topic)
    return None if found is None else await _locked(conn, key_id, *found)


async def _begin(
    conn: BaseDBAsyncClient, key: GrantKey, topic: str, worker: str, claim_id: UUID
) -> Minted | Refusal:
    row = await _topic_row(conn, key.key_id, topic)
    if row is None:
        return Refusal.UNAVAILABLE
    admission_id, slot = row["admission_id"], int(row["slot_index"])
    record = await rows.grant_record(conn, admission_id, slot, claim_id)
    now = await db_now(conn)
    fingerprint = key.capability_fingerprint(
        admission_id, slot, row["intent_fingerprint"], row["t_read"], row["authority_incarnation"]
    )
    revoked = await rows.any_revoked(conn, admission_id, slot)
    released = await rows.released_elsewhere(conn, admission_id, slot, claim_id)
    refusal = begin_refusal(BeginFacts(worker, fingerprint, row, record, now, revoked, released))
    if refusal is None and record is None:
        record = await rows.mint(conn, row, claim_id, worker, fingerprint, now)
        operation: rows.Operation = "begin_mint"
    else:
        operation = "begin_mint" if record is None else "begin_retry"
    epoch = None if record is None else int(record["granted_epoch"])
    if refusal is Refusal.SUPERSEDED and record is not None:
        await rows.set_grant_state(conn, record, "superseded", record["confirmed_at"])
    await rows.decide(conn, row, operation, _decision(refusal), claim_id, epoch, now)
    if refusal is not None or record is None:
        return refusal or Refusal.UNAVAILABLE
    return Minted(admission_id, slot, claim_id, worker, MappingProxyType(dict(record)))


async def _confirm(conn: BaseDBAsyncClient, key: GrantKey, minted: Minted) -> str | Refusal:
    admission_id, slot, claim_id = minted.admission_id, minted.slot_index, minted.claim_id
    row = await _locked(conn, key.key_id, admission_id, slot)
    if row is None:
        return Refusal.UNAVAILABLE
    record = await rows.grant_record(conn, admission_id, slot, claim_id)
    now = await db_now(conn)
    snapshot = minted.snapshot
    pair = same_pair(
        snapshot["incarnation"],
        snapshot["key_id"],
        row["authority_incarnation"],
        row["authority_key_id"],
    )
    revoked = await rows.any_revoked(conn, admission_id, slot)
    refusal, state, stamp = confirm_outcome(row, record, snapshot, pair, revoked, now)
    if state is not None and record is not None:
        await rows.set_grant_state(conn, record, state, stamp)
    epoch = int(snapshot["granted_epoch"])
    await rows.decide(conn, row, "begin_confirm", _decision(refusal), claim_id, epoch, now)
    if refusal is not None or record is None:
        return refusal or Refusal.UNAVAILABLE
    # WHY the record's fields: the token names the grant the fence holds, never the caller's.
    return key.sign(
        ClaimGrant(
            admission_id,
            slot,
            record["claim_id"],
            record["worker"],
            int(record["granted_epoch"]),
            record["incarnation"],
            record["key_id"],
            record["cutoff"],
        )
    )


async def _authorize(
    conn: BaseDBAsyncClient, grant: ClaimGrant, refs: Sequence[SourceBinding]
) -> tuple[UUID, ...] | Refusal:
    row = await _locked(conn, grant.key_id, grant.admission_id, grant.slot_index)
    if row is None:
        return Refusal.UNAVAILABLE
    record = await rows.grant_record(conn, grant.admission_id, grant.slot_index, grant.claim_id)
    now = await db_now(conn)
    wanted = [(ref.binding, ref.kind) for ref in refs]
    bound = await rows.bound_sources(conn, grant.admission_id, grant.slot_index, wanted)
    found = [bound.get(pair) for pair in wanted]
    named = all(
        source is not None and source["digest"] == "sha256:" + ref.sha256
        for source, ref in zip(found, refs, strict=True)
    )
    revoked = any(source is not None and source["revoked_at"] for source in found)
    facts = _release_facts(row, record, grant, now, revoked=revoked, integral=True, matches=named)
    refusal = release_refusal(facts)
    if refusal is not None:
        return refusal
    return tuple(source["generation_id"] for source in found if source is not None)


async def _read(
    conn: BaseDBAsyncClient,
    grant: ClaimGrant,
    generation_id: UUID,
    refs: Sequence[SourceBinding],
    clock: Callable[[], float],
) -> Released | Refusal:
    row = await _locked(conn, grant.key_id, grant.admission_id, grant.slot_index)
    if row is None:
        return Refusal.UNAVAILABLE
    record = await rows.grant_record(conn, grant.admission_id, grant.slot_index, grant.claim_id)
    group = await rows.generation_group(conn, grant.admission_id, grant.slot_index, generation_id)
    # INVARIANT: the clock is read once every lock of the read is held, so a read that waited on
    # its generation past the cutoff decides on the time it would release the bytes at.
    now = await db_now(conn)
    asked = {(ref.binding, ref.kind, "sha256:" + ref.sha256) for ref in refs}
    bound = {(each["router_binding"], each["input_kind"], each["digest"]) for each in group}
    # INVARIANT: the whole group or nothing: a group that omits a binding of the generation, or
    # names one twice, never reads it.
    exact = bool(group) and len(asked) == len(refs) and asked == bound
    payload = _held(group[0], now) if group else None
    revoked = bool(group) and group[0]["revoked_at"] is not None
    facts = _release_facts(
        row,
        record,
        grant,
        now,
        revoked=revoked,
        integral=True,
        matches=exact,
        readable=payload is not None,
    )
    refusal = release_refusal(facts)
    # INVARIANT: eligibility first, integrity last, in the work done as in the answer: only the
    # slot's own eligible read of held bytes hashes them, and refuses `invalid` if not whole.
    if refusal is None and payload is not None and not _whole(group[0], payload):
        refusal = release_refusal(replace(facts, integral=False))
    if refusal is not None or payload is None:
        await rows.decide(
            conn, row, "release", _decision(refusal), grant.claim_id, grant.epoch, now
        )
        return refusal or Refusal.UNAVAILABLE

    def late_at(at: datetime) -> Refusal | None:
        # WHY integral: the bytes were whole at ``now``, and their hold ends at the admission's
        # cleanup, never before ``t_read`` (schema), so only the cutoff can have passed since.
        return release_refusal(
            _release_facts(row, record, grant, at, revoked=revoked, integral=True, matches=exact)
        )

    return await _release(conn, row, grant, now, payload, late_at, clock)


async def _release(
    conn: BaseDBAsyncClient,
    row: rows.Row,
    grant: ClaimGrant,
    now: datetime,
    payload: bytes,
    late_at: Callable[[datetime], Refusal | None],
    clock: Callable[[], float],
) -> Released | Refusal:
    """Write the ``granted`` decision of a read decided at ``now``, then read the clock again:
    the write can wait (a lock on its table, a slow disk), and a release whose
    decision ended past the cutoff is undone and refused at the instant that found it.
    """
    seq = row["op_seq"]
    await conn.execute_script(f"SAVEPOINT {_RELEASING}")
    await rows.decide(conn, row, "release", "granted", grant.claim_id, grant.epoch, now)
    # WHY the App's clock first: the instant the database answers is no earlier than this, so the
    # cutoff carried over to the App's clock is never later than the database's.
    started = clock()
    after = await db_now(conn)
    late = late_at(after)
    if late is not None:
        # INVARIANT: no `granted` row outlives a release decided past the cutoff; the refusal
        # is recorded at the instant that found it, next in the slot's order.
        await conn.execute_script(f"ROLLBACK TO SAVEPOINT {_RELEASING}")
        row["op_seq"] = seq
        await rows.decide(conn, row, "release", late.value, grant.claim_id, grant.epoch, after)
        return late
    return Released(payload, started + (row["t_read"] - after).total_seconds())


def _release_facts(
    row: Row,
    record: Row | None,
    grant: ClaimGrant,
    now: datetime,
    *,
    revoked: bool,
    integral: bool,
    matches: bool,
    readable: bool = True,
) -> ReleaseFacts:
    """A read's facts. ``integral``: the bytes are whole; ``matches``: the request is the slot's
    own and the recorded grant is still the fence's current, active claim; ``readable``: the
    generation still holds bytes a read may release (`_held`)."""
    identical = (
        record is not None
        and record["worker"] == grant.worker
        and int(record["granted_epoch"]) == grant.epoch
        and same_pair(record["incarnation"], record["key_id"], grant.incarnation, grant.key_id)
        and same_instant(record["cutoff"], grant.cutoff)
    )
    current = (
        record is not None
        and record["state"] == "active"
        and record_current(record, row)
        and same_pair(
            grant.incarnation, grant.key_id, row["authority_incarnation"], row["authority_key_id"]
        )
    )
    return ReleaseFacts(
        open=True,
        identical=identical,
        terminal=terminal_state(row),
        lower=grant.epoch < int(row["current_epoch"]),
        expired=now >= row["t_read"],
        revoked=revoked,
        integral=integral,
        matches=matches and current,
        readable=readable,
    )


def _held(stored: Row, now: datetime) -> bytes | None:
    """A generation's bytes when it is readable and held at ``now``, else None.

    WHY apart from `_whole`: a generation that is tombstoned, past its hold or in no readable
    state is gone (``unavailable``); only bytes still held can be corrupt (``invalid``).
    """
    payload = stored["payload"]
    readable = (
        stored["state"] in _READABLE_STATES
        and not stored["tombstoned"]
        and stored["hold_until"] > now
    )
    # WHY bytes: the driver answers BYTEA as bytes, and a NULL payload holds nothing.
    if not readable or not isinstance(payload, bytes):
        return None
    return payload


def _whole(stored: Row, payload: bytes) -> bool:
    """Whether held ``payload`` is the generation's own bytes: identity codec, its recorded size
    and its recorded digest (C14: a wrong codec or corrupt content is ``invalid``)."""
    digest = "sha256:" + hashlib.sha256(payload).hexdigest()
    return (
        stored["codec"] == "identity"
        and len(payload) == stored["size_bytes"]
        and digest == stored["digest"]
    )


def _decision(refusal: Refusal | None) -> str:
    return "granted" if refusal is None else refusal.value


__all__ = ["MAX_SOURCES", "ClaimAuthority", "Minted"]
