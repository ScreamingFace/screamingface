"""Every call the outcome stream's owner makes ends, and none is sent over a link that is down.

FEATURE: first-class Runs (OME-1785), E5 P1 spec R4, R11. STORY: as an operator, an App that cannot
reach its broker fails at once, and one that loses it later says so.
INVARIANT: a stream or consumer call begun while the link is down waits in nats-py's reconnect
buffer, and leaks its reply when the buffer is full; so the link is checked before each one.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest
import pytest_asyncio
from nats.errors import NoServersError, OutboundBufferLimitError
from nats.errors import TimeoutError as NatsTimeoutError
from nats.js.api import StreamConfig
from nats.js.errors import APIError, NotFoundError, ServiceUnavailableError
from stub_nats import NO_RESPONDERS, Reply, StubNats, stub_nats
from test_outcome_publish_ack import NOT_FOUND, _lose_link, _replies_awaited, _restore_link

from screamingface_engine.adapters import candidate_outcomes_jetstream as adapter
from screamingface_engine.adapters.candidate_outcomes_jetstream import (
    CandidateOutcomesStreamConfig,
    JetStreamCandidateOutcomeStream,
)
from screamingface_engine.adapters.jetstream import STREAM_NAME_IN_USE_ERR_CODE
from screamingface_engine.adapters.nats_pub_ack import InboxClient
from screamingface_engine.adapters.outcome_pull import fetch
from screamingface_engine.candidate_outcomes import CandidateOutcome, OutcomeNotAccepted
from screamingface_engine.outcome_flow import OutcomeFlow
from screamingface_engine.runs.writer_alarm import WriterAlarm

pytestmark = pytest.mark.asyncio

LIMIT_S = 0.3
SLACK_S = 0.5


@pytest_asyncio.fixture
async def stub() -> AsyncIterator[StubNats]:
    async with stub_nats() as server:
        yield server


@pytest_asyncio.fixture
async def stream(
    stub: StubNats, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[JetStreamCandidateOutcomeStream]:
    monkeypatch.setattr(adapter, "CALL_TIMEOUT_S", LIMIT_S)
    made = JetStreamCandidateOutcomeStream(stub.url)
    try:
        yield made
    finally:
        await asyncio.wait_for(made.close(), 5)


class _JetStream:
    """Records each call; the link goes down once the one named ``drop_after`` was answered."""

    def __init__(
        self, live: StreamConfig | None, drop_after: str, drop: Callable[[], Awaitable[None]]
    ) -> None:
        self.calls: list[str] = []
        self._live = live
        self._drop_after = drop_after
        self._drop = drop

    async def _called(self, name: str) -> None:
        self.calls.append(name)
        if name == self._drop_after:
            await self._drop()

    async def stream_info(self, name: str) -> Any:
        await self._called("stream_info")
        if self._live is None:
            raise NotFoundError
        return SimpleNamespace(config=self._live)

    async def add_stream(self, config: StreamConfig) -> None:
        await self._called("add_stream")
        self._live = config
        raise APIError(code=400, err_code=STREAM_NAME_IN_USE_ERR_CODE)

    async def update_stream(self, config: StreamConfig) -> None:
        await self._called("update_stream")

    async def add_consumer(self, *args: Any) -> None:
        await self._called("add_consumer")

    async def pull_subscribe(self, *args: Any, **kwargs: Any) -> None:
        await self._called("pull_subscribe")

    async def consumer_info(self, *args: Any) -> None:
        await self._called("consumer_info")


async def _declare(stream: JetStreamCandidateOutcomeStream) -> None:
    await stream.ensure_stream(update=True)


async def _consume(stream: JetStreamCandidateOutcomeStream) -> None:
    await anext(stream.consume())


NARROW = CandidateOutcomesStreamConfig(max_bytes=1024**2).stream_config()


@pytest.mark.parametrize(
    ("work", "live", "drop_after"),
    [
        pytest.param(_declare, None, [], id="before the lookup"),
        pytest.param(_declare, None, ["stream_info"], id="before the create"),
        pytest.param(_declare, None, ["stream_info", "add_stream"], id="before the second lookup"),
        pytest.param(_declare, NARROW, ["stream_info"], id="before the update"),
        pytest.param(_declare, NARROW, ["stream_info", "update_stream"], id="before the consumer"),
        pytest.param(_consume, None, [], id="before a bind"),
        pytest.param(_consume, None, ["add_consumer"], id="before the subscribe"),
    ],
)
async def test_no_call_is_sent_once_the_link_is_down(
    stub: StubNats,
    stream: JetStreamCandidateOutcomeStream,
    work: Callable[[JetStreamCandidateOutcomeStream], Awaitable[None]],
    live: StreamConfig | None,
    drop_after: list[str],
) -> None:
    drop = await _linked(stub, stream)
    js = _JetStream(live, drop_after[-1] if drop_after else "", drop)
    stream._js = cast(Any, js)
    if not drop_after:
        await drop()

    with pytest.raises(OutcomeNotAccepted, match="not connected"):
        await work(stream)

    assert js.calls == drop_after


async def test_a_probe_over_a_link_that_is_down_is_a_failed_one(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream
) -> None:
    drop = await _linked(stub, stream)
    js = _JetStream(None, "", drop)
    stream._js = cast(Any, js)
    await drop()

    await stream.probe()

    assert js.calls == []
    assert stream.flow.probe_errors == 1
    assert stream.flow.failing_since is not None


async def _linked(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream
) -> Callable[[], Awaitable[None]]:
    """Open the stream's connection; returns what breaks it."""
    await stream.publish("t", CandidateOutcome("succeeded"))
    client = stream._nc
    assert client is not None

    async def drop() -> None:
        stub.drop_connections()
        async with asyncio.timeout(2):
            while client.is_connected:
                await asyncio.sleep(0)

    return drop


async def test_the_runner_pool_updates_the_stream_and_not_the_apps_consumer(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream
) -> None:
    js = _JetStream(NARROW, "", await _linked(stub, stream))
    stream._js = cast(Any, js)

    await stream.ensure_stream(update=True, update_consumer=False)

    assert js.calls == ["stream_info", "update_stream"]


async def test_a_pull_refused_at_once_is_not_asked_again_at_once() -> None:
    asked = 0

    class _Refused:
        async def fetch(self, batch: int, timeout: float) -> list[Any]:
            nonlocal asked
            asked += 1
            raise TimeoutError

    flow = OutcomeFlow(ack_wait_s=30)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.8):
            while True:
                assert await fetch(cast(Any, _Refused()), flow, 5.0) == []

    assert 1 < asked <= 4


async def test_a_startup_without_a_broker_fails_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """nats-py itself tries again for two minutes."""
    monkeypatch.setattr(adapter, "CALL_TIMEOUT_S", LIMIT_S)
    unreachable = JetStreamCandidateOutcomeStream("nats://127.0.0.1:1")

    async with asyncio.timeout(LIMIT_S + SLACK_S):
        with pytest.raises(TimeoutError):
            await unreachable.ensure_stream(update=True)


@pytest.mark.parametrize("work", [_declare, _consume])
async def test_a_broker_that_never_answers_ends_the_call(
    stub: StubNats,
    stream: JetStreamCandidateOutcomeStream,
    work: Callable[[JetStreamCandidateOutcomeStream], Awaitable[None]],
) -> None:
    await _linked(stub, stream)
    stub.handler = lambda subject, payload: None

    async with asyncio.timeout(LIMIT_S + SLACK_S):
        with pytest.raises(TimeoutError):
            await work(stream)

    assert stream._nc is not None
    assert not stream._nc._resp_map


async def test_probes_that_never_get_an_answer_fail_in_time_and_leave_no_reply(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream
) -> None:
    await _linked(stub, stream)
    stub.handler = lambda subject, payload: None

    async with asyncio.timeout(2 * LIMIT_S + SLACK_S):
        await stream.probe()
        await stream.probe()

    assert stream.flow.probe_errors == 2
    assert stream._nc is not None
    assert not stream._nc._resp_map


async def test_a_link_lost_between_the_check_and_the_send_leaves_no_reply(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check and the call run in two tasks, so the link can go down between them."""
    await _linked(stub, stream)
    client = stream._nc
    assert client is not None
    # nats-py's own replies are in use too, as after any earlier request.
    await client.request("warm", b"", timeout=1)
    check = stream._require_connected_for_management

    def pass_then_lose_the_link() -> None:
        check()
        asyncio.get_running_loop().call_soon(_lose_link, client)

    monkeypatch.setattr(stream, "_require_connected_for_management", pass_then_lose_the_link)
    for _ in range(3):
        with pytest.raises((OutboundBufferLimitError, OutcomeNotAccepted)):
            await _consume(stream)
        _restore_link(client)

    assert _replies_awaited(stream) == (0, 0)
    assert stream._nc is client  # the shared connection was never replaced


async def test_a_link_lost_inside_the_subscribe_leaves_no_reply(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream
) -> None:
    """nats-py's `pull_subscribe` looks the consumer up and, when it is gone, creates it: two calls
    of its own that no check of ours comes between."""
    await _linked(stub, stream)
    client = stream._nc
    assert client is not None
    info = {
        "stream_name": stream.config.name,
        "name": stream.config.consumer,
        "created": "2026-11-05T10:00:00Z",
        "config": {"durable_name": stream.config.consumer, "ack_policy": "explicit"},
    }

    def gone_and_then_no_link(subject: str, payload: bytes) -> Reply:
        if ".CONSUMER.INFO." not in subject:
            return json.dumps(info).encode()
        _lose_link(client)
        return NOT_FOUND

    stub.handler = gone_and_then_no_link
    # WHY once: nats-py stops reading a link it takes for lost, so a second bind would only time
    # out.
    with pytest.raises(OutboundBufferLimitError):
        await _consume(stream)
    _restore_link(client)

    assert _replies_awaited(stream) == (0, 0)
    assert stream._nc is client


async def test_a_stream_call_nobody_answers_for_is_a_service_that_is_unavailable(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream
) -> None:
    """As nats-py's own `request` tells it: a broker without JetStream."""
    await _linked(stub, stream)
    stub.handler = lambda subject, payload: NO_RESPONDERS

    with pytest.raises(ServiceUnavailableError):
        await stream.ensure_stream()

    assert _replies_awaited(stream) == (0, 0)


async def test_a_request_ends_at_its_own_timeout_and_leaves_no_reply(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream
) -> None:
    await _linked(stub, stream)
    client = stream._nc
    assert client is not None
    stub.handler = lambda subject, payload: None

    async with asyncio.timeout(SLACK_S):
        with pytest.raises(NatsTimeoutError):
            await client.request("nobody", timeout=0.05)

    assert _replies_awaited(stream) == (0, 0)


async def test_a_connection_that_is_refused_is_not_accepted_now(
    stream: JetStreamCandidateOutcomeStream, monkeypatch: pytest.MonkeyPatch
) -> None:
    """INVARIANT: the client the stream makes itself is the one that is refused."""
    refused: list[str] = []

    async def refuse(client: InboxClient, url: str, **options: Any) -> None:
        refused.append(url)
        raise NoServersError

    monkeypatch.setattr(InboxClient, "connect", refuse)

    async with asyncio.timeout(SLACK_S):
        with pytest.raises(OutcomeNotAccepted):
            await stream.publish("t", CandidateOutcome("succeeded"))

    assert len(refused) == 1


async def test_a_user_that_may_not_pull_is_reported_and_never_asks_in_a_tight_loop(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream
) -> None:
    """Everything else is allowed, so only the backlog that never moves tells."""
    config = stream.config
    seq = {"consumer_seq": 0, "stream_seq": 0}
    info = {
        "stream_name": config.name,
        "name": config.consumer,
        "created": "2026-11-05T10:00:00Z",
        "config": {"durable_name": config.consumer, "ack_policy": "explicit"},
        "delivered": seq,
        "ack_floor": seq,
        "num_pending": 1,
        "num_ack_pending": 0,
    }

    def pulls_denied(subject: str, payload: bytes) -> Reply:
        if ".CONSUMER.MSG.NEXT." not in subject:
            return json.dumps(info).encode()
        stub.send_error(f'Permissions Violation for Publish to "{subject}"')
        return None

    stub.handler = pulls_denied
    stream.flow = OutcomeFlow(ack_wait_s=30, empty_window_s=0.3)
    stream._fetch_window_s = 0.1
    alarm = WriterAlarm(stream.flow, probe=stream.probe, tick_s=0.1, stall_s=60)
    watching = asyncio.create_task(alarm.run())
    pulling = asyncio.create_task(_consume(stream))
    try:
        async with asyncio.timeout(3):
            while stream.flow.rebinds < 2:
                await asyncio.sleep(0.01)
        assert alarm.stalled
        assert stream.acl_errors >= 2
        pulls = [subject for subject, _ in stub.published if ".MSG.NEXT." in subject]
        assert len(pulls) <= 20
    finally:
        for task in (watching, pulling):
            task.cancel()
        await asyncio.gather(watching, pulling, return_exceptions=True)
