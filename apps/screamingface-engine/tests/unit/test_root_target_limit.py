"""The root request-target limit of `GET /?q=` (C16, OME-2067).

FEATURE: Router Recipe extension, C16. A root `GET /?q=` carries its plan as the request target,
and the Engine refuses a target above `L = 16,384` bytes of the final origin-form `path?query` with
a permanent 414 `uri_too_long` problem.

INVARIANT: the count is over the raw ASGI scope, the bytes the parser received, never the decoded
`q`. The refusal runs after authentication and the selector refusal and before any application
processing: the runner-availability 503, `q` validation, `Prefer`, the subscriber 428, topic claim
and scheduling. Neither the target nor `q` reaches the problem body, a log record or a span.

WHY status and body and never the reason phrase: CPython 3.12 and 3.13 word the 414 phrase
differently, and no client may depend on it.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import uvicorn
from _fakes import FixedGate, RecordingJobRunner
from fastapi import FastAPI
from httpx import ASGITransport
from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol
from uvicorn.server import ServerState

from screamingface_engine import job_env
from screamingface_engine.app import create_app
from screamingface_engine.auth import JwtCodec
from screamingface_engine.config import Settings
from screamingface_engine.rest import routes
from screamingface_engine.testing import InMemoryEventStream
from screamingface_engine.tracing.accept import ACCEPT_SPAN_NAME
from screamingface_engine.tracing.span_tree import Span

L = 16_384
PARSER_CEILING = 65_536  # httptools 0.8.0 under uvicorn 0.52.3 refuses this target with 400
SECRET = "root-target-unit-secret-at-least-32-bytes"
WINDOW_S = 60
LIFETIME_S = 58_800
T0 = datetime(2026, 11, 29, 9, 0, 0, tzinfo=UTC)
SENTINEL = "synthetic-sentinel-c16-7f3a"
PROBLEM = "application/problem+json"
_LOGGERS = ("uvicorn.access", "uvicorn.error")


class _Sink:
    def __init__(self) -> None:
        self.spans: list[Span] = []

    def emit(self, span: Span) -> None:
        self.spans.append(span)

    def close(self) -> None:
        pass


def _token(
    topic: str, *, secret: str = SECRET, at: datetime = T0, lifetime_s: int = LIFETIME_S
) -> str:
    codec = JwtCodec(secret=secret, iat_window_s=WINDOW_S, capability_lifetime_s=lifetime_s)
    return codec.sign(topic, at)


def _app(
    runner: RecordingJobRunner | None = None, *, sink: _Sink | None = None, no_runner: bool = False
) -> FastAPI:
    """An App whose subscriber gate is empty, so a target that passes the limit stops at 428."""
    return create_app(
        Settings(jwt_secret=SECRET, iat_window_s=WINDOW_S),
        stream=InMemoryEventStream(),
        job_runner=None if no_runner else (runner or RecordingJobRunner()),
        clock=lambda: T0,
        interest=FixedGate(present=False),
        span_sink=sink,
    )


def _target(n: int, unit: str = "a", *, head: str = "/?q=") -> str:
    """An origin-form target of exactly ``n`` bytes: ``head``, then ``unit`` repeated, then `a`s."""
    room = n - len(head)
    body = unit * (room // len(unit))
    return head + body + "a" * (room - len(body))


async def _get(app: FastAPI, target: str, **headers: str) -> httpx.Response:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        return await c.get(target, headers=headers)


def _capability(topic: str = "c16-topic") -> dict[str, str]:
    return {"URL4-Capability": _token(topic), "Prefer": "respond-async"}


def _assert_uri_too_long(status: int, content_type: str, body: dict[str, Any], n: int) -> None:
    assert status == 414
    assert content_type == PROBLEM
    assert body["status"] == 414
    assert body["code"] == "uri_too_long"
    assert body["permanent"] is True
    assert body["detail"] == f"The request target is {n} bytes; the limit is {L}."


# --- the limit, through the App -----------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("n", [L - 1, L], ids=["L-1", "L"])
async def test_a_target_at_or_below_the_limit_goes_on_to_the_subscriber_gate(n: int) -> None:
    runner = RecordingJobRunner()

    resp = await _get(_app(runner), _target(n), **_capability())

    assert resp.status_code == 428
    assert runner.scheduled == []


@pytest.mark.asyncio
async def test_a_target_one_byte_over_the_limit_is_a_permanent_414_problem() -> None:
    runner = RecordingJobRunner()

    resp = await _get(_app(runner), _target(L + 1), **_capability())

    _assert_uri_too_long(resp.status_code, resp.headers["content-type"], resp.json(), L + 1)
    assert runner.scheduled == []


@pytest.mark.asyncio
async def test_the_limit_precedes_the_runner_availability_503() -> None:
    app = _app(no_runner=True)

    at_limit = await _get(app, _target(L), **_capability())
    over = await _get(app, _target(L + 1), **_capability())

    assert at_limit.status_code == 503
    assert over.status_code == 414


@pytest.mark.asyncio
async def test_the_limit_precedes_q_validation() -> None:
    """A target with no `q` at all is still refused for its size, not for the missing `q`."""
    resp = await _get(_app(), _target(L + 1, head="/?x="), **_capability())

    assert resp.status_code == 414


@pytest.mark.asyncio
async def test_the_selector_refusal_precedes_the_limit() -> None:
    resp = await _get(_app(), _target(L + 1), **_capability(), **{"X-Profile": "team"})

    assert resp.status_code == 400
    assert resp.json()["code"] == "x_profile_unsupported"


@pytest.mark.asyncio
async def test_the_accept_span_ends_refused_with_414() -> None:
    sink = _Sink()

    await _get(_app(sink=sink), _target(L + 1), **_capability())

    (accept,) = [s for s in sink.spans if s.name == ACCEPT_SPAN_NAME]
    assert accept.attributes["url4.accept.outcome"] == "refused"
    assert accept.attributes["http.response.status_code"] == 414


def test_get_root_documents_the_414_problem() -> None:
    responses = _app().openapi()["paths"]["/"]["get"]["responses"]

    assert PROBLEM in responses["414"]["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "capability",
    [
        None,
        _token("c16-topic", at=T0 - timedelta(hours=1), lifetime_s=60),
        _token("c16-topic", secret="another-secret-that-is-at-least-32-bytes"),
        "not-a-token",
    ],
    ids=["missing", "expired", "foreign-signature", "malformed"],
)
async def test_without_a_valid_capability_an_oversized_target_answers_401(
    capability: str | None,
) -> None:
    """Status precedence only: authentication answers first at any size the parser admits."""
    headers = {"Prefer": "respond-async"}
    if capability is not None:
        headers["URL4-Capability"] = capability

    resp = await _get(_app(), _target(L + 1), **headers)

    assert resp.status_code == 401


# --- the count ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scope", "expected"),
    [
        ({"raw_path": b"/", "query_string": b""}, 1),
        ({"raw_path": b"/", "query_string": b"q=abc"}, 7),
        ({"query_string": b"q=abc"}, 7),
        ({"raw_path": None, "query_string": b""}, 1),
        ({"raw_path": b"/engine/", "root_path": "/engine", "query_string": b"q=abc"}, 7),
        ({"raw_path": b"/engine/engine/", "root_path": "/engine", "query_string": b""}, 8),
        ({"raw_path": b"/", "root_path": "/engine", "query_string": b"q=abc"}, 7),
    ],
    ids=[
        "bare-root",
        "query",
        "no-raw-path",
        "raw-path-none",
        "root-path-prefix",
        "root-path-removed-once",
        "root-path-not-a-prefix",
    ],
)
def test_the_count_is_over_the_raw_scope(scope: dict[str, Any], expected: int) -> None:
    assert routes._root_target_bytes(scope) == expected  # pyright: ignore[reportPrivateUsage]


@pytest.mark.asyncio
@pytest.mark.parametrize("unit", ["%E2%9C%93", "%25", "+"], ids=["multibyte", "percent", "plus"])
async def test_escapes_count_as_their_wire_bytes_never_as_decoded_characters(unit: str) -> None:
    """The decoded `q` is far below `L` in each case; only the bytes on the wire count."""
    over = await _get(_app(), _target(L + 1, unit), **_capability())
    at_limit = await _get(_app(), _target(L, unit), **_capability())

    _assert_uri_too_long(over.status_code, over.headers["content-type"], over.json(), L + 1)
    assert at_limit.status_code == 428


def test_the_root_limit_is_16384_bytes() -> None:
    assert routes.MAX_ROOT_TARGET_BYTES == L


def test_the_direct_mount_limit_is_16384_bytes_too() -> None:
    """INVARIANT (OME-2196): one value on every route with a target limit, held by two symbols."""
    assert job_env.MAX_DIRECT_TARGET_BYTES == L


@pytest.mark.asyncio
async def test_the_direct_mount_limit_does_not_govern_the_root_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(job_env, "MAX_DIRECT_TARGET_BYTES", 1)

    resp = await _get(_app(), _target(L), **_capability())

    assert resp.status_code == 428


# --- the real parser: raw bytes through uvicorn's httptools protocol ----------------------------


@pytest.fixture(autouse=True)
def _own_uvicorn_loggers() -> Iterator[None]:
    """Each test leaves the uvicorn loggers' filters, handlers and levels as it found them."""
    saved = [
        (lg, list(lg.filters), list(lg.handlers), lg.level)
        for lg in map(logging.getLogger, _LOGGERS)
    ]
    try:
        yield
    finally:
        for logger, filters, handlers, level in saved:
            logger.filters[:] = filters
            logger.handlers[:] = handlers
            logger.setLevel(level)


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


class _Counting:
    """The App behind a call counter: zero calls means neither the App nor its auth ran."""

    def __init__(self, app: FastAPI) -> None:
        self.app = app
        self.calls = 0
        self.done = False

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        self.calls += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.done = True


class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(f"{record.name} {logging.Formatter().format(record)}")


async def _serve_raw(
    app: _Counting, target: str, chunk: int | None
) -> tuple[int, bytes, list[str]]:
    """One request through the pinned parser: the status code, the body and the log lines."""
    records = _Records()
    for logger in map(logging.getLogger, _LOGGERS):
        logger.addHandler(records)
        logger.setLevel(logging.INFO)
    config = uvicorn.Config(app=app, http="httptools", log_config=None, lifespan="off")
    config.load()
    assert config.http_protocol_class is HttpToolsProtocol
    protocol = HttpToolsProtocol(config=config, server_state=ServerState(), app_state={})
    transport = _Transport()
    request = (
        f"GET {target} HTTP/1.1\r\nHost: engine.test\r\nURL4-Capability: {_token('raw-topic')}\r\n"
        "Prefer: respond-async\r\n\r\n"
    ).encode()
    try:
        protocol.connection_made(transport)
        step = chunk or len(request)
        for i in range(0, len(request), step):
            protocol.data_received(request[i : i + step])
        for _ in range(500):
            if transport.written and (app.done or not app.calls):
                break
            await asyncio.sleep(0.01)
    finally:
        protocol.connection_lost(None)
    head, _, body = bytes(transport.written).partition(b"\r\n\r\n")
    return int(head.split(b" ", 2)[1]), body, records.lines


@pytest.mark.asyncio
@pytest.mark.parametrize("chunk", [None, 1024], ids=["one-write", "1KiB-fragments"])
@pytest.mark.parametrize(
    ("n", "status"),
    [(L, 428), (L + 1, 414), (PARSER_CEILING - 1, 414)],
    ids=["L", "L+1", "ceiling-1"],
)
async def test_the_pinned_parser_hands_the_app_the_exact_target(
    n: int, status: int, chunk: int | None
) -> None:
    app = _Counting(_app())

    code, body, _ = await _serve_raw(app, _target(n), chunk)

    assert app.calls == 1
    assert code == status
    if status == 414:
        assert json.loads(body)["detail"] == f"The request target is {n} bytes; the limit is {L}."


@pytest.mark.asyncio
@pytest.mark.parametrize("chunk", [None, 1024], ids=["one-write", "1KiB-fragments"])
async def test_the_parser_ceiling_is_a_400_before_the_app(chunk: int | None) -> None:
    app = _Counting(_app())

    code, body, lines = await _serve_raw(
        app, _target(PARSER_CEILING, head=f"/?q={SENTINEL}"), chunk
    )

    assert code == 400
    assert app.calls == 0
    assert b"uri_too_long" not in body
    assert not [line for line in lines if SENTINEL in line]


@pytest.mark.asyncio
async def test_no_sentinel_in_q_reaches_the_body_the_logs_or_the_accept_span() -> None:
    sink = _Sink()
    app = _Counting(_app(sink=sink))

    code, body, lines = await _serve_raw(app, _target(L + 1, head=f"/?q={SENTINEL}"), None)

    assert code == 414
    # The access line was recorded, and redacted: without it the log check would prove nothing.
    assert [line for line in lines if line.endswith('"GET / HTTP/1.1" 414')]
    assert SENTINEL.encode() not in body
    assert not [line for line in lines if SENTINEL in line]
    (accept,) = [s for s in sink.spans if s.name == ACCEPT_SPAN_NAME]
    assert not [v for v in accept.attributes.values() if SENTINEL in str(v)]
