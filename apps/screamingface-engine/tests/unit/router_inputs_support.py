"""What the ``PUT /v1/router-inputs`` tests share: an App, a counting body and the checks (C14).

WHY an App from `create_app` with the store put on its state: the route, its dependencies and the
Problem handler are the production ones, and no node of this release opens a store itself.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterator

import httpx
from fastapi import FastAPI
from httpx import ASGITransport
from starlette.types import Message

from screamingface_engine.app import create_app
from screamingface_engine.config import Settings

ALICE = "alice@example.com"
QUESTION = b"Which branch answers this?"
HEX = hashlib.sha256(QUESTION).hexdigest()
TEXT = "text/plain; charset=utf-8"
JSON = "application/json"
PRIVATE = {"cache-control": "private, no-store", "vary": "X-User-Email"}


class Upload:
    """A request body that counts the chunks the App pulls; each later chunk waits ``pause``."""

    def __init__(self, *chunks: bytes, pause: float = 0.0) -> None:
        self.chunks = chunks
        self.pause = pause
        self.pulled = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for index, chunk in enumerate(self.chunks):
            if index:
                await asyncio.sleep(self.pause)
            self.pulled += 1
            yield chunk


def engine(store: object | None = None) -> FastAPI:
    app = create_app(Settings())
    app.state.prepared_inputs = store
    return app


def path(kind: str = "question", hexdigest: str = HEX) -> str:
    return f"/v1/router-inputs/{kind}/sha256/{hexdigest}"


def head(media: str | None = TEXT, **extra: str) -> dict[str, str]:
    headers = {"X-User-Email": ALICE, **extra}
    if media is not None:
        headers["Content-Type"] = media
    return headers


async def put(
    app: FastAPI,
    target: str,
    headers: dict[str, str] | list[tuple[str, str]],
    body: bytes | Upload = QUESTION,
) -> httpx.Response:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://e") as client:
        return await client.put(target, content=body, headers=headers)


def is_private(response: httpx.Response) -> bool:
    return all(response.headers.get(name) == value for name, value in PRIVATE.items())


def assert_closing_503(response: httpx.Response) -> None:
    """A stalled body's code-less 503 that closes the connection, with no Retry-After."""
    assert response.status_code == 503 and "code" not in response.json()
    assert response.headers["connection"] == "close" and is_private(response)
    assert "retry-after" not in response.headers


async def leave_mid_body(app: FastAPI) -> tuple[list[Message], list[Message]]:
    """Drive one PUT whose client leaves after 5 of its 26 declared bytes; ``(sent, unread)``.

    WHY raw ASGI: an HTTP client cannot leave mid-body without also closing its own end, and the
    App must see ``http.disconnect`` while it still reads.
    """
    inbox: list[Message] = [
        {"type": "http.request", "body": QUESTION[:5], "more_body": True},
        {"type": "http.disconnect"},
    ]
    sent: list[Message] = []

    async def receive() -> Message:
        return inbox.pop(0)

    async def send(message: Message) -> None:
        sent.append(message)

    headers = [(b"host", b"e"), (b"x-user-email", ALICE.encode()), (b"content-type", TEXT.encode())]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "PUT",
        "scheme": "http",
        "path": path(),
        "raw_path": path().encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [*headers, (b"content-length", str(len(QUESTION)).encode())],
        "client": ("127.0.0.1", 1),
        "server": ("e", 80),
    }
    await asyncio.wait_for(app(scope, receive, send), 10)
    return sent, inbox


__all__ = [
    "ALICE",
    "HEX",
    "JSON",
    "QUESTION",
    "TEXT",
    "Upload",
    "assert_closing_503",
    "engine",
    "head",
    "is_private",
    "leave_mid_body",
    "path",
    "put",
]
