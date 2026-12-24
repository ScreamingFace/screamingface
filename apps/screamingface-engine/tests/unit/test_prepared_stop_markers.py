"""Unused-topic stop markers on the decision table: their expiry and their global bound (Unit 6).

FEATURE: Unit 6 prepared Router inputs (C14). A stop of a topic no admission holds marks it, so a
prepared GET started on it later is refused; the marker keeps the stop token's signed ``exp`` and
is eligible for deletion exactly `MARKER_GRACE` past it, on the database clock.
INVARIANT: a stop decides an admission that holds its topic first, whatever the marker budget.
INVARIANT: no more than the cap of markers stand; one past it is refused with the release estimate
of the marker whose deletion makes room, and writes nothing. Marker writes are serialized, so two
racing stops never both take the last room and no number of concurrent stops overshoots the cap.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from functools import partial
from uuid import uuid4

import pytest
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import QUESTION, Slot, open_authority, slot, stored
from prepared_input_support import POSTGRES, SCHEMA, World, world
from run_registry_support import postgres_server
from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.runs import prepared_terminal_rows as rows
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_marker_budget import (
    DEFAULT_POOL,
    GLOBAL_MARKERS,
    MARKER_GRACE,
    SWEEP_LAG,
    MarkerRefused,
)
from screamingface_engine.runs.prepared_terminal_rows import Committed
from screamingface_engine.runs.prepared_terminals import PreparedTerminals, StopDecision

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

LOST_AFTER = timedelta(hours=48)
# WHY a slack: the statements run a little after the test reads the clock.
SLACK_S = 2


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


def _terminals(world: World, store: PreparedInputStore | None = None) -> PreparedTerminals:
    return PreparedTerminals(store or world.store(), lost_after=LOST_AFTER)


async def _target(world: World) -> Slot:
    await open_authority(world.conn)
    return await slot(world, {"question": await stored(world.conn, QUESTION, "question")})


async def _markers(world: World) -> dict[str, tuple[datetime, datetime]]:
    rows = await world.conn.fetch(
        "SELECT topic, marker_token_expires_at, marker_keep_until "
        f"FROM {SCHEMA}.admission_decisions WHERE admission_id IS NULL"
    )
    return {
        row["topic"]: (row["marker_token_expires_at"], row["marker_keep_until"]) for row in rows
    }


async def _now(world: World) -> datetime:
    now: datetime = await world.db_now()
    return now


async def test_an_unused_topic_is_decided_by_nothing_and_marks_nothing(world: World) -> None:
    assert await _terminals(world).stop(uuid4().hex) is None
    assert await _markers(world) == {}


async def test_a_marker_keeps_its_tokens_signed_expiry_and_one_grace_past_it(
    world: World,
) -> None:
    terminals, topic = _terminals(world), uuid4().hex
    exp = (await _now(world)).replace(microsecond=0) + timedelta(seconds=600)

    assert await terminals.mark(topic, exp, GLOBAL_MARKERS) == StopDecision(None)
    assert await terminals.mark(topic, exp + timedelta(hours=1), GLOBAL_MARKERS) == StopDecision(
        None
    )
    assert await terminals.stop(topic) == StopDecision(None)

    assert await _markers(world) == {topic: (exp, exp + MARKER_GRACE)}


async def test_a_mark_on_a_topic_an_admission_holds_decides_it_whatever_the_cap(
    world: World,
) -> None:
    target = await _target(world)
    exp = await _now(world) + timedelta(hours=1)

    decided = await _terminals(world).mark(target.topic, exp, 0)

    assert decided == StopDecision(Committed(target.admission_id, True, "stopped"))
    assert await _markers(world) == {}


async def test_a_marker_is_eligible_exactly_one_grace_past_its_tokens_expiry(
    world: World,
) -> None:
    terminals, kept, spent = _terminals(world), uuid4().hex, uuid4().hex
    now = await _now(world)
    await terminals.mark(kept, now - MARKER_GRACE + timedelta(seconds=30), GLOBAL_MARKERS)
    await terminals.mark(spent, now - MARKER_GRACE - timedelta(milliseconds=500), GLOBAL_MARKERS)

    assert await terminals.delete_spent_markers(10) == 1

    assert list(await _markers(world)) == [kept]


@pytest.mark.parametrize(
    ("before", "deleted"),
    [
        (timedelta(seconds=1), False),
        (timedelta(milliseconds=1), False),
        (timedelta(microseconds=1), False),
        (timedelta(0), True),
    ],
    ids=["exp+3599", "exp+3599.999", "a microsecond before", "exp+3600"],
)
async def test_the_sweep_keeps_a_marker_until_exactly_one_grace_past_its_expiry(
    world: World, before: timedelta, deleted: bool
) -> None:
    """WHY a pinned instant: the boundary is one instant of the database clock, which no test can
    land on; the very predicate the sweep runs is asked at it instead."""
    store, topic = world.store(), uuid4().hex
    exp = (await _now(world)).replace(microsecond=0) + timedelta(hours=1)
    await _terminals(world, store).mark(topic, exp, GLOBAL_MARKERS)
    at = exp + MARKER_GRACE - before

    swept = await store.transact(partial(rows.delete_spent_markers, limit=10, at=at))

    assert swept == int(deleted)
    assert (topic in await _markers(world)) is not deleted


async def test_a_marker_past_the_global_cap_is_refused_with_the_first_release(
    world: World,
) -> None:
    terminals, overdue, live, refused = _terminals(world), *(uuid4().hex for _ in range(3))
    now = await _now(world)
    # WHY overdue: its release, keep-until plus the sweep's lag, is already past; the estimate
    # then counts one more lag from now.
    await terminals.mark(overdue, now - MARKER_GRACE - SWEEP_LAG - timedelta(seconds=100), 9)
    await terminals.mark(live, now + timedelta(seconds=100), 9)

    with pytest.raises(MarkerRefused) as at_cap:
        await terminals.mark(refused, now + timedelta(hours=1), 2)
    with pytest.raises(MarkerRefused) as above_cap:
        await terminals.mark(refused, now + timedelta(hours=1), 1)

    lag_s = int(SWEEP_LAG.total_seconds())
    grace_s = int(MARKER_GRACE.total_seconds())
    assert lag_s - SLACK_S <= at_cap.value.retry_after_s <= lag_s + SLACK_S
    second = 100 + grace_s + lag_s
    assert second - SLACK_S <= above_cap.value.retry_after_s <= second + SLACK_S
    assert set(await _markers(world)) == {overdue, live}


async def test_two_racing_marks_never_both_take_the_last_room(world: World) -> None:
    paused, first, second = _Paused(world), uuid4().hex, uuid4().hex
    exp = await _now(world) + timedelta(hours=1)

    holding = asyncio.create_task(_terminals(world, paused).mark(first, exp, 1))
    await asyncio.wait_for(paused.inside.wait(), 5)
    racing = asyncio.create_task(_terminals(world).mark(second, exp, 1))
    await asyncio.sleep(0.3)
    assert not racing.done(), "the second mark waits for the first to end"
    paused.go.set()

    assert await holding == StopDecision(None)
    with pytest.raises(MarkerRefused):
        await racing
    assert list(await _markers(world)) == [first]


async def test_concurrent_marks_on_every_pool_connection_never_overshoot_the_cap(
    world: World,
) -> None:
    terminals, cap, topics = _terminals(world), 3, [uuid4().hex for _ in range(8)]
    exp = await _now(world) + timedelta(hours=1)

    # WHY more marks than the pool has connections: each one counts and writes on its own.
    answers = await asyncio.gather(
        *(terminals.mark(topic, exp, cap) for topic in topics), return_exceptions=True
    )

    marked = zip(topics, answers, strict=True)
    written = {topic for topic, answer in marked if answer == StopDecision(None)}
    refused = [answer for answer in answers if isinstance(answer, MarkerRefused)]
    assert (len(written), len(refused)) == (cap, len(topics) - cap)
    assert set(await _markers(world)) == written


async def test_the_store_reports_the_runs_pool_its_transactions_take(world: World) -> None:
    """WHY the default: the test database URL sets no pool size, as a deployed one need not."""
    assert world.store().pool_size() == DEFAULT_POOL
