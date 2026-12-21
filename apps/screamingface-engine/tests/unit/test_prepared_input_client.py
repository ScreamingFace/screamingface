"""A run's client for its prepared Router inputs over the App's read channel (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs: a run authorizes its sources, then reads each generation
with the grant its worker's begin returned.
INVARIANT: a refusal is the input's: `PreparedInputUnavailable` from an authorize, None from a
read. No answer in time, no responder or a broken connection is an outage, and so is the App's
own `outage` answer. An answer the client cannot parse is a refusal, never bytes.
INVARIANT: the opener closes the connection it made on the way out, never drains it, and a
connection it cannot make is an outage.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import pytest
from nats.errors import ConnectionClosedError, NoRespondersError, NoServersError
from nats.errors import TimeoutError as NatsTimeoutError

from screamingface_engine.prepared_input_wire import (
    BUDGET_HEADER,
    STATUS_HEADER,
    decode_request,
    encode_generations,
)
from screamingface_engine.runner.prepared_input_client import (
    REQUEST_TIMEOUT_S,
    PreparedInputClient,
    prepared_input_opener,
)
from screamingface_engine.subjects import PREPARED_INPUT_READ_SUBJECT
from screamingface_engine.world.router_prepared_input import (
    BoundSource,
    PreparedInputOutage,
    PreparedInputUnavailable,
    SourceBinding,
)

pytestmark = pytest.mark.asyncio

GRANT = "v1.grant-body.grant-mac"
ROUTER_1 = SourceBinding("router_1", "definition", "a" * 64)
ROUTER_2 = SourceBinding("router_2", "definition", "b" * 64)
Q = SourceBinding("question", "question", "c" * 64)
REFUSED = ("superseded", "terminal", "expired", "revoked", "unavailable", "released")


@dataclass
class _Reply:
    data: bytes
    headers: Mapping[str, str] | None


@dataclass
class _Core:
    """A core connection whose App answers each request from ``answers``, or fails with ``fail``."""

    answers: list[_Reply] = field(default_factory=list[_Reply])
    fail: Exception | None = None
    asked: list[tuple[str, bytes, float]] = field(default_factory=list[tuple[str, bytes, float]])
    closes: int = 0
    drains: int = 0

    async def request(self, subject: str, payload: bytes = b"", timeout: float = 0.5) -> _Reply:
        self.asked.append((subject, payload, timeout))
        if self.fail is not None:
            raise self.fail
        return self.answers.pop(0)

    async def close(self) -> None:
        self.closes += 1

    async def drain(self) -> None:
        self.drains += 1


def _ok(data: bytes) -> _Reply:
    return _Reply(data, {STATUS_HEADER: "ok"})


def _refused(status: str) -> _Reply:
    return _Reply(b"", {STATUS_HEADER: status})


def _bound(*sources: SourceBinding) -> tuple[BoundSource, ...]:
    generation = uuid4()
    return tuple(BoundSource(source, str(generation), generation) for source in sources)


async def test_an_authorize_binds_each_source_to_its_generation_in_order() -> None:
    first, second = uuid4(), uuid4()
    core = _Core([_ok(encode_generations([first, second]))])

    bound = await PreparedInputClient(core, GRANT).authorize((ROUTER_1, Q))

    assert [(b.source, b.generation) for b in bound] == [(ROUTER_1, str(first)), (Q, str(second))]
    [(subject, payload, timeout)] = core.asked
    assert (subject, timeout) == (PREPARED_INPUT_READ_SUBJECT, REQUEST_TIMEOUT_S)
    request = decode_request(payload)
    assert request is not None
    assert (request.op, request.grant, request.generation) == ("authorize", GRANT, None)
    assert request.refs == (
        ("router_1", "definition", "a" * 64),
        ("question", "question", "c" * 64),
    )


@pytest.mark.parametrize("status", REFUSED)
async def test_a_refused_authorize_is_unavailable(status: str) -> None:
    with pytest.raises(PreparedInputUnavailable):
        await PreparedInputClient(_Core([_refused(status)]), GRANT).authorize((ROUTER_1,))


@pytest.mark.parametrize(
    "reply",
    [
        _ok(encode_generations([uuid4()])),
        _ok(b"not json"),
        _Reply(encode_generations([uuid4(), uuid4()]), None),
        _Reply(encode_generations([uuid4(), uuid4()]), {STATUS_HEADER: "granted"}),
    ],
    ids=["too-few-generations", "unparsable", "no-status", "unknown-status"],
)
async def test_an_answer_the_client_cannot_parse_is_unavailable(reply: _Reply) -> None:
    with pytest.raises(PreparedInputUnavailable):
        await PreparedInputClient(_Core([reply]), GRANT).authorize((ROUTER_1, ROUTER_2))


@pytest.mark.parametrize(
    "fail",
    [NatsTimeoutError(), NoRespondersError(), ConnectionClosedError()],
    ids=["timeout", "no-responders", "closed"],
)
async def test_no_answer_is_an_outage(fail: Exception) -> None:
    client = PreparedInputClient(_Core(fail=fail), GRANT)

    with pytest.raises(PreparedInputOutage):
        await client.authorize((ROUTER_1,))
    with pytest.raises(PreparedInputOutage):
        await client.read_verified(_bound(ROUTER_1))


async def test_the_apps_outage_is_an_outage_for_both_steps() -> None:
    client = PreparedInputClient(_Core([_refused("outage"), _refused("outage")]), GRANT)

    with pytest.raises(PreparedInputOutage):
        await client.authorize((ROUTER_1,))
    with pytest.raises(PreparedInputOutage):
        await client.read_verified(_bound(ROUTER_1))


async def test_a_read_returns_the_generations_bytes_for_the_whole_group() -> None:
    group = _bound(ROUTER_1, ROUTER_2)
    budget = {BUDGET_HEADER: "60000"}
    core = _Core([_Reply(b'{"policy":"router-policy"}', {STATUS_HEADER: "ok", **budget})])

    data = await PreparedInputClient(core, GRANT, timeout_s=2.5).read_verified(group)

    assert data == b'{"policy":"router-policy"}'
    [(subject, payload, timeout)] = core.asked
    assert (subject, timeout) == (PREPARED_INPUT_READ_SUBJECT, 2.5)
    request = decode_request(payload)
    assert request is not None
    assert (request.op, request.grant) == ("read", GRANT)
    assert request.generation == group[0].proof
    assert [ref[0] for ref in request.refs] == ["router_1", "router_2"]


@pytest.mark.parametrize("status", REFUSED)
async def test_a_refused_read_is_none(status: str) -> None:
    client = PreparedInputClient(_Core([_refused(status)]), GRANT)

    assert await client.read_verified(_bound(ROUTER_1)) is None


async def test_a_read_with_no_status_is_none_even_with_bytes() -> None:
    core = _Core([_Reply(b"bytes without a status", None)])

    assert await PreparedInputClient(core, GRANT).read_verified(_bound(ROUTER_1)) is None


async def test_a_group_of_two_generations_is_never_asked_for() -> None:
    core = _Core()
    group = (*_bound(ROUTER_1), *_bound(ROUTER_2))

    assert await PreparedInputClient(core, GRANT).read_verified(group) is None
    assert core.asked == []


async def test_a_grant_the_client_did_not_give_is_never_sent() -> None:
    core = _Core()
    forged = (BoundSource(ROUTER_1, str(uuid4()), "not a generation"),)

    assert await PreparedInputClient(core, GRANT).read_verified(forged) is None
    assert core.asked == []


async def test_nothing_to_authorize_or_read_asks_nothing() -> None:
    core = _Core()
    client = PreparedInputClient(core, GRANT)

    assert await client.authorize(()) == ()
    assert await client.read_verified(()) is None
    assert core.asked == []


def _connector(core: _Core, urls: list[str]) -> Callable[[str], Awaitable[_Core]]:
    async def connect(url: str) -> _Core:
        urls.append(url)
        return core

    return connect


async def test_the_opener_connects_to_the_url_and_closes_never_drains() -> None:
    core = _Core([_ok(encode_generations([UUID(int=1)]))])
    urls: list[str] = []
    opener = prepared_input_opener("nats://app:4222", GRANT, connect=_connector(core, urls))

    async with opener() as authority:
        [bound] = await authority.authorize((ROUTER_1,))

    assert bound.generation == str(UUID(int=1))
    assert urls == ["nats://app:4222"]
    assert (core.closes, core.drains) == (1, 0)


async def test_the_opener_closes_when_the_run_fails_inside() -> None:
    core = _Core()
    opener = prepared_input_opener("nats://app:4222", GRANT, connect=_connector(core, []))

    with pytest.raises(RuntimeError, match="the run failed"):
        async with opener():
            raise RuntimeError("the run failed")

    assert (core.closes, core.drains) == (1, 0)


async def test_a_connection_the_opener_cannot_make_is_an_outage() -> None:
    async def connect(url: str) -> _Core:
        del url
        raise NoServersError()

    with pytest.raises(PreparedInputOutage):
        async with prepared_input_opener("nats://app:4222", GRANT, connect=connect)():
            pytest.fail("no authority without a connection")


async def test_the_client_never_shows_its_grant() -> None:
    client = PreparedInputClient(_Core(), GRANT)

    assert GRANT not in repr(client)
    assert GRANT not in str(client)
