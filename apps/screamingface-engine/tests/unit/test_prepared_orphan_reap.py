"""The orphan reaper on a prepared GET whose start was never confirmed (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. A committed admission whose publish never landed leaves no
schedule record on any App, so the reaper asks Runs: after the orphan grace it reads the unset
admission, commits ``stopped``, appends its frame and sends the bound stop; with no input
released, the stop obligation completes at once. The decision rows and the subject are real
(PostgreSQL and the broker); the run queue, the control client and the audience are fakes.
INVARIANT: one terminal whether or not the run had started: a reader of the subject sees the
stop (``cancelled``) once, and a run that starts later loses to it.
INVARIANT: the reap and a run's own success are one compare-and-set on the same rows: the one in
flight wins, the other waits and reads it; a lost reap appends and sends nothing.
INVARIANT: a store that cannot answer re-arms the reaper and decides nothing; the next sweep
after it answers reaps.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

from nats.aio.client import Client
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import Slot
from prepared_input_support import POSTGRES, SCHEMA, World, world
from run_registry_support import postgres_server
from test_jetstream_append_outcome import _log
from test_lost_runs_queue_reads import _Control, _ReadingQueue
from test_prepared_get_sweep_stream import _get, _stored, nc, publisher
from test_prepared_get_terminal import HELD_S
from test_prepared_reader_rule import _next
from test_prepared_stops import Log, _Clock, _Nobody, _Runner
from test_topic_claims_contract import NATS_URL, NO_BROKER
from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.adapters.jetstream import JetStreamConsumer, JetStreamPublisher
from screamingface_engine.adapters.queue_runner import QueueJobRunner
from screamingface_engine.reaper import RunReaper
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_stops import CANCELLED, PreparedReapControl, PreparedStops
from screamingface_engine.runs.prepared_terminal_rows import Committed
from screamingface_engine.runs.prepared_terminals import PreparedTerminals
from screamingface_engine.subjects import control_subject_for
from url4.streaming.protocol import LogEvent, OutboundFrame, TerminatedEvent

pytestmark = [*POSTGRES, NO_BROKER]
__all__ = ["nc", "orm_cache_cleared", "postgres_server", "publisher", "world"]

GRACE_S = 60.0
TICK_S = 10.0


class _PausedCommit(PreparedInputStore):
    """The store, with a compare-and-set's transaction held open after its work until ``go``."""

    def __init__(self, world: World) -> None:
        super().__init__(context=world.context)
        self.inside = asyncio.Event()
        self.go = asyncio.Event()

    async def transact[T](self, work: Callable[[BaseDBAsyncClient], Awaitable[T]]) -> T:
        async def held(conn: BaseDBAsyncClient) -> T:
            answer = await work(conn)
            if isinstance(answer, Committed):
                self.inside.set()
                await self.go.wait()
            return answer

        return await super().transact(held)


class _Down(PreparedInputStore):
    """The store, failing every transaction while ``down``."""

    def __init__(self, world: World) -> None:
        super().__init__(context=world.context)
        self.down = True

    async def transact[T](self, work: Callable[[BaseDBAsyncClient], Awaitable[T]]) -> T:
        if self.down:
            raise ConnectionError("the store did not answer")
        return await super().transact(work)


def _terminals(store: PreparedInputStore) -> PreparedTerminals:
    return PreparedTerminals(
        store,
        lost_after=timedelta(hours=48),
        clock=lambda: datetime.now(UTC),
    )


class _Orphan:
    """A prepared GET with nobody attached and no schedule record, its grace window closed."""

    def __init__(
        self,
        world: World,
        publisher: JetStreamPublisher,
        target: Slot,
        store: PreparedInputStore | None = None,
    ) -> None:
        self.control = _Control()
        self.ordinary: Log = []
        runner = QueueJobRunner(
            queue=cast(Any, _ReadingQueue()),
            publisher=publisher,
            control=cast(Any, self.control),
            clock=lambda: datetime.now(UTC),
            capability_lifetime_s=58_800,
        )
        stops = PreparedStops(_terminals(store or world.store()), runner)
        self.clock = _Clock()
        self.reaper = RunReaper(
            PreparedReapControl(_Runner(self.ordinary), lambda: stops),
            _Nobody(),
            grace_s=GRACE_S,
            clock=self.clock,
            tick_s=TICK_S,
        )
        self.reaper.audience_left(target.topic)
        self.clock.now = GRACE_S + 1

    def bound_stops(self) -> list[str]:
        return [subject for subject, _, _ in self.control.requested]


async def _kind(world: World, admission_id: UUID) -> object:
    return await world.conn.fetchval(
        f"SELECT terminal_kind FROM {SCHEMA}.admission_decisions WHERE admission_id = $1",
        admission_id,
    )


async def _obligations(world: World, admission_id: UUID) -> tuple[bool, ...]:
    """Whether each stop obligation of the GET is completed."""
    rows = await world.conn.fetch(
        f"SELECT completed_at FROM {SCHEMA}.stop_obligations WHERE admission_id = $1",
        admission_id,
    )
    return tuple(row["completed_at"] is not None for row in rows)


def _is_stop(frame: OutboundFrame) -> bool:
    return (
        isinstance(frame, TerminatedEvent)
        and frame.data.status == "stopped"
        and frame.data.error is not None
        and frame.data.error.code == CANCELLED
    )


async def test_an_unpublished_admission_is_reaped_stopped_once_and_its_obligation_completes(
    world: World, publisher: JetStreamPublisher, nc: Client
) -> None:
    target = await _get(world)
    orphan = _Orphan(world, publisher, target)

    assert await orphan.reaper.sweep() == (target.topic,)

    assert await _kind(world, target.admission_id) == "stopped"
    assert orphan.bound_stops() == [control_subject_for(target.topic)]
    assert orphan.ordinary == [], "a prepared GET is never the ordinary runner's to stop"
    ((_, frame),) = await _stored(nc, target.topic)
    assert _is_stop(frame)
    assert await _obligations(world, target.admission_id) == (True,)
    late = await _terminals(world.store()).commit(target.admission_id, "succeeded")
    assert late == Committed(target.admission_id, False, "stopped")


async def test_an_orphan_that_started_ends_with_the_one_stop_its_reader_sees(
    world: World, publisher: JetStreamPublisher, nc: Client
) -> None:
    target = await _get(world)
    assert await publisher.append_after(target.topic, _log(target.topic, 1), after=0) is not None
    orphan = _Orphan(world, publisher, target)

    assert await orphan.reaper.sweep() == (target.topic,)

    assert [type(frame) for _, frame in await _stored(nc, target.topic)] == [
        LogEvent,
        TerminatedEvent,
    ]
    consumer = JetStreamConsumer(NATS_URL)
    frames = consumer.subscribe(target.topic)
    assert isinstance(frames, AsyncGenerator)
    try:
        # WHY closed here: a read left open unsubscribes later, from a closed connection.
        async with aclosing(frames):
            first, last = await _next(frames), await _next(frames)
    finally:
        await consumer.close()
    assert isinstance(first, LogEvent)
    assert _is_stop(last)


async def test_a_store_that_cannot_answer_rearms_and_the_next_sweep_reaps(
    world: World, publisher: JetStreamPublisher, nc: Client
) -> None:
    target = await _get(world)
    store = _Down(world)
    orphan = _Orphan(world, publisher, target, store)

    assert await orphan.reaper.sweep() == ()
    assert orphan.reaper.is_armed(target.topic)
    assert await _kind(world, target.admission_id) is None
    assert (orphan.bound_stops(), orphan.ordinary) == ([], [])
    assert await _stored(nc, target.topic) == []

    store.down = False
    orphan.clock.now += TICK_S
    assert await orphan.reaper.sweep() == (target.topic,)
    assert await _kind(world, target.admission_id) == "stopped"
    assert orphan.bound_stops() == [control_subject_for(target.topic)]


async def test_a_reap_racing_a_success_in_flight_waits_loses_and_sends_nothing(
    world: World, publisher: JetStreamPublisher, nc: Client
) -> None:
    target = await _get(world)
    paused = _PausedCommit(world)
    succeeding = asyncio.ensure_future(_terminals(paused).commit(target.admission_id, "succeeded"))
    await asyncio.wait_for(paused.inside.wait(), 10)

    orphan = _Orphan(world, publisher, target)
    reaping = asyncio.ensure_future(orphan.reaper.sweep())
    await asyncio.sleep(HELD_S)
    assert not reaping.done(), "the reap's commit must wait for the rows the success holds"
    paused.go.set()

    assert await succeeding == Committed(target.admission_id, True, "succeeded")
    assert await reaping == (target.topic,)
    assert (orphan.bound_stops(), orphan.ordinary) == ([], [])
    assert await _stored(nc, target.topic) == []
    assert await _obligations(world, target.admission_id) == ()


async def test_a_success_racing_a_reap_in_flight_waits_and_loses_to_the_stop(
    world: World, publisher: JetStreamPublisher, nc: Client
) -> None:
    target = await _get(world)
    paused = _PausedCommit(world)
    orphan = _Orphan(world, publisher, target, paused)
    reaping = asyncio.ensure_future(orphan.reaper.sweep())
    await asyncio.wait_for(paused.inside.wait(), 10)

    succeeding = asyncio.ensure_future(
        _terminals(world.store()).commit(target.admission_id, "succeeded")
    )
    await asyncio.sleep(HELD_S)
    assert not succeeding.done(), "the success must wait for the rows the reap holds"
    paused.go.set()

    assert await reaping == (target.topic,)
    assert await succeeding == Committed(target.admission_id, False, "stopped")
    assert orphan.bound_stops() == [control_subject_for(target.topic)]
    ((_, frame),) = await _stored(nc, target.topic)
    assert _is_stop(frame)
    assert await _obligations(world, target.admission_id) == (True,)
