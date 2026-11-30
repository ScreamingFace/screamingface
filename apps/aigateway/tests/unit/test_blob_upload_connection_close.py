"""On the wire: every early refusal of an upload closes the socket, on real uvicorn (OME-1970).

FEATURE: Case files by blob reference (OME-1970, PR 4; review of #2067).
STORY: as the gateway operator, a client refused before its body ends (bad name or token, no
caller, no such route, no length, too large, wrong type, stalled, budget full) loses the socket;
it cannot keep the gateway reading the rest of a 210 MB body and then reuse the connection, as a
review saw after a 415.
INVARIANT: the upload path sits outside the app-wide body cap, so each refusal there carries
`Connection: close`, and uvicorn (httptools and h11) closes the transport after it without
draining the caller's remainder. A stored upload keeps HTTP/1.1 keep-alive.
"""

from __future__ import annotations

import hashlib
import socket
import threading
import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI, HTTPException, Request

from aigateway.core.auth.middleware import current_account
from aigateway.core.media_store import MediaStore
from aigateway.core.upload_gate import UploadByteGate
from aigateway.middleware.body_cap import BodyCapMiddleware
from aigateway.routes import blobs

# WHY far above the probe window: a close inside the window can then only come from the
# refusal's `Connection: close`, never from uvicorn's idle keep-alive timer.
_KEEP_ALIVE_S = 30
_CLOSE_WITHIN_S = 2.0
# Stand-in for the run token the Engine mints (43 URL-safe characters).
TOKEN = "wire-" + "W" * 38
PNG = b"\x89PNG\r\n\x1a\n" + b"pixels" * 50
DIGEST = "0" * 64
# The stand-in idle deadline: 200 ms instead of the route's 10 s, so the stalled case is quick.
_IDLE_S = 0.2


def _app() -> FastAPI:
    """The upload route behind the real body cap, with the caller named by a test header."""
    app = FastAPI()
    app.state.media_store = MediaStore(max_bytes=100_000_000, scope_ttl_seconds=600)
    app.state.blob_upload_gate = UploadByteGate(max_bytes=60_000_000, wait_seconds=1)
    app.include_router(blobs.router)

    def _caller(request: Request) -> Any:
        caller: str | None = request.headers.get("X-Test-Caller")
        if caller is None:
            raise HTTPException(status_code=401, detail={"code": "auth_required"})
        return SimpleNamespace(id=caller)

    app.dependency_overrides[current_account] = _caller
    app.add_middleware(
        BodyCapMiddleware, max_bytes=1024, exempt_prefixes=(blobs.BLOB_ROUTE_PREFIX,)
    )
    return app


@pytest.fixture(params=["httptools", "h11"])
def server_port(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    """A real uvicorn on an ephemeral loopback port serving the upload route."""
    monkeypatch.setattr(blobs, "UPLOAD_IDLE_TIMEOUT_SECONDS", _IDLE_S)
    config = uvicorn.Config(
        _app(),
        host="127.0.0.1",
        port=0,
        http=request.param,
        lifespan="off",
        log_level="warning",
        timeout_keep_alive=_KEEP_ALIVE_S,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.01)
    port: int = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield port
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def _head(method: str, path: str, headers: dict[str, str]) -> bytes:
    lines: list[str] = [f"{method} {path} HTTP/1.1", "Host: t"]
    lines += [f"{name}: {value}" for name, value in headers.items()]
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


def _read_response_head(sock: socket.socket) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        assert chunk, f"connection closed before a response: {data!r}"
        data += chunk
    return data


def _keeps_sending_until_closed(sock: socket.socket, seconds: float) -> bool:
    """Keep sending the body's remainder, as the review's client did; True once the peer closes."""
    sock.settimeout(0.05)
    deadline = time.monotonic() + seconds
    try:
        while time.monotonic() < deadline:
            sock.sendall(b"r" * 65_536)
            try:
                if not sock.recv(65_536):
                    return True
            except TimeoutError:
                continue
    except (ConnectionResetError, BrokenPipeError):
        return True
    return False


_UPLOAD = f"/v1/blobs/sha256/{DIGEST}"
_UPLOADER = {"X-Test-Caller": "caller-a", blobs.RUN_TOKEN_HEADER: TOKEN}


@pytest.mark.parametrize(
    ("method", "path", "headers", "first_body", "status"),
    [
        # The review's case: leading bytes no allowed type starts, then 10 MB still to come.
        (
            "PUT",
            _UPLOAD,
            {**_UPLOADER, "Content-Length": "10000000"},
            b"<svg xmlns='http://www.w3.org/2000/svg'>" + b"s" * 4000,
            415,
        ),
        # A chunked body: no Content-Length to reserve from.
        (
            "PUT",
            _UPLOAD,
            {**_UPLOADER, "Transfer-Encoding": "chunked"},
            b"10\r\n" + b"c" * 16 + b"\r\n",
            411,
        ),
        ("PUT", _UPLOAD, {**_UPLOADER, "Content-Length": "20000000"}, b"%PDF-1.7\n", 413),
        (
            "PUT",
            _UPLOAD,
            {
                "X-Test-Caller": "caller-a",
                blobs.RUN_TOKEN_HEADER: "short",
                "Content-Length": "10000000",
            },
            b"%PDF-1.7\n",
            400,
        ),
        (
            "PUT",
            _UPLOAD,
            {blobs.RUN_TOKEN_HEADER: TOKEN, "Content-Length": "10000000"},
            b"%PDF-",
            401,
        ),
        ("POST", "/v1/blobs/x", {"Content-Length": "10000000000"}, b"z" * 100, 404),
    ],
    ids=[
        "415-wrong-type",
        "411-chunked",
        "413-declared",
        "400-token",
        "401-no-caller",
        "404-no-route",
    ],
)
def test_an_early_refusal_closes_the_socket_while_the_client_keeps_sending(
    server_port: int,
    method: str,
    path: str,
    headers: dict[str, str],
    first_body: bytes,
    status: int,
) -> None:
    with socket.create_connection(("127.0.0.1", server_port), timeout=5) as sock:
        sock.sendall(_head(method, path, headers) + first_body)
        response = _read_response_head(sock)

        assert response.startswith(f"HTTP/1.1 {status}".encode()), response
        assert b"connection: close" in response.lower()
        assert _keeps_sending_until_closed(sock, _CLOSE_WITHIN_S), "the socket stayed open"


def test_a_stalled_body_is_refused_and_the_socket_closed(server_port: int) -> None:
    head = _head("PUT", _UPLOAD, {**_UPLOADER, "Content-Length": "1000000"})

    with socket.create_connection(("127.0.0.1", server_port), timeout=5) as sock:
        sock.sendall(head + b"%PDF-1.7\n")  # then nothing more: the client stalls
        response = _read_response_head(sock)

        assert response.startswith(b"HTTP/1.1 408"), response
        assert b"connection: close" in response.lower()
        assert _keeps_sending_until_closed(sock, _CLOSE_WITHIN_S), "the socket stayed open"


def test_a_stored_upload_keeps_the_connection_alive(server_port: int) -> None:
    digest: str = hashlib.sha256(PNG).hexdigest()
    head = _head(
        "PUT", f"/v1/blobs/sha256/{digest}", {**_UPLOADER, "Content-Length": str(len(PNG))}
    )

    with socket.create_connection(("127.0.0.1", server_port), timeout=5) as sock:
        sock.sendall(head + PNG)
        response = _read_response_head(sock)

        assert response.startswith(b"HTTP/1.1 201"), response
        assert b"connection: close" not in response.lower()
        sock.settimeout(0.5)
        with pytest.raises(TimeoutError):
            sock.recv(4096)  # still open: nothing arrives and no EOF
