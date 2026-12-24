"""A stalled ``PUT /v1/router-inputs`` body ends with zero bytes, over a real socket (C14).

FEATURE: Unit 6 prepared Router inputs, explicit preparation.
INVARIANT: on the Engine's own server, a PUT whose body stalls gets no byte of an answer: the
connection closes with nothing written, after the store released the reservation. With
``Expect: 100-continue`` the client has the interim ``100 Continue`` it asked for, and no final
answer after it.
INVARIANT: the close is the request's own. An earlier pipelined answer still arrives whole, and
a request that is not the latest one on its connection closes without a 500 or an error log.
WHY a real server and socket: only the bytes on the wire prove "zero bytes"; an in-process
transport has no connection to close, so there the route still answers its closing 503
(`test_router_inputs_put.py`).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI
from router_inputs_support import ALICE, QUESTION, TEXT, engine, path

from screamingface_engine import cli
from screamingface_engine.rest import router_inputs
from screamingface_engine.rest.close_unanswered import close_unanswered
from screamingface_engine.runs.prepared_inputs import StoredInput

pytestmark = pytest.mark.asyncio

INTERIM = b"HTTP/1.1 100 Continue\r\n\r\n"
Reader = Callable[[], Awaitable[bytes]]


class _Store:
    """A store that reads each body whole and keeps what the read raised."""

    def __init__(self) -> None:
        self.puts = 0
        self.read_error: BaseException | None = None

    async def put_question(
        self, owner: str, sha256: str, declared: int | None, read_body: Reader
    ) -> StoredInput:
        self.puts += 1
        try:
            data = await read_body()
        except BaseException as exc:
            self.read_error = exc
            raise
        return StoredInput("question", sha256, len(data), datetime(2026, 12, 21, tzinfo=UTC))


def _engine_server(monkeypatch: pytest.MonkeyPatch) -> type[uvicorn.Server]:
    """The server class `cli._run_server` serves with; its `run` is replaced, so nothing serves."""
    built: list[uvicorn.Server] = []

    def _run(self: uvicorn.Server, sockets: Any = None) -> None:
        self.started = True
        built.append(self)

    monkeypatch.setattr(uvicorn.Server, "run", _run)
    cli._run_server("screamingface_engine.app:create_app", factory=True, host="h", port=9111)
    # WHY: building that config applies uvicorn's logging config, whose "uvicorn" logger does
    # not propagate, so its error log would never reach the records the tests check.
    monkeypatch.setattr(logging.getLogger("uvicorn"), "propagate", True)
    return type(built[0])


@contextlib.asynccontextmanager
async def _served(server_class: type[uvicorn.Server], app: Any) -> AsyncIterator[int]:
    """Serve ``app`` with ``server_class`` on a free local port, as `cli` configures it."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        config = uvicorn.Config(app, http="httptools", lifespan="off", log_config=None)
        server = server_class(config)
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    await asyncio.sleep(0.01)
            yield sock.getsockname()[1]
        finally:
            server.should_exit = True
            await asyncio.wait_for(serving, 10)


def _put_head(length: int, *, expect: bool = False) -> bytes:
    lines = [
        f"PUT {path()} HTTP/1.1",
        "Host: engine",
        f"X-User-Email: {ALICE}",
        f"Content-Type: {TEXT}",
        f"Content-Length: {length}",
    ]
    if expect:
        lines.append("Expect: 100-continue")
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


async def _response(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    """One whole answer with a ``Content-Length``: its status and its body."""
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
    status_line, *fields = head.decode("latin-1").split("\r\n")
    length = next(
        int(value)
        for name, _, value in (f.partition(": ") for f in fields)
        if name.lower() == "content-length"
    )
    return int(status_line.split(" ")[1]), await reader.readexactly(length)


async def _rest(reader: asyncio.StreamReader) -> bytes:
    """Every byte the server still sends before it closes; a reset raises."""
    return await asyncio.wait_for(reader.read(), 10)


def _complaints(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]


def _engine_app(store: _Store, caplog: pytest.LogCaptureFixture) -> FastAPI:
    """The Engine App over ``store``. WHY the clear: what building it logs (a store it has no
    configuration for) is not the server's; every record from serving on is kept."""
    app = engine(store)
    caplog.clear()
    return app


async def _talk(port: int, *sends: bytes) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    for data in sends:
        writer.write(data)
    await writer.drain()
    return reader, writer


@pytest.mark.parametrize("sent", [b"", QUESTION[:5]], ids=["no-body-byte", "part-of-the-body"])
async def test_a_stalled_body_closes_the_connection_with_zero_bytes(
    sent: bytes, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    server_class = _engine_server(monkeypatch)
    monkeypatch.setattr(router_inputs, "IDLE_S", 0.2)
    store = _Store()

    async with _served(server_class, _engine_app(store, caplog)) as port:
        reader, writer = await _talk(port, _put_head(len(QUESTION)) + sent)
        answer = await _rest(reader)
        writer.close()

    assert answer == b"", "no status line, no header, no body"
    assert isinstance(store.read_error, TimeoutError), "the store saw the stall first"
    assert _complaints(caplog) == []


async def test_an_expect_continue_put_that_stalls_gets_the_interim_100_and_no_final_answer(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The interim answer is the one the client asked for; no final answer follows it."""
    server_class = _engine_server(monkeypatch)
    monkeypatch.setattr(router_inputs, "IDLE_S", 0.2)
    store = _Store()

    async with _served(server_class, _engine_app(store, caplog)) as port:
        reader, writer = await _talk(port, _put_head(len(QUESTION), expect=True))
        answer = await _rest(reader)
        writer.close()

    assert answer == INTERIM
    assert isinstance(store.read_error, TimeoutError)
    assert _complaints(caplog) == []


async def test_an_expect_continue_put_that_sends_its_body_after_the_100_gets_its_receipt(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A compliant client waits for the 100 before its body: the close never touches that."""
    server_class = _engine_server(monkeypatch)
    store = _Store()

    async with _served(server_class, _engine_app(store, caplog)) as port:
        reader, writer = await _talk(port, _put_head(len(QUESTION), expect=True))
        interim = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        writer.write(QUESTION)
        status, body = await _response(reader)
        writer.close()

    assert interim == INTERIM
    assert status == 200 and json.loads(body)["size_bytes"] == len(QUESTION)
    assert store.read_error is None and _complaints(caplog) == []


async def test_an_earlier_pipelined_put_is_answered_whole_before_the_stalled_one_closes(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    server_class = _engine_server(monkeypatch)
    monkeypatch.setattr(router_inputs, "IDLE_S", 0.2)
    store = _Store()
    whole = _put_head(len(QUESTION)) + QUESTION
    stalled = _put_head(len(QUESTION)) + QUESTION[:5]

    async with _served(server_class, _engine_app(store, caplog)) as port:
        reader, writer = await _talk(port, whole + stalled)
        status, body = await _response(reader)
        rest = await _rest(reader)
        writer.close()

    assert status == 200 and json.loads(body)["size_bytes"] == len(QUESTION)
    assert rest == b"", "nothing of the second answer"
    assert store.puts == 2 and isinstance(store.read_error, TimeoutError)
    assert _complaints(caplog) == []


# --- the server's close itself, with a stand-in App -------------------------------------------


class _Closer:
    """An App whose ``/close`` reads its body, waits, then asks for the close; others say ok."""

    def __init__(self) -> None:
        self.closed: list[bool] = []

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return
        if scope["path"] == "/close":
            while (await receive()).get("more_body"):
                pass
            # WHY the wait: the pipelined request after this one is parsed, so it is the
            # connection's latest request when this one closes.
            await asyncio.sleep(0.2)
            self.closed.append(close_unanswered(scope))
            return
        body = _BIG if scope["path"] == "/big" else b"ok"
        headers = [(b"content-length", str(len(body)).encode())]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        if scope["path"] == "/started":
            self.closed.append(close_unanswered(scope))
        await send({"type": "http.response.body", "body": body})


# WHY 32 MiB: more than the loopback socket buffers hold, so most of it is still in the
# server's write buffer when the next request closes the connection.
_BIG = bytes(32 * 1024 * 1024)


def _request(method: str, target: str, body: bytes = b"") -> bytes:
    head = f"{method} {target} HTTP/1.1\r\nHost: engine\r\nContent-Length: {len(body)}\r\n\r\n"
    return head.encode() + body


async def test_a_request_that_is_not_the_latest_on_its_connection_closes_its_own(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The close names its own request: no 500 and no error for it, nothing for the next one."""
    server_class = _engine_server(monkeypatch)
    app = _Closer()

    async with _served(server_class, app) as port:
        reader, writer = await _talk(port, _request("POST", "/close", b"hi") + _request("GET", "/"))
        answer = await _rest(reader)
        writer.close()

    assert answer == b""
    assert app.closed == [True]
    assert _complaints(caplog) == []


async def test_an_earlier_answer_still_being_written_arrives_whole_before_the_close(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The close writes out what the connection still buffers, then ends it."""
    server_class = _engine_server(monkeypatch)
    app = _Closer()

    async with _served(server_class, app) as port:
        reader, writer = await _talk(port, _request("GET", "/big") + _request("POST", "/close"))
        async with asyncio.timeout(10):
            while not app.closed:
                await asyncio.sleep(0.05)
        status, body = await _response(reader)
        rest = await _rest(reader)
        writer.close()

    assert app.closed == [True], "closed while the big answer was still being written"
    assert (status, len(body), rest) == (200, len(_BIG), b"")
    assert _complaints(caplog) == []


async def test_an_answer_already_started_is_not_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    server_class = _engine_server(monkeypatch)
    app = _Closer()

    async with _served(server_class, app) as port:
        reader, writer = await _talk(port, _request("GET", "/started"))
        status, body = await _response(reader)
        writer.close()

    assert (status, body) == (200, b"ok")
    assert app.closed == [False]


async def test_a_server_without_the_close_offers_none() -> None:
    assert close_unanswered({"type": "http", "path": "/"}) is False


async def test_the_engine_server_refuses_to_serve_http_without_its_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fail closed: a parser the close is not built on stops the start."""
    server_class = _engine_server(monkeypatch)
    server = server_class(uvicorn.Config(FastAPI(), http="h11", lifespan="off", log_config=None))

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        # WHY the bound: a server that started anyway serves until cancelled.
        with pytest.raises(RuntimeError, match="httptools"):
            async with asyncio.timeout(5):
                await server.serve(sockets=[sock])

    assert not server.started
