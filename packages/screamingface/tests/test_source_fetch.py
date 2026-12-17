"""SE-11: sf.DataSource(...).fetch(), the test call of one source with the connection of the default
client, and the root GET it uses.

FEATURE: spec D16.7 and D17.1; plan U10, PD44, U14, PD61.
Offline: the Engine is an httpx mock.
"""

from __future__ import annotations

import inspect
import json
import logging
import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager

import httpx
import pytest
from _inline_router_fixtures import MINT, ROOT, Root
from _inline_router_fixtures import TOKEN as CAPABILITY_TOKEN
from _router_capability_fixtures import CAPABILITIES, ROUTER_ID, document
from url4 import Source, render

import screamingface as sf
from screamingface import _default_client
from screamingface._engine import root_get
from screamingface._evaluation.candidate import _url4_text, source_call
from screamingface._evaluation.capability_requirements import SYFTHUB_SOURCE
from screamingface._evaluation.source_run import SOURCE_TOKEN_NEEDED
from screamingface._inference.source_auth import source_auth
from screamingface.errors import (
    AuthenticationError,
    EngineCapabilityError,
    EngineUnavailableError,
    ExecutionError,
    PlanningError,
    RouterResultError,
)

ENGINE_URL = "http://engine.test"


def _get(
    handler: Callable[[httpx.Request], httpx.Response], seen: list[httpx.Request]
) -> Callable[..., AbstractContextManager[httpx.Response]]:
    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    http = httpx.Client(base_url=ENGINE_URL, transport=httpx.MockTransport(record))

    def get(
        path: str, *, headers: Mapping[str, str], timeout: httpx.Timeout
    ) -> AbstractContextManager[httpx.Response]:
        return http.stream("GET", path, headers=headers, timeout=timeout)

    return get


def _problem(status: int, code: str | None = None, title: str = "x") -> httpx.Response:
    document: dict[str, object] = {"title": title, "status": status, "detail": "d"}
    if code is not None:
        document["code"] = code
    return httpx.Response(
        status,
        headers={"content-type": "application/problem+json"},
        content=json.dumps(document).encode(),
    )


def test_send_adds_the_extra_headers_and_the_capability_wins() -> None:
    seen: list[httpx.Request] = []
    get = _get(lambda request: httpx.Response(200, content=b"text"), seen)

    body = root_get.send(
        get,
        ENGINE_URL,
        "/?q=x",
        "cap",
        extra_headers={"URL4-Auth-Token": "h:v", "URL4-Capability": "forged"},
        label="sf.DataSource",
    )

    assert body == b"text"
    assert seen[0].headers["URL4-Capability"] == "cap"
    assert seen[0].headers["URL4-Auth-Token"] == "h:v"


def test_send_with_no_extra_headers_sends_only_the_capability() -> None:
    seen: list[httpx.Request] = []
    get = _get(lambda request: httpx.Response(200, content=b"text"), seen)

    root_get.send(get, ENGINE_URL, "/?q=x", "cap")

    assert seen[0].headers["URL4-Capability"] == "cap"
    assert "URL4-Auth-Token" not in seen[0].headers


@pytest.mark.parametrize(
    ("status", "code", "title", "error_type", "start"),
    [
        (401, None, "x", AuthenticationError, "The SF Engine refused the sf.DataSource call"),
        (
            400,
            None,
            "x",
            PlanningError,
            "The SF Engine refused the sf.DataSource call before it ran",
        ),
        (502, "syfthub_credential_refused", "x", ExecutionError, "The sf.DataSource call failed"),
        (
            404,
            None,
            "Result artifact unavailable",
            RouterResultError,
            "The sf.DataSource call finished",
        ),
    ],
)
def test_each_refusal_names_the_label(
    status: int,
    code: str | None,
    title: str,
    error_type: type[Exception],
    start: str,
) -> None:
    get = _get(lambda request: _problem(status, code, title), [])

    with pytest.raises(error_type) as caught:
        root_get.send(get, ENGINE_URL, "/?q=x", "cap", label="sf.DataSource")

    assert str(caught.value).startswith(start)
    if code is not None:
        assert getattr(caught.value, "code") == code


def test_the_default_label_keeps_the_router_text() -> None:
    get = _get(lambda request: _problem(502, "syfthub_credential_refused"), [])

    with pytest.raises(ExecutionError) as caught:
        root_get.send(get, ENGINE_URL, "/?q=x", "cap")

    assert str(caught.value).startswith("The sf.Router call failed")


def test_an_unreachable_engine_names_the_label() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    get = _get(refuse, [])

    with pytest.raises(EngineUnavailableError) as caught:
        root_get.send(get, ENGINE_URL, "/?q=x", "cap", label="sf.DataSource")

    assert "to run the sf.DataSource" in str(caught.value)


def test_root_path_names_the_label() -> None:
    with pytest.raises(PlanningError) as caught:
        root_get.root_path(ENGINE_URL, "x" * 17000, label="sf.DataSource")

    error = caught.value
    assert error.code == "uri_too_long"
    assert "The sf.DataSource call is" in str(error)
    assert "sf.Router" not in str(error)
    assert error.hint is not None
    assert "sf.Router" not in error.hint


def test_read_bounded_names_the_label(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(root_get, "_READ_LIMIT_BYTES", 4)
    get = _get(lambda request: httpx.Response(200, content=b"0123456789"), [])

    with pytest.raises(RouterResultError) as caught:
        root_get.send(get, ENGINE_URL, "/?q=x", "cap", label="sf.DataSource")

    assert "The sf.DataSource answer passed" in str(caught.value)


# --- DataSource.fetch(): one source alone, for tests only (PD44, PD61, D16.7) ---
#
# The mock answers copy the Engine root route (apps/screamingface-engine/src/screamingface_engine/
# rest/routes.py). A 200 body is the plain text of `_result_response`: the route's text, as
# tests/unit/test_syfthub_lane_end_to_end.py of the Engine expects it. A failed run is the
# problem document of `_terminal_response` (`_TERMINAL_PROBLEM["failed"]`): 502,
# application/problem+json, with the route's `code` from the terminal frame.

TOKEN = "syfthub-pat-SECRET-7f3a"
HOST = "syfthub.openmined.org"
DOCUMENTS = "[1] (alice/notes) Doc\nDoc text"
VALUE = source_auth(HOST, TOKEN)


def _secrets() -> tuple[str, str]:
    return TOKEN, VALUE


def _failed_run(code: str) -> httpx.Response:
    """The Engine's answer for a run that ended "failed" (`rest/routes.py::_terminal_response`).

    The codes are the `syfthub_*` codes of `ENGINE_ERROR_CODES` (`error_text.py`).
    `_sanitized_error` (`rest/routes.py`) keeps them, and turns any other code into
    `internal_error`.
    """

    document = {
        "type": "about:blank",
        "title": "Bad Gateway",
        "status": 502,
        "detail": "the SyftHub route refused the call",
        "code": code,
        "permanent": True,
    }
    return httpx.Response(502, headers={"content-type": "application/problem+json"}, json=document)


def _source_engine(*roots: httpx.Response | Exception, capability: str = SYFTHUB_SOURCE) -> Root:
    """One capability answer for each call (one for a call that sends no root GET)."""

    return Root((), *roots, capabilities=(document(capability),) * max(len(roots), 1))


@pytest.fixture(autouse=True)
def no_host_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Hub host is the constant, so no test reads the environment variable."""

    monkeypatch.delenv("SCREAMINGFACE_SYFTHUB_HOST", raising=False)


@pytest.fixture
def install(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., list[str]]]:
    """Install a default client on ``engine``, connected to SyftHub unless ``connected=False``;
    give the list of WebSocket opens (none expected)."""

    from screamingface._engine import topic_events

    clients: list[sf.Client] = []
    opens: list[str] = []

    def refuse(uri: str, **options: object) -> object:
        opens.append(uri)
        raise AssertionError("fetch() must not open the run's events")

    monkeypatch.setattr(topic_events.sync_ws, "connect", refuse)
    monkeypatch.delenv("SCREAMINGFACE_SYFTHUB_HOST", raising=False)

    def put(engine: Root, *, connected: bool = True) -> list[str]:
        client = sf.Client(
            engine_url=ENGINE_URL,
            scoreboard_url="http://scoreboard.test",
            http_transport=httpx.MockTransport(engine),
            save_results=False,
        )
        clients.append(client)
        if connected:
            client.connect("syfthub", api_key=TOKEN)
        monkeypatch.setattr(_default_client, "_client", client)
        return opens

    yield put
    for client in clients:
        client.close()


@pytest.fixture
def no_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """An argument error makes no default client."""

    def refuse() -> sf.Client:
        raise AssertionError("the argument check must come before the default client")

    monkeypatch.setattr(_default_client, "default_client", refuse)


def _expected(source: sf.DataSource) -> str:
    assert isinstance(source.query, str)
    call = source_call(source, binding="source_1", query_text=_url4_text(source.query))
    assert isinstance(call, Source)
    return render(call.value)


def test_fetch_sends_one_get_with_the_expression_and_both_headers(
    install: Callable[..., list[str]],
) -> None:
    engine = _source_engine(httpx.Response(200, text=DOCUMENTS))
    install(engine)
    source = sf.DataSource("syfthub/nasa/news", query="what happened", limit=3)

    text = source.fetch()

    assert text == DOCUMENTS
    assert engine.log == [CAPABILITIES, MINT, ROOT]
    (request,) = engine.root_requests
    assert request.url.params["q"] == "/syfthub?limit=3&q=(nasa/news)!'what happened'"
    assert request.url.params["q"] == _expected(source)
    assert request.headers["URL4-Capability"] == CAPABILITY_TOKEN
    assert request.headers["URL4-Auth-Token"] == VALUE
    for secret in _secrets():
        assert secret not in str(request.url)
        assert secret not in request.content.decode()


def test_a_query_with_a_dollar_is_escaped_as_the_compile_escapes_it(
    install: Callable[..., list[str]],
) -> None:
    engine = _source_engine(httpx.Response(200, text=DOCUMENTS))
    install(engine)
    source = sf.DataSource("syfthub/nasa/news", query="cost $5")

    source.fetch()

    (request,) = engine.root_requests
    assert request.url.params["q"] == _expected(source)
    assert "$$5" in request.url.params["q"]


@pytest.mark.parametrize(
    "code",
    [
        "syfthub_credential_missing",
        "syfthub_credential_refused",
        "syfthub_source_unavailable",
        "syfthub_unavailable",
        "syfthub_unconfigured",
    ],
)
def test_a_route_refusal_raises_with_its_code(install: Callable[..., list[str]], code: str) -> None:
    engine = _source_engine(_failed_run(code))
    install(engine)

    with pytest.raises(ExecutionError) as caught:
        sf.DataSource("syfthub/nasa/news", query="q").fetch()

    assert caught.value.code == code
    assert len(engine.root_requests) == 1
    for secret in _secrets():
        assert secret not in str(caught.value)
        assert secret not in repr(caught.value)


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(202, json={"status": "running"}), httpx.ReadError("lost")],
    ids=["accepted", "lost"],
)
def test_an_answer_that_is_not_final_raises_and_sends_no_second_request(
    install: Callable[..., list[str]], answer: httpx.Response | Exception
) -> None:
    engine = _source_engine(answer)
    opens = install(engine)

    with pytest.raises(ExecutionError) as caught:
        sf.DataSource("syfthub/nasa/news", query="q").fetch()

    assert caught.value.code == "source_outcome_unknown"
    assert caught.value.permanent is False
    assert len(engine.root_requests) == 1
    assert engine.log == [CAPABILITIES, MINT, ROOT]
    assert opens == []


def test_fetch_on_a_closed_default_client_raises_before_a_request(
    install: Callable[..., list[str]],
) -> None:
    engine = _source_engine(httpx.Response(200, text=DOCUMENTS))
    install(engine)
    client = _default_client.default_client()
    client.close()

    with pytest.raises(RuntimeError, match="closed"):
        sf.DataSource("syfthub/nasa/news", query="q").fetch()

    assert engine.log == []


@pytest.mark.usefixtures("no_client")
def test_request_query_raises_before_a_request() -> None:
    with pytest.raises(ValueError, match="sf.REQUEST"):
        sf.DataSource("syfthub/nasa/news", query=sf.REQUEST).fetch()


def test_no_connection_raises_before_a_request(install: Callable[..., list[str]]) -> None:
    engine = _source_engine(httpx.Response(200, text=DOCUMENTS))
    install(engine, connected=False)

    with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)) as caught:
        sf.DataSource("syfthub/nasa/news", query="q").fetch()

    assert 'sf.connect("syfthub", api_key=...)' in str(caught.value)
    assert engine.log == []


def test_a_disconnected_client_raises_before_a_request(
    install: Callable[..., list[str]],
) -> None:
    engine = _source_engine(httpx.Response(200, text=DOCUMENTS))
    install(engine)
    _default_client.default_client().disconnect("syfthub")

    with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)):
        sf.DataSource("syfthub/nasa/news", query="q").fetch()

    assert engine.log == []


def test_an_engine_without_the_capability_refuses_before_the_mint(
    install: Callable[..., list[str]],
) -> None:
    engine = _source_engine(capability=ROUTER_ID)
    install(engine)

    with pytest.raises(EngineCapabilityError):
        sf.DataSource("syfthub/nasa/news", query="q").fetch()

    assert engine.log == [CAPABILITIES]
    assert engine.root_requests == []


def test_fetch_is_a_sync_method_with_no_parameter() -> None:
    assert not inspect.iscoroutinefunction(sf.DataSource.fetch)
    assert list(inspect.signature(sf.DataSource.fetch).parameters) == ["self"]


def test_the_token_is_in_no_log_line(
    install: Callable[..., list[str]], caplog: pytest.LogCaptureFixture
) -> None:
    engine = _source_engine(
        httpx.Response(200, text=DOCUMENTS), _failed_run("syfthub_credential_refused")
    )
    install(engine)
    source = sf.DataSource("syfthub/nasa/news", query="q")
    caplog.set_level(logging.DEBUG)

    source.fetch()
    with pytest.raises(ExecutionError):
        source.fetch()

    assert len(engine.root_requests) == 2
    for secret in _secrets():
        assert secret not in caplog.text
