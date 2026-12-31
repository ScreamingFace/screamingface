"""E5 P2 spec R6: a driver-started run's outcome is retried until the stream takes it.

FEATURE: a detached Run (OME-1837). STORY: as a researcher whose Run outlived a broker outage, every
Candidate still settles, so my Run ends and its slots free.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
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
from nats.errors import NoServersError
from nats.js.api import DiscardPolicy

from screamingface_engine.adapters.candidate_outcomes_jetstream import (
    CandidateOutcomesStreamConfig,
    CandidateOutcomesStreamConfigError,
    JetStreamCandidateOutcomeStream,
)
from screamingface_engine.adapters.memory import (
    InMemoryCandidateOutcomeStream,
    OutcomeStreamFull,
)
from screamingface_engine.candidate_outcomes import CandidateOutcome, OutcomeNotAccepted
from screamingface_engine.outcome_flow import OutcomeFlow
from screamingface_engine.runs.consumer import OutcomeWriter
from screamingface_engine.runs.writer_alarm import WriterAlarm
from screamingface_engine.worker.outcome_retry import OutcomeRetries

pytestmark = pytest.mark.asyncio

NATS_URL = os.environ.get("URL4_CLOUD_TEST_NATS_URL", "nats://localhost:4222")
OUTCOME = CandidateOutcome("succeeded", None, Decimal("0.5"))


def _nats_reachable() -> bool:
    parsed = urlsplit(NATS_URL)
    try:
        with socket.create_connection((parsed.hostname or "localhost", parsed.port or 4222), 0.5):
            return True
    except OSError:
        return False


class _Flaky:
    """An outcome stream that refuses ``refusals`` publishes with ``error``, then accepts."""

    def __init__(self, refusals: int, error: Exception | None = None) -> None:
        self.refusals = refusals
        self.error = error or OutcomeNotAccepted("the broker is unreachable")
        self.published: list[tuple[str, CandidateOutcome]] = []
        self.attempts = 0

    async def publish(self, topic: str, outcome: CandidateOutcome) -> None:
        self.attempts += 1
        if self.refusals:
            self.refusals -= 1
            raise self.error
        self.published.append((topic, outcome))


def _whole(outcome: CandidateOutcome) -> tuple[object, ...]:
    """The outcome with what `==` leaves out: its record, and when it was seen."""
    return outcome, outcome.record, outcome.finished_at


def _retries(stream: Any) -> OutcomeRetries:
    return OutcomeRetries(stream, first_delay_s=0.01, max_delay_s=0.02)


async def test_an_accepted_outcome_starts_no_retry() -> None:
    stream = _Flaky(0)
    retries = _retries(stream)

    await retries.publish("t1", OUTCOME)

    assert stream.published == [("t1", OUTCOME)]
    assert retries.pending == 0


async def test_a_refused_outcome_is_published_again_until_it_lands() -> None:
    stream = _Flaky(3)
    retries = _retries(stream)

    await retries.publish("t1", OUTCOME)
    await retries.drain(grace_s=5)

    assert stream.published == [("t1", OUTCOME)]
    assert stream.attempts == 4


async def test_any_other_refusal_is_dropped_as_today() -> None:
    stream = _Flaky(1, ValueError("an outcome the codec refuses"))
    retries = _retries(stream)

    await retries.publish("t1", OUTCOME)
    await retries.drain(grace_s=5)

    assert stream.published == []
    assert stream.attempts == 1


async def test_the_drain_stops_a_retry_that_never_lands() -> None:
    stream = _Flaky(10_000)
    retries = _retries(stream)

    await retries.publish("t1", OUTCOME)
    await asyncio.wait_for(retries.drain(grace_s=0.05), timeout=5)

    assert stream.published == []
    assert retries.pending == 0


async def test_a_full_in_memory_stream_is_not_accepted_now() -> None:
    assert issubclass(OutcomeStreamFull, OutcomeNotAccepted)
    stream = InMemoryCandidateOutcomeStream(max_outcomes=1)
    await stream.publish("t1", OUTCOME)

    with pytest.raises(OutcomeNotAccepted):
        await stream.publish("t2", OUTCOME)


@pytest.mark.skipif(not _nats_reachable(), reason=f"no NATS at {NATS_URL}")
async def test_a_full_jetstream_stream_is_not_accepted_now() -> None:
    """The broker answers a full `discard=new` stream with a 503 (code 10077)."""
    config = CandidateOutcomesStreamConfig(name=f"test-full-{uuid4().hex}", max_bytes=1024)
    stream = JetStreamCandidateOutcomeStream(NATS_URL, config=config)
    await stream.ensure_stream()
    try:
        with pytest.raises(OutcomeNotAccepted):
            for index in range(100):
                await stream.publish(f"t{index}", OUTCOME)
    finally:
        nc = await nats.connect(NATS_URL)
        try:
            await nc.jetstream().delete_stream(config.name)
        finally:
            await nc.close()
        await stream.close()


async def test_an_unreachable_broker_is_not_accepted_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nats, "connect", _refuse)
    stream = JetStreamCandidateOutcomeStream("nats://127.0.0.1:1")

    with pytest.raises(OutcomeNotAccepted):
        await stream.publish("t1", OUTCOME)


async def _refuse(*args: Any, **kwargs: Any) -> Any:
    raise NoServersError


async def _delete(stream: JetStreamCandidateOutcomeStream) -> None:
    nc = await nats.connect(NATS_URL)
    try:
        await nc.jetstream().delete_stream(stream.config.name)
    finally:
        await nc.close()


@pytest.mark.skipif(not _nats_reachable(), reason=f"no NATS at {NATS_URL}")
async def test_a_deleted_stream_is_made_again_and_takes_the_outcome() -> None:
    """The broker answers a publish no stream listens to with "no responders". It used to be
    final, so every outcome until the next worker start was lost."""
    config = CandidateOutcomesStreamConfig(
        name=f"test-gone-{uuid4().hex}", max_bytes=64 * 1024**2, max_age_s=100_000
    )
    stream = JetStreamCandidateOutcomeStream(NATS_URL, config=config)
    await stream.ensure_stream()
    await _delete(stream)
    try:
        retries = _retries(stream)
        await retries.publish("t1", OUTCOME)
        await retries.drain(grace_s=5)

        nc = await nats.connect(NATS_URL)
        try:
            info = await nc.jetstream().stream_info(config.name)
        finally:
            await nc.close()
        assert info.state.messages == 1
        assert (info.config.max_bytes, info.config.max_age) == (64 * 1024**2, 100_000)
        await _delete(stream)
    finally:
        await stream.close()


@pytest.mark.skipif(not _nats_reachable(), reason=f"no NATS at {NATS_URL}")
async def test_a_stream_made_again_to_drop_old_outcomes_takes_none() -> None:
    """INVARIANT: recovery refuses what startup refuses. Published there, an outcome was reported
    as taken, and the next one pushed it out before the writer read it."""
    config = CandidateOutcomesStreamConfig(name=f"test-old-{uuid4().hex}")
    stream = JetStreamCandidateOutcomeStream(NATS_URL, config=config)
    await stream.ensure_stream()
    await _delete(stream)
    nc = await nats.connect(NATS_URL)
    js = nc.jetstream()
    try:
        with pytest.raises(OutcomeNotAccepted):
            await stream.publish("t1", OUTCOME)
        dropping = replace(config.stream_config(), discard=DiscardPolicy.OLD, max_msgs=1)
        await js.add_stream(dropping)
        for topic in ("t1", "t2"):
            with pytest.raises(CandidateOutcomesStreamConfigError, match="discard"):
                await stream.publish(topic, OUTCOME)
        assert (await js.stream_info(config.name)).state.messages == 0

        await js.update_stream(config.stream_config())
        await stream.publish("t1", OUTCOME)
        assert (await js.stream_info(config.name)).state.messages == 1
    finally:
        await nc.close()
        await _delete(stream)
        await stream.close()


@pytest.mark.skipif(not _nats_reachable(), reason=f"no NATS at {NATS_URL}")
async def test_an_outcome_whose_acknowledgement_was_lost_is_sent_again_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The broker stored the first copy, so the writer reads two, and either one is the whole
    outcome."""
    config = CandidateOutcomesStreamConfig(name=f"test-lost-ack-{uuid4().hex}")
    stream = JetStreamCandidateOutcomeStream(NATS_URL, config=config)
    await stream.ensure_stream()
    outcome = CandidateOutcome("succeeded", None, Decimal("0.123456789"), record={"a": [1, "b"]})
    assert outcome.record
    accepted = stream.publish
    lost = iter([True])

    async def lose_one(topic: str, sent: CandidateOutcome) -> None:
        await accepted(topic, sent)
        if next(lost, False):
            raise OutcomeNotAccepted("the acknowledgement was lost")

    monkeypatch.setattr(stream, "publish", lose_one)
    try:
        retries = _retries(stream)
        await retries.publish("t1", outcome)
        await retries.drain(grace_s=5)

        deliveries = stream.consume()
        for _ in range(2):
            delivery = await asyncio.wait_for(anext(deliveries), 5)
            assert (delivery.topic, *_whole(delivery.outcome)) == ("t1", *_whole(outcome))
            await delivery.ack()
        await deliveries.aclose()
    finally:
        await _delete(stream)
        await stream.close()


# The App's side (E5 P1 spec R4): its one writer over the real broker, at a fiftieth of the time.
ACK_WAIT_S = 0.6


class _DeadPull:
    """The client of a pull whose waiting requests get only ``status``, or are lost."""

    def __init__(self, client: Any, status: str | None) -> None:
        self._client, self._status, self.requests = client, status, 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    async def publish(self, subject: str, payload: bytes, reply: str) -> None:
        self.requests += 1
        # The first request of a fetch asks what is there now; it is told "no messages".
        status = "404" if json.loads(payload).get("no_wait") else self._status
        if self._status is not None and status is not None:
            await self._client.publish(reply, b"", headers={"Status": status})


class _Db:
    """The registry the writer settles in, failing while `down`."""

    def __init__(self) -> None:
        self.down = False
        self.settled: list[str] = []

    async def settle(self, topic: str, outcome: CandidateOutcome) -> None:
        if self.down:
            raise ConnectionError("the database is down")
        if topic not in self.settled:
            self.settled.append(topic)


class _App:
    def __init__(self, stream: JetStreamCandidateOutcomeStream) -> None:
        self.stream, self.flow, self.db = stream, stream.flow, _Db()
        self.dead: list[_DeadPull] = []
        self.writer = OutcomeWriter(stream, self.db, retry_s=0.1)
        self.alarm = self.writer.alarm = WriterAlarm(
            stream.flow, probe=stream.probe, tick_s=0.1, stall_s=0.6
        )

    async def kill_pulls(self, count: int, status: str | None) -> None:
        """The next ``count`` pulls bind, and return nothing."""
        js: Any = await self.stream._jetstream()
        bind = js.pull_subscribe

        async def pull_subscribe(*args: Any, **kwargs: Any) -> Any:
            sub = await bind(*args, **kwargs)
            if len(self.dead) < count:
                self.dead.append(_DeadPull(sub._nc, status))
                sub._nc = self.dead[-1]
            return sub

        js.pull_subscribe = pull_subscribe

    async def until(self, condition: Callable[[], object], timeout: float = 8) -> None:
        async with asyncio.timeout(timeout):
            while not condition():
                await asyncio.sleep(0.01)

    @contextlib.asynccontextmanager
    async def writing(self) -> AsyncIterator[None]:
        task = asyncio.create_task(self.writer.run())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@contextlib.asynccontextmanager
async def _app() -> AsyncIterator[_App]:
    if not _nats_reachable():
        pytest.skip(f"no NATS at {NATS_URL}")
    config = CandidateOutcomesStreamConfig(name=f"test-app-{uuid4().hex}", ack_wait_s=ACK_WAIT_S)
    stream = JetStreamCandidateOutcomeStream(NATS_URL, config=config)
    stream.flow = OutcomeFlow(ack_wait_s=ACK_WAIT_S, empty_window_s=0.3)
    stream._fetch_window_s = 0.1
    await stream.ensure_stream()
    try:
        yield _App(stream)
    finally:
        await _delete(stream)
        await stream.close()


@pytest.mark.parametrize("status", ["409", "503", None])
async def test_a_pull_the_broker_stopped_serving_is_reported_and_bound_again(
    status: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    """The pull returned nothing for good, without an error: every later outcome stayed on the
    broker until the App restarted."""
    async with _app() as app:
        await app.kill_pulls(1, status)
        async with app.writing():
            await app.until(lambda: app.dead)
            await app.stream.publish("t1", OUTCOME)
            await app.until(lambda: app.db.settled == ["t1"])
            await app.until(lambda: not app.alarm.stalled)

        assert "outcomes wait on the stream and the pull returns none" in caplog.text
        assert app.flow.rebinds == 1
        assert app.dead[0].requests <= 40


async def test_binding_again_and_again_leaves_no_reply_awaited() -> None:
    async with _app() as app:
        await app.kill_pulls(4, "503")
        async with app.writing():
            await app.stream.publish("t1", OUTCOME)
            await app.until(lambda: app.db.settled == ["t1"], 15)
            for _ in range(5):
                await app.stream.probe()

        assert app.flow.rebinds == 4
        assert not app.stream._acks.pending
        assert app.stream._nc is not None
        assert not app.stream._nc._resp_map


async def test_a_consumer_deleted_under_the_writer_is_made_again() -> None:
    async with _app() as app, app.writing():
        await app.stream.publish("t1", OUTCOME)
        await app.until(lambda: app.db.settled == ["t1"])
        js = await app.stream._jetstream()
        await js.delete_consumer(app.stream.config.name, app.stream.config.consumer)
        await app.stream.publish("t2", OUTCOME)
        await app.until(lambda: app.db.settled == ["t1", "t2"])


@pytest.mark.parametrize("dead", [0, 1])
async def test_outcomes_a_dead_writer_held_reach_the_next_one(dead: int) -> None:
    """A healthy pull gets them after `ack_wait` and is left alone; a dead one is bound again."""
    async with _app() as app:
        await app.stream.publish("t1", OUTCOME)
        last = JetStreamCandidateOutcomeStream(NATS_URL, config=app.stream.config)
        assert (await asyncio.wait_for(anext(last.consume()), 5)).topic == "t1"
        await last.close()
        await app.kill_pulls(dead, None)
        async with app.writing():
            await app.until(lambda: app.db.settled == ["t1"])

        assert app.flow.rebinds == dead


async def test_a_database_outage_binds_nothing_again_and_keeps_the_order() -> None:
    async with _app() as app:
        app.db.down = True
        async with app.writing():
            await app.stream.publish("t1", OUTCOME)
            await app.until(lambda: app.flow.held)
            await app.stream.publish("t2", OUTCOME)
            await asyncio.sleep(0.8)
            assert app.alarm.stalled
            app.db.down = False
            await app.until(lambda: len(app.db.settled) == 2)

        assert sorted(app.db.settled) == ["t1", "t2"]
        assert app.flow.rebinds == 0


async def test_a_writer_that_gave_up_on_an_outcome_holds_nothing_and_pulls_again() -> None:
    """Past `IN_PLACE_TRIES` the outcome goes back to the broker. INVARIANT: it no longer counts as
    held, or a dead pull would never be bound again."""
    async with _app() as app:
        app.db.down = True
        async with app.writing():
            await app.stream.publish("t1", OUTCOME)
            await app.until(lambda: app.flow.held)
            await app.until(lambda: not app.flow.held)
            app.db.down = False
            await app.until(lambda: app.db.settled == ["t1"])
            await app.until(lambda: not app.flow.held)
