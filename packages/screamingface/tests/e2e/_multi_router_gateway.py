"""The fake Gateway of the multi-Router Fusion checks (not a test module).

It answers the Engine's own HTTP calls in this process: metadata for every known model, scripted
classifications, and a log of each inference. It opens no connection.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx
from _multi_router_benchmark import EXPECTED_ANSWER

CHAT = "/v1/chat/completions"
CLASSIFY = "/v1/classifications"
WRITER = "codex/gpt-5.6-sol"
MODELS: tuple[str, ...] = (
    "anthropic/claude-fable-5",
    "anthropic/claude-haiku-4-5",
    "anthropic/claude-opus-4-5",
    "anthropic/claude-opus-4-6",
    "anthropic/claude-opus-4-7",
    "anthropic/claude-opus-4-8",
    "anthropic/claude-opus-5",
    "anthropic/claude-sonnet-4-5",
    "anthropic/claude-sonnet-4-6",
    "anthropic/claude-sonnet-5",
    "gemini-cli/gemini-2.5-flash",
    "gemini-cli/gemini-2.5-pro",
)

# WHY bounded: a wait that can never end, because the Engine did not start the awaited call,
# must fail the test and not hang the suite.
WAIT_S = 20.0


def reply_of(model: str) -> str:
    """The distinct answer the fake Gateway gives for a member ``model``."""

    return f"reply from {model}"


@dataclass(frozen=True)
class GatewayCall:
    """One inference request the Engine sent."""

    path: str
    model: str
    body: Mapping[str, Any]


@dataclass
class FakeGateway:
    """Metadata for every known model, scripted classifications, and a log of each inference."""

    #: Classifier ID -> its scores, in the order the Gateway returns them.
    scores: dict[str, dict[str, float]]
    #: Classifier IDs left out of the list that ``GET /v1/classifiers`` returns.
    unlisted: frozenset[str] = frozenset()
    #: Chat models that refuse every call.
    refusing: frozenset[str] = frozenset()
    #: Chat model -> the chat model whose answer must be sent first.
    answer_after: dict[str, str] = field(default_factory=dict)
    started: list[GatewayCall] = field(default_factory=list)
    answered: list[str] = field(default_factory=list)

    def sent(self, path: str) -> list[str]:
        """The models asked at ``path``, in the order the requests arrived."""

        return [call.model for call in self.started if call.path == path]

    def bodies(self, model: str) -> list[Mapping[str, Any]]:
        return [call.body for call in self.started if call.model == model]

    async def respond(self, request: httpx.Request) -> httpx.Response:
        path, body = request.url.path, await request.aread()
        if request.method == "GET":
            return self._metadata(path, request.url.params.get("model", ""))
        if path not in (CHAT, CLASSIFY):
            raise AssertionError(f"unexpected Gateway request {request.method} {path}")
        payload = json.loads(body)
        model = payload["model"]
        self.started.append(GatewayCall(path, model, payload))
        if path == CLASSIFY:
            return httpx.Response(200, json=self._classification(model))
        return await self._chat(model)

    async def _chat(self, model: str) -> httpx.Response:
        await self._wait_for_turn(model)
        self.answered.append(model)
        if model in self.refusing:
            detail = {"code": "invalid_request", "message": "refused by the test"}
            return httpx.Response(400, json={"detail": detail})
        return httpx.Response(200, json=_completion(model))

    async def _wait_for_turn(self, model: str) -> None:
        first = self.answer_after.get(model)
        if first is None:
            return
        async with asyncio.timeout(WAIT_S):
            while first not in self.answered:
                await asyncio.sleep(0.002)

    def _metadata(self, path: str, model: str) -> httpx.Response:
        listed = [item for item in self.scores if item not in self.unlisted]
        ready = {"execution_access": "configured", "result_contract": "classification-scores-v1"}
        documents: dict[str, dict[str, object]] = {
            "/v1/models": _listing([_model_row(item) for item in (*MODELS, WRITER)]),
            "/v1/classifiers": _listing([_classifier_row(item) for item in listed]),
            "/v1/model-parameters": _parameters(model),
        }
        if model in self.scores:
            documents["/v1/classifiers/details"] = {**_classifier_row(model), **ready}
        if path not in documents:
            return httpx.Response(404, json={"detail": {"code": "not_found", "message": path}})
        return httpx.Response(200, json=documents[path])

    def _classification(self, model: str) -> dict[str, object]:
        return {
            "object": "classification",
            "model": model,
            "contract": "classification-scores-v1",
            "scores": [
                {"label": label, "score": score} for label, score in self.scores[model].items()
            ],
        }


def _listing(rows: list[dict[str, object]]) -> dict[str, object]:
    return {"object": "list", "data": rows}


def _model_row(model: str) -> dict[str, object]:
    return {
        "id": model,
        "object": "model",
        "owned_by": model.partition("/")[0],
        "supported_parameters": [],
        "supported_tools": [],
        "unsupported_parameter_behavior": "reject",
        "parameter_contract_url": f"/v1/model-parameters?model={model}",
    }


def _classifier_row(model: str) -> dict[str, object]:
    limits = {
        "contract": "classifier-limits-v1",
        "max_labels": 32,
        "max_label_bytes": 64,
        "max_text_chars": 4096,
    }
    return {"id": model, "input_contracts": ["text"], "limits": limits}


def _parameters(model: str) -> dict[str, object]:
    provider, _, upstream = model.partition("/")
    return {
        "schema_version": 1,
        "model": {"id": model, "gateway_provider": provider, "upstream_id": upstream},
        "contract_id": f"contract-{upstream}",
        "context": {
            "scope": "account",
            "auth_mode": "api_key",
            "revision": "r1",
            "execution_access": "configured",
        },
        "parameters": {},
        "tools": {},
        "transport": {},
        "freshness": {
            "observed_at": None,
            "expires_at": None,
            "stale": False,
            "degraded": False,
        },
    }


def _completion(model: str) -> dict[str, object]:
    text = EXPECTED_ANSWER if model == WRITER else reply_of(model)
    return {
        "id": "completion",
        "object": "chat.completion",
        "created": 1,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
    }
