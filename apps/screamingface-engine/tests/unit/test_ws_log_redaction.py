"""No WebSocket ticket reaches the Engine's `uvicorn.error` log.

FEATURE: the run stream. A client attaches with `/ws?ticket=<JWT>`, and that ticket is a
capability credential. uvicorn writes each handshake line to `uvicorn.error` with the whole
request target, and the auto-selected `websockets-sansio` protocol hands the same logger to
`websockets`, whose DEBUG request line repeats it. The App's filter cuts the query from both,
whatever form the target takes: origin-form, absolute-form (`GET http://host/ws?ticket=...`),
or prefixed by a `root_path` without a leading slash.

WHY uvicorn's own protocols for the end-to-end cases: the records come from the installed
uvicorn and websockets, upgraded by the parser the Engine serves with, so a changed argument
shape fails here instead of logging a ticket.

INVARIANT: the client, the path, the method, the HTTP version and the outcome stay; nothing but
uvicorn's two loggers is touched.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
import uvicorn
from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol
from uvicorn.protocols.websockets.websockets_sansio_impl import WebSocketsSansIOProtocol
from uvicorn.server import ServerState

from screamingface_engine.access_log import install_access_log_filter
from screamingface_engine.app import create_app
from screamingface_engine.config import Settings
from screamingface_engine.rest.closing_protocol import UnansweredCloseProtocol, engine_protocol

_TICKET = "synthetic-ticket-7e2a"
_ERROR = "uvicorn.error"
_ACCESS = "uvicorn.access"
_LOGGERS = (_ERROR, _ACCESS)
_CLIENT = "10.0.0.1:5000"
_TARGET = f"/ws?ticket={_TICKET}"


@pytest.fixture(autouse=True)
def _own_uvicorn_loggers() -> Iterator[None]:
    """Each test starts with no filters on uvicorn's two loggers, and leaves them as they were."""
    saved = {name: list(logging.getLogger(name).filters) for name in _LOGGERS}
    for name, filters in saved.items():
        for existing in filters:
            logging.getLogger(name).removeFilter(existing)
    try:
        yield
    finally:
        for name, filters in saved.items():
            logger = logging.getLogger(name)
            for current in list(logger.filters):
                logger.removeFilter(current)
            for existing in filters:
                logger.addFilter(existing)


def _error_record(
    message: str, args: tuple[object, ...], *, name: str = _ERROR
) -> logging.LogRecord:
    return logging.LogRecord(name, logging.INFO, __file__, 0, message, args, None)


def _passed(record: logging.LogRecord) -> str:
    """The message after the record's own logger filters, as any handler would format it."""
    assert logging.getLogger(record.name).filter(record)
    return record.getMessage()


# uvicorn's handshake lines: (message, the arguments after client and target, logged outcome).
_HANDSHAKES = {
    "accepted": ('%s - "WebSocket %s" [accepted]', (), "[accepted]"),
    "refused": ('%s - "WebSocket %s" 403', (), "403"),
    "denial-response": ('%s - "WebSocket %s" %d', (401,), "401"),
}

# The target as uvicorn renders it (quoted path plus query), and the path it must keep.
_FORMS = {
    "origin-form": (_TARGET, "/ws"),
    "absolute-form": (f"http%3A//engine.test/ws?ticket={_TICKET}", "http%3A//engine.test/ws"),
    "unslashed-root-path": (f"api/ws?ticket={_TICKET}", "api/ws"),
    "no-slash": (f"ws?ticket={_TICKET}", "ws"),
}


@pytest.mark.parametrize(("target", "path"), list(_FORMS.values()), ids=list(_FORMS))
@pytest.mark.parametrize(
    ("message", "extra", "outcome"), list(_HANDSHAKES.values()), ids=list(_HANDSHAKES)
)
def test_a_handshake_line_keeps_client_path_and_outcome_without_the_query(
    message: str, extra: tuple[object, ...], outcome: str, target: str, path: str
) -> None:
    install_access_log_filter()

    line = _passed(_error_record(message, (_CLIENT, target, *extra)))

    assert line == f'{_CLIENT} - "WebSocket {path}" {outcome}'


@pytest.mark.parametrize(
    ("target", "path"),
    [(_TARGET, "/ws"), (f"http://engine.test/ws?ticket={_TICKET}", "http://engine.test/ws")],
    ids=["origin-form", "absolute-form"],
)
def test_the_websockets_request_line_keeps_method_path_and_version_without_the_query(
    target: str, path: str
) -> None:
    """`websockets` logs the raw target the client sent, unquoted."""
    install_access_log_filter()

    line = _passed(_error_record("< %s %s %s", ("GET", target, "HTTP/1.1")))

    assert line == f"< GET {path} HTTP/1.1"


def test_only_the_target_of_a_handshake_line_is_cut() -> None:
    """The line's other arguments keep any `?` they hold."""
    install_access_log_filter()

    line = _passed(_error_record('%s - "WebSocket %s" 403', ("client?", f"ws?ticket={_TICKET}")))

    assert line == 'client? - "WebSocket ws" 403'


def test_a_record_whose_message_is_not_a_string_passes_unchanged() -> None:
    """A logging call may pass any object as the message; an unhashable one must not raise."""
    install_access_log_filter()
    record = logging.LogRecord(_ERROR, logging.INFO, __file__, 0, ["not", "text"], (), None)

    assert _passed(record) == "['not', 'text']"


def test_a_question_mark_inside_the_path_is_not_taken_for_the_query() -> None:
    """uvicorn percent-encodes the path, so the first literal `?` always starts the query."""
    install_access_log_filter()

    line = _passed(
        _error_record('%s - "WebSocket %s" 403', (_CLIENT, f"/ws/what%3F?ticket={_TICKET}"))
    )

    assert line == f'{_CLIENT} - "WebSocket /ws/what%3F" 403'


def test_a_question_mark_inside_the_query_does_not_end_the_cut() -> None:
    install_access_log_filter()

    line = _passed(_error_record('%s - "WebSocket %s" 403', (_CLIENT, f"{_TARGET}&next=/a?b")))

    assert line == f'{_CLIENT} - "WebSocket /ws" 403'


def test_a_target_in_any_argument_position_loses_its_query() -> None:
    """The access line's shape on `uvicorn.error`, which the access filter never reads: the
    target is the third argument here, so a change of uvicorn's argument order cannot leak it."""
    install_access_log_filter()

    line = _passed(_error_record('%s - "%s %s HTTP/%s" %d', (_CLIENT, "GET", _TARGET, "1.1", 200)))

    assert line == f'{_CLIENT} - "GET /ws HTTP/1.1" 200'


_PLAIN_LINES = {
    "pid": ("Started server process [%d]", (4242,)),
    "bind": ("Uvicorn running on %s://%s:%d (Press CTRL+C to quit)", ("http", "0.0.0.0", 8000)),
    "non-path-question": ("ASGI callable should return None, but returned '%s'.", ("why?",)),
    "question-in-second-argument": ("%s asked %s", (_CLIENT, "why?")),
    "no-args": ("Waiting for application startup.", ()),
}


@pytest.mark.parametrize(("message", "args"), list(_PLAIN_LINES.values()), ids=list(_PLAIN_LINES))
def test_a_line_without_a_request_target_is_unchanged(
    message: str, args: tuple[object, ...]
) -> None:
    install_access_log_filter()
    record = _error_record(message, args)
    before = record.getMessage()

    assert _passed(record) == before
    assert record.args == args


@pytest.mark.parametrize("name", ["uvicorn", "screamingface_engine.ws.endpoint"])
def test_another_logger_is_untouched(name: str) -> None:
    install_access_log_filter()

    line = _passed(_error_record('%s - "WebSocket %s" 403', (_CLIENT, _TARGET), name=name))

    assert _TICKET in line


def _ours(name: str) -> int:
    return sum(
        type(f).__module__ == "screamingface_engine.access_log"
        for f in logging.getLogger(name).filters
    )


def test_creating_the_app_twice_installs_one_filter_on_each_uvicorn_logger() -> None:
    create_app(Settings(jwt_secret="ws-log-secret"))
    create_app(Settings(jwt_secret="ws-log-secret"))

    assert _ours(_ERROR) == 1
    assert _ours(_ACCESS) == 1


# --- uvicorn's own handshake, through the Engine's parser ----------------------------------------


class _Transport(asyncio.Transport):
    """A connection uvicorn's protocols write to; nothing leaves the process."""

    def __init__(self) -> None:
        super().__init__()
        self.written = bytearray()
        self.closed = False
        self.upgraded: asyncio.BaseProtocol | None = None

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

    def set_protocol(self, protocol: asyncio.BaseProtocol) -> None:
        self.upgraded = protocol


class _Recording(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    def lines(self, name: str) -> list[str]:
        return [record.getMessage() for record in self.records if record.name == name]

    def handshakes(self) -> list[str]:
        """uvicorn's own handshake lines; `websockets` adds its `connection ...` lines beside."""
        return [line for line in self.lines(_ERROR) if '"WebSocket ' in line]


@contextmanager
def _recording(level: int) -> Iterator[_Recording]:
    """One handler on both uvicorn loggers, at `level`; both restored afterwards."""
    handler = _Recording()
    loggers = [logging.getLogger(name) for name in _LOGGERS]
    levels = [logger.level for logger in loggers]
    for logger in loggers:
        logger.addHandler(handler)
        logger.setLevel(level)
    try:
        yield handler
    finally:
        for logger, saved in zip(loggers, levels, strict=True):
            logger.removeHandler(handler)
            logger.setLevel(saved)


def _upgrade(target: str) -> bytes:
    return (
        f"GET {target} HTTP/1.1\r\nHost: engine.test\r\nUpgrade: websocket\r\n"
        "Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
        "Sec-WebSocket-Version: 13\r\n\r\n"
    ).encode()


async def _exchange(
    app: Any, request: bytes, *, level: int = logging.INFO, root_path: str = ""
) -> _Recording:
    """Feed one request to uvicorn as the Engine serves it, then drop the connection."""
    state = ServerState()
    with _recording(level) as handler:
        config = uvicorn.Config(
            app=app, http=HttpToolsProtocol, log_config=None, lifespan="off", root_path=root_path
        )
        config.load()
        assert config.ws_protocol_class is WebSocketsSansIOProtocol
        # WHY: the protocol the Engine's server swaps in at startup for the pinned parser.
        assert engine_protocol(config.http_protocol_class) is UnansweredCloseProtocol
        protocol = UnansweredCloseProtocol(config=config, server_state=state, app_state={})
        transport = _Transport()
        protocol.connection_made(transport)
        protocol.data_received(request)
        for _ in range(200):
            if transport.written:
                break
            await asyncio.sleep(0.01)
        (transport.upgraded or protocol).connection_lost(None)
        await asyncio.wait_for(asyncio.gather(*state.tasks, return_exceptions=True), 5)
    assert transport.written, "uvicorn answered nothing"
    return handler


async def _accepting(_scope: Any, receive: Any, send: Any) -> None:
    await receive()
    await send({"type": "websocket.accept"})
    await receive()


async def _refusing(_scope: Any, receive: Any, send: Any) -> None:
    await receive()
    await send({"type": "websocket.close", "code": 1008})


async def _denying(_scope: Any, receive: Any, send: Any) -> None:
    await receive()
    await send({"type": "websocket.http.response.start", "status": 401, "headers": []})
    await send({"type": "websocket.http.response.body", "body": b""})


def _no_ticket_anywhere(handler: _Recording) -> None:
    for name in _LOGGERS:
        for line in handler.lines(name):
            assert _TICKET not in line
            assert "ticket=" not in line


# (request target sent, uvicorn's root_path, the path the handshake line keeps). httptools
# passes an absolute-form target to the upgrade unchanged; uvicorn quotes it into the path.
_WIRE_FORMS = {
    "origin-form": (_TARGET, "", "/ws"),
    "absolute-form": (f"http://engine.test/ws?ticket={_TICKET}", "", "http%3A//engine.test/ws"),
    "unslashed-root-path": (_TARGET, "api", "api/ws"),
}
_WIRE = pytest.mark.parametrize(
    ("target", "root_path", "path"), list(_WIRE_FORMS.values()), ids=list(_WIRE_FORMS)
)


@pytest.mark.asyncio
@_WIRE
@pytest.mark.parametrize(
    ("app", "outcome"),
    [(_accepting, "[accepted]"), (_refusing, "403"), (_denying, "401")],
    ids=["accepted", "refused", "denial-response"],
)
async def test_uvicorn_s_own_handshake_line_carries_no_ticket(
    app: Any, outcome: str, target: str, root_path: str, path: str
) -> None:
    install_access_log_filter()

    handler = await _exchange(app, _upgrade(target), root_path=root_path)

    _no_ticket_anywhere(handler)
    assert handler.handshakes() == [f'{_CLIENT} - "WebSocket {path}" {outcome}']
    assert handler.lines(_ACCESS) == []


@pytest.mark.asyncio
@_WIRE
async def test_the_websockets_debug_request_line_carries_no_ticket(
    target: str, root_path: str, path: str
) -> None:
    install_access_log_filter()

    handler = await _exchange(
        _accepting, _upgrade(target), level=logging.DEBUG, root_path=root_path
    )

    _no_ticket_anywhere(handler)
    lines = handler.lines(_ERROR)
    assert f"< GET {target.partition('?')[0]} HTTP/1.1" in lines
    assert f'{_CLIENT} - "WebSocket {path}" [accepted]' in lines


@pytest.mark.asyncio
@_WIRE
async def test_the_engine_refusing_an_unverifiable_ticket_logs_no_ticket(
    target: str, root_path: str, path: str
) -> None:
    """The real App: on `/ws` the ticket fails verification and the route closes 1008 before
    accepting; an absolute-form path matches no route and is closed the same way. uvicorn
    records either refusal as a 403."""
    app = create_app(Settings(jwt_secret="ws-log-secret"))

    handler = await _exchange(app, _upgrade(target), root_path=root_path)

    _no_ticket_anywhere(handler)
    assert handler.handshakes() == [f'{_CLIENT} - "WebSocket {path}" 403']


@pytest.mark.asyncio
async def test_a_plain_request_for_the_ws_path_keeps_its_ticket_out_of_the_access_line() -> None:
    app = create_app(Settings(jwt_secret="ws-log-secret"))
    request = f"GET {_TARGET} HTTP/1.1\r\nHost: engine.test\r\n\r\n".encode()

    handler = await _exchange(app, request)

    _no_ticket_anywhere(handler)
    assert handler.lines(_ACCESS) == [f'{_CLIENT} - "GET /ws HTTP/1.1" 404']
