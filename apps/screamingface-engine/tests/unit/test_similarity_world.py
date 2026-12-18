"""The similarity route in a gateway world: registration, settings and the world call (OME-2183).

FEATURE: OME-2183 unit 3 (plan C8, P3), `install_similarity_runtime` serves
`/ensemble/similarity/v1` on each gateway world, after the direct-mount snapshot, so no sync
caller spends the platform key.
STORY: as a Candidate with a similarity vote, the world answers my call with one SIMILARITY_RESULT
text, or with the declared code `similarity_unsupported` when the Engine has no usable server.
INVARIANT: no network. Every embedding call goes through `httpx.MockTransport` (the stub server).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence

import httpx
import pytest
from combine_similarity_support import similarity_context, similarity_intent, similarity_spec
from combine_support import context_text, run, spec_text
from similarity_stub_server import BASE_URL, TEST_KEY, StubEmbeddingServer, failing_gateway

from screamingface_engine import job_env
from screamingface_engine.combine.builtins import BUILTIN_OPERATORS
from screamingface_engine.combine.similarity import parse_similarity_result
from screamingface_engine.world.config import AigatewaySection, ModelSpec, WorldConfig
from screamingface_engine.world.embeddings_config import EmbeddingsConfig
from screamingface_engine.world.factory import build_world, direct_mount_paths
from screamingface_engine.world.gateway_endpoints import install_similarity_runtime
from screamingface_engine.world.similarity import SIMILARITY_ROUTE, SIMILARITY_UNSUPPORTED
from url4 import RelExpr, Text, expr, render, src, text
from url4.core.errors import ResolutionError
from url4.io.static import StaticIOLayer
from url4.peer.server import Url4Node

_PUBLIC = "anthropic/claude-haiku-4-5"
_OUTPUTS = ("Paris", "It is Paris", "Lyon")
_SERVER_ENV = {job_env.EMBEDDINGS_BASE_URL: BASE_URL, job_env.EMBEDDINGS_API_KEY: TEST_KEY}


def _gateway_world(model: str) -> WorldConfig:
    return WorldConfig(
        aigateway=AigatewaySection(
            base_url="http://aigateway.test",
            default_model=model,
            models=(ModelSpec(id=model, web_search=False),),
        )
    )


async def _evaluate(node: Url4Node, intent: str, context: str) -> str:
    expression = expr(
        src(text(context), name="ctx", weight=0.0),
        RelExpr(
            path=SIMILARITY_ROUTE,
            context="$ctx",
            intent=Text(intent),
            params=(("binding", "similarity_1"),),
        ),
        intent=Text(""),
    )
    return (await node.evaluate(render(expression))).text


async def _world(
    env: Mapping[str, str], server: StubEmbeddingServer | None = None
) -> tuple[Url4Node, httpx.AsyncClient, Callable[[], Awaitable[None]]]:
    client = failing_gateway()
    transport = None if server is None else server.transport()
    node, aclose = await build_world(
        env=env,
        config=_gateway_world(_PUBLIC),
        client=client,
        embeddings_transport=transport,
    )
    assert isinstance(node, Url4Node)
    assert aclose is not None
    return node, client, aclose


async def _refused(node: Url4Node, outputs: Sequence[str] = _OUTPUTS) -> ResolutionError:
    with pytest.raises(ResolutionError) as caught:
        await _evaluate(node, similarity_intent(len(outputs)), context_text(list(outputs)))
    return caught.value


# --- registration ----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_gateway_world_serves_the_route_and_it_is_not_a_direct_mount() -> None:
    node, client, aclose = await _world({})
    try:
        assert SIMILARITY_ROUTE in node.processor_routes()
        assert SIMILARITY_ROUTE not in direct_mount_paths(node)
    finally:
        await aclose()
        await client.aclose()


def test_install_is_idempotent() -> None:
    node = Url4Node("t", outbound=StaticIOLayer())
    client = httpx.AsyncClient()
    install_similarity_runtime(node, client, EmbeddingsConfig(), BUILTIN_OPERATORS)
    install_similarity_runtime(node, client, EmbeddingsConfig(), BUILTIN_OPERATORS)
    assert node.processor_routes().count(SIMILARITY_ROUTE) == 1


# --- SC-21, SC-30, SC-33: refusals --------------------------------------------------------------


@pytest.mark.asyncio
async def test_sc21_no_base_url_refuses_each_call_as_permanent_unsupported() -> None:
    node, client, aclose = await _world({})
    try:
        error = await _refused(node)
        assert error.code == SIMILARITY_UNSUPPORTED
        assert error.permanent is True
    finally:
        await aclose()
        await client.aclose()


@pytest.mark.asyncio
async def test_sc30_plain_http_to_a_host_name_with_a_key_is_refused_before_any_call() -> None:
    server = StubEmbeddingServer()
    env = {
        job_env.EMBEDDINGS_BASE_URL: "http://embeddings.test",
        job_env.EMBEDDINGS_API_KEY: TEST_KEY,
    }
    node, client, aclose = await _world(env, server)
    try:
        error = await _refused(node)
        assert error.code == SIMILARITY_UNSUPPORTED
        assert len(server.requests) == 0
    finally:
        await aclose()
        await client.aclose()


@pytest.mark.asyncio
async def test_sc33_a_negative_price_is_refused_and_a_zero_price_is_accepted() -> None:
    refused = StubEmbeddingServer()
    node, client, aclose = await _world(
        {**_SERVER_ENV, job_env.EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS: "-1"}, refused
    )
    try:
        error = await _refused(node)
        assert error.code == SIMILARITY_UNSUPPORTED
        assert len(refused.requests) == 0
    finally:
        await aclose()
        await client.aclose()

    accepted = StubEmbeddingServer()
    node, client, aclose = await _world(
        {**_SERVER_ENV, job_env.EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS: "0"}, accepted
    )
    try:
        result = await _evaluate(node, similarity_intent(3), context_text(list(_OUTPUTS)))
        assert parse_similarity_result(result).members == ("member_1", "member_2", "member_3")
    finally:
        await aclose()
        await client.aclose()


@pytest.mark.asyncio
async def test_a_loopback_http_url_with_a_key_is_accepted() -> None:
    server = StubEmbeddingServer()
    env = {
        job_env.EMBEDDINGS_BASE_URL: "http://127.0.0.1:8080",
        job_env.EMBEDDINGS_API_KEY: TEST_KEY,
    }
    node, client, aclose = await _world(env, server)
    try:
        result = await _evaluate(node, similarity_intent(3), context_text(list(_OUTPUTS)))
        assert parse_similarity_result(result).members == ("member_1", "member_2", "member_3")
        assert len(server.requests) == 1
    finally:
        await aclose()
        await client.aclose()


# --- SC-24: the world call ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sc24_the_world_call_is_deterministic_and_feeds_the_combine_core() -> None:
    server = StubEmbeddingServer()
    node, client, aclose = await _world(_SERVER_ENV, server)
    try:
        intent = similarity_intent(3)
        context = context_text(list(_OUTPUTS))
        first = await _evaluate(node, intent, context)
        second = await _evaluate(node, intent, context)
        assert first == second
        parsed = parse_similarity_result(first)
        assert len(parsed.members) == 3
        assert parsed.dimensions == 8
        assert len(server.requests) == 2
        for request in server.requests:
            assert request.headers["authorization"] == f"Bearer {TEST_KEY}"
        outcome = run(
            spec_text(similarity_spec()),
            similarity_context(list(_OUTPUTS), first),
            registry=BUILTIN_OPERATORS,
        )
        assert outcome.output
    finally:
        await aclose()
        await client.aclose()


# --- SC-29: the key in no log line, result or error --------------------------------------------


@pytest.mark.asyncio
async def test_sc29_the_key_is_in_no_log_line_result_or_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    server = StubEmbeddingServer()
    node, client, aclose = await _world(_SERVER_ENV, server)
    try:
        with caplog.at_level(logging.DEBUG):
            result = await _evaluate(node, similarity_intent(3), context_text(list(_OUTPUTS)))
        assert TEST_KEY not in caplog.text
        assert TEST_KEY not in result
    finally:
        await aclose()
        await client.aclose()

    refusing = StubEmbeddingServer(httpx.Response(401, json={"error": "no access"}))
    node, client, aclose = await _world(_SERVER_ENV, refusing)
    try:
        with caplog.at_level(logging.DEBUG):
            error = await _refused(node)
        assert error.code == "embedding_refused"
        assert TEST_KEY not in str(error)
        assert TEST_KEY not in caplog.text
    finally:
        await aclose()
        await client.aclose()
