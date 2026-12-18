"""Test-only embedding server doubles and route builders (OME-2183 units 3 and 4).

Role: a scripted OpenAI-compatible embedding server behind ``httpx.MockTransport`` (no network), a
sleep that records its delays, a fake of the ``EmbeddingClient`` port, and the shared builders of
the route tests (the endpoint, one route call, a usage sink, the aigateway doubles). The reply
shape follows the live call facts L1 to L3 of the plan (section 12).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

import httpx
import pytest
from combine_similarity_support import SIMILARITY_MODEL, similarity_intent
from combine_support import context_text

from screamingface_engine.combine.builtins import BUILTIN_OPERATORS
from screamingface_engine.operation_calls import OperationCall, capture_operation_calls
from screamingface_engine.request_scope import RequestScope, request_scope
from screamingface_engine.world import gateway_transport
from screamingface_engine.world.embedding_client import EmbeddingClient, EmbeddingReply
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.similarity import SimilarityEndpoint

TEST_KEY = "test-key-not-real"  # noqa: S105 - a made-up value
BASE_URL = "https://embeddings.test"
MODEL = SIMILARITY_MODEL
OUTPUTS = ("Paris", "It is Paris", "Lyon")
BINDING = {"binding": "similarity_1"}


def stub_vector(text: str, dims: int = 8) -> list[float]:
    """A deterministic vector of a text; item 0 gets 0.01 more so that the norm is never 0."""
    digest = hashlib.sha256(text.encode()).digest()
    vector = [(byte - 127.5) / 127.5 for byte in digest[:dims]]
    vector[0] += 0.01
    return vector


def embedding_reply(
    vectors: Sequence[Sequence[float]],
    *,
    prompt_tokens: int | None = 5,
    cost: float | None = 7.5e-07,
    model: str = "gemini-embedding-001",
) -> dict[str, Any]:
    """A reply body in the shape of the live call (L1): extra keys that the parser must ignore."""
    reply: dict[str, Any] = {
        "object": "list",
        "data": [
            {"object": "embedding", "index": index, "embedding": list(vector)}
            for index, vector in enumerate(vectors)
        ],
        "model": model,
        "provider": "Google",
        "id": "gen-emb-test",
    }
    if prompt_tokens is None and cost is None:
        return reply
    usage: dict[str, Any] = {}
    if prompt_tokens is not None:
        usage["prompt_tokens"] = prompt_tokens
        usage["total_tokens"] = prompt_tokens
    if cost is not None:
        usage["cost"] = cost
    usage["is_byok"] = False
    usage["cost_details"] = {"upstream_inference_cost": None}
    reply["usage"] = usage
    return reply


class StubEmbeddingServer:
    """Scripted replies in order; the last one repeats.

    With no steps, each reply embeds the request input, with a token count and no cost.
    """

    def __init__(self, *steps: httpx.Response | BaseException) -> None:
        self._steps = steps
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if not self._steps:
            texts = json.loads(request.content)["input"]
            body = embedding_reply(
                [stub_vector(text) for text in texts], prompt_tokens=len(texts), cost=None
            )
            return httpx.Response(200, json=body)
        step = self._steps[min(len(self.requests), len(self._steps)) - 1]
        if isinstance(step, BaseException):
            raise step
        # WHY a copy: a scripted reply can repeat, and each request gets its own response.
        return httpx.Response(step.status_code, headers=step.headers, content=step.content)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def bodies(self) -> list[Any]:
        return [json.loads(request.content) for request in self.requests]


class RecordingSleep:
    """An injected sleep that records each delay and does not wait."""

    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)


class ScriptedEmbeddingClient:
    """A fake of the EmbeddingClient port: records each call, then raises or returns its script."""

    def __init__(self, reply: EmbeddingReply | BaseException | None = None) -> None:
        self._reply = reply
        self.calls: list[tuple[str, tuple[str, ...], float | None]] = []

    async def embed(
        self, model: str, texts: Sequence[str], *, deadline: float | None
    ) -> EmbeddingReply:
        self.calls.append((model, tuple(texts), deadline))
        if isinstance(self._reply, BaseException):
            raise self._reply
        if self._reply is not None:
            return self._reply
        return EmbeddingReply(
            vectors=tuple(tuple(stub_vector(text)) for text in texts),
            prompt_tokens=len(texts),
            cost=None,
            attempts=1,
            latency_ms=3,
        )


def capture_usage(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Every usage record the route reports to the run total, as the keyword arguments it passed."""
    records: list[dict[str, Any]] = []

    def sink(**fields: Any) -> None:
        records.append(fields)

    monkeypatch.setattr(gateway_transport, "current_usage_sink", lambda: sink)
    return records


def refusing_gateway() -> httpx.AsyncClient:
    """The aigateway client of the world: the similarity call of unit 3 never uses it."""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"the similarity route called the aigateway at {request.url.path}")

    return httpx.AsyncClient(transport=httpx.MockTransport(refuse))


def failing_gateway() -> httpx.AsyncClient:
    """A gateway client whose every call answers 500: a test that reaches it has failed."""
    return httpx.AsyncClient(
        base_url="http://aigateway.test",
        transport=httpx.MockTransport(lambda request: httpx.Response(500)),
    )


def similarity_endpoint(
    client: EmbeddingClient | None,
    price: Decimal | None = None,
    *,
    gateway_client: httpx.AsyncClient | None = None,
) -> SimilarityEndpoint:
    """A route over a fake client, with this price; the aigateway refuses each request."""
    return SimilarityEndpoint(
        client=client,
        price_usd_per_million_tokens=price,
        gateway_client=refusing_gateway() if gateway_client is None else gateway_client,
        registry=BUILTIN_OPERATORS,
    )


async def call_route(
    endpoint: SimilarityEndpoint,
    outputs: Sequence[str],
    *,
    intent: str | None = None,
    params: Mapping[str, str] = BINDING,
    scope: RequestScope | None = None,
) -> tuple[str, list[OperationCall]]:
    """One route call in a run scope; the result text and the operation calls it recorded."""
    spec_intent = similarity_intent(len(outputs)) if intent is None else intent
    with (
        request_scope(RequestScope(origin="run") if scope is None else scope),
        capture_operation_calls() as calls,
    ):
        result = await endpoint(context_text(list(outputs)), spec_intent, params)
    return result, list(calls)


async def failed_call(
    endpoint: SimilarityEndpoint,
    outputs: Sequence[str],
    *,
    intent: str | None = None,
    params: Mapping[str, str] = BINDING,
) -> tuple[RunnerRequestError, list[OperationCall]]:
    """The error of one route call that fails, and the operation calls it recorded."""
    spec_intent = similarity_intent(len(outputs)) if intent is None else intent
    with (
        request_scope(RequestScope(origin="run")),
        capture_operation_calls() as calls,
        pytest.raises(RunnerRequestError) as caught,
    ):
        await endpoint(context_text(list(outputs)), spec_intent, params)
    return caught.value, list(calls)
