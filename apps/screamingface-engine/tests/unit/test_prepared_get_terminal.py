"""A prepared GET's one terminal decision, its stop marker and its stop obligation (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. The first writer whose compare-and-set commits names the
GET's terminal kind; every later writer reads it. A stop with no admission on its topic decides
nothing; its marker is recorded by `mark`, under the budget (`test_prepared_stop_markers`). A
committed stop owes a bound stop until proof or the time release completes it.
INVARIANT: ``terminal_at`` and ``completed_at`` are the writing App's clock; a clock behind the row
it is checked against writes nothing (SQLSTATE 23514) and a later try writes it.
INVARIANT: a begin or a release is serialized with the stop's commit on the same rows and refused
once ``stopped`` stands, so no paid work starts after a stop.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import asyncpg
import pytest
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import (
    KEY,
    QUESTION,
    WORKER,
    Refusal,
    Slot,
    authority,
    granted,
    minted,
    open_authority,
    slot,
    stored,
)
from prepared_input_support import POSTGRES, SCHEMA, World, world
from run_registry_support import postgres_server
from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.runs.prepared_authority import ClaimAuthority, Minted
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_marker_budget import GLOBAL_MARKERS, MARKER_GRACE
from screamingface_engine.runs.prepared_terminal_rows import Committed
from screamingface_engine.runs.prepared_terminals import PreparedTerminals, StopDecision

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

LOST_AFTER = timedelta(hours=48)
HELD_S = 0.3


class _Paused(PreparedInputStore):
    """The store, with each transaction held open after its work until ``go`` is set."""

    def __init__(self, world: World) -> None:
        super().__init__(context=world.context)
        self.inside = asyncio.Event()
        self.go = asyncio.Event()

    async def transact[T](self, work: Callable[[BaseDBAsyncClient], Awaitable[T]]) -> T:
        async def held(conn: BaseDBAsyncClient) -> T:
            answer = await work(conn)
            self.inside.set()
            await self.go.wait()
            return answer

        return await super().transact(held)


async def _target(world: World) -> Slot:
    await open_authority(world.conn)
    return await slot(world, {"question": await stored(world.conn, QUESTION, "question")})


def _terminals(
    world: World,
    lost_after: timedelta = LOST_AFTER,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    store: PreparedInputStore | None = None,
) -> PreparedTerminals:
    return PreparedTerminals(store or world.store(), lost_after=lost_after, clock=clock)


def _at(stamp: datetime) -> Callable[[], datetime]:
    return lambda: stamp


async def _committed(stopping: Awaitable[StopDecision | None]) -> Committed | None:
    """The terminal a stop of an admitted topic left standing."""
    decided = await stopping
    assert decided is not None, "an admission decides its stop"
    return decided.committed


async def _row(world: World, admission_id: UUID) -> asyncpg.Record:
    row = await world.conn.fetchrow(
        f"SELECT t0, terminal_kind, terminal_at FROM {SCHEMA}.admission_decisions "
        "WHERE admission_id = $1",
        admission_id,
    )
    assert row is not None
    return row


async def _obligations(world: World) -> list[tuple[UUID, datetime | None]]:
    rows = await world.conn.fetch(
        f"SELECT admission_id, completed_at FROM {SCHEMA}.stop_obligations ORDER BY admission_id"
    )
    return [(row["admission_id"], row["completed_at"]) for row in rows]


def _sqlstate(exc: BaseException | None) -> str | None:
    """The SQLSTATE behind ``exc``, through the wrappers the database layer adds."""
    while exc is not None:
        state = getattr(exc, "sqlstate", None)
        if isinstance(state, str):
            return state
        inner = next((arg for arg in exc.args if isinstance(arg, BaseException)), None)
        exc = inner or exc.__cause__ or exc.__context__
    return None


async def test_the_first_commit_wins_and_every_later_writer_reads_it(world: World) -> None:
    target = await _target(world)
    stamp = datetime.now(UTC).replace(microsecond=0)

    first = await _terminals(world, clock=_at(stamp)).commit(target.admission_id, "succeeded")
    later = await _terminals(world).commit(target.admission_id, "failed")

    assert first == Committed(target.admission_id, True, "succeeded")
    assert later == Committed(target.admission_id, False, "succeeded")
    assert await _terminals(world).kind(target.admission_id) == "succeeded"
    row = await _row(world, target.admission_id)
    assert row["terminal_at"] == stamp, "terminal_at is the committing App's clock"
    assert await _obligations(world) == []


async def test_a_commit_for_no_such_get_answers_none(world: World) -> None:
    await _target(world)
    assert await _terminals(world).commit(uuid4(), "failed") is None


async def test_a_commit_stamped_before_t0_writes_nothing_until_the_clock_passes(
    world: World,
) -> None:
    target = await _target(world)
    t0 = (await _row(world, target.admission_id))["t0"]

    with pytest.raises(Exception) as behind:
        await _terminals(world, clock=_at(t0 - timedelta(seconds=1))).commit(
            target.admission_id, "failed"
        )

    assert _sqlstate(behind.value) == "23514"
    assert (await _row(world, target.admission_id))["terminal_kind"] is None
    later = await _terminals(world).commit(target.admission_id, "failed")
    assert later == Committed(target.admission_id, True, "failed")


async def test_a_stop_on_an_unused_topic_records_nothing_until_it_is_marked(world: World) -> None:
    terminals, topic = _terminals(world), uuid4().hex
    expires = await world.db_now() + timedelta(minutes=10)

    assert await terminals.stop(topic) is None
    assert await terminals.decision(topic) is None
    assert await terminals.mark(topic, expires, GLOBAL_MARKERS) == StopDecision(None)

    decision = await terminals.decision(topic)
    assert decision is not None and decision.admission_id is None
    assert await terminals.stop(topic) == StopDecision(None), "the marker now decides a stop"


async def test_a_stop_commits_stopped_once_and_owes_one_bound_stop(world: World) -> None:
    target, terminals = await _target(world), _terminals(world)

    first = await terminals.stop(target.topic)
    repeated = await terminals.stop(target.topic)

    assert first == StopDecision(Committed(target.admission_id, True, "stopped"))
    assert repeated == StopDecision(Committed(target.admission_id, False, "stopped"))
    assert await _obligations(world) == [(target.admission_id, None)]
    assert [due.admission_id for due in await terminals.pending_stops(10)] == [target.admission_id]


async def test_a_stop_after_a_success_loses_and_owes_nothing(world: World) -> None:
    target, terminals = await _target(world), _terminals(world)
    await terminals.commit(target.admission_id, "succeeded")

    decided = await terminals.stop(target.topic)

    assert decided == StopDecision(Committed(target.admission_id, False, "succeeded"))
    assert await _obligations(world) == []


async def test_a_stop_with_no_release_completes_on_proof(world: World) -> None:
    target = await _target(world)
    await _terminals(world).stop(target.topic)
    stamp = (await _row(world, target.admission_id))["terminal_at"] + timedelta(seconds=1)
    terminals = _terminals(world, clock=_at(stamp))

    assert await terminals.complete_unreleased(target.admission_id) is True
    assert await terminals.complete_unreleased(target.admission_id) is False

    assert await _obligations(world) == [(target.admission_id, stamp)]
    assert await terminals.pending_stops(10) == []


async def test_a_completion_stamped_before_the_stop_is_retried_not_counted(
    world: World,
) -> None:
    target = await _target(world)
    await _terminals(world).stop(target.topic)
    terminal_at = (await _row(world, target.admission_id))["terminal_at"]

    with pytest.raises(Exception) as behind:
        await _terminals(world, clock=_at(terminal_at - timedelta(seconds=1))).complete_unreleased(
            target.admission_id
        )

    assert _sqlstate(behind.value) == "23514"
    assert await _obligations(world) == [(target.admission_id, None)]
    assert await _terminals(world).complete_unreleased(target.admission_id) is True


async def test_a_released_input_needs_its_claims_end_report(world: World) -> None:
    target, terminals, auth = await _target(world), _terminals(world), authority(world)
    claim = uuid4()
    token = await granted(auth, target, claim_id=claim)
    assert await auth.read(token, target.generation("question"), target.refs()) == QUESTION
    await terminals.stop(target.topic)

    assert await terminals.complete_unreleased(target.admission_id) is False
    assert await terminals.complete_ended(target.admission_id, uuid4(), 1) is False
    assert await terminals.complete_ended(target.admission_id, claim, 2) is False
    assert await _obligations(world) == [(target.admission_id, None)]
    assert await terminals.complete_ended(target.admission_id, claim, 1) is True


async def test_a_retried_release_is_still_one_pair(world: World) -> None:
    target, auth, terminals = await _target(world), authority(world), _terminals(world)
    claim = uuid4()
    token = await granted(auth, target, claim_id=claim)
    for _ in range(2):
        assert await auth.read(token, target.generation("question"), target.refs()) == QUESTION
    await terminals.stop(target.topic)

    assert await terminals.complete_ended(target.admission_id, claim, 1) is True


async def test_two_granted_pairs_complete_only_by_time(world: World) -> None:
    """WHY raw rows: begin refuses a copy after a granted release, so the authority itself never
    grants a second pair; the rule must still hold for one."""
    target, auth = await _target(world), authority(world)
    claim = uuid4()
    token = await granted(auth, target, claim_id=claim)
    assert await auth.read(token, target.generation("question"), target.refs()) == QUESTION
    other = uuid4()
    await world.conn.execute(
        f"INSERT INTO {SCHEMA}.authority_decisions (admission_id, slot_index, op_seq, operation, "
        "claim_id, epoch, decision, authority_at, incarnation, key_id) "
        "SELECT d.admission_id, d.slot_index, d.op_seq + 1, 'release', $2, 2, 'granted', "
        "d.authority_at, d.incarnation, d.key_id "
        f"FROM {SCHEMA}.authority_decisions d WHERE d.admission_id = $1 "
        "ORDER BY d.op_seq DESC LIMIT 1",
        target.admission_id,
        other,
    )
    await _terminals(world).stop(target.topic)

    assert await _terminals(world).complete_ended(target.admission_id, claim, 1) is False
    assert await _terminals(world).complete_ended(target.admission_id, other, 2) is False
    assert await _terminals(world).release_by_time(target.admission_id) is False
    assert await _terminals(world, timedelta(0)).release_by_time(target.admission_id) is True


async def test_an_unsettled_get_past_the_lost_threshold_is_listed(world: World) -> None:
    target = await _target(world)

    assert await _terminals(world).lost(10) == []
    (due,) = await _terminals(world, timedelta(0)).lost(10)
    assert (due.admission_id, due.topic, due.kind) == (target.admission_id, target.topic, None)

    await _terminals(world).commit(target.admission_id, "failed")
    assert await _terminals(world, timedelta(0)).lost(10) == []


async def test_the_repair_window_is_measured_on_the_sweeping_apps_clock(world: World) -> None:
    target = await _target(world)
    stamp = datetime.now(UTC).replace(microsecond=0)
    await _terminals(world, clock=_at(stamp)).commit(target.admission_id, "succeeded")
    sweeper = _terminals(world, clock=_at(stamp + timedelta(seconds=10)))

    (due,) = await sweeper.settled_within(timedelta(seconds=5), timedelta(hours=1), 10)
    assert (due.admission_id, due.kind) == (target.admission_id, "succeeded")
    assert await sweeper.settled_within(timedelta(seconds=20), timedelta(hours=1), 10) == []
    assert await sweeper.settled_within(timedelta(0), timedelta(seconds=5), 10) == []


async def test_only_spent_markers_are_deleted(world: World) -> None:
    terminals, now = _terminals(world), await world.db_now()
    spent, live = uuid4().hex, uuid4().hex
    await terminals.mark(spent, now - MARKER_GRACE - timedelta(minutes=1), GLOBAL_MARKERS)
    await terminals.mark(live, now + timedelta(minutes=10), GLOBAL_MARKERS)
    target = await _target(world)

    assert await terminals.delete_spent_markers(10) == 1
    assert await terminals.decision(spent) is None
    assert await terminals.decision(live) is not None
    assert await terminals.decision(target.topic) is not None


async def test_a_begin_after_the_stop_is_refused_terminal(world: World) -> None:
    target, auth = await _target(world), authority(world)
    await _terminals(world).stop(target.topic)

    assert await auth.begin(target.topic, WORKER, uuid4()) is Refusal.TERMINAL


async def test_a_release_after_the_stop_is_refused_and_counts_no_grant(world: World) -> None:
    target, auth, terminals = await _target(world), authority(world), _terminals(world)
    token = await granted(auth, target)
    await terminals.stop(target.topic)

    assert await auth.read(token, target.generation("question"), target.refs()) is Refusal.TERMINAL
    assert await terminals.complete_unreleased(target.admission_id) is True


async def test_a_minted_claim_cannot_confirm_after_the_stop(world: World) -> None:
    target, auth = await _target(world), authority(world)
    begun = await minted(auth, target)
    await _terminals(world).stop(target.topic)

    assert await auth.confirm(begun) is Refusal.TERMINAL


async def test_a_begin_racing_a_stop_in_flight_waits_and_is_refused(world: World) -> None:
    target = await _target(world)
    paused = _Paused(world)
    stopping = asyncio.ensure_future(_terminals(world, store=paused).stop(target.topic))
    await asyncio.wait_for(paused.inside.wait(), 10)

    begin = asyncio.ensure_future(authority(world).begin(target.topic, WORKER, uuid4()))
    await asyncio.sleep(HELD_S)
    assert not begin.done(), "the begin must wait for the rows the stop holds"
    paused.go.set()

    assert await _committed(stopping) == Committed(target.admission_id, True, "stopped")
    assert await begin is Refusal.TERMINAL


async def test_a_stop_racing_a_begin_in_flight_waits_and_then_wins(world: World) -> None:
    target = await _target(world)
    paused = _Paused(world)
    beginning = asyncio.ensure_future(
        ClaimAuthority(paused, KEY).begin(target.topic, WORKER, uuid4())
    )
    await asyncio.wait_for(paused.inside.wait(), 10)

    stopping = asyncio.ensure_future(_terminals(world).stop(target.topic))
    await asyncio.sleep(HELD_S)
    assert not stopping.done(), "the stop must wait for the rows the begin holds"
    paused.go.set()

    begun = await beginning
    assert isinstance(begun, Minted)
    assert await _committed(stopping) == Committed(target.admission_id, True, "stopped")
    assert await authority(world).confirm(begun) is Refusal.TERMINAL


@pytest.mark.parametrize(
    "table", ["admission_decisions", "admission_slots", "claim_fences"], ids=["a", "sl", "f"]
)
async def test_the_stop_locks_each_row_a_begin_or_release_locks(world: World, table: str) -> None:
    target = await _target(world)
    holder = await asyncpg.connect(world.url)
    try:
        async with holder.transaction():
            await holder.fetch(
                f"SELECT 1 FROM {SCHEMA}.{table} WHERE admission_id = $1 FOR UPDATE",
                target.admission_id,
            )
            stopping = asyncio.ensure_future(_terminals(world).stop(target.topic))
            await asyncio.sleep(HELD_S)
            assert not stopping.done(), f"the stop must wait for the held {table} row"
        assert await _committed(stopping) == Committed(target.admission_id, True, "stopped")
    finally:
        await holder.close()
