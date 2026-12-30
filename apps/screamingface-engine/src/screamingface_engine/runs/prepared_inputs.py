"""The C14 prepared Router input store: explicit preparation on PostgreSQL (Unit 6).

FEATURE: Unit 6 prepared Router inputs. ``PUT /v1/router-inputs/{kind}/sha256/{hex}`` stores one
verified definition or question for its owner and answers its receipt (C14).
STORY: as an SDK caller, I prepare a Router definition or question once, and refer to it by its
digest while it is valid.

INVARIANT (order): the identity lookup, then capacity, then this request's staged reservation,
then the body, then the commit. An unexpired object answers without a body byte and is never
charged again.
INVARIANT: expiry is written once, at the commit: the DB clock + 24 h. A retry before it answers
the same receipt and never moves it.
INVARIANT: concurrent first PUTs each reserve; the first commit wins, and each other releases its
own reservation uncharged and answers the winner's receipt. Never a 409.
INVARIANT: nothing here deletes a committed generation (`prepared_input_rows`).
INVARIANT: a failed, rejected or abandoned PUT leaves nothing: its own reservation is rolled back
before the failure propagates.
INVARIANT: each store transaction, its pool wait included, ends within `TRANSACTION_S`; giving
its connection back to the pool, a ROLLBACK included, takes at most `CLEANUP_S` more. No path
keeps a connection out of the pool or leaves a transaction open on one.
WHY no crash reclaim here: the sweep reclaims a crashed App's reservation at ``staged_at`` + 120 s
(`runs/prepared_input_sweep.py`), and a commit against a reclaimed one refuses.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Collection
from datetime import timedelta
from typing import Concatenate, Final, cast
from uuid import UUID, uuid4

import anyio
import asyncpg
from asyncpg.pool import PoolConnectionProxy
from pydantic import ValidationError
from tortoise.backends.asyncpg.client import AsyncpgDBClient, TransactionWrapper
from tortoise.backends.base.client import BaseDBAsyncClient
from tortoise.connection import get_connections
from tortoise.context import TortoiseContext

from screamingface_engine.router_definition import MAX_DEFINITION_BYTES, Definition
from screamingface_engine.router_vocabulary import RouterPolicy
from screamingface_engine.runs.db import CONNECTION, UNAVAILABLE_ERRORS, using
from screamingface_engine.runs.prepared_input_quota import (
    SCHEMA,
    SHARDS,
    QuotaLimits,
    check_capacity,
    ensure_shards,
    lock_shards,
    shift,
)
from screamingface_engine.runs.prepared_input_rows import (
    Reservation,
    StoredInput,
    db_now,
    digest,
    generation_row,
    key_row,
    lock_key,
    release,
    stored,
    valid,
    write_commit,
)
from screamingface_engine.world.router_prepared_input import (
    InputKind,
    PreparedInputInvalid,
    verified_revision,
)
from screamingface_engine.world.router_question import MAX_QUESTION_BYTES, question_document

logger = logging.getLogger(__name__)

# WHY not in `config.RECOGNIZED_CAPABILITY_IDS`: this release refuses to advertise it, so no node
# opens the store and every PUT answers the dormant 400; tests inject a store.
PREPARED_INPUT_CAPABILITY_ID: Final = "router-input-ref-v1"
# A prepared object is valid while the DB clock is before its commit + 24 h.
VALIDITY: Final = timedelta(hours=24)
# A staged row's expiry is the instant its reservation becomes reclaimable; nothing reads it as a
# validity.
RECLAIM_AFTER: Final = timedelta(seconds=120)
# WHY: the liveness bound on one store transaction, its pool wait included. Past it the PUT
# answers 503 with Retry-After 5: the transaction rolled back or its commit went unacknowledged,
# and a retry converges at the identity lookup on one receipt and one charge.
TRANSACTION_S: Final = 30.0
# WHY: the bound on giving a store transaction's connection back, its ROLLBACK included. Past it
# the connection is closed instead, and the server ends the transaction with it.
CLEANUP_S: Final = 5.0
KIND_CAPS: Final[dict[InputKind, int]] = {
    "definition": MAX_DEFINITION_BYTES,
    "question": MAX_QUESTION_BYTES,
}

BodyReader = Callable[[], Awaitable[bytes]]


class BodyRejected(ValueError):
    """The body is not the bytes its path names: ``422 invalid_request``."""


class StoreUnavailable(RuntimeError):
    """The store could not answer, or the outcome is unknown: ``503``, ``Retry-After: 5``."""


class ReservationLost(StoreUnavailable):
    """The commit met a reservation that is no longer staged: it was reclaimed."""


class PreparedInputStore:
    """The authority's explicit preparation, in the Run registry's own Tortoise context.

    WHY the context is shared, not owned: the Run registry opens and closes it; this store never
    closes a connection.
    """

    def __init__(
        self,
        *,
        context: TortoiseContext,
        limits: QuotaLimits | None = None,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._context = context
        self._limits = limits or QuotaLimits()
        self._new_id = new_id

    async def put_definition(
        self, owner: str, sha256: str, declared: int | None, read_body: BodyReader
    ) -> StoredInput:
        """Store a Router definition ``D`` under its bare digest, or answer the valid one.

        ``declared`` is the request's ``Content-Length`` (None when absent), at most 64 KiB.

        Raises:
            CapacityRefused: before ``read_body`` is called.
            BodyRejected: not the canonical C3 bytes of a closed ``D`` with this digest whose
                policy is a router-policy.
            StoreUnavailable: the store could not answer, or a transaction did not end within
                `TRANSACTION_S`; ``ReservationLost`` when the reservation was reclaimed.
            Exception: whatever ``read_body`` raises, unchanged, after the reservation is released.
        """
        return await self._put("definition", owner, sha256, declared, read_body)

    async def put_question(
        self, owner: str, sha256: str, declared: int | None, read_body: BodyReader
    ) -> StoredInput:
        """Store a Router question, 1..16,384 bytes of strict UTF-8, under its bare digest.

        Raises: as `put_definition`; `BodyRejected` for an empty or not strict UTF-8 question.
        """
        return await self._put("question", owner, sha256, declared, read_body)

    async def reserve(
        self, owner: str, kind: InputKind, sha256: str, declared: int | None
    ) -> StoredInput | Reservation:
        """The valid object, or this request's new reservation of ``declared`` or the kind cap.

        Raises:
            CapacityRefused: nothing is charged and no row is left.
            TimeoutError: the transaction did not end within `TRANSACTION_S` and rolled back.
        """
        cap = KIND_CAPS[kind]
        if declared is not None and not 0 <= declared <= cap:
            raise ValueError("a declared length is checked against the kind cap first")
        need = cap if declared is None else declared
        return await self._transaction(
            self._reserve_in, owner, kind, sha256, need, declared is not None
        )

    async def commit(self, reservation: Reservation, data: bytes) -> StoredInput:
        """Commit verified ``data`` against ``reservation``, or answer the object that won.

        Raises:
            BodyRejected: ``data`` is not the declared length, or is longer than the reservation.
            ReservationLost: the reservation is no longer staged; nothing is stored.
            TimeoutError: the transaction did not end within `TRANSACTION_S`: it rolled back, or
                its commit went unacknowledged and a retry finds it at the identity lookup.
        """
        r = reservation
        size = len(data)
        if size > r.size_bytes or (r.declared and size != r.size_bytes):
            raise BodyRejected("the body is not its declared length")
        # WHY a new id: an undeclared body shorter than the kind cap commits as a new row.
        committed_id = r.generation_id if size == r.size_bytes else self._new_id()
        return await self._transaction(_commit_in, r, committed_id, data)

    async def abort(self, reservation: Reservation) -> bool:
        """Roll this request's reservation back; False when it is no longer a staged row.

        WHY safe after an unknown commit outcome: only the exact still-staged row that never held
        a byte is removed, so a committed or replacement generation is never touched.

        Raises:
            TimeoutError: the transaction did not end within `TRANSACTION_S` and rolled back.
        """
        return await self._transaction(_release_in, reservation)

    async def transact[T](self, work: Callable[[BaseDBAsyncClient], Awaitable[T]]) -> T:
        """Run ``work`` in one store transaction: how the sweep runs each batch.

        Raises:
            TimeoutError: the transaction did not end within `TRANSACTION_S`.
        """
        return await self._transaction(work)

    def pool_size(self) -> int:
        """How many connections the Runs pool, which every store transaction takes one of, holds."""
        with using(self._context):
            client = get_connections().get(CONNECTION)
        # INVARIANT: `prepared_input_store` opens the store on PostgreSQL only.
        assert isinstance(client, AsyncpgDBClient)
        return client.pool_maxsize

    async def _transaction[**P, T](
        self,
        work: Callable[Concatenate[BaseDBAsyncClient, P], Awaitable[T]],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> T:
        """Run ``work`` in one store transaction, within the bounds the module INVARIANT names.

        WHY not Tortoise's `in_transaction`: it checks a connection out, then BEGINs, with no
        cleanup between the two, so a deadline inside BEGIN keeps that connection out of the
        pool for good; and its ROLLBACK and its pool release have no bound. This takes the same
        steps on the same Tortoise transaction wrapper, and gives the connection back itself.
        WHY no context variable: the wrapper is passed to ``work``, never made the task's current
        connection, so a later transaction in the same request cannot nest in this one.
        """
        deadline = asyncio.get_running_loop().time() + TRANSACTION_S
        with using(self._context):
            client = get_connections().get(CONNECTION)
            # INVARIANT: `prepared_input_store` opens the store on PostgreSQL only.
            assert isinstance(client, AsyncpgDBClient)
            async with asyncio.timeout_at(deadline):
                # Opens the pool on first use, as `in_transaction` does.
                await client.acquire_connection().ensure_connection()
                pool = client._pool
                assert pool is not None
                connection = await pool.acquire()
            transaction = TransactionWrapper(client)
            # WHY a cast: the pool's proxy forwards every connection method, and Tortoise's own
            # pooled transaction keeps the same proxy here.
            transaction._connection = cast(asyncpg.Connection, connection)
            committed = False
            try:
                async with asyncio.timeout_at(deadline):
                    await transaction.begin()
                    result = await work(transaction, *args, **kwargs)
                    await transaction.commit()
                committed = True
            finally:
                await _give_back(pool, connection, None if committed else transaction)
            return result

    async def _reserve_in(
        self,
        conn: BaseDBAsyncClient,
        owner: str,
        kind: InputKind,
        sha256: str,
        need: int,
        declared: bool,
    ) -> StoredInput | Reservation:
        key = await lock_key(conn, owner, kind, sha256)
        current = await generation_row(conn, key["current_generation_id"])
        if current is not None and valid(current, await db_now(conn)):
            return stored(kind, sha256, current)
        await ensure_shards(conn, owner, self._limits)
        await lock_shards(conn, owner)
        now = await db_now(conn)
        # A refusal raises inside the transaction, so it rolls back whatever this one created:
        # no guard, key or charge is left behind.
        await check_capacity(conn, owner, need, self._limits, now)
        generation_id = self._new_id()
        shard = generation_id.int % SHARDS
        await conn.execute_query(
            f"INSERT INTO {SCHEMA}.generations (id, logical_key_id, generation_no, "
            "principal_key, kind, digest, size_bytes, state, staged_at, base_expiry, "
            "quota_shard) VALUES ($1, $2, $3, $4, $5, $6, $7, 'staged', $8, $9, $10)",
            [generation_id, key["id"], key["next_generation"], owner, kind, digest(sha256)]
            + [need, now, now + RECLAIM_AFTER, shard],
        )
        await shift(conn, owner, shard, need, target="staged")
        await conn.execute_query(
            f"UPDATE {SCHEMA}.logical_keys SET staged_generation_id = $2, "
            "next_generation = next_generation + 1 WHERE id = $1",
            [key["id"], generation_id],
        )
        return Reservation(
            generation_id, key["id"], owner, kind, sha256, need, declared, shard, now
        )

    async def _put(
        self,
        kind: InputKind,
        owner: str,
        sha256: str,
        declared: int | None,
        read_body: BodyReader,
    ) -> StoredInput:
        outcome = await _answered(self.reserve(owner, kind, sha256, declared))
        if isinstance(outcome, StoredInput):
            return outcome
        try:
            data = await read_body()
            _check(outcome, data)
            return await _answered(self.commit(outcome, data))
        except BaseException:
            # WHY shielded: a cancelled request still releases its reservation now, rather
            # than leaving it to count until the reclaim.
            with anyio.CancelScope(shield=True):
                await self._abort_quietly(outcome)
            raise

    async def _abort_quietly(self, reservation: Reservation) -> None:
        try:
            await self.abort(reservation)
        except UNAVAILABLE_ERRORS as exc:
            # INVARIANT: the type only: a driver's text could carry the owner or the digest. The
            # reclaim releases the row later.
            logger.warning(
                "a prepared input reservation was left for the reclaim (%s)", type(exc).__name__
            )


def prepared_input_store(
    advertised: Collection[str], context: TortoiseContext | None, *, local: bool
) -> PreparedInputStore | None:
    """The admission store, only where explicit preparation is on; None keeps the PUT and the
    prepared root GET dormant (400 after identity) and refuses a prepared Run (422), no store IO.

    INVARIANT: only a hosted node, on PostgreSQL, that advertises ``router-input-ref-v1`` opens
    it. WHY apart from `prepared_settlement_store`: a withdrawn capability still has admitted work
    to settle and inputs to read and reclaim (C14), which is not accepting a new PUT.
    """

    if PREPARED_INPUT_CAPABILITY_ID not in advertised:
        return None
    return prepared_settlement_store(context, local=local)


def prepared_settlement_store(
    context: TortoiseContext | None, *, local: bool
) -> PreparedInputStore | None:
    """The store behind prepared work already admitted: its begins, reads, stops and outcomes.
    INVARIANT: any hosted PostgreSQL context opens it; the App asks only while the fleet switch
    is on (`prepared_wiring.fleet_settlement_store`, C14 G6)."""

    if local or context is None:
        return None
    if context.connections.get(CONNECTION).capabilities.dialect != "postgres":
        return None
    return PreparedInputStore(context=context)


async def _commit_in(
    conn: BaseDBAsyncClient, r: Reservation, committed_id: UUID, data: bytes
) -> StoredInput:
    key = await key_row(conn, r.logical_key_id)
    own = await generation_row(conn, r.generation_id, lock=True)
    # WHY a missing key too: once the sweep reclaims a reservation, the key it leaves empty goes
    # in the same pass.
    if key is None or own is None or own["state"] != "staged":
        raise ReservationLost()
    now = await db_now(conn)
    current = await generation_row(conn, key["current_generation_id"], lock=True)
    if current is not None and valid(current, now):
        await release(conn, r)
        return stored(r.kind, r.sha256, current)
    expires_at = now + VALIDITY
    await write_commit(conn, r, key, current, committed_id, data, expires_at)
    return StoredInput(r.kind, r.sha256, len(data), expires_at)


async def _release_in(conn: BaseDBAsyncClient, reservation: Reservation) -> bool:
    if await key_row(conn, reservation.logical_key_id) is None:
        return False
    return await release(conn, reservation)


async def _give_back(
    pool: asyncpg.Pool, connection: PoolConnectionProxy, open_transaction: TransactionWrapper | None
) -> None:
    """Give ``connection`` back to ``pool`` within `CLEANUP_S`, rolling ``open_transaction`` back.

    INVARIANT: the pool gets its connection back on every path. Past the bound, asyncpg closes
    the connection instead of waiting, and the server then ends its transaction and its locks.
    INVARIANT: an unavailable store here never replaces the work's outcome: after a commit the
    answer is still the commit's. It is logged by its type only.
    """
    end_by = asyncio.get_running_loop().time() + CLEANUP_S
    try:
        if open_transaction is not None:
            async with asyncio.timeout_at(end_by):
                await open_transaction.rollback()
    except UNAVAILABLE_ERRORS as exc:
        logger.warning("a prepared input transaction did not roll back (%s)", type(exc).__name__)
    finally:
        try:
            # A budget of zero still returns at once: the connection is closed, not reused.
            budget = max(end_by - asyncio.get_running_loop().time(), 0.0)
            await pool.release(connection, timeout=budget)
        except UNAVAILABLE_ERRORS as exc:
            logger.warning(
                "a prepared input connection was closed, not given back (%s)", type(exc).__name__
            )


async def _answered[T](call: Awaitable[T]) -> T:
    try:
        return await call
    except UNAVAILABLE_ERRORS as exc:
        raise StoreUnavailable("the prepared input store did not answer") from exc


def _check(reservation: Reservation, data: bytes) -> None:
    """Prove ``data`` is the object its path names, by the codec its kind's readers use."""

    try:
        if reservation.kind == "question":
            question_document(data, reservation.sha256)
        else:
            verified_revision(data, digest(reservation.sha256))
            # WHY the closed `D` schema and the policy kind admission checks: a `D` that admission
            # would refuse holds no quota for 24 h. `D` also parses a named profile's
            # `unique-argmax-v1`, which never runs as a prepared Router (C2, C15).
            definition = Definition.model_validate_json(data)
            if not isinstance(definition.policy, RouterPolicy):
                raise ValueError("a prepared definition carries a router-policy")
    except (PreparedInputInvalid, ValidationError, ValueError, RecursionError):
        raise BodyRejected("the body is not the object its path names") from None


__all__ = [
    "KIND_CAPS",
    "PREPARED_INPUT_CAPABILITY_ID",
    "VALIDITY",
    "BodyReader",
    "BodyRejected",
    "PreparedInputStore",
    "Reservation",
    "ReservationLost",
    "StoreUnavailable",
    "StoredInput",
    "prepared_input_store",
    "prepared_settlement_store",
]
