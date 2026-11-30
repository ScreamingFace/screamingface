"""A fake gateway with a Case file store that can lose files, for the OME-1970 PR 8 tests.

FEATURE (OME-1970 PR 8): stands in for aigateway's upload route (`routes/blobs.py`) and its chat
route (`routes/chat.py` with `core/blob_refs.py`). Like the real gateway, an upload puts the file
in a store held in memory, and a chat call naming a file the store does not hold is answered
503 ``blob_unknown`` before any model call; a test empties the store to play an eviction or a
restart. Not a test module itself, so the append-only gate sees only new files.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
from collections.abc import Awaitable, Callable

import httpx

from screamingface_engine.benchmarks.contract import CANDIDATE_INPUT_V2_SCHEMA
from screamingface_engine.world.config import ModelSpec, routes_for
from screamingface_engine.world.connector import AigatewayConfig, _ModelEndpoint
from url4.peer.server import Request

MODEL = "anthropic/claude-haiku-4-5"
TOKEN_HEADER = "x-aigw-run-token"
PNG_BYTES: bytes = b"\x89PNG\r\n\x1a\n" + b"a bar chart, tallest bar 42"
PNG_URI: str = "data:image/png;base64," + base64.b64encode(PNG_BYTES).decode("ascii")
PNG_SHA256: str = hashlib.sha256(PNG_BYTES).hexdigest()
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
                        {"type": "image_url", "image_url": {"url": PNG_URI}},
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


class LosingGateway:
    """aigateway's upload and chat routes over a file store a test can empty.

    ``upload_steps``: the answers to successive uploads (``None`` stores the file, as a 201);
    after the list runs out every upload stores. ``lose_before``: a predicate on the chat call's
    1-based number; when it holds, the store is emptied before that call is checked.
    """

    def __init__(
        self,
        *,
        upload_steps: list[UploadStep] | None = None,
        lose_before: Callable[[int], bool] = lambda _n: False,
    ) -> None:
        self.upload_steps: list[UploadStep] = list(upload_steps or [])
        self.lose_before: Callable[[int], bool] = lose_before
        self.held: set[str] = set()
        self.uploads: list[httpx.Request] = []
        self.calls: list[httpx.Request] = []
        self.gate: Callable[[], Awaitable[None]] | None = None
        self._chats_seen: int = 0

    def _upload(self, request: httpx.Request) -> httpx.Response:
        """The upload route: the next scripted answer, else store the file and answer 201."""
        self.uploads.append(request)
        step: UploadStep = self.upload_steps.pop(0) if self.upload_steps else None
        if isinstance(step, BaseException):
            raise step
        if step is not None:
            return step
        digest: str = request.url.path.rsplit("/", 1)[1]
        assert hashlib.sha256(request.content).hexdigest() == digest
        self.held.add(digest)
        return httpx.Response(
            201,
            json={
                "ref": f"blob:sha256/{digest}",
                "media_type": "image/png",
                "size_bytes": len(request.content),
            },
        )

    def _chat(self, request: httpx.Request) -> httpx.Response:
        """The chat route: ``blob_unknown`` for a file not held, else the model's answer."""
        self.calls.append(request)
        if self.lose_before(len(self.calls)):
            self.held.clear()
        named: set[str] = set(_REFERENCE.findall(request.content.decode()))
        if named - self.held:
            return gateway_error(503, "blob_unknown")
        return httpx.Response(
            200,
            headers={"X-AIGW-Capture": "stored"},
            json={
                "choices": [{"message": {"content": "42"}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 1, "total_tokens": 12},
            },
        )

    def client(self) -> httpx.AsyncClient:
        """An httpx client whose every request reaches this fake (after ``gate``, when set)."""

        async def handle(request: httpx.Request) -> httpx.Response:
            if request.url.path.startswith("/v1/blobs/sha256/"):
                return self._upload(request)
            assert request.url.path == "/v1/chat/completions"
            if self.gate is not None:
                await self.gate()
            return self._chat(request)

        return httpx.AsyncClient(
            transport=httpx.MockTransport(handle), base_url="http://aigateway.test"
        )

    def hold_first_calls(self, count: int) -> None:
        """Park the first ``count`` chat calls until all arrive, so they overlap for certain."""
        barrier = asyncio.Barrier(count)

        async def gate() -> None:
            self._chats_seen += 1
            if self._chats_seen <= count:
                await barrier.wait()

        self.gate = gate


def endpoint(client: httpx.AsyncClient) -> _ModelEndpoint:
    """The handler of the one declared route, over ``client``, with ``blob_refs`` on."""
    cfg = AigatewayConfig(
        models=(ModelSpec(id=MODEL, web_search=False),), default_model=MODEL, blob_refs=True
    )
    return _ModelEndpoint(
        http_client=client,
        cfg=cfg,
        routes=routes_for(cfg.models),
        tavily_http=None,
        tavily_api_key=None,
    )


async def call(handler: _ModelEndpoint, context: str | None = None) -> str:
    """One model call on the declared route, its context a picture Case by default."""
    return await handler(
        Request(path=f"/{MODEL}", context=context or picture_case(), intent="", params={})
    )
