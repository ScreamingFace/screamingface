"""E5 P2 spec R6: one outcome publish ends in bounded time, says whether a later one may land, and
leaves nothing behind in the client the process shares.

FEATURE: a detached Run (OME-1837). STORY: as a researcher whose Run outlived a broker fault, each
Candidate keeps its cost and its record.
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from nats.aio.client import Client
from nats.errors import MaxPayloadError
from stub_nats import ACCEPTED, NO_RESPONDERS, Reply, StubNats, stub_nats

from screamingface_engine.adapters import candidate_outcomes_jetstream as adapter
from screamingface_engine.adapters.candidate_outcomes_jetstream import (
    JetStreamCandidateOutcomeStream,
)
from screamingface_engine.adapters.nats_pub_ack import within
from screamingface_engine.candidate_outcomes import (
    CandidateOutcome,
    OutcomeNotAccepted,
    decode_outcome,
)
from screamingface_engine.worker.outcome_retry import OutcomeRetries

pytestmark = pytest.mark.asyncio

OUTCOME = CandidateOutcome("succeeded", None, Decimal("0.5"))
TIMEOUT_S = 0.5
SLACK_S = 0.5
FULL = b'{"error": {"code": 503, "err_code": 10077, "description": "maximum bytes exceeded"}}'
NOT_FOUND = b'{"error": {"code": 404, "err_code": 10059, "description": "stream not found"}}'
SUBJECT = adapter.CANDIDATE_OUTCOMES_STREAM


@pytest_asyncio.fixture
async def stub() -> AsyncIterator[StubNats]:
    async with stub_nats() as server:
        yield server


@pytest_asyncio.fixture
async def stream(stub: StubNats) -> AsyncIterator[JetStreamCandidateOutcomeStream]:
    made = JetStreamCandidateOutcomeStream(stub.url)
    _budget(made, TIMEOUT_S)
    try:
        yield made
    finally:
        await asyncio.wait_for(made.close(), 5)


def _budget(stream: JetStreamCandidateOutcomeStream, seconds: float) -> None:
    stream._publish_timeout_s = seconds


def _client(stream: JetStreamCandidateOutcomeStream) -> Client:
    assert stream._nc is not None
    return stream._nc


def _replies_awaited(stream: JetStreamCandidateOutcomeStream) -> tuple[int, int]:
    """The replies still awaited: in nats-py's own map, then in the adapter's."""
    return len(_client(stream)._resp_map or {}), len(stream._acks.pending)


def _seconds() -> float:
    return asyncio.get_running_loop().time()


def _hang_transport(client: Client) -> None:
    """The socket takes no more bytes: nothing sent from here reaches the broker, the flusher
    waits in the transport's drain, and every send is over the pending limit, so nats-py forces a
    flush that never completes."""

    async def never() -> None:
        await asyncio.Event().wait()

    assert client._transport is not None
    client._transport.drain = never
    client._transport.writelines = lambda payload: None
    client._max_pending_size = 1


def _lose_link(client: Client) -> None:
    """A long reconnect whose buffer is already full, so nats-py refuses each send outright."""
    client._status = Client.RECONNECTING
    client._pending_data_size = client._max_pending_size


def _restore_link(client: Client) -> None:
    client._status = Client.CONNECTED
    client._pending_data_size = 0


async def test_a_publish_refused_before_it_waits_leaves_no_reply_awaited(
    stream: JetStreamCandidateOutcomeStream,
) -> None:
    """INVARIANT: nats-py's `request` registers the reply before it sends, and forgets it only
    when the wait ends, so each send refused outright leaked one entry for the client's life."""
    await stream.publish("t", OUTCOME)
    client = _client(stream)
    limit, client._max_payload = client._max_payload, 1
    for _ in range(5):
        with pytest.raises(MaxPayloadError):
            await stream.publish("t", OUTCOME)
    client._max_payload = limit
    _lose_link(client)
    for _ in range(5):
        with pytest.raises(OutcomeNotAccepted):
            await stream.publish("t", OUTCOME)
    _restore_link(client)

    assert _replies_awaited(stream) == (0, 0)
    assert _client(stream) is client  # the shared connection was never replaced
    await stream.publish("t", OUTCOME)


async def test_a_management_call_on_a_lost_link_leaves_no_reply_awaited(
    stream: JetStreamCandidateOutcomeStream,
) -> None:
    await stream.publish("t", OUTCOME)
    client = _client(stream)
    _lose_link(client)
    for _ in range(5):
        with pytest.raises(OutcomeNotAccepted):
            await stream.ensure_stream()
    _restore_link(client)

    assert _replies_awaited(stream) == (0, 0)


async def test_a_link_lost_between_two_management_calls_leaves_no_reply_awaited(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lookup answers "no such stream", then the link drops before the create is sent."""
    await stream.publish("t", OUTCOME)
    client = _client(stream)
    request = client.request

    async def answer_then_lose_the_link(*args: Any, **kwargs: Any) -> Any:
        message = await request(*args, **kwargs)
        _lose_link(client)
        return message

    monkeypatch.setattr(client, "request", answer_then_lose_the_link)
    stub.handler = lambda subject, payload: NOT_FOUND

    with pytest.raises(OutcomeNotAccepted):
        await stream.ensure_stream()

    _restore_link(client)
    assert _replies_awaited(stream) == (0, 0)


async def test_a_lost_acknowledgement_is_not_accepted_and_a_late_one_is_ignored(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream
) -> None:
    await stream.publish("t", OUTCOME)
    stub.handler = lambda subject, payload: None
    started = _seconds()

    with pytest.raises(OutcomeNotAccepted):
        await stream.publish("t", OUTCOME)

    assert _seconds() - started < TIMEOUT_S + SLACK_S
    assert _replies_awaited(stream) == (0, 0)
    stub.answer_late(ACCEPTED)
    stub.handler = lambda subject, payload: FULL
    with pytest.raises(OutcomeNotAccepted):  # the late acceptance is never taken for this one's
        await stream.publish("t", OUTCOME)


async def test_the_default_budget_leaves_the_runs_queue_message_alone() -> None:
    """The first publish runs before the run's message is acked, so it must end long before that
    message's `ack_wait`: 5 s in all."""
    stream = JetStreamCandidateOutcomeStream("nats://unused:4222")

    assert stream._publish_timeout_s + adapter.FLUSH_TIMEOUT_S <= 5.0


async def test_a_broker_that_never_greets_is_not_accepted_now(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream
) -> None:
    """The budget covers the connect: it used to try for two minutes, holding a worker slot."""
    stub.silent = True
    started = _seconds()

    with pytest.raises(OutcomeNotAccepted):
        await asyncio.wait_for(stream.publish("t", OUTCOME), 3)

    assert _seconds() - started < TIMEOUT_S + SLACK_S
    stub.silent = False
    await stream.publish("t", OUTCOME)


async def test_a_hung_socket_ends_the_first_publish_within_its_budget(
    stream: JetStreamCandidateOutcomeStream,
) -> None:
    await stream.publish("t", OUTCOME)
    _hang_transport(_client(stream))
    started = _seconds()

    with pytest.raises(OutcomeNotAccepted):
        await asyncio.wait_for(stream.publish("t", OUTCOME), 3)

    assert _seconds() - started < TIMEOUT_S + SLACK_S
    assert _replies_awaited(stream) == (0, 0)


async def test_a_full_flush_queue_ends_the_publish_within_its_budget(
    stream: JetStreamCandidateOutcomeStream,
) -> None:
    """nats-py waits for a place in its flush queue outside its own flush timeout."""
    await stream.publish("t", OUTCOME)
    client = _client(stream)
    queue: Any = client._flush_queue
    _hang_transport(client)
    client._pending_data_size = 1
    await client._flush_pending()  # the flusher takes this one and hangs
    await asyncio.sleep(0.01)
    while not queue.full():
        queue.put_nowait(asyncio.get_running_loop().create_future())
    started = _seconds()

    with pytest.raises(OutcomeNotAccepted):
        await asyncio.wait_for(stream.publish("t", OUTCOME), 3)

    assert _seconds() - started < TIMEOUT_S + SLACK_S
    assert _replies_awaited(stream) == (0, 0)
    while not queue.empty():
        queue.get_nowait()
    # nats-py's own close waits for the socket without a limit: let it write again.
    del vars(client._transport)["drain"]


async def test_a_drain_ends_a_retry_that_started_just_before_its_cutoff(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream, monkeypatch: pytest.MonkeyPatch
) -> None:
    """INVARIANT: nats-py swallows a cancel that arrives while it forces a flush, so the retry
    went on to wait for the acknowledgement, past the end of the worker's drain."""
    _budget(stream, 4.5)
    await stream.publish("t", OUTCOME)
    stub.handler = lambda subject, payload: FULL
    publish, starts = stream.publish, []

    async def timed(topic: str, outcome: CandidateOutcome) -> None:
        starts.append(_seconds())
        await publish(topic, outcome)

    monkeypatch.setattr(stream, "publish", timed)
    retries = OutcomeRetries(stream, first_delay_s=0.2, max_delay_s=0.2)
    await retries.publish("t", OUTCOME)
    asyncio.get_running_loop().call_later(0.1, _hang_transport, _client(stream))
    started = _seconds()

    await asyncio.wait_for(retries.drain(0.3), 3)

    assert 0.15 < starts[-1] - started < 0.3
    assert _seconds() - started < 0.3 + SLACK_S
    assert retries.pending == 0
    assert _replies_awaited(stream) == (0, 0)


async def test_a_drain_ends_a_retry_that_is_making_the_stream_again(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream
) -> None:
    """The recovery asks the broker about the stream first. That call can swallow the drain's
    cancel too, and then waits for its own answer."""
    _budget(stream, 4.5)
    await stream.publish("t", OUTCOME)
    client = _client(stream)

    def no_stream(subject: str, payload: bytes) -> Reply:
        if subject == SUBJECT:
            return NO_RESPONDERS
        _hang_transport(client)
        return NOT_FOUND

    stub.handler = no_stream
    retries = OutcomeRetries(stream, first_delay_s=0.05, max_delay_s=0.05)
    await retries.publish("t", OUTCOME)
    started = _seconds()

    await asyncio.wait_for(retries.drain(0.3), 3)

    assert any(subject.startswith("$JS.API.STREAM") for subject, _ in stub.published)
    assert _seconds() - started < 0.3 + SLACK_S
    assert _replies_awaited(stream) == (0, 0)


async def test_a_retry_after_a_lost_acknowledgement_carries_the_same_outcome(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream
) -> None:
    outcome = CandidateOutcome("succeeded", None, Decimal("0.123456789"))
    answers: list[Reply] = [None, ACCEPTED]
    stub.handler = lambda subject, payload: answers.pop(0)
    retries = OutcomeRetries(stream, first_delay_s=0.01, max_delay_s=0.02)

    await retries.publish("t", outcome)
    await retries.drain(5)

    sent = [decode_outcome(payload) for subject, payload in stub.published if subject == SUBJECT]
    assert sent == [("t", outcome), ("t", outcome)]


async def test_a_publish_across_a_short_disconnect_is_buffered_and_lands(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream
) -> None:
    """Guard: a caller that publishes once keeps nats-py's reconnect buffer."""
    _budget(stream, 4.5)
    await stream.publish("t", OUTCOME)
    client = _client(stream)
    stub.published.clear()
    stub.drop_connections()
    async with asyncio.timeout(2):
        while client.is_connected:
            await asyncio.sleep(0.01)

    await stream.publish("t2", OUTCOME)

    assert _client(stream) is client
    assert [decode_outcome(payload)[0] for _, payload in stub.published] == ["t2"]


async def test_a_denied_publish_is_counted_and_works_again_once_allowed(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream, caplog: pytest.LogCaptureFixture
) -> None:
    """The broker answers a denied publish with an error line and no reply at all."""

    def deny(subject: str, payload: bytes) -> Reply:
        stub.send_error(f'Permissions Violation for Publish to "{subject}"')
        return None

    stub.handler = deny
    with pytest.raises(OutcomeNotAccepted):
        await stream.publish("t", OUTCOME)

    assert stream.acl_errors == 1
    assert "refused by its permissions" in caplog.text
    stub.handler = lambda subject, payload: ACCEPTED
    await stream.publish("t", OUTCOME)
    assert stream.acl_errors == 1


async def test_a_call_cancelled_again_while_it_ends_still_ends_first() -> None:
    """INVARIANT: bounded calls nest (a publish makes the stream again), so the outer one cancels
    the inner one until it ends, more than once. The inner one left its call running."""
    ended = asyncio.Event()

    async def swallows_two_cancels() -> None:
        try:
            for _ in range(2):
                with contextlib.suppress(asyncio.CancelledError):
                    await asyncio.sleep(5)
            await asyncio.sleep(5)
        finally:
            ended.set()

    caller = asyncio.create_task(within(5, swallows_two_cancels()))
    for _ in range(2):
        await asyncio.sleep(0.01)
        caller.cancel()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(caller, 2)
    assert ended.is_set()


async def test_a_call_that_fails_as_it_is_cancelled_is_not_reported_as_forgotten() -> None:
    """The caller's own cancel wins, but asyncio logs a failure nobody looked at as a bug."""
    reported: list[Any] = []
    asyncio.get_running_loop().set_exception_handler(lambda _, context: reported.append(context))

    async def fails_when_cancelled() -> None:
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            raise RuntimeError("the connection broke") from None

    caller = asyncio.create_task(within(5, fails_when_cancelled()))
    await asyncio.sleep(0.01)
    caller.cancel()
    await asyncio.wait({caller}, timeout=2)

    assert caller.cancelled()
    del caller
    gc.collect()
    assert reported == []


@pytest.mark.parametrize("answer", [b"{}", b'{"stream": "stub"}'])
async def test_an_answer_that_names_no_stored_message_is_no_acceptance(
    stub: StubNats, stream: JetStreamCandidateOutcomeStream, answer: bytes
) -> None:
    stub.handler = lambda subject, payload: answer

    with pytest.raises(TypeError, match="seq"):
        await stream.publish("t", OUTCOME)

    assert _replies_awaited(stream) == (0, 0)
