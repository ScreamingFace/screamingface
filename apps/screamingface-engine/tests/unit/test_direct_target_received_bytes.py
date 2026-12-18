"""A direct mount counts the request target it RECEIVED, never the path it was registered at.

FEATURE: Router Recipe extension C16 with hosted BYOM Unit 3 §3.4 (OME-1306, OME-2196). A direct
mount (`/route-answer`, `/classify`) answers a `path?query` over 16,384 received bytes with a
pre-queue 414, exactly as the root `GET /?q=` does.

STORY: as an operator, I need the documented 16 KiB bound to hold for every spelling of a mount
path, so a percent-encoded path cannot carry a longer target than the limit names.

WHY these spellings: `/%72oute-answer` reaches the `/route-answer` route, because the server
decodes the path to match it, yet it travels two bytes longer. The received bytes are the
scope's `raw_path`; the registered path is only the decoded match.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from httpx import ASGITransport
from routing_support import (
    CALLER,
    CLASSIFICATIONS_PATH,
    Gateway,
    context,
    engine,
    query,
    write_world,
)
from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol
from uvicorn.server import ServerState

from screamingface_engine.rest.mounts import RUN_HEADER

pytestmark = [pytest.mark.asyncio, pytest.mark.no_default_scope]

L = 16_384
ROUTE = "/route-answer"
SPELLINGS = {"ordinary": ROUTE, "encoded": "/%72oute-answer"}


def _fitted(path: str, n: int) -> str:
    """The raw route-answer query that makes `path?query` exactly ``n`` received bytes."""
    filler = len(query(context(text="")))
    raw = query(context(text="a" * (n - len(path) - 1 - filler)))
    assert len(path) + 1 + len(raw) == n
    return raw


async def _get(app: Any, target: str, *, root_path: str = "", **headers: str) -> httpx.Response:
    transport = ASGITransport(app=app, root_path=root_path)
    async with httpx.AsyncClient(transport=transport, base_url="http://engine.test") as caller:
        return await caller.get(target, headers=headers)


def _refused(resp: httpx.Response, gateway: Gateway) -> None:
    """A pre-queue 414 that names no run, makes no Gateway call and echoes none of the target.

    INVARIANT: the answer carries no query bytes: they hold the caller's question.
    """
    assert (resp.status_code, resp.json()["error"]["code"]) == (414, "uri_too_long")
    assert RUN_HEADER not in resp.headers
    assert gateway.requests == []
    assert "a" * 32 not in resp.text


def _answered(resp: httpx.Response, gateway: Gateway) -> None:
    assert resp.status_code == 200, resp.text
    assert len(gateway.posts(CLASSIFICATIONS_PATH)) == 1


@pytest.mark.parametrize("n", [L - 1, L, L + 1], ids=["L-1", "L", "L+1"])
@pytest.mark.parametrize("spelling", list(SPELLINGS))
async def test_a_mount_counts_the_target_bytes_it_received(
    tmp_path: Path, spelling: str, n: int
) -> None:
    path = SPELLINGS[spelling]
    gateway = Gateway()
    async with engine(gateway, write_world(tmp_path)) as (app, _):
        resp = await _get(app, f"{path}?{_fitted(path, n)}", **CALLER)

    if n > L:
        _refused(resp, gateway)
    else:
        _answered(resp, gateway)


@pytest.mark.parametrize("path", ["/classify", "/%63lassify"], ids=["ordinary", "encoded"])
async def test_classify_counts_the_target_bytes_it_received(tmp_path: Path, path: str) -> None:
    """One byte over on the other text mount, in both spellings."""
    raw = "q=" + "a" * (L - len(path) - 2)
    assert len(path) + 1 + len(raw) == L + 1
    gateway = Gateway()
    async with engine(gateway, write_world(tmp_path)) as (app, _):
        resp = await _get(app, f"{path}?{raw}", **CALLER)

    _refused(resp, gateway)


@pytest.mark.parametrize("n", [L, L + 1], ids=["L", "L+1"])
async def test_the_root_path_prefix_is_not_part_of_the_received_target(
    tmp_path: Path, n: int
) -> None:
    """WHY: uvicorn prepends `root_path` to `raw_path`; the client never sent those bytes."""
    gateway = Gateway()
    async with engine(gateway, write_world(tmp_path)) as (app, _):
        resp = await _get(app, f"/engine{ROUTE}?{_fitted(ROUTE, n)}", root_path="/engine", **CALLER)

    if n > L:
        _refused(resp, gateway)
    else:
        _answered(resp, gateway)


def _without_raw_path(app: FastAPI) -> Any:
    async def call(scope: dict[str, Any], receive: Any, send: Any) -> None:
        await app({key: value for key, value in scope.items() if key != "raw_path"}, receive, send)

    return call


@pytest.mark.parametrize("n", [L, L + 1], ids=["L", "L+1"])
async def test_a_server_without_raw_path_counts_the_matched_route(tmp_path: Path, n: int) -> None:
    """WHY: `raw_path` is optional in ASGI; without it the matched route path is what arrived."""
    gateway = Gateway()
    async with engine(gateway, write_world(tmp_path)) as (app, _):
        resp = await _get(_without_raw_path(app), f"{ROUTE}?{_fitted(ROUTE, n)}", **CALLER)

    if n > L:
        _refused(resp, gateway)
    else:
        _answered(resp, gateway)


async def test_the_identity_check_precedes_the_size_of_an_encoded_target(tmp_path: Path) -> None:
    """INVARIANT (MC-D3): authentication answers first, before any count of the target."""
    path = SPELLINGS["encoded"]
    gateway = Gateway()
    async with engine(gateway, write_world(tmp_path)) as (app, _):
        resp = await _get(app, f"{path}?{_fitted(path, L + 1)}")

    assert (resp.status_code, resp.json()["error"]["code"]) == (403, "identity_access_denied")
    assert RUN_HEADER not in resp.headers
    assert gateway.requests == []


# --- the real parser: the encoded target through uvicorn's httptools protocol -------------------


class _Transport(asyncio.Transport):
    """A connection uvicorn's protocol writes to; nothing leaves the process."""

    def __init__(self) -> None:
        super().__init__()
        self.written = bytearray()
        self.closed = False

    def get_extra_info(self, name: str, default: Any = None) -> Any:
        return {"sockname": ("127.0.0.1", 8000), "peername": ("10.0.0.1", 5000)}.get(name, default)

    def write(self, data: bytes | bytearray | memoryview) -> None:
        self.written += data

    def close(self) -> None:
        self.closed = True

    def is_closing(self) -> bool:
        return self.closed

    def pause_reading(self) -> None:
        pass

    def resume_reading(self) -> None:
        pass


class _Finished:
    """The App behind a completion flag, so the connection closes only after it answered."""

    def __init__(self, app: FastAPI) -> None:
        self.app = app
        self.done = False

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await self.app(scope, receive, send)
        finally:
            self.done = True


async def _serve_raw(app: FastAPI, target: str) -> int:
    """One request through the pinned parser; the status code it answered."""
    finished = _Finished(app)
    config = uvicorn.Config(app=finished, http="httptools", log_config=None, lifespan="off")
    config.load()
    assert config.http_protocol_class is HttpToolsProtocol
    protocol = HttpToolsProtocol(config=config, server_state=ServerState(), app_state={})
    transport = _Transport()
    head = "".join(f"{name}: {value}\r\n" for name, value in CALLER.items())
    request = f"GET {target} HTTP/1.1\r\nHost: engine.test\r\n{head}\r\n".encode()
    try:
        protocol.connection_made(transport)
        protocol.data_received(request)
        for _ in range(1000):
            if finished.done and transport.written:
                break
            await asyncio.sleep(0.01)
    finally:
        protocol.connection_lost(None)
    return int(bytes(transport.written).split(b" ", 2)[1])


@pytest.mark.parametrize(("n", "status"), [(L, 200), (L + 1, 414)], ids=["L", "L+1"])
async def test_the_pinned_parser_hands_the_mount_the_encoded_target(
    tmp_path: Path, n: int, status: int
) -> None:
    path = SPELLINGS["encoded"]
    gateway = Gateway()
    async with engine(gateway, write_world(tmp_path)) as (app, _):
        answered = await _serve_raw(app, f"{path}?{_fitted(path, n)}")

    assert answered == status
    assert len(gateway.posts(CLASSIFICATIONS_PATH)) == (1 if status == 200 else 0)
