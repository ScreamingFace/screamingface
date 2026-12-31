"""The outcome writer on a real broker: what it holds stays its own (E5 P1 spec R4).

FEATURE: first-class Runs. STORY: as an operator, a database outage longer than the broker's
`ack_wait` delivers nothing twice, and the writer never holds more than its limit.
INVARIANT: an extension that is lost, a restart, or two Apps at once cost a second delivery, never a
second write that counts: the first commit wins and every copy is acked.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import nats
import pytest
import pytest_asyncio
from nats.aio.msg import Msg
from nats.js.api import ReplayPolicy

from screamingface_engine.adapters.candidate_outcomes_jetstream import (
    CandidateOutcomesStreamConfig,
    JetStreamCandidateOutcomeStream,
)
from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.runs.consumer import MAX_PARKED, OutcomeWriter
from screamingface_engine.runs.writer_alarm import WriterAlarm

NATS_URL = os.environ.get("URL4_CLOUD_TEST_NATS_URL", "nats://localhost:4222")
ACK_WAIT_S = 1.0


def _nats_reachable() -> bool:
    parsed = urlsplit(NATS_URL)
    try:
        with socket.create_connection((parsed.hostname or "localhost", parsed.port or 4222), 0.5):
            return True
    except OSError:
        return False


needs_broker = pytest.mark.skipif(not _nats_reachable(), reason=f"no NATS at {NATS_URL}")


class _Rows:
    """The registry's first-commit-wins, shared by every App of a test."""

    def __init__(self) -> None:
        self.won: dict[str, CandidateOutcome] = {}


class _Db:
    """One App's registry: fails while ``down``, and holds each write while ``gate`` is shut."""

    def __init__(self, rows: _Rows) -> None:
        self.rows = rows
        self.down = False
        self.gate = asyncio.Event()
        self.gate.set()
        self.tries = 0
        self.wins: list[bool] = []

    async def settle(self, topic: str, outcome: CandidateOutcome) -> bool:
        self.tries += 1
        await self.gate.wait()
        if self.down:
            raise ConnectionError("the database is down")
        won = topic not in self.rows.won
        if won:
            self.rows.won[topic] = outcome
        self.wins.append(won)
        return won


class _App:
    def __init__(self, config: CandidateOutcomesStreamConfig, rows: _Rows) -> None:
        self.stream = JetStreamCandidateOutcomeStream(NATS_URL, config=config)
        self.db = _Db(rows)
        # WHY half a second: the writer's 12 tries must outlast every outage simulated here.
        self.writer = OutcomeWriter(self.stream, self.db, retry_s=0.5, max_park_age_s=600)
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self.writer.run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        await self.stream.close()

    def lose_extensions(self) -> None:
        async def lost(msg: Any) -> None:
            return None

        self.stream._extend = lost


class _FirstWaits:
    """The client's own extension, but the one of the stream's first message takes ``takes_s``, or
    never ends when that is None."""

    def __init__(self, takes_s: float | None) -> None:
        self._takes_s = takes_s
        self._real = Msg.in_progress
        self.running = self.most_running = 0

    async def in_progress(self, msg: Msg) -> None:
        if msg.metadata.sequence.stream != 1:
            await self._real(msg)
            return
        self.running += 1
        self.most_running = max(self.most_running, self.running)
        try:
            if self._takes_s is None:
                await asyncio.Event().wait()
            await asyncio.sleep(self._takes_s or 0)
            await self._real(msg)
        finally:
            self.running -= 1


class _World:
    def __init__(self) -> None:
        self.rows = _Rows()
        self.config = CandidateOutcomesStreamConfig(
            name=f"test-writer-{uuid4().hex}", ack_wait_s=ACK_WAIT_S
        )
        self.apps: list[_App] = []

    def app(self, *, ack_wait_s: float = ACK_WAIT_S) -> _App:
        config = CandidateOutcomesStreamConfig(name=self.config.name, ack_wait_s=ack_wait_s)
        self.apps.append(_App(config, self.rows))
        return self.apps[-1]

    async def consumer(self) -> Any:
        """What the broker says about the writer's consumer."""
        nc = await nats.connect(NATS_URL)
        try:
            return await nc.jetstream().consumer_info(self.config.name, self.config.consumer)
        finally:
            await nc.close()


@pytest_asyncio.fixture
async def world() -> AsyncIterator[_World]:
    made = _World()
    try:
        yield made
    finally:
        for app in made.apps:
            await app.stop()
        nc = await nats.connect(NATS_URL)
        with contextlib.suppress(Exception):
            await nc.jetstream().delete_stream(made.config.name)
        await nc.close()


async def _until(condition: Callable[[], object], timeout: float = 10) -> None:
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.01)


async def _drained(world: _World) -> Any:
    async with asyncio.timeout(10):
        while True:
            info = await world.consumer()
            if not info.num_pending and not info.num_ack_pending:
                return info
            await asyncio.sleep(0.05)


def _outcome(number: int) -> CandidateOutcome:
    return CandidateOutcome("succeeded", None, Decimal(number) / 100, record={"n": number})


@needs_broker
@pytest.mark.asyncio
@pytest.mark.parametrize("ack_wait_s", [1.0, 3.0])
async def test_an_outage_past_ack_wait_delivers_nothing_twice(
    world: _World, ack_wait_s: float
) -> None:
    app = world.app(ack_wait_s=ack_wait_s)
    await app.stream.ensure_stream()
    app.db.down = True
    app.start()
    for n in range(3):
        await app.stream.publish(f"t{n}", _outcome(n))
    await _until(lambda: app.stream.flow.held == 3)
    await asyncio.sleep(1.5 * ack_wait_s)
    assert (await world.consumer()).delivered.consumer_seq == 3

    app.db.down = False
    await _until(lambda: len(world.rows.won) == 3)
    info = await _drained(world)
    assert info.delivered.consumer_seq == 3
    assert [world.rows.won[f"t{n}"].record for n in range(3)] == [{"n": n} for n in range(3)]


@needs_broker
@pytest.mark.asyncio
async def test_lost_extensions_cost_a_second_delivery_and_no_second_write(world: _World) -> None:
    app = world.app()
    app.lose_extensions()
    await app.stream.ensure_stream()
    app.db.down = True
    app.start()
    await app.stream.publish("t", _outcome(1))
    await _until(lambda: app.db.tries)
    await asyncio.sleep(1.6 * ACK_WAIT_S)
    assert (await world.consumer()).delivered.consumer_seq >= 2
    assert app.stream.flow.held == 1

    app.db.down = False
    await _until(lambda: world.rows.won)
    await _drained(world)
    # A copy already on its way when the first write committed is settled too, and changes nothing.
    assert app.db.wins.count(True) == 1


@needs_broker
@pytest.mark.asyncio
@pytest.mark.parametrize("takes_s", [None, 1.9], ids=["never ends", "ends late"])
async def test_one_outcome_whose_extension_waits_costs_no_other_a_second_delivery(
    world: _World, monkeypatch: pytest.MonkeyPatch, takes_s: float | None
) -> None:
    """For several `ack_wait` in a row, and with one call at a time for the one that waits."""
    first = _FirstWaits(takes_s)
    monkeypatch.setattr(Msg, "in_progress", lambda msg: first.in_progress(msg))
    app = world.app()
    deliver, delivered = app.stream._delivery, list[int]()

    async def seen(msg: Msg) -> Any:
        delivered.append(msg.metadata.sequence.stream)
        return await deliver(msg)

    monkeypatch.setattr(app.stream, "_delivery", seen)
    await app.stream.ensure_stream()
    app.db.down = True
    for n in range(3):
        await app.stream.publish(f"t{n}", _outcome(n))
    app.start()
    await _until(lambda: app.stream.flow.held == 3)
    await asyncio.sleep(3.5 * ACK_WAIT_S)
    assert (delivered.count(2), delivered.count(3)) == (1, 1)
    assert delivered.count(1) > 1, "the one that waits did come again"
    assert app.stream.flow.held == 3

    app.db.down = False
    await _until(lambda: len(world.rows.won) == 3)
    await _drained(world)
    assert app.db.wins.count(True) == 3
    await app.stop()
    assert (first.running, first.most_running) == (0, 1)


@needs_broker
@pytest.mark.asyncio
async def test_a_backlog_past_the_limit_is_held_at_the_limit_and_written_in_order(
    world: _World,
) -> None:
    app = world.app()
    await app.stream.ensure_stream()
    app.db.down = True
    for n in range(200):
        await app.stream.publish(f"t{n:03}", _outcome(n))
    app.start()
    await _until(lambda: app.stream.flow.pulls_paused)
    await asyncio.sleep(1.5 * ACK_WAIT_S)
    info = await world.consumer()
    assert (app.stream.flow.held, info.num_ack_pending) == (MAX_PARKED, MAX_PARKED)
    assert (info.num_pending, info.num_redelivered) == (200 - MAX_PARKED, 0)

    app.db.down = False
    await _until(lambda: len(world.rows.won) == 200, 20)
    info = await _drained(world)
    # WHY in no order: only one topic's outcomes keep theirs, and these are 200 topics.
    written = {topic: (won.record, won.cost_usd) for topic, won in world.rows.won.items()}
    published = {f"t{n:03}": _outcome(n) for n in range(200)}
    assert written == {topic: (sent.record, sent.cost_usd) for topic, sent in published.items()}
    assert info.delivered.consumer_seq == 200
    assert not app.stream.flow.pulls_paused


@needs_broker
@pytest.mark.asyncio
async def test_two_apps_at_once_the_first_commit_wins_and_both_ack(world: _World) -> None:
    """A rollout overlaps the old App and the new one on one consumer."""
    old, new = world.app(), world.app()
    old.lose_extensions()
    await old.stream.ensure_stream()
    old.db.gate.clear()
    old.start()
    await old.stream.publish("t", _outcome(1))
    await _until(lambda: old.db.tries)
    # WHY no more pulls by the old App: the second delivery must reach the new one.
    old.stream.flow.limit = 1
    new.start()
    await _until(lambda: world.rows.won)
    assert new.db.wins == [True]

    old.db.gate.set()
    await _until(lambda: old.db.wins)
    assert old.db.wins == [False]
    await _drained(world)
    await _until(lambda: not old.stream.flow.held and not new.stream.flow.held)
    assert world.rows.won["t"].record == {"n": 1}


@needs_broker
@pytest.mark.asyncio
async def test_a_restart_before_and_after_the_commit_settles_each_outcome_once(
    world: _World,
) -> None:
    first = world.app()
    await first.stream.ensure_stream()
    first.db.gate.clear()
    first.start()
    await first.stream.publish("cut", _outcome(1))
    await first.stream.publish("behind", _outcome(2))
    await _until(lambda: first.db.tries and first.stream.flow.held == 2)
    # The write in hand committed, and the App ended before it could ack.
    world.rows.won["cut"] = _outcome(1)
    await first.stop()
    assert first.stream.flow.held == 0
    assert (await world.consumer()).num_ack_pending == 2

    second = world.app()
    second.start()
    await _until(lambda: "behind" in world.rows.won)
    await _drained(world)
    assert sorted(second.db.wins) == [False, True]


@needs_broker
@pytest.mark.asyncio
async def test_an_outcome_of_a_stream_made_again_is_not_taken_for_an_old_one(
    world: _World,
) -> None:
    """A new stream counts from 1 again, so the number alone does not name an outcome."""
    app = world.app()
    await app.stream.ensure_stream()
    app.db.down = True
    app.start()
    await app.stream.publish("t", CandidateOutcome("failed", "first"))
    await _until(lambda: app.db.tries)
    js = await app.stream._jetstream()
    await js.delete_stream(world.config.name)
    await app.stream.ensure_stream()
    await js.add_consumer(world.config.name, world.config.consumer_config())
    await app.stream.publish("t", CandidateOutcome("succeeded"))
    await _until(lambda: app.stream.flow.held == 2, 15)

    app.db.down = False
    await _until(lambda: len(app.db.wins) == 2)
    assert world.rows.won["t"].error_code == "first"


@needs_broker
@pytest.mark.asyncio
async def test_a_consumer_that_cannot_be_bound_is_reported_once(
    world: _World, caplog: pytest.LogCaptureFixture
) -> None:
    """A durable made by hand with a policy the broker never changes: every look-up says it is there
    and empty, and every bind is refused."""
    app = world.app()
    await app.stream.ensure_stream()
    js = await app.stream._jetstream()
    by_hand = replace(world.config.consumer_config(), replay_policy=ReplayPolicy.ORIGINAL)
    await js.add_consumer(world.config.name, by_hand)
    app.writer = OutcomeWriter(app.stream, app.db, retry_s=0.15)
    app.writer.alarm = alarm = WriterAlarm(
        app.stream.flow, probe=app.stream.probe, tick_s=0.1, stall_s=0.3
    )

    with caplog.at_level(logging.INFO, logger="screamingface_engine.runs.writer_alarm"):
        app.start()
        await _until(lambda: alarm.stalled)
        await asyncio.sleep(1.5)
        told = [r.levelname for r in caplog.records if r.name.endswith("writer_alarm")]
        assert told == ["ERROR"]
        assert app.stream.flow.backlog is not None
        assert app.stream.flow.backlog.empty

        await js.delete_consumer(world.config.name, world.config.consumer)
        await _until(lambda: not alarm.stalled)
        await asyncio.sleep(0.5)
    told = [r.levelname for r in caplog.records if r.name.endswith("writer_alarm")]
    assert told == ["ERROR", "INFO"]


@pytest.mark.parametrize(
    ("ack_wait_s", "window_s"), [(30.0, 5.0), (15.0, 5.0), (3.0, 1.0), (0.3, 0.2)]
)
def test_a_pull_ends_well_within_ack_wait(ack_wait_s: float, window_s: float) -> None:
    config = CandidateOutcomesStreamConfig(ack_wait_s=ack_wait_s)

    assert JetStreamCandidateOutcomeStream("nats://x", config=config)._fetch_window_s == window_s
