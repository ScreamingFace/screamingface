"""One fake aigateway and the shared helpers for the OME-1970 Case-file tests.

FEATURE (OME-1970 PR 7): ``FakeGateway`` stands in for aigateway's upload route
(`routes/blobs.py`) and its chat route (`routes/chat.py`), recording every request. It answers
like them: an upload whose bytes hash to the digest in its path is stored (201, naming the type
the route read); bytes that do not are refused 422 ``blob_digest_mismatch``; a gateway built
before the route answers 404; a refusal carries the gateway's own code.

FEATURE (OME-1970 PR 8): ``LosingGateway`` adds the gateway's file store (`core/blob_refs.py`).
Like the real gateway, an upload puts the file in a store held in memory, and a chat call naming
a file the store does not hold is answered 503 ``blob_unknown`` before any model call; a test
empties the store to play an eviction or a restart, and can script the upload route's answers.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from screamingface_engine.benchmarks.case_selection import cases_handler
from screamingface_engine.benchmarks.contract import CANDIDATE_INPUT_V2_SCHEMA
from screamingface_engine.world.config import ModelSpec, routes_for
from screamingface_engine.world.connector import (
    AigatewayConfig,
    _ModelEndpoint,
    build_aigateway_world,
)
from url4.peer.server import Request

MODEL = "anthropic/claude-haiku-4-5"
TOKEN_HEADER = "x-aigw-run-token"
PNG_BYTES: bytes = b"\x89PNG\r\n\x1a\n" + b"a bar chart, tallest bar 42"
PNG_URI: str = "data:image/png;base64," + base64.b64encode(PNG_BYTES).decode("ascii")
PNG_SHA256: str = hashlib.sha256(PNG_BYTES).hexdigest()
PICTURE_PART: dict[str, Any] = {"type": "image_url", "image_url": {"url": PNG_URI}}
UPLOAD_PATH_PREFIX = "/v1/blobs/sha256/"
CHAT_PATH = "/v1/chat/completions"
_REFERENCE = re.compile(r"blob:sha256/([0-9a-f]{64})")

UploadStep = httpx.Response | BaseException | None
"""One scripted upload answer: a response, a raised transport error, or ``None`` to store."""


def picture_case() -> str:
    """One v2 Case, compact like the importer writes it: a question and one PNG."""
    return json.dumps(
        {
            "schema": CANDIDATE_INPUT_V2_SCHEMA,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "What is the height of the tallest bar?"},
                        PICTURE_PART,
                    ],
                }
            ],
        },
        separators=(",", ":"),
    )


def gateway_error(status: int, code: str, headers: dict[str, str] | None = None) -> httpx.Response:
    """A gateway refusal in its own shape: ``{"detail": {"code", "message"}}``."""
    return httpx.Response(
        status, headers=headers or {}, json={"detail": {"code": code, "message": "refused"}}
    )


class FakeGateway:
    """aigateway's upload and chat routes, recording every request before answering it.

    ``upload_status``: 201 stores the file as the real route does, naming ``stored_as`` as its
    ``media_type`` (``None`` leaves it out); 404 is a gateway built before the route; any other
    status answers with that status and ``upload_code``.
    """

    def __init__(
        self,
        *,
        upload_status: int = 201,
        upload_code: str = "",
        stored_as: str | None = "image/png",
    ) -> None:
        self.upload_status: int = upload_status
        self.upload_code: str = upload_code
        self.stored_as: str | None = stored_as
        self.uploads: list[httpx.Request] = []
        self.calls: list[httpx.Request] = []

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        """Send one request to the route its path names."""
        if request.url.path.startswith(UPLOAD_PATH_PREFIX):
            return self._upload(request)
        assert request.url.path == CHAT_PATH
        return self._chat(request)

    def _upload(self, request: httpx.Request) -> httpx.Response:
        """Record one upload, then answer it."""
        self.uploads.append(request)
        return self._upload_answer(request)

    def _upload_answer(self, request: httpx.Request) -> httpx.Response:
        """The upload route's answer: store as the real one does, or the configured refusal."""
        if self.upload_status != 201:
            return self._refusal()
        digest: str = request.url.path.rsplit("/", 1)[1]
        # WHY: the real route recomputes the SHA-256 and refuses a mismatch, so an Engine that
        # labelled a file with the wrong digest fails here as it would against the gateway.
        if hashlib.sha256(request.content).hexdigest() != digest:
            return gateway_error(422, "blob_digest_mismatch")
        stored: dict[str, Any] = {
            "ref": f"blob:sha256/{digest}",
            "size_bytes": len(request.content),
        }
        if self.stored_as is not None:
            stored["media_type"] = self.stored_as
        return httpx.Response(201, json=stored)

    def _refusal(self) -> httpx.Response:
        """The configured refusal: 404 is a gateway built before the route, else the code."""
        if self.upload_status == 404:
            return httpx.Response(404, json={"detail": "Not Found"})
        return gateway_error(self.upload_status, self.upload_code)

    def _chat(self, request: httpx.Request) -> httpx.Response:
        """Record one chat call, then answer it."""
        self.calls.append(request)
        return self._chat_answer(request)

    def _chat_answer(self, request: httpx.Request) -> httpx.Response:
        """The chat route's answer: the model says 42."""
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "42"}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 1, "total_tokens": 12},
            },
        )

    def client(self) -> httpx.AsyncClient:
        """An httpx client whose every request reaches this fake."""
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self._handle), base_url="http://aigateway.test"
        )


def gateway_config(blob_refs: bool | None = None) -> AigatewayConfig:
    """One declared model; ``blob_refs`` set when given, else left at today's default."""
    models: tuple[ModelSpec, ...] = (ModelSpec(id=MODEL, web_search=False),)
    if blob_refs is None:
        return AigatewayConfig(models=models, default_model=MODEL)
    return AigatewayConfig(models=models, default_model=MODEL, blob_refs=blob_refs)


def endpoint(client: httpx.AsyncClient, *, blob_refs: bool | None = None) -> _ModelEndpoint:
    """The handler every declared route runs, over ``client``."""
    cfg: AigatewayConfig = gateway_config(blob_refs)
    return _ModelEndpoint(
        http_client=client,
        cfg=cfg,
        routes=routes_for(cfg.models),
        tavily_http=None,
        tavily_api_key=None,
    )


async def call_model(handler: _ModelEndpoint, context: str | None = None, intent: str = "") -> str:
    """One model call on the declared route, its context a picture Case by default."""
    return await handler(
        Request(path=f"/{MODEL}", context=context or picture_case(), intent=intent, params={})
    )


def case_rows(*sizes: int) -> str:
    """Case rows whose inputs are ``sizes`` bytes long (plain prompts, ids from 1)."""
    return json.dumps([{"id": n, "input": "x" * size} for n, size in enumerate(sizes, start=1)])


async def serve_cases(
    cfg: AigatewayConfig, rows: str, intent: str, gateway: FakeGateway | None = None
) -> str:
    """Serve the Cases route of a world built from ``cfg``, as a run's Cases step does."""
    async with (gateway or FakeGateway()).client() as client:
        world = await build_aigateway_world(cfg, client=client)
        served: object = cases_handler(lambda: rows, node=world.node)(
            Request(path="/benchmarks/demo/cases", context="", intent=intent, params={})
        )
        assert asyncio.iscoroutine(served)
        return await served


class LosingGateway(FakeGateway):
    """``FakeGateway`` over a file store a test can empty, with scripted upload answers.

    ``upload_steps``: the answers to successive uploads (``None`` stores the file, as a 201);
    after the list runs out every upload stores. ``lose_before``: a predicate on the chat call's
    1-based number; when it holds, the store loses ``lost`` (every file when ``None``) before that
    call is checked.
    """

    def __init__(
        self,
        *,
        upload_steps: list[UploadStep] | None = None,
        lose_before: Callable[[int], bool] = lambda _n: False,
        lost: frozenset[str] | None = None,
    ) -> None:
        super().__init__()
        self.upload_steps: list[UploadStep] = list(upload_steps or [])
        self.lose_before: Callable[[int], bool] = lose_before
        self.lost: frozenset[str] | None = lost
        self.held: set[str] = set()
        self.gate: Callable[[], Awaitable[None]] | None = None
        self._chats_seen: int = 0

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        """Park a chat call at ``gate`` when one is set, then route it as the fake does."""
        if self.gate is not None and request.url.path == CHAT_PATH:
            await self.gate()
        return await super()._handle(request)

    def _upload_answer(self, request: httpx.Request) -> httpx.Response:
        """The next scripted answer, else store as the fake does and hold the file."""
        step: UploadStep = self.upload_steps.pop(0) if self.upload_steps else None
        if isinstance(step, BaseException):
            raise step
        if step is not None:
            return step
        stored: httpx.Response = super()._upload_answer(request)
        if stored.status_code == 201:
            self.held.add(request.url.path.rsplit("/", 1)[1])
        return stored

    def _chat_answer(self, request: httpx.Request) -> httpx.Response:
        """``blob_unknown`` for a file not held, else the model's answer, stored by capture."""
        if self.lose_before(len(self.calls)):
            if self.lost is None:
                self.held.clear()
            else:
                self.held -= self.lost
        named: set[str] = set(_REFERENCE.findall(request.content.decode()))
        if named - self.held:
            return gateway_error(503, "blob_unknown")
        answer: httpx.Response = super()._chat_answer(request)
        answer.headers["X-AIGW-Capture"] = "stored"
        return answer

    def hold_first_calls(self, count: int) -> None:
        """Park the first ``count`` chat calls until all arrive, so they overlap for certain."""
        barrier = asyncio.Barrier(count)

        async def gate() -> None:
            self._chats_seen += 1
            if self._chats_seen <= count:
                await barrier.wait()

        self.gate = gate
