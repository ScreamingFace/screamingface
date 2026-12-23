"""The GETs' sweep and the queue's failure writers on a real subject and real rows (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. The queue runner's conditional append and the decision
rows are real (PostgreSQL and the broker); only the run queue and the control client are fakes.
INVARIANT: the repair appends a committed kind onto a subject with no terminal, finds the one it
wrote on the next pass, and appends it again once that terminal was evicted, inside the broker's
duplicate window too.
INVARIANT: on a prepared GET's topic the lost-run sweep and the max-deliveries advisor each commit
through Runs; the first one's frame is the one terminal on the stream.
INVARIANT: a resume above the repaired terminal ends reclaimed, by the GET's admission; the same
resume of a topic no prepared GET holds keeps waiting.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import nats
import pytest
import pytest_asyncio
from nats.aio.client import Client
from nats.js.errors import NotFoundError
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import QUESTION, Slot, open_authority, slot, stored
from prepared_input_support import POSTGRES, SCHEMA, World, world
from run_registry_support import postgres_server
from test_jetstream_append_outcome import _log
from test_lost_runs_queue_reads import _Control, _ReadingQueue
from test_prepared_reader_rule import QUIET_S, _next, _terminal_alone
from test_topic_claims_contract import NATS_URL, NO_BROKER

from screamingface_engine.adapters.jetstream import JetStreamConsumer, JetStreamPublisher
from screamingface_engine.adapters.max_deliveries import MAX_DELIVERIES, MaxDeliveriesAdvisor
from screamingface_engine.adapters.queue_runner import QUEUE_LOST, QueueJobRunner
from screamingface_engine.runs.prepared_get_sweep import REPAIR_AFTER, PreparedGetSweeper
from screamingface_engine.runs.prepared_stops import PreparedStops, prepared_failure
from screamingface_engine.runs.prepared_terminals import PreparedTerminals
from screamingface_engine.subjects import EVENTS_STREAM, RUN_ROOT_NODE, subject_for
from screamingface_engine.ws.replay import resume_frames
from url4.streaming.codec import decode
from url4.streaming.interfaces import StreamNotFoundError
from url4.streaming.protocol import OutboundFrame, TerminatedEvent, source_for

pytestmark = [*POSTGRES, NO_BROKER]
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

Stored = list[tuple[int, OutboundFrame]]


@pytest_asyncio.fixture
async def publisher() -> AsyncIterator[JetStreamPublisher]:
    events = JetStreamPublisher(NATS_URL)
    try:
        yield events
    finally:
        await events.close()


@pytest_asyncio.fixture
async def nc() -> AsyncIterator[Client]:
    conn = await nats.connect(NATS_URL)
    try:
        yield conn
    finally:
        await conn.close()


async def _get(world: World) -> Slot:
    await open_authority(world.conn)
    return await slot(world, {"question": await stored(world.conn, QUESTION, "question")})


def _at(stamp: datetime) -> Callable[[], datetime]:
    return lambda: stamp


def _terminals(world: World, clock: Callable[[], datetime]) -> PreparedTerminals:
    return PreparedTerminals(world.store(), lost_after=timedelta(hours=48), clock=clock)


def _runner(publisher: JetStreamPublisher) -> QueueJobRunner:
    return QueueJobRunner(
        queue=cast(Any, _ReadingQueue()),
        publisher=publisher,
        control=cast(Any, _Control()),
        clock=lambda: datetime.now(UTC),
        capability_lifetime_s=58_800,
    )


async def _stored(nc: Client, topic: str) -> Stored:
    """Every frame stored on the run's subject, with its stream sequence, oldest first."""
    js, frames, seq = nc.jetstream(), [], 1
    while True:
        try:
            msg = await js.get_msg(EVENTS_STREAM, seq=seq, subject=subject_for(topic), next=True)
        except NotFoundError:
            return frames
        seq = msg.seq or seq
        frames.append((seq, decode(msg.data or b"")))
        seq += 1


def _terminal(stored: Stored) -> TerminatedEvent:
    ((_, frame),) = stored
    assert isinstance(frame, TerminatedEvent)
    return frame


async def test_the_repair_writes_once_finds_its_terminal_and_writes_again_after_an_eviction(
    world: World, publisher: JetStreamPublisher, nc: Client
) -> None:
    target = await _get(world)
    stamp = datetime.now(UTC).replace(microsecond=0)
    await _terminals(world, _at(stamp)).commit(target.admission_id, "succeeded")
    stops = PreparedStops(_terminals(world, _at(stamp + REPAIR_AFTER)), _runner(publisher))
    sweeper = PreparedGetSweeper(stops)

    for _ in range(2):
        await sweeper.sweep_once()
    stored = await _stored(nc, target.topic)
    first = _terminal(stored)
    assert (first.data.status, first.data.error, first.source, first.sequence) == (
        "succeeded",
        None,
        source_for(target.topic, RUN_ROOT_NODE),
        "1",
    )

    await nc.jetstream().delete_msg(EVENTS_STREAM, stored[0][0])
    await sweeper.sweep_once()
    again = _terminal(await _stored(nc, target.topic))
    assert (again.data.status, again.sequence) == ("succeeded", "1")
    assert again.id != first.id


async def test_on_a_prepared_get_the_first_queue_failure_is_the_one_terminal(
    world: World, publisher: JetStreamPublisher, nc: Client
) -> None:
    target = await _get(world)
    runner, advisor = _writers(world, publisher)

    assert await runner.fail_lost_run(target.topic) is True
    # WHY read here: the sweep's own decision, before the advisor could commit one for it.
    assert await _decided_kind(world, target.admission_id) == "failed"
    await advisor._publish_failure(publisher, target.topic)

    frame = _terminal(await _stored(nc, target.topic))
    assert frame.data.status == "failed"
    assert frame.data.error is not None and frame.data.error.code == QUEUE_LOST != MAX_DELIVERIES
    assert await _decided_kind(world, target.admission_id) == "failed"


async def test_on_a_prepared_get_an_advisor_first_is_the_one_terminal(
    world: World, publisher: JetStreamPublisher, nc: Client
) -> None:
    target = await _get(world)
    runner, advisor = _writers(world, publisher)

    await advisor._publish_failure(publisher, target.topic)
    # WHY read here: the advisor's own decision, before the sweep could commit one for it.
    assert await _decided_kind(world, target.admission_id) == "failed"
    assert await runner.fail_lost_run(target.topic) is False

    frame = _terminal(await _stored(nc, target.topic))
    assert frame.data.status == "failed"
    assert frame.data.error is not None and frame.data.error.code == MAX_DELIVERIES


async def test_after_an_eviction_a_resume_above_the_repaired_terminal_ends_reclaimed(
    world: World, publisher: JetStreamPublisher, nc: Client
) -> None:
    target = await _get(world)
    after = 0
    for n in (1, 2):
        stored = await publisher.append_after(target.topic, _log(target.topic, n), after=after)
        assert stored is not None
        after = stored
    stamp = datetime.now(UTC).replace(microsecond=0)
    await _terminals(world, _at(stamp)).commit(target.admission_id, "succeeded")
    for sequence, _ in await _stored(nc, target.topic):
        await nc.jetstream().delete_msg(EVENTS_STREAM, sequence)
    stops = PreparedStops(_terminals(world, _at(stamp + REPAIR_AFTER)), _runner(publisher))
    await PreparedGetSweeper(stops).sweep_once()
    assert _terminal(await _stored(nc, target.topic)).sequence == "1"
    ordinary = await _terminal_alone(publisher)

    consumer = JetStreamConsumer(NATS_URL)
    try:
        with pytest.raises(StreamNotFoundError):
            await _next(resume_frames(consumer, stops, target.topic, 3))
        with pytest.raises(TimeoutError):
            await _next(resume_frames(consumer, stops, ordinary, 3), within_s=QUIET_S)
    finally:
        await consumer.close()


def _writers(
    world: World, publisher: JetStreamPublisher
) -> tuple[QueueJobRunner, MaxDeliveriesAdvisor]:
    """The two queue failure writers, each asking Runs through one stop decision store."""
    stops = PreparedStops(_terminals(world, lambda: datetime.now(UTC)), _runner(publisher))
    runner = _runner(publisher)
    runner.use_prepared_failure(prepared_failure(lambda: stops))
    return runner, MaxDeliveriesAdvisor(NATS_URL, prepared=prepared_failure(lambda: stops))


async def _decided_kind(world: World, admission_id: object) -> object:
    return await world.conn.fetchval(
        f"SELECT terminal_kind FROM {SCHEMA}.admission_decisions WHERE admission_id = $1",
        admission_id,
    )
