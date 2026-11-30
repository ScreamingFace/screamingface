"""The upload's memory and time bounds: the in-flight byte gate, read deadlines, disconnects.

FEATURE: Case files by blob reference (OME-1970, PR 4; review of #2067).
STORY: as the gateway operator, any number of Engines uploading their largest PDFs at once, a
stalled sender or one that disconnects cannot push the pod past its memory or fill its logs.
INVARIANT: uploads in flight never hold more than `AIGW_BLOB_UPLOAD_INFLIGHT_MAX_BYTES`; every
reservation comes back on every exit; a full budget is a retryable 503, a stalled body a 408,
and a disconnect one INFO line with no traceback.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import tracemalloc
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, Request
from starlette.types import Message

from aigateway.core.auth.middleware import current_account
from aigateway.core.blob_limits import MAX_BLOB_UPLOAD_BYTES, upload_reservation_bytes
from aigateway.core.media_store import BlobScope, MediaStore, StoredMedia
from aigateway.core.upload_gate import UploadByteGate
from aigateway.routes import blobs

CALLER_A = "11111111-1111-1111-1111-111111111111"
# Stand-in for the random per-run token the Engine mints (`secrets.token_urlsafe(32)`, 43 chars).
TOKEN_RUN_1 = "run1-" + "A" * 38
PDF = b"%PDF-1.7\n" + b"the Case's PDF body " * 50
PNG = b"\x89PNG\r\n\x1a\n" + b"pixels" * 50
# The default in-flight budget (`AIGW_BLOB_UPLOAD_INFLIGHT_MAX_BYTES`).
INFLIGHT_BUDGET = 60_000_000


def _path(digest: str) -> str:
    return f"/v1/blobs/sha256/{digest}"


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


@pytest.fixture
def store() -> MediaStore:
    return MediaStore(max_bytes=100_000_000, scope_ttl_seconds=600)


def test_a_full_in_flight_budget_answers_a_retryable_503_and_reads_nothing(
    store: MediaStore,
) -> None:
    async def scenario() -> tuple[httpx.Response, int, int]:
        gate = UploadByteGate(max_bytes=INFLIGHT_BUDGET, wait_seconds=0.05)
        app = _app_with(store, gate)
        async with _async_client(app) as client:
            # Another upload holds all but a few bytes of the budget.
            async with gate.reserve(INFLIGHT_BUDGET - 10):
                resp = await client.put(
                    _path(_digest(PNG)), content=PNG, headers={blobs.RUN_TOKEN_HEADER: TOKEN_RUN_1}
                )
                held_during: int = gate.held_bytes
        return resp, held_during, gate.held_bytes

    resp, held_during, held_after = asyncio.run(scenario())

    assert resp.status_code == 503, resp.text
    assert resp.json()["detail"]["code"] == "blob_upload_busy"
    assert resp.headers["retry-after"] == "1"
    assert resp.headers["connection"] == "close"
    assert held_during == INFLIGHT_BUDGET - 10
    assert held_after == 0
    assert store.held_bytes == 0


def test_a_stalled_body_is_refused_and_its_reservation_comes_back(
    store: MediaStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The stand-in: a 50 ms idle deadline instead of the route's 10 s, so the test is quick.
    monkeypatch.setattr(blobs, "UPLOAD_IDLE_TIMEOUT_SECONDS", 0.05)
    gate = UploadByteGate(max_bytes=INFLIGHT_BUDGET, wait_seconds=1)
    declared: int = 1_000_000

    async def stalls() -> AsyncIterator[bytes]:
        yield PDF
        await asyncio.sleep(3600)
        yield b"never sent"

    async def scenario() -> httpx.Response:
        async with _async_client(_app_with(store, gate)) as client:
            return await client.put(
                _path("0" * 64),
                content=stalls(),
                headers={blobs.RUN_TOKEN_HEADER: TOKEN_RUN_1, "Content-Length": str(declared)},
            )

    resp = asyncio.run(asyncio.wait_for(scenario(), timeout=5))

    assert resp.status_code == 408, resp.text
    assert resp.json()["detail"]["code"] == "blob_upload_timeout"
    assert resp.headers["connection"] == "close"
    assert gate.held_bytes == 0
    assert store.held_bytes == 0


def test_a_client_that_disconnects_mid_upload_is_one_info_line_and_no_traceback(
    store: MediaStore, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="aigateway")
    gate = UploadByteGate(max_bytes=INFLIGHT_BUDGET, wait_seconds=1)
    app = _app_with(store, gate)
    digest: str = _digest(PDF + b"more")
    messages: list[Message] = [
        {"type": "http.request", "body": PDF, "more_body": True},
        {"type": "http.disconnect"},
    ]
    sent: list[Message] = []
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "PUT",
        "scheme": "http",
        "path": _path(digest),
        "raw_path": _path(digest).encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"t"),
            (b"content-length", b"100000"),
            (blobs.RUN_TOKEN_HEADER.lower().encode(), TOKEN_RUN_1.encode()),
        ],
        "client": ("127.0.0.1", 1),
        "server": ("127.0.0.1", 80),
    }

    async def receive() -> Message:
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))

    gateway_records: list[logging.LogRecord] = [
        r for r in caplog.records if r.name.startswith("aigateway")
    ]
    assert [r.levelno for r in gateway_records] == [logging.INFO]
    assert gateway_records[0].exc_info is None
    assert "disconnect" in gateway_records[0].getMessage()
    assert digest[:12] in gateway_records[0].getMessage()
    assert digest not in gateway_records[0].getMessage()
    assert gate.held_bytes == 0
    assert store.held_bytes == 0


class _DiscardingStore:
    """A store stand-in that keeps nothing, so a memory peak measures only uploads in flight."""

    max_bytes: int = 0
    held_bytes: int = 0

    def put(self, scope: BlobScope, digest: str, media: StoredMedia) -> None:
        """Accept the file and drop it."""


def test_concurrent_largest_uploads_stay_within_the_in_flight_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY: the review measured four largest uploads at once peaking at 160 MB in a 512 Mi pod.
    # With the gate, only one largest upload (40,565,536 reserved) is read at a time, while
    # small ones pass beside it; every upload still succeeds.
    largest_count: int = 4
    small_count: int = 6
    largest: list[bytes] = [
        b"%PDF-" + bytes([65 + i]) * (MAX_BLOB_UPLOAD_BYTES - 5) for i in range(largest_count)
    ]
    small: list[bytes] = [PNG + bytes([i]) * 10_000 for i in range(small_count)]
    gate = UploadByteGate(max_bytes=INFLIGHT_BUDGET, wait_seconds=60)
    app = _app_with(_DiscardingStore(), gate)  # type: ignore[arg-type]

    async def pieces(payload: bytes) -> AsyncIterator[bytes]:
        view = memoryview(payload)
        for start in range(0, len(payload), 65_536):
            yield bytes(view[start : start + 65_536])
            await asyncio.sleep(0)

    async def upload(client: httpx.AsyncClient, payload: bytes) -> int:
        resp = await client.put(
            _path(_digest(payload)),
            content=pieces(payload),
            headers={blobs.RUN_TOKEN_HEADER: TOKEN_RUN_1, "Content-Length": str(len(payload))},
        )
        return resp.status_code

    async def scenario() -> list[int]:
        async with _async_client(app) as client:
            return list(await asyncio.gather(*(upload(client, p) for p in [*largest, *small])))

    tracemalloc.start()
    try:
        baseline: int = tracemalloc.get_traced_memory()[0]
        statuses: list[int] = asyncio.run(scenario())
        peak: int = tracemalloc.get_traced_memory()[1] - baseline
    finally:
        tracemalloc.stop()

    assert statuses == [201] * (largest_count + small_count)
    assert peak < INFLIGHT_BUDGET, f"uploads in flight peaked at {peak:,} bytes"
    # A sanity floor: one largest upload's real peak was measured, so the test saw one.
    assert peak > upload_reservation_bytes(MAX_BLOB_UPLOAD_BYTES) * 0.9
    assert gate.held_bytes == 0


def _app_with(store: Any, gate: UploadByteGate) -> FastAPI:
    """The stand-in app of the `app` fixture, for tests that build their own store or gate."""
    app = FastAPI()
    app.state.media_store = store
    app.state.blob_upload_gate = gate
    app.include_router(blobs.router)

    def _caller(request: Request) -> Any:
        return SimpleNamespace(id=request.headers.get("X-Test-Caller", CALLER_A))

    app.dependency_overrides[current_account] = _caller
    return app


def _async_client(app: FastAPI) -> httpx.AsyncClient:
    """A client that streams the request body to the app as it is produced, on one event loop."""
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
