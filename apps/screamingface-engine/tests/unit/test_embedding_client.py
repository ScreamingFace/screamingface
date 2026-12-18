"""The OpenAI-compatible embedding client adapter (OME-2183 unit 3, contracts C2).

STORY: the similarity route sends the voter texts to the embedding server through one port. The
adapter maps each reply status to one stable code, retries once, keeps to the deadline, sends the
key only in the Authorization header and checks every reply before the route computes a number.
All replies come from a scripted ``httpx.MockTransport`` server: no network.
"""

from __future__ import annotations

import json
import time
from decimal import Decimal
from typing import Any

import httpx
import pytest
from similarity_stub_server import (
    BASE_URL,
    MODEL,
    TEST_KEY,
    RecordingSleep,
    StubEmbeddingServer,
    embedding_reply,
    stub_vector,
)

from screamingface_engine.combine.ports import canonical_decimal
from screamingface_engine.world.embedding_client import (
    EMBEDDING_BAD_RESPONSE,
    EMBEDDING_INPUT_TOO_LONG,
    EMBEDDING_MODEL_UNKNOWN,
    EMBEDDING_REFUSED,
    EMBEDDING_UNAVAILABLE,
    MAX_REPLY_BYTES,
    EmbeddingCallError,
    EmbeddingReply,
    OpenAIEmbeddingClient,
)

TEXTS = ("a", "b")


def _client(
    server: StubEmbeddingServer, key: str | None = TEST_KEY
) -> tuple[OpenAIEmbeddingClient, RecordingSleep]:
    sleep = RecordingSleep()
    return OpenAIEmbeddingClient(BASE_URL, key, transport=server.transport(), sleep=sleep), sleep


def _ok(body: dict[str, Any] | None = None) -> httpx.Response:
    return httpx.Response(200, json=_good() if body is None else body)


def _good() -> dict[str, Any]:
    return embedding_reply([stub_vector(text) for text in TEXTS])


async def _embed(
    server: StubEmbeddingServer, *, deadline: float | None = None, key: str | None = TEST_KEY
) -> EmbeddingReply:
    client, _ = _client(server, key)
    return await client.embed(MODEL, TEXTS, deadline=deadline)


async def _failure(
    server: StubEmbeddingServer, *, deadline: float | None = None
) -> EmbeddingCallError:
    with pytest.raises(EmbeddingCallError) as caught:
        await _embed(server, deadline=deadline)
    return caught.value


# --- the error map (SC-1, SC-2, SC-15) ---------------------------------------------------------


@pytest.mark.asyncio
async def test_two_5xx_replies_give_embedding_unavailable_after_one_retry() -> None:
    server = StubEmbeddingServer(httpx.Response(503), httpx.Response(500))
    client, sleep = _client(server)
    with pytest.raises(EmbeddingCallError) as caught:
        await client.embed(MODEL, TEXTS, deadline=None)
    assert caught.value.code == EMBEDDING_UNAVAILABLE
    assert caught.value.permanent is False
    assert caught.value.status == 500
    assert len(server.requests) == 2
    assert sleep.delays == [0.5]


@pytest.mark.asyncio
async def test_a_5xx_then_a_200_returns_the_vectors() -> None:
    server = StubEmbeddingServer(httpx.Response(502), _ok())
    reply = await _embed(server)
    assert reply.attempts == 2
    assert reply.vectors == tuple(tuple(stub_vector(text)) for text in TEXTS)
    assert reply.latency_ms >= 0


@pytest.mark.asyncio
async def test_a_429_with_retry_after_waits_that_delay() -> None:
    server = StubEmbeddingServer(httpx.Response(429, headers={"Retry-After": "2"}), _ok())
    client, sleep = _client(server)
    reply = await client.embed(MODEL, TEXTS, deadline=None)
    assert reply.attempts == 2
    assert sleep.delays == [2.0]


@pytest.mark.asyncio
async def test_a_429_with_no_number_in_retry_after_waits_the_default_delay() -> None:
    server = StubEmbeddingServer(
        httpx.Response(429, headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}), _ok()
    )
    client, sleep = _client(server)
    await client.embed(MODEL, TEXTS, deadline=None)
    assert sleep.delays == [0.5]


@pytest.mark.asyncio
async def test_a_429_with_a_long_retry_after_is_not_retried() -> None:
    server = StubEmbeddingServer(httpx.Response(429, headers={"Retry-After": "120"}), _ok())
    error = await _failure(server)
    assert error.code == EMBEDDING_UNAVAILABLE
    assert error.permanent is False
    assert error.status == 429
    assert len(server.requests) == 1


@pytest.mark.asyncio
async def test_a_transport_failure_is_retried_once() -> None:
    server = StubEmbeddingServer(httpx.ConnectError("x"), httpx.ReadTimeout("x"))
    client, sleep = _client(server)
    with pytest.raises(EmbeddingCallError) as caught:
        await client.embed(MODEL, TEXTS, deadline=None)
    assert caught.value.code == EMBEDDING_UNAVAILABLE
    assert caught.value.permanent is False
    assert caught.value.status is None
    assert str(caught.value) == "the embedding server did not answer"
    assert len(server.requests) == 2
    assert sleep.delays == [0.5]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "code"), [(404, EMBEDDING_MODEL_UNKNOWN), (413, EMBEDDING_INPUT_TOO_LONG)]
)
async def test_404_is_embedding_model_unknown_and_413_is_embedding_input_too_long(
    status: int, code: str
) -> None:
    server = StubEmbeddingServer(httpx.Response(status), _ok())
    error = await _failure(server)
    assert (error.code, error.permanent, error.status) == (code, True, status)
    assert len(server.requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 401, 403, 422])
async def test_another_4xx_is_embedding_refused(status: int) -> None:
    server = StubEmbeddingServer(httpx.Response(status), _ok())
    error = await _failure(server)
    assert (error.code, error.permanent, error.status) == (EMBEDDING_REFUSED, True, status)
    assert len(server.requests) == 1


# --- the reply checks (SC-7, SC-35, P16) ---------------------------------------------------------


def _rows(*rows: tuple[Any, Any]) -> dict[str, Any]:
    body = _good()
    body["data"] = [{"object": "embedding", "index": i, "embedding": v} for i, v in rows]
    return body


def _usage(**usage: Any) -> dict[str, Any]:
    body = _good()
    body["usage"] = usage
    return body


def _raw(content: bytes, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=content)


def _cost_body(literal: bytes) -> httpx.Response:
    """A reply whose usage.cost is the JSON number ``literal`` (Python json cannot write it)."""
    data = json.dumps(_good()["data"]).encode()
    return _raw(b'{"data": ' + data + b', "usage": {"prompt_tokens": 5, "cost": ' + literal + b"}}")


_BAD_BODIES: list[tuple[str, httpx.Response]] = [
    ("html", _raw(b"<html>")),
    ("a list", _raw(b"[]")),
    ("wrong row count", _ok(embedding_reply([stub_vector("a")]))),
    ("repeated index", _ok(_rows((0, [0.1, 0.2]), (0, [0.3, 0.4])))),
    ("index out of range", _ok(_rows((0, [0.1, 0.2]), (2, [0.3, 0.4])))),
    ("index true", _ok(_rows((True, [0.1, 0.2]), (0, [0.3, 0.4])))),
    ("different lengths", _ok(_rows((0, [0.1, 0.2]), (1, [0.3])))),
    ("empty vector", _ok(_rows((0, []), (1, [0.3, 0.4])))),
    ("zero vector", _ok(_rows((0, [0, 0.0]), (1, [0.3, 0.4])))),
    ("vector item text", _ok(_rows((0, ["0.1", 0.2]), (1, [0.3, 0.4])))),
    ("vector item true", _ok(_rows((0, [True, 0.2]), (1, [0.3, 0.4])))),
    (
        "vector number 1e400",
        _raw(b'{"data": [{"index": 0, "embedding": [1e400]}, {"index": 1, "embedding": [1]}]}'),
    ),
    ("cost text", _ok(_usage(prompt_tokens=5, cost="0.1"))),
    ("cost true", _ok(_usage(prompt_tokens=5, cost=True))),
    ("cost negative", _ok(_usage(prompt_tokens=5, cost=-0.1))),
    ("cost null", _ok(_usage(prompt_tokens=5, cost=None))),
    ("usage not an object", _ok({**_good(), "usage": [5]})),
    ("prompt_tokens negative", _ok(_usage(prompt_tokens=-1))),
    ("prompt_tokens fraction", _ok(_usage(prompt_tokens=1.5))),
    ("body over 8 MiB", _raw(b" " * (MAX_REPLY_BYTES + 1))),
    ("status 201", httpx.Response(201, json=_good())),
    ("status 302", httpx.Response(302, headers={"Location": "https://elsewhere.test/"})),
    # A cost out of the bounds of a real call, or with too many digits (F3).
    ("cost 1e400", _cost_body(b"1e400")),
    ("cost 1e-100000", _cost_body(b"1e-100000")),
    ("cost 1e-1000000000", _cost_body(b"1e-1000000000")),
    ("cost 41 digits", _cost_body(b"0." + b"1" * 41)),
    ("cost 1e7", _cost_body(b"1e7")),
    # A token count that a float cannot hold exactly (F4).
    ("prompt_tokens 2**53", _ok(_usage(prompt_tokens=2**53))),
    ("prompt_tokens 300 digits", _ok(_usage(prompt_tokens=10**300))),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [r for _, r in _BAD_BODIES], ids=[i for i, _ in _BAD_BODIES])
async def test_a_reply_that_fails_a_check_is_embedding_bad_response(reply: httpx.Response) -> None:
    server = StubEmbeddingServer(reply)
    error = await _failure(server)
    assert error.code == EMBEDDING_BAD_RESPONSE
    assert error.permanent is True
    assert str(error).startswith("the embedding server reply is not valid: ")
    assert len(server.requests) == 1


# --- the parser facts of the live call (L1 to L4) ------------------------------------------------


@pytest.mark.asyncio
async def test_the_rows_are_put_in_index_order() -> None:
    body = _rows((2, [0.0, 3.0]), (0, [1.0, 0.0]), (1, [0.0, 2.0]))
    client, _ = _client(StubEmbeddingServer(_ok(body)))
    reply = await client.embed(MODEL, ("x", "y", "z"), deadline=None)
    assert reply.vectors == ((1.0, 0.0), (0.0, 2.0), (0.0, 3.0))


@pytest.mark.asyncio
async def test_unknown_keys_and_the_reply_model_are_ignored() -> None:
    body = _good()
    assert body["model"] == "gemini-embedding-001"
    assert {"provider", "id", "object"} <= body.keys()
    assert {"total_tokens", "is_byok", "cost_details"} <= body["usage"].keys()
    body["data"][0]["extra"] = {"anything": [1, 2]}
    reply = await _embed(StubEmbeddingServer(_ok(body)))
    assert len(reply.vectors) == 2
    assert reply.prompt_tokens == 5


@pytest.mark.asyncio
async def test_the_reply_cost_is_an_exact_decimal() -> None:
    data = json.dumps(_good()["data"])
    content = f'{{"data": {data}, "usage": {{"prompt_tokens": 5, "cost": 7.5e-7}}}}'.encode()
    assert b'"cost": 7.5e-7' in content
    reply = await _embed(StubEmbeddingServer(_raw(content)))
    assert reply.cost == Decimal("7.5E-7")
    assert isinstance(reply.cost, Decimal)
    assert reply.cost is not None
    assert canonical_decimal(reply.cost) == "0.00000075"
    assert reply.prompt_tokens == 5


@pytest.mark.asyncio
async def test_an_integer_cost_is_an_exact_decimal() -> None:
    reply = await _embed(StubEmbeddingServer(_ok(_usage(prompt_tokens=5, cost=0))))
    assert reply.cost == Decimal(0)
    assert isinstance(reply.cost, Decimal)


@pytest.mark.asyncio
async def test_no_usage_gives_no_tokens_and_no_cost() -> None:
    body = embedding_reply([stub_vector(text) for text in TEXTS], prompt_tokens=None, cost=None)
    assert "usage" not in body
    reply = await _embed(StubEmbeddingServer(_ok(body)))
    assert (reply.prompt_tokens, reply.cost) == (None, None)
    null_usage = await _embed(StubEmbeddingServer(_ok({**body, "usage": None})))
    assert (null_usage.prompt_tokens, null_usage.cost) == (None, None)


@pytest.mark.asyncio
async def test_a_zero_cost_with_a_large_exponent_is_zero() -> None:
    reply = await _embed(StubEmbeddingServer(_cost_body(b"0e-1000000000")))
    assert reply.cost == Decimal(0)
    assert reply.cost is not None
    assert canonical_decimal(reply.cost) == "0"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("literal", "cost"), [(b"1e-30", Decimal("1E-30")), (b"9999999", Decimal(9999999))]
)
async def test_a_cost_at_the_bounds_is_kept(literal: bytes, cost: Decimal) -> None:
    reply = await _embed(StubEmbeddingServer(_cost_body(literal)))
    assert reply.cost == cost
    assert isinstance(reply.cost, Decimal)


@pytest.mark.asyncio
async def test_the_largest_token_count_is_kept() -> None:
    reply = await _embed(StubEmbeddingServer(_ok(_usage(prompt_tokens=2**53 - 1))))
    assert reply.prompt_tokens == 2**53 - 1


@pytest.mark.asyncio
async def test_a_body_that_does_not_decode_is_a_bad_response() -> None:
    # WHY a stream: httpx.Response(content=...) decodes the body in its constructor.
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200, headers={"Content-Encoding": "gzip"}, stream=httpx.ByteStream(b"not gzip")
        )
    )
    sleep = RecordingSleep()
    client = OpenAIEmbeddingClient(BASE_URL, TEST_KEY, transport=transport, sleep=sleep)
    with pytest.raises(EmbeddingCallError) as caught:
        await client.embed(MODEL, TEXTS, deadline=None)
    assert caught.value.code == EMBEDDING_BAD_RESPONSE
    assert caught.value.permanent is True
    assert caught.value.__cause__ is None
    assert sleep.delays == []


@pytest.mark.asyncio
async def test_null_prompt_tokens_is_no_token_count() -> None:
    reply = await _embed(StubEmbeddingServer(_ok(_usage(prompt_tokens=None, cost=0.5))))
    assert reply.prompt_tokens is None
    assert reply.cost == Decimal("0.5")


@pytest.mark.asyncio
async def test_3072_numbers_per_vector() -> None:
    body = embedding_reply([stub_vector(text, dims=32) * 96 for text in TEXTS])
    reply = await _embed(StubEmbeddingServer(_ok(body)))
    assert len(reply.vectors[0]) == 3072
    assert len(reply.vectors[1]) == 3072


# --- the request: headers and body (SC-28, SC-14) ------------------------------------------------


@pytest.mark.asyncio
async def test_with_a_key_the_request_has_only_the_bearer_header() -> None:
    server = StubEmbeddingServer()
    reply = await _embed(server)
    (request,) = server.requests
    assert str(request.url) == "https://embeddings.test/v1/embeddings"
    assert request.method == "POST"
    assert request.headers["authorization"] == f"Bearer {TEST_KEY}"
    assert "x-user-email" not in request.headers
    assert "traceparent" not in request.headers
    assert server.bodies() == [{"model": MODEL, "input": ["a", "b"], "encoding_format": "float"}]
    assert reply.attempts == 1


@pytest.mark.asyncio
async def test_a_base_url_with_a_trailing_slash_gives_one_slash() -> None:
    server = StubEmbeddingServer()
    client = OpenAIEmbeddingClient(BASE_URL + "/", None, transport=server.transport())
    await client.embed(MODEL, TEXTS, deadline=None)
    assert str(server.requests[0].url) == "https://embeddings.test/v1/embeddings"


@pytest.mark.asyncio
async def test_with_no_key_there_is_no_authorization_header() -> None:
    server = StubEmbeddingServer()
    await _embed(server, key=None)
    assert "authorization" not in server.requests[0].headers


# --- the deadline (SC-16) ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_attempt_timeout_is_not_longer_than_the_time_left() -> None:
    server = StubEmbeddingServer()
    await _embed(server, deadline=time.monotonic() + 5)
    assert 0 < server.requests[0].extensions["timeout"]["read"] <= 5
    await _embed(server, deadline=None)
    assert server.requests[1].extensions["timeout"]["read"] == 30.0


@pytest.mark.asyncio
async def test_no_time_left_sends_no_request() -> None:
    server = StubEmbeddingServer()
    error = await _failure(server, deadline=time.monotonic() - 1)
    assert (error.code, error.permanent, error.status) == (EMBEDDING_UNAVAILABLE, False, None)
    assert server.requests == []


@pytest.mark.asyncio
async def test_a_retry_that_does_not_fit_the_deadline_is_not_sent() -> None:
    server = StubEmbeddingServer(httpx.Response(503), _ok())
    client, sleep = _client(server)
    with pytest.raises(EmbeddingCallError) as caught:
        await client.embed(MODEL, TEXTS, deadline=time.monotonic() + 0.2)
    assert caught.value.code == EMBEDDING_UNAVAILABLE
    assert len(server.requests) == 1
    assert sleep.delays == []


# --- the key (SC-29, adapter part) ---------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [httpx.Response(401), _raw(b"<html>")], ids=["401", "bad body"])
async def test_the_key_is_in_no_error_text_and_no_repr(reply: httpx.Response) -> None:
    server = StubEmbeddingServer(reply)
    client, _ = _client(server)
    with pytest.raises(EmbeddingCallError) as caught:
        await client.embed(MODEL, TEXTS, deadline=None)
    assert TEST_KEY not in str(caught.value)
    assert TEST_KEY not in repr(caught.value)
    assert TEST_KEY not in repr(client)
    assert repr(client) == "OpenAIEmbeddingClient(url='https://embeddings.test/v1/embeddings')"
