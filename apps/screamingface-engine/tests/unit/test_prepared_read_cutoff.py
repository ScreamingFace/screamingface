"""A read whose bytes are ready only past its cutoff sends none of them (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. A read decides at its slot's ``t_read`` on the database's
clock; the decision is written, committed and answered over core NATS, and each step takes time.
INVARIANT (gate 1): the clock is read again once the ``granted`` decision is written; a decision
that ended at or past ``t_read`` is rolled back and refused at that later instant, so no
``granted`` row and no byte exists for it.
INVARIANT (gate 2): bytes whose decision committed in time but whose answer is ready only past
the cutoff leave as ``expired`` with an empty body: zero bytes of them on the wire. The committed
``granted`` stands, nothing is recorded after it, and the App logs the suppression.
INVARIANT: bytes ready in time leave with their budget, the whole milliseconds left to ``t_read``
when the App sends them.

WHY real PostgreSQL and a real broker: only the database's clock can pass ``t_read``, and the
zero bytes are those the run's own request receives.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime, timedelta
from typing import Final

import pytest
import pytest_asyncio
from nats.aio.client import Client
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import (
    DEFINITION,
    KEY,
    Refusal,
    Slot,
    authority,
    decisions,
    granted,
    open_authority,
    slot,
    stored,
)
from prepared_input_support import POSTGRES, SCHEMA, World, world
from pydantic import SecretStr
from run_registry_support import postgres_server
from test_prepared_input_round_trip import SECRET, _answering, claims, nc
from test_topic_claims_contract import NATS_URL, NO_BROKER
from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine import prepared_input_wire as wire
from screamingface_engine.adapters.prepared_input_nats import READ_SUPPRESSED
from screamingface_engine.adapters.topic_claims_jetstream import JetStreamTopicClaims
from screamingface_engine.config import Settings
from screamingface_engine.runs.prepared_authority import ClaimAuthority
from screamingface_engine.runs.prepared_authority_rules import Released
from screamingface_engine.runs.prepared_grant import GrantKey
from screamingface_engine.runs.prepared_input_serving import prepared_input_serving
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.subjects import PREPARED_INPUT_READ_SUBJECT

pytestmark = POSTGRES
__all__ = ["claims", "nc", "orm_cache_cleared", "postgres_server", "world"]

READ_IN: Final = timedelta(seconds=2)
APP_KEY: Final = GrantKey(SECRET.encode())
# WHY a slack below the budget: the App reads its clock before it asks the database for the
# time, so the budget it sends is smaller than the time left by that one round trip.
SLACK_S: Final = 0.05
# WHY a fixed App clock: the instant the bytes must leave by is then the time left to ``t_read``
# on the database's clock, offset by this.
APP_NOW: Final = 1000.0
WRITE_WAIT_S: Final = 0.3


class _HeldCommit(PreparedInputStore):
    """The store, with a read's transaction held open after its work until ``go``: its decision is
    written in time, and its commit lands when the test says."""

    def __init__(self, world: World) -> None:
        super().__init__(context=world.context)
        self.inside = asyncio.Event()
        self.go = asyncio.Event()

    async def transact[T](self, work: Callable[[BaseDBAsyncClient], Awaitable[T]]) -> T:
        async def held(conn: BaseDBAsyncClient) -> T:
            answer = await work(conn)
            if isinstance(answer, bytes):
                self.inside.set()
                await self.go.wait()
            return answer

        return await super().transact(held)


@pytest_asyncio.fixture
async def held(world: World, claims: JetStreamTopicClaims) -> AsyncIterator[_HeldCommit]:
    """The App serving reads from a store whose read commits are held, as a hosted node does."""
    store = _HeldCommit(world)
    settings = Settings(
        runner="queue", nats_url=NATS_URL, prepared_input_grant_key=SecretStr(SECRET)
    )
    serving = prepared_input_serving(
        settings, store, claims=lambda: JetStreamTopicClaims(NATS_URL, config=claims.config)
    )
    assert serving is not None
    task = asyncio.create_task(serving.run())
    try:
        await _answering(task)
        yield store
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def _ready(world: World) -> tuple[Slot, str]:
    """A slot binding one definition, ``READ_IN`` before its cutoff, and the App's grant on it."""
    await open_authority(world.conn, key_id=APP_KEY.key_id)
    definition = await stored(world.conn, DEFINITION, "definition")
    target = await slot(world, {"router_1": definition}, read_in=READ_IN)
    return target, await granted(ClaimAuthority(world.store(), APP_KEY), target)


def _read_request(target: Slot, token: str) -> bytes:
    refs = [(ref.binding, ref.kind, ref.sha256) for ref in target.refs()]
    return wire.encode_read(token, target.generation("router_1"), refs)


async def _t_read(world: World, target: Slot) -> datetime:
    t_read = await world.conn.fetchval(
        f"SELECT t_read FROM {SCHEMA}.admission_decisions WHERE admission_id = $1",
        target.admission_id,
    )
    assert isinstance(t_read, datetime)
    return t_read


async def _db_now(world: World) -> datetime:
    now = await world.conn.fetchval("SELECT clock_timestamp()")
    assert isinstance(now, datetime)
    return now


async def _past(world: World, t_read: datetime) -> None:
    """Until the database's clock reaches ``t_read``."""
    while await _db_now(world) < t_read:
        await asyncio.sleep(0.05)


async def _waiting_on(world: World, statement: str) -> None:
    """Until a session waits on a lock in a statement that contains ``statement``."""
    while not await world.conn.fetchval(
        "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
        "AND query LIKE '%' || $1 || '%'",
        statement,
    ):
        # WHY the clear: this poll runs inside the holder's transaction, where PostgreSQL keeps
        # its first pg_stat_activity snapshot to the end, so a later wait is unseen.
        await world.conn.execute("SELECT pg_stat_clear_snapshot()")
        await asyncio.sleep(0.05)


async def _releases(world: World, target: Slot) -> list[str]:
    found = await decisions(world.conn, target.admission_id)
    return [decision for operation, decision in found if operation == "release"]


async def _gap_free(world: World, target: Slot) -> bool:
    """The slot's decisions hold consecutive places in its order, and its fence names the last."""
    seqs = [
        row["op_seq"]
        for row in await world.conn.fetch(
            f"SELECT op_seq FROM {SCHEMA}.authority_decisions WHERE admission_id = $1 "
            "ORDER BY op_seq",
            target.admission_id,
        )
    ]
    fence = await world.conn.fetchval(
        f"SELECT op_seq FROM {SCHEMA}.claim_fences WHERE admission_id = $1",
        target.admission_id,
    )
    return seqs == list(range(seqs[0], seqs[0] + len(seqs))) and fence == seqs[-1]


async def _locked_out(world: World) -> None:
    """Lock the decision table against writes in a transaction on the test's own connection."""
    await world.conn.execute(f"LOCK TABLE {SCHEMA}.authority_decisions IN SHARE MODE")


async def test_a_release_whose_decision_write_waits_past_t_read_is_expired_never_granted(
    world: World,
) -> None:
    """Delayed INSERT: the read decides before ``t_read``, and its decision row is written after.

    WHY a table lock: the decision INSERT waits on it while the database's clock passes the cutoff.
    """
    await open_authority(world.conn)
    definition = await stored(world.conn, DEFINITION, "definition")
    target = await slot(world, {"router_1": definition}, read_in=READ_IN)
    auth = authority(world)
    token = await granted(auth, target)
    t_read = await _t_read(world, target)
    holder = world.conn.transaction()
    await holder.start()
    await _locked_out(world)
    read = asyncio.create_task(auth.read(token, definition, target.refs()))
    async with asyncio.timeout(10):
        await _waiting_on(world, "INSERT INTO")
        assert await world.conn.fetchval("SELECT clock_timestamp() < $1", t_read)
        await _past(world, t_read)
    await holder.rollback()

    assert await read is Refusal.EXPIRED
    assert await _releases(world, target) == ["expired"]
    # The undone grant leaves no hole: the refusal takes the place it would have held.
    assert await _gap_free(world, target)


async def test_the_instant_bytes_must_leave_by_is_t_read_as_of_after_the_decision_write(
    world: World,
) -> None:
    """A decision write that waits, still before ``t_read``, shortens the time the bytes have.

    WHY: the App's clock reads `APP_NOW`, so ``leave_by - APP_NOW`` is the time to ``t_read`` the
    read measured, which must be from after its write, not from when it decided.
    """
    await open_authority(world.conn)
    definition = await stored(world.conn, DEFINITION, "definition")
    target = await slot(world, {"router_1": definition}, read_in=READ_IN)
    auth = ClaimAuthority(world.store(), KEY, clock=lambda: APP_NOW)
    token = await granted(auth, target)
    t_read = await _t_read(world, target)
    holder = world.conn.transaction()
    await holder.start()
    await _locked_out(world)
    read = asyncio.create_task(auth.read(token, definition, target.refs()))
    async with asyncio.timeout(10):
        await _waiting_on(world, "INSERT INTO")
    await asyncio.sleep(WRITE_WAIT_S)
    written = await _db_now(world)
    await holder.rollback()
    released = await read
    done = await _db_now(world)

    assert written < t_read
    assert isinstance(released, Released)
    assert bytes(released) == DEFINITION
    left_s = released.leave_by - APP_NOW
    assert (t_read - done).total_seconds() <= left_s <= (t_read - written).total_seconds()
    assert await _releases(world, target) == ["granted"]
    assert await _gap_free(world, target)


@NO_BROKER
async def test_bytes_ready_only_past_t_read_leave_as_expired_with_no_body(
    world: World, held: _HeldCommit, nc: Client, caplog: pytest.LogCaptureFixture
) -> None:
    """Delayed COMMIT: the decision is written in time, and the answer is ready after the cutoff."""
    caplog.set_level(logging.WARNING)
    target, token = await _ready(world)
    t_read = await _t_read(world, target)
    asking = asyncio.create_task(
        nc.request(PREPARED_INPUT_READ_SUBJECT, _read_request(target, token), timeout=10)
    )
    async with asyncio.timeout(10):
        await held.inside.wait()
        assert await world.conn.fetchval("SELECT clock_timestamp() < $1", t_read)
        await _past(world, t_read)
    held.go.set()
    reply = await asking

    assert (reply.data, wire.status_of(reply.headers)) == (b"", "expired")
    assert wire.BUDGET_HEADER not in (reply.headers or {})
    # The grant committed before the cutoff stands, and nothing implies it was never made.
    assert await _releases(world, target) == ["granted"]
    assert any(record.getMessage().startswith(READ_SUPPRESSED) for record in caplog.records)


@NO_BROKER
async def test_bytes_ready_in_time_leave_with_their_budget_to_t_read(
    world: World, held: _HeldCommit, nc: Client
) -> None:
    target, token = await _ready(world)
    t_read = await _t_read(world, target)
    held.go.set()

    before = await _db_now(world)
    reply = await nc.request(PREPARED_INPUT_READ_SUBJECT, _read_request(target, token), timeout=10)
    after = await _db_now(world)

    assert (reply.data, wire.status_of(reply.headers)) == (DEFINITION, "ok")
    assert reply.headers is not None
    budget_s = int(reply.headers[wire.BUDGET_HEADER]) / 1000
    assert (t_read - after).total_seconds() - SLACK_S <= budget_s
    assert budget_s <= (t_read - before).total_seconds()
    assert await _releases(world, target) == ["granted"]
