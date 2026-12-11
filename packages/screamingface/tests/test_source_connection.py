"""DC rows: the SyftHub token of sf.connect("syfthub", api_key=...) (spec D17.1; plan U14, PD57
to PD62).

FEATURE: SyftHub sources (docs/spec/2026-12-03-syfthub-search-route.md, D17.1; plan unit U14).

STORY: as an SDK user, I give my SyftHub token one time with sf.connect("syfthub", api_key=...).
The client keeps the token in memory and sends no request. The client sends the token in the
URL4-Auth-Token header only on a request that can read a source: POST /runs of a run in which a
Candidate reads a source, a chat call whose URL4 text calls the route /syfthub, and the root GET of
sf.DataSource.fetch(). No other request has the header, and no text form, log line, error text or
saved file has the token.

Offline: each Engine is a mock or a local stub. No test calls a Hub or a model.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from _chat_engine import CHAT_PATH, catalogue_engine, ok, recording_client, sent_body
from _chat_stream import async_recording_client
from _inline_router_fixtures import MINT, ROOT, Root
from _router_capability_fixtures import (
    BENCHMARK,
    CAPABILITIES,
    Engine,
    Port,
    async_client,
    client,
    document,
    linked,
)
from _run_engine import RunEngine, one_candidate, run_engine
from _source_connection_support import (
    HOST,
    TOKEN,
    VALUE,
    _async_wired,
    _decoded,
    _files,
    _lower,
    _no_secret,
    _plain_recipe,
    _source_body,
    _wired,
)
from url4 import build

import screamingface as sf
import screamingface.inference as inference
from screamingface import _default_client, _replay
from screamingface._core.retry import RetryingAsyncTransport, RetryingTransport
from screamingface._engine import transport as engine_transport
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.capability_requirements import SYFTHUB_SOURCE
from screamingface._evaluation.source_run import SOURCE_NO_CAPTURE, SOURCE_TOKEN_NEEDED
from screamingface._inference.source_auth import (
    SOURCE_AUTH_HEADER,
    SYFTHUB_HOST,
    SYFTHUB_HOST_ENV,
    SourceConnection,
    source_auth,
)
from screamingface._inference.source_route import SYFTHUB_ROUTE, calls_source_route
from screamingface.connections import Connection
from screamingface.errors import ProviderConnectionError
from screamingface.source import PROVIDERS

# The README recipe of the Engine: two sources, then one model, in the form the chat route takes.
RECIPE = (
    "(model_1:0.0:/anthropic/claude-haiku-4-5("
    "/syfthub(nasa/news)!'$input', /syfthub(esa/news)!'$input'"
    ")!'Answer from the documents: $input')!'$model_1'"
)
CONNECT_TEXT = 'sf.connect("syfthub", api_key=...)'
CONNECTED = Connection(
    provider="syfthub",
    display_name="SyftHub",
    auth_methods=("api_key",),
    status="connected",
    auth_method="api_key",
    account_label=None,
)
NOT_CONNECTED = Connection(
    provider="syfthub",
    display_name="SyftHub",
    auth_methods=("api_key",),
    status="not_connected",
    auth_method=None,
    account_label=None,
)
SNAPSHOT = Path(__file__).parent / "public_surface_snapshot.json"


def _source_recipe() -> sf.Recipe:
    """A recipe that reads a SyftHub source: one model with the source in its context."""

    return sf.Model(
        "provider/general", context=[sf.DataSource("syfthub/nasa/news", query=sf.REQUEST)]
    )


def _chat_engine_with(*ids: str) -> Callable[[httpx.Request], httpx.Response]:
    """The chat Engine of the chat rows, with a capability document that lists `ids`."""

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/capabilities":
            return document(*ids)
        return catalogue_engine(request)

    return handle


def _install(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
    requests: list[httpx.Request],
    *,
    connected: bool = False,
) -> sf.Client:
    """Make a recording client the default client of one test; the test closes it.

    `connected` True connects it to SyftHub with TOKEN.
    """

    door = recording_client(handler, requests)
    if connected:
        door.connect("syfthub", api_key=TOKEN)
    monkeypatch.setattr(_default_client, "_client", door)
    return door


@pytest.fixture(autouse=True)
def _default_hub(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each row uses the default Hub host: a value of the shell does not change the header."""

    monkeypatch.delenv(SYFTHUB_HOST_ENV, raising=False)


def _no_header(requests: list[httpx.Request]) -> None:
    for request in requests:
        assert SOURCE_AUTH_HEADER not in request.headers


def _chats(requests: list[httpx.Request]) -> list[httpx.Request]:
    return [request for request in requests if request.url.path == CHAT_PATH]


def _stub_headers(stub: RunEngine) -> list[dict[str, str]]:
    """The headers of each follow and each result read of the stub (not POST /runs)."""

    return _lower(stub.state.follow_headers + stub.state.fetch_headers)


class _ResetFirstPost(httpx.BaseTransport):
    """A transport under the retry layer: the first POST /runs is lost (a reset), then each
    request goes to the stub. It keeps each POST /runs that it got."""

    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._inner = inner
        self.posts: list[httpx.Request] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/runs"):
            self.posts.append(request)
            if len(self.posts) == 1:
                raise httpx.ReadError("connection reset", request=request)
        return self._inner.handle_request(request)

    def close(self) -> None:
        self._inner.close()


class _AsyncResetFirstPost(httpx.AsyncBaseTransport):
    """The async twin of _ResetFirstPost."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner
        self.posts: list[httpx.Request] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/runs"):
            self.posts.append(request)
            if len(self.posts) == 1:
                raise httpx.ReadError("connection reset", request=request)
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


async def _no_wait(_seconds: float) -> None:
    return None


# --- DC-1: connect and disconnect (PD57) ---------------------------------------------------------


def test_dc1_connect_keeps_the_token_and_sends_no_request() -> None:
    """DC-1 (a): Client.connect("syfthub", ...) gives the SyftHub Connection and sends nothing."""
    requests: list[httpx.Request] = []
    with recording_client(catalogue_engine, requests) as door:
        assert door._source_connection.header() is None
        connection = door.connect("syfthub", api_key=TOKEN)

        assert connection == CONNECTED
        assert door._source_connection.header() == VALUE
        assert requests == []


def test_dc1_the_async_client_connects_with_no_request() -> None:
    """DC-1 (b): AsyncClient.connect is the same call, awaited; it sends no request."""
    requests: list[httpx.Request] = []

    async def connect() -> tuple[Connection, str | None]:
        async with async_recording_client(ok, requests) as door:
            connection = await door.connect("syfthub", api_key=TOKEN)
            return connection, door._source_connection.header()

    assert asyncio.run(connect()) == (CONNECTED, VALUE)
    assert requests == []


def test_dc1_the_module_functions_use_the_default_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DC-1 (c): sf.connect and sf.disconnect change the connection of the default client."""
    requests: list[httpx.Request] = []
    with recording_client(catalogue_engine, requests) as door:
        monkeypatch.setattr(_default_client, "_client", door)

        assert sf.connect("syfthub", api_key=TOKEN) == CONNECTED
        assert door._source_connection.header() == VALUE
        assert sf.disconnect("syfthub") == NOT_CONNECTED
        assert door._source_connection.header() is None

    assert requests == []


def test_dc1_a_plain_http_engine_is_not_refused_for_syfthub() -> None:
    """DC-1 (d): the SyftHub connect comes before the origin check, so a plain http Engine that is
    not a loopback address is not refused. A model provider on the same client still is."""
    requests: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(404)

    with sf.Client(
        engine_url="http://engine.example.test",
        scoreboard_url="http://scoreboard.test",
        http_transport=httpx.MockTransport(answer),
        save_results=False,
    ) as door:
        assert door.connect("syfthub", api_key=TOKEN) == CONNECTED
        assert door._source_connection.header() == VALUE
        with pytest.raises(ProviderConnectionError) as info:
            door.connect("openrouter", api_key="k")

    assert info.value.code == "secure_transport_required"
    assert requests == []


def test_dc1_disconnect_removes_the_token_and_a_second_disconnect_raises_nothing() -> None:
    """DC-1 (e): disconnect gives the status not_connected, the header goes away, and no request
    goes."""
    requests: list[httpx.Request] = []
    with recording_client(catalogue_engine, requests) as door:
        door.connect("syfthub", api_key=TOKEN)

        assert door.disconnect("syfthub") == NOT_CONNECTED
        assert door._source_connection.header() is None
        assert door.disconnect("syfthub") == NOT_CONNECTED
        assert door._source_connection.header() is None

    assert requests == []


def test_dc1_the_async_disconnect_removes_the_token() -> None:
    """DC-1 (e), async: the same disconnect on an AsyncClient."""
    requests: list[httpx.Request] = []

    async def run() -> tuple[Connection, Connection, str | None]:
        async with async_recording_client(ok, requests) as door:
            await door.connect("syfthub", api_key=TOKEN)
            first = await door.disconnect("syfthub")
            second = await door.disconnect("syfthub")
            return first, second, door._source_connection.header()

    assert asyncio.run(run()) == (NOT_CONNECTED, NOT_CONNECTED, None)
    assert requests == []


_REFUSED = pytest.mark.parametrize(
    ("options", "error"),
    [
        ({"api_key": TOKEN, "method": "oauth"}, ValueError),
        ({"method": "oauth"}, ValueError),
        ({"api_key": "   "}, ValueError),
        ({}, ValueError),
        ({"api_key": 7}, TypeError),
        ({"api_key": TOKEN, "method": "password"}, ValueError),
    ],
    ids=["key-and-oauth", "oauth", "blank", "no-key", "not-a-str", "other-method"],
)


@_REFUSED
def test_dc1_a_wrong_connect_raises_and_keeps_the_token_of_before(
    options: dict[str, Any], error: type[Exception]
) -> None:
    """DC-1 (f): each wrong connect raises; a connect that is refused after a good one keeps the
    header of before; no error text has the token."""
    requests: list[httpx.Request] = []
    with recording_client(catalogue_engine, requests) as door:
        with pytest.raises(error) as refused:
            door.connect("syfthub", **options)
        assert door._source_connection.header() is None
        door.connect("syfthub", api_key=TOKEN)
        with pytest.raises(error) as again:
            door.connect("syfthub", **options)

        assert door._source_connection.header() == VALUE

    assert requests == []
    for text in (str(refused.value), str(again.value)):
        _no_secret(text)


@_REFUSED
def test_dc1_the_async_connect_refuses_the_same_values(
    options: dict[str, Any], error: type[Exception]
) -> None:
    """DC-1 (f), async: the same refusals, and no request."""
    requests: list[httpx.Request] = []

    async def connect() -> None:
        async with async_recording_client(ok, requests) as door:
            await door.connect("syfthub", **options)

    with pytest.raises(error) as info:
        asyncio.run(connect())

    _no_secret(str(info.value))
    assert requests == []


@pytest.mark.parametrize(
    "options",
    [{"method": "oauth"}, {"api_key": TOKEN, "method": "oauth"}, {}, {"method": "api_key"}],
    ids=["oauth", "key-and-oauth", "no-key", "api-key-and-no-key"],
)
def test_dc1_the_module_connect_refuses_oauth_and_no_key(
    options: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """DC-1 (f): sf.connect("syfthub", method="oauth") and a call with no key raise ValueError."""
    requests: list[httpx.Request] = []
    with recording_client(catalogue_engine, requests) as door:
        monkeypatch.setattr(_default_client, "_client", door)
        with pytest.raises(ValueError) as info:
            sf.connect("syfthub", **options)

        assert door._source_connection.header() is None

    _no_secret(str(info.value))
    assert requests == []


def test_dc1_connections_list_is_not_read_by_connect_or_disconnect() -> None:
    """DC-1 (g): the SyftHub connect and disconnect read no connection list of the Engine."""
    requests: list[httpx.Request] = []
    with recording_client(catalogue_engine, requests) as door:
        door.connect("syfthub", api_key=TOKEN)
        door.disconnect("syfthub")
        door.connect("syfthub", api_key=TOKEN)

    assert requests == []


# --- DC-2: the header on POST /runs of a run that reads a source (PD59) ------------------------


def _check_value(value: str) -> None:
    host, payload = _decoded(value)
    assert value == VALUE
    assert host == SYFTHUB_HOST == HOST
    assert payload["target_identity"] == SYFTHUB_HOST
    assert payload["credential_value"] == TOKEN


def test_dc2_an_attached_and_a_detached_run_send_the_header_on_post_runs_only() -> None:
    """DC-2: POST /runs has the header of spec D6 with the host syfthub.openmined.org; the body,
    the follow, the result read and each read of the Engine have no token."""
    seen: list[httpx.Request] = []
    script, results = one_candidate(_source_body())
    engine = Engine(document(SYFTHUB_SOURCE), document(SYFTHUB_SOURCE))
    with run_engine(script, results) as stub:
        with _wired(stub, engine, seen, connected=True) as wired:
            report = wired.evaluate(_source_recipe(), benchmark="fixture", progress=False)
            wired.evaluate(_source_recipe(), benchmark="fixture", detach=True)

    assert len(report.candidates) == 1
    posts = _lower(stub.state.post_headers)
    assert len(posts) == 2
    for headers in posts:
        _check_value(headers["url4-auth-token"])
    _no_secret(json.dumps(stub.state.registered))
    assert stub.state.follow_headers and stub.state.fetch_headers
    for headers in _stub_headers(stub):
        assert "url4-auth-token" not in headers
        _no_secret(json.dumps(headers))
    assert seen
    _no_header(seen)


def test_dc2_a_second_try_of_post_runs_sends_the_header_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DC-2: the first POST /runs is lost; the retry layer sends it again with the header."""
    layers: list[_ResetFirstPost] = []

    def retrying(inner: httpx.BaseTransport) -> RetryingTransport:
        layers.append(_ResetFirstPost(inner))
        return RetryingTransport(layers[-1], sleep=lambda _seconds: None)

    monkeypatch.setattr(engine_transport, "RetryingTransport", retrying)
    with run_engine([], {}) as stub:
        with _wired(stub, Engine(document(SYFTHUB_SOURCE)), [], connected=True) as wired:
            wired.evaluate(_source_recipe(), benchmark="fixture", detach=True)

    [layer] = layers
    assert len(layer.posts) == 2
    assert [request.headers[SOURCE_AUTH_HEADER] for request in layer.posts] == [VALUE] * 2
    assert layer.posts[0].content == layer.posts[1].content
    assert [headers["url4-auth-token"] for headers in _lower(stub.state.post_headers)] == [VALUE]


def test_dc2_the_async_client_sends_the_header_on_each_post_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DC-2, async: an attached run, a detached run, and a second try of POST /runs."""
    layers: list[_AsyncResetFirstPost] = []

    def retrying(inner: httpx.AsyncBaseTransport) -> RetryingAsyncTransport:
        layers.append(_AsyncResetFirstPost(inner))
        return RetryingAsyncTransport(layers[-1], sleep=_no_wait)

    monkeypatch.setattr(engine_transport, "RetryingAsyncTransport", retrying)
    seen: list[httpx.Request] = []
    script, results = one_candidate(_source_body())

    async def evaluate(stub: RunEngine) -> None:
        engine = Engine(document(SYFTHUB_SOURCE), document(SYFTHUB_SOURCE))
        async with _async_wired(stub, engine, seen) as wired:
            await wired.connect("syfthub", api_key=TOKEN)
            await wired.evaluate(_source_recipe(), benchmark="fixture", progress=False)
            await wired.evaluate(_source_recipe(), benchmark="fixture", detach=True)

    with run_engine(script, results) as stub:
        asyncio.run(evaluate(stub))

    posts = _lower(stub.state.post_headers)
    assert [headers["url4-auth-token"] for headers in posts] == [VALUE, VALUE]
    [layer] = layers
    assert [request.headers[SOURCE_AUTH_HEADER] for request in layer.posts] == [VALUE] * 3
    _no_secret(json.dumps(stub.state.registered))
    for headers in _stub_headers(stub):
        assert "url4-auth-token" not in headers
    _no_header(seen)


def test_dc2_the_module_function_sends_the_header(monkeypatch: pytest.MonkeyPatch) -> None:
    """DC-2: sf.evaluate on the default client of sf.connect sends the header, also detached."""
    seen: list[httpx.Request] = []
    script, results = one_candidate(_source_body())
    engine = Engine(document(SYFTHUB_SOURCE), document(SYFTHUB_SOURCE))
    with run_engine(script, results) as stub:
        with _wired(stub, engine, seen) as wired:
            monkeypatch.setattr(_default_client, "_client", wired)
            sf.connect("syfthub", api_key=TOKEN)
            sf.evaluate(_source_recipe(), benchmark="fixture", progress=False)
            sf.evaluate(_source_recipe(), benchmark="fixture", detach=True)

    posts = _lower(stub.state.post_headers)
    assert [headers["url4-auth-token"] for headers in posts] == [VALUE, VALUE]
    _no_secret(json.dumps(stub.state.registered))
    _no_header(seen)


# --- DC-3: a connected client and a request that cannot read a source (PD59) -------------------


def test_dc3_a_plain_recipe_on_a_connected_client_sends_no_header() -> None:
    """DC-3: an attached run, a detached run and a linked URL4 with no source send no header and
    read no capability.

    WHY this row: it fails when the runner sends the token of the connection for each run
    (the rule "only for a request that can read a source" of PD59).
    """
    seen: list[httpx.Request] = []
    script, results = one_candidate(_source_body())
    engine = Engine()
    with run_engine(script, results) as stub:
        with _wired(stub, engine, seen, connected=True) as wired:
            wired.evaluate(_plain_recipe(), benchmark="fixture", progress=False)
            wired.evaluate(_plain_recipe(), benchmark="fixture", detach=True)
            wired.evaluate(linked(_plain_recipe()), detach=True)

    posts = _lower(stub.state.post_headers)
    assert len(posts) == 3
    assert all("url4-auth-token" not in headers for headers in posts)
    assert all("url4-auth-token" not in headers for headers in _stub_headers(stub))
    assert CAPABILITIES not in engine.log
    _no_header(seen)


def test_dc3_the_async_client_sends_no_header_for_a_plain_recipe() -> None:
    """DC-3, async: the async runner keeps the same rule."""
    seen: list[httpx.Request] = []
    engine = Engine()

    async def evaluate(stub: RunEngine) -> None:
        async with _async_wired(stub, engine, seen) as wired:
            await wired.connect("syfthub", api_key=TOKEN)
            await wired.evaluate(_plain_recipe(), benchmark="fixture", detach=True)
            await wired.evaluate(linked(_plain_recipe()), detach=True)

    with run_engine([], {}) as stub:
        asyncio.run(evaluate(stub))

    posts = _lower(stub.state.post_headers)
    assert len(posts) == 2
    assert all("url4-auth-token" not in headers for headers in posts)
    assert CAPABILITIES not in engine.log
    _no_header(seen)


def test_dc3_a_chat_with_no_source_on_a_connected_client_sends_no_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DC-3: client.chat with a recipe with no source and with a gateway id, and recipe.chat of a
    plain recipe, send no header and read no capability."""
    requests: list[httpx.Request] = []
    door = _install(monkeypatch, _chat_engine_with(SYFTHUB_SOURCE), requests, connected=True)
    try:
        door.chat.completions.create("Hi", model=sf.Model("openrouter/a"))
        door.chat.completions.create("Hi", model="openrouter/a")
        _plain_recipe().chat.completions.create("Hi")
        sf.chat.completions.create("Hi", model=sf.Model("openrouter/a"))
    finally:
        door.close()

    assert len(_chats(requests)) == 4
    assert "/v1/capabilities" not in [request.url.path for request in requests]
    _no_header(requests)


def test_dc3_the_async_chat_with_no_source_sends_no_header() -> None:
    """DC-3, async: the async client.chat with no source sends no header."""
    requests: list[httpx.Request] = []

    async def chat() -> None:
        async with async_recording_client(catalogue_engine, requests) as door:
            await door.connect("syfthub", api_key=TOKEN)
            await door.chat.completions.create("Hi", model=sf.Model("openrouter/a"))
            await door.chat.completions.create("Hi", model="openrouter/a")

    asyncio.run(chat())

    assert len(_chats(requests)) == 2
    _no_header(requests)


# --- DC-4: a source and no connection (PD60, PD61) -----------------------------------------------


def _needs_connect(info: pytest.ExceptionInfo[ValueError]) -> None:
    assert CONNECT_TEXT in str(info.value)
    _no_secret(str(info.value))


def test_dc4_evaluate_of_a_source_with_no_connection_raises_before_a_request_that_spends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DC-4: the Client, sf.evaluate and the async Client raise the error of PD60 after the free
    benchmark read only; a linked URL4 raises before each request."""
    engine = Engine(document(SYFTHUB_SOURCE))
    with client(engine) as door:
        with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)) as info:
            door.evaluate(_source_recipe(), benchmark="fixture")
        _needs_connect(info)
        assert engine.log == [BENCHMARK]
        monkeypatch.setattr(_default_client, "_client", door)
        with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)) as info:
            sf.evaluate(_source_recipe(), benchmark="fixture")
        _needs_connect(info)
        assert engine.log == [BENCHMARK] * 2
        with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)):
            door.evaluate(linked(_source_recipe()))

    assert engine.log == [BENCHMARK] * 2

    async def evaluate() -> None:
        async with async_client(engine) as door:
            await door.evaluate(_source_recipe(), benchmark="fixture")

    with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)) as info:
        asyncio.run(evaluate())
    _needs_connect(info)
    assert engine.log == [BENCHMARK] * 3
    assert not any(line.startswith("register") for line in engine.log)


def test_dc4_recipe_chat_of_a_source_with_no_connection_sends_no_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DC-4: recipe.chat of a recipe with a source and no connection raises before each request."""
    requests: list[httpx.Request] = []
    door = _install(monkeypatch, _chat_engine_with(SYFTHUB_SOURCE), requests)
    try:
        with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)) as info:
            _source_recipe().chat.completions.create("Hi")
    finally:
        door.close()

    _needs_connect(info)
    assert requests == []


def test_dc4_fetch_with_no_connection_sends_no_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """DC-4: sf.DataSource(...).fetch() on a default client with no connection raises before each
    request."""
    engine = Root((), capabilities=(document(SYFTHUB_SOURCE),))
    with sf.Client(
        engine_url="http://engine.test",
        scoreboard_url="http://scoreboard.test",
        http_transport=httpx.MockTransport(engine),
        save_results=False,
    ) as door:
        monkeypatch.setattr(_default_client, "_client", door)
        with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)) as info:
            sf.DataSource("syfthub/nasa/news", query="q").fetch()

    _needs_connect(info)
    assert engine.requests == []
    assert engine.log == []


# --- DC-5: capture and replay (PD60) ----------------------------------------------------------


def test_dc5_capture_with_a_source_is_refused_on_a_connected_client() -> None:
    """DC-5: a source and capture=True raise before a request that spends, also when connected."""
    engine = Engine(document(SYFTHUB_SOURCE))
    with client(engine) as door:
        door.connect("syfthub", api_key=TOKEN)
        with pytest.raises(ValueError, match=re.escape(SOURCE_NO_CAPTURE)):
            door.evaluate(_source_recipe(), benchmark="fixture", capture=True)

    assert engine.log == [BENCHMARK]

    async def evaluate() -> None:
        async with async_client(engine) as door:
            await door.connect("syfthub", api_key=TOKEN)
            await door.evaluate(_source_recipe(), benchmark="fixture", capture=True)

    with pytest.raises(ValueError, match=re.escape(SOURCE_NO_CAPTURE)):
        asyncio.run(evaluate())
    assert engine.log == [BENCHMARK] * 2


_REPLAYS = pytest.mark.parametrize(
    "replay", [{"pinned_cache": "copy"}, {"score_id": "score-1"}], ids=["pinned", "score"]
)


@_REPLAYS
def test_dc5_a_replay_on_a_connected_client_raises_nothing_and_gets_no_token(
    replay: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """DC-5: a replay skips the source checks; the replay gets no keyword of a source and no
    request goes from the door."""
    sentinel = object()
    calls: list[dict[str, Any]] = []

    def replay_sync(*_args: object, **kwargs: Any) -> object:
        calls.append(kwargs)
        return sentinel

    async def replay_async(*_args: object, **kwargs: Any) -> object:
        calls.append(kwargs)
        return sentinel

    monkeypatch.setattr(_replay, "replay_sync", replay_sync)
    monkeypatch.setattr(_replay, "replay_async", replay_async)
    engine = Engine()
    with client(engine) as door:
        door.connect("syfthub", api_key=TOKEN)
        assert door.evaluate(**cast(Any, replay)) is sentinel
        monkeypatch.setattr(_default_client, "_client", door)
        assert sf.evaluate(**cast(Any, replay)) is sentinel

    async def evaluate() -> object:
        async with async_client(engine) as door:
            await door.connect("syfthub", api_key=TOKEN)
            return await door.evaluate(**cast(Any, replay))

    assert asyncio.run(evaluate()) is sentinel
    assert len(calls) == 3
    assert all(not key.startswith("source") for call in calls for key in call)
    for call in calls:
        _no_secret(repr(call))
    assert engine.log == []


# --- DC-6: the Hub host of the header (PD58, A29) -----------------------------------------------


def test_dc6_the_host_setting_goes_into_the_header(monkeypatch: pytest.MonkeyPatch) -> None:
    """DC-6: SCREAMINGFACE_SYFTHUB_HOST, read at connect, is the host of the header and its
    target_identity."""
    monkeypatch.setenv(SYFTHUB_HOST_ENV, "hub.test:8443")
    requests: list[httpx.Request] = []
    with recording_client(ok, requests) as door:
        door.connect("syfthub", api_key=TOKEN)
        door.chat.completions.create("Hi", model=RECIPE)

    [request] = requests
    value = request.headers[SOURCE_AUTH_HEADER]
    host, payload = _decoded(value)
    assert value.startswith("hub.test:8443:")
    assert value == source_auth("hub.test:8443", TOKEN)
    assert host == "hub.test:8443"
    assert payload["target_identity"] == "hub.test:8443"


def test_dc6_the_setting_is_read_at_connect_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """DC-6: a change of the setting after connect does not change the header."""
    with recording_client(catalogue_engine, []) as door:
        door.connect("syfthub", api_key=TOKEN)
        monkeypatch.setenv(SYFTHUB_HOST_ENV, "hub.test:8443")

        assert door._source_connection.header() == VALUE
        door.connect("syfthub", api_key=TOKEN)
        assert door._source_connection.header() == source_auth("hub.test:8443", TOKEN)


@pytest.mark.parametrize("value", ["https://hub.test", "hub.test/api", "hub test", ""])
def test_dc6_a_value_that_is_not_a_host_raises_at_connect(
    value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DC-6: a wrong setting raises at connect; the text names the variable and not the token."""
    monkeypatch.setenv(SYFTHUB_HOST_ENV, value)
    requests: list[httpx.Request] = []
    with recording_client(catalogue_engine, requests) as door:
        with pytest.raises(ValueError) as info:
            door.connect("syfthub", api_key=TOKEN)

        assert door._source_connection.header() is None

    assert "SCREAMINGFACE_SYFTHUB_HOST" in str(info.value)
    _no_secret(str(info.value))
    assert requests == []


@pytest.mark.parametrize(
    ("host", "token", "text"),
    [("https://hub.test", TOKEN, "must be a host"), (HOST, "   ", "must not be blank")],
    ids=["not-a-host", "blank-token"],
)
def test_dc6_the_header_maker_refuses_a_wrong_host_or_a_blank_token(
    host: str, token: str, text: str
) -> None:
    """DC-6 (unit): source_auth refuses a host with a scheme and a blank token; no text has the
    token."""
    with pytest.raises(ValueError, match=text) as info:
        source_auth(host, token)

    _no_secret(str(info.value))


# --- DC-7: recipe.chat (PD59) -------------------------------------------------------------------


def test_dc7_recipe_chat_sends_the_header_plain_and_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    """DC-7: recipe.chat of a recipe with a source sends the header, plain and stream; the body has
    no token."""
    requests: list[httpx.Request] = []
    door = _install(monkeypatch, _chat_engine_with(SYFTHUB_SOURCE), requests, connected=True)
    try:
        _source_recipe().chat.completions.create("Hi")
        list(_source_recipe().chat.completions.create("Hi", stream=True))
        sf.chat.completions.create("Hi", model=_source_recipe())
    finally:
        door.close()

    chats = _chats(requests)
    assert len(chats) == 3
    assert [request.headers[SOURCE_AUTH_HEADER] for request in chats] == [VALUE] * 3
    for request in requests:
        _no_secret(request.content.decode())
        _no_secret(str(request.url))
    _no_header([request for request in requests if request.url.path != CHAT_PATH])


# --- DC-8: URL4 text (PD59, PD60) ---------------------------------------------------------------

_SOURCE_URL4 = compile_candidate(_source_recipe()).url4


@pytest.mark.parametrize("text", [RECIPE, _SOURCE_URL4], ids=["readme", "compiled"])
def test_dc8_text_that_calls_the_route_sends_the_header(text: str) -> None:
    """DC-8 (a, b): URL4 text with a call of /syfthub sends the header of the connection.

    WHY an Engine with the capability: the compiled text has the source metadata, so the call asks
    for the capability of the source first (PD42).
    """
    requests: list[httpx.Request] = []
    with recording_client(_chat_engine_with(SYFTHUB_SOURCE), requests) as door:
        door.connect("syfthub", api_key=TOKEN)
        door.chat.completions.create("Hi", model=text)

    [chat] = _chats(requests)
    assert chat.headers[SOURCE_AUTH_HEADER] == VALUE
    assert sent_body(chat)["model"] == text


@pytest.mark.parametrize(
    "text",
    [compile_candidate(sf.Model("openrouter/a")).url4, "openrouter/a"],
    ids=["no-route", "gateway-id"],
)
def test_dc8_text_with_no_call_of_the_route_sends_no_header(text: str) -> None:
    """DC-8 (c): text with no call of /syfthub and a gateway id send no header."""
    requests: list[httpx.Request] = []
    with recording_client(catalogue_engine, requests) as door:
        door.connect("syfthub", api_key=TOKEN)
        door.chat.completions.create("Hi", model=text)

    assert len(_chats(requests)) == 1
    _no_header(requests)


def test_dc8_text_that_does_not_parse_sends_no_header() -> None:
    """DC-8 (d): text that starts with "(" and does not parse calls nothing, so no header goes."""
    text = "(/syfthub(nasa/news"
    requests: list[httpx.Request] = []
    with recording_client(catalogue_engine, requests) as door:
        door.connect("syfthub", api_key=TOKEN)
        door.chat.completions.create("Hi", model=text)

    assert calls_source_route(text) is False
    assert len(_chats(requests)) == 1
    _no_header(requests)


def test_dc8_text_that_calls_the_route_with_no_connection_raises() -> None:
    """DC-8 (e): the error of DC-4, before each request; also on the async client."""
    requests: list[httpx.Request] = []
    with recording_client(catalogue_engine, requests) as door:
        with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)) as info:
            door.chat.completions.create("Hi", model=RECIPE)

    _needs_connect(info)

    async def chat() -> None:
        async with async_recording_client(catalogue_engine, requests) as door:
            await door.chat.completions.create("Hi", model=RECIPE)

    with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)):
        asyncio.run(chat())
    assert requests == []


def test_dc8_an_evaluation_url4_with_a_source_runs_with_the_header() -> None:
    """DC-8 (f): a linked URL4 with a source Candidate sends the header, sync and async."""
    url4 = linked(_source_recipe())

    async def evaluate(stub: RunEngine) -> None:
        async with _async_wired(stub, Engine(document(SYFTHUB_SOURCE)), []) as wired:
            await wired.connect("syfthub", api_key=TOKEN)
            await wired.evaluate(url4, detach=True)

    with run_engine([], {}) as stub:
        with _wired(stub, Engine(document(SYFTHUB_SOURCE)), [], connected=True) as wired:
            wired.evaluate(url4, detach=True)
        asyncio.run(evaluate(stub))

    posts = _lower(stub.state.post_headers)
    assert [headers["url4-auth-token"] for headers in posts] == [VALUE, VALUE]
    _no_secret(json.dumps(stub.state.registered))


_CALLS = [
    pytest.param(RECIPE, id="readme-recipe"),
    pytest.param(_SOURCE_URL4, id="compiled-recipe"),
    pytest.param("(/syfthub)!'x'", id="bare-route"),
    pytest.param("(/syfthub?q=x)!'y'", id="route-with-a-query"),
    pytest.param("('alpha','beta')*(r:0:/syfthub(nasa/news)!'$item')!'$r'", id="iteration-body"),
    pytest.param(
        "('alpha','beta')*()!'(/syfthub(nasa/news)!\"$item\")!\"x\"'", id="iteration-intent"
    ),
    pytest.param(
        "(('alpha','beta')*()!'X $item')!'(/syfthub(nasa/news)!\"q\")!\"x\"'",
        id="iteration-reducer",
    ),
    pytest.param("('(/syfthub(nasa/news)!\"q\")!\"x\"')!'x'", id="nested-text-literal"),
    pytest.param(
        "(a:0.0:/openrouter/a(/syfthub(nasa/news)!'$input')!'$input')!'$a'",
        id="local-call-context",
    ),
    pytest.param(
        "('(not closed', '(/syfthub(nasa/news)!\"q\")!\"x\"')!'x'",
        id="a-broken-literal-before-a-call",
    ),
]

_NO_CALLS = [
    pytest.param("(a:0.0:/openrouter/a(@/syfthub(nasa/news)!'$input')!'$input')!'$a'", id="at"),
    pytest.param("(/syfthubx(nasa/news)!'q')!'x'", id="syfthubx"),
    pytest.param("(/syfthub/x(nasa/news)!'q')!'x'", id="syfthub-slash-x"),
    pytest.param("($syfthub)!'x'", id="dollar-path"),
    pytest.param("(/openrouter/a(hi)!'$input')!'x'", id="no-route"),
    pytest.param("('alpha','beta')*()!'X $item'", id="iteration-with-no-route"),
    pytest.param("('use /syfthub(nasa/news) please')!'x'", id="route-in-prompt-text"),
    pytest.param("('(not closed')!'x'", id="broken-text-literal"),
]


@pytest.mark.parametrize("text", _CALLS)
def test_dc8_calls_source_route_finds_a_call_at_each_depth(text: str) -> None:
    """DC-8 (unit): a call of /syfthub at the top, in an iteration body, intent or reducer, in a
    nested text literal and in a local call context."""
    build(text)

    assert calls_source_route(text) is True


@pytest.mark.parametrize("text", _NO_CALLS)
def test_dc8_calls_source_route_finds_no_call(text: str) -> None:
    """DC-8 (unit): a context with "@", another route, a $-path and plain text are not a call."""
    build(text)

    assert calls_source_route(text) is False


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("openrouter/a", id="gateway-id"),
        pytest.param("/syfthub(nasa/news)!'q'", id="no-parenthesis-first"),
        pytest.param("(/syfthub(nasa/news", id="does-not-parse"),
        pytest.param("(" * 5000 + "x" + ")" * 5000, id="deep"),
    ],
)
def test_dc8_text_that_is_not_an_expression_calls_nothing(text: str) -> None:
    """DC-8 (unit): a gateway id, text that does not parse and very deep text are not a call."""
    assert calls_source_route(text) is False


def test_dc8_a_recursion_error_is_not_a_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """DC-8 (unit): text whose parse raises RecursionError calls nothing."""
    from screamingface._inference import source_route

    def deep(_text: str) -> object:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(source_route, "build", deep)

    assert calls_source_route(RECIPE) is False


def test_dc8_the_route_is_the_route_of_the_provider() -> None:
    """DC-8 (unit): the route of the walk is the route of the provider syfthub."""
    assert SYFTHUB_ROUTE == PROVIDERS["syfthub"].route


_PARITY_TEXTS = [
    text
    for text in (str(row.values[0]) for row in (*_CALLS, *_NO_CALLS))
    if text.lstrip().startswith("(")
]


@pytest.mark.parametrize("text", _PARITY_TEXTS)
def test_dc8_the_route_walk_agrees_with_the_engine_walk(text: str) -> None:
    """DC-8 (parity): the SDK walk and the Engine walk agree on a call of the route."""
    from screamingface_engine.benchmarks.expression_routes import local_route_paths

    assert calls_source_route(text) == (SYFTHUB_ROUTE in local_route_paths(text))


# --- DC-9: DataSource.fetch() (PD61) ------------------------------------------------------------


def test_dc9_fetch_has_no_keyword_and_uses_the_default_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DC-9: fetch() has only self; on a connected default client the root GET sends the header."""
    assert list(inspect.signature(sf.DataSource.fetch).parameters) == ["self"]
    engine = Root((), httpx.Response(200, text="[1] doc"), capabilities=(document(SYFTHUB_SOURCE),))
    with sf.Client(
        engine_url="http://engine.test",
        scoreboard_url="http://scoreboard.test",
        http_transport=httpx.MockTransport(engine),
        save_results=False,
    ) as door:
        monkeypatch.setattr(_default_client, "_client", door)
        sf.connect("syfthub", api_key=TOKEN)
        text = sf.DataSource("syfthub/nasa/news", query="q").fetch()

    assert text == "[1] doc"
    assert engine.log == [CAPABILITIES, MINT, ROOT]
    [root] = engine.root_requests
    assert root.headers[SOURCE_AUTH_HEADER] == VALUE
    _no_header([request for request in engine.requests if request is not root])


# --- DC-10: no text form has the token (PD62) ---------------------------------------------------


def test_dc10_the_token_is_in_no_text_form_no_log_line_and_no_saved_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """DC-10: an attached run that saves its results and a detached run keep no part of a token
    in a text form, a log line, an error text or a saved file."""
    monkeypatch.setenv("SCREAMINGFACE_RESULTS_DIR", str(tmp_path))
    caplog.set_level(logging.DEBUG)
    script, results = one_candidate(_source_body())
    engine = Engine(document(SYFTHUB_SOURCE), document(SYFTHUB_SOURCE))
    with run_engine(script, results) as stub:
        with _wired(stub, engine, [], save_results=True) as wired:
            connection = wired.connect("syfthub", api_key=TOKEN)
            source_engine = wired._source_engine()
            report = wired.evaluate(_source_recipe(), benchmark="fixture", progress=False)
            run = wired.evaluate(_source_recipe(), benchmark="fixture", detach=True)
            shown = [
                repr(wired),
                str(wired),
                repr(connection),
                str(connection),
                repr(wired._source_connection),
                str(wired._source_connection),
                repr(source_engine),
            ]

    with client(Engine(document(SYFTHUB_SOURCE))) as door:
        with pytest.raises(ValueError) as missing:
            door.evaluate(_source_recipe(), benchmark="fixture")
        door.connect("syfthub", api_key="a-good-token")
        monkeypatch.setenv(SYFTHUB_HOST_ENV, "https://hub.test")
        with pytest.raises(ValueError) as wrong_host:
            door.connect("syfthub", api_key=TOKEN)

    assert _lower(stub.state.post_headers)[0]["url4-auth-token"] == VALUE
    assert _files(tmp_path), "the attached run saves its result"
    shown += [repr(report), str(report), repr(run), str(run), report.to_json(), caplog.text]
    shown += [str(missing.value), repr(missing.value), str(wrong_host.value)]
    for text in shown:
        _no_secret(text)
    for path in _files(tmp_path):
        _no_secret(path.read_bytes().decode("utf-8", errors="replace"))


def test_dc10_the_source_connection_shows_only_its_state() -> None:
    """DC-10: the repr of the connection names only whether it has a token."""
    connection = SourceConnection()
    assert repr(connection) == "SourceConnection(connected=False)"
    connection.connect(TOKEN, None)
    assert repr(connection) == "SourceConnection(connected=True)"


# --- DC-11: sf.configure makes a client with no token (PD62) ------------------------------------


def test_dc11_a_new_default_client_of_configure_has_no_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DC-11: sf.configure does not copy the token; a source run and a source chat then raise."""
    first = Engine(document(SYFTHUB_SOURCE))
    old = client(first)
    old.connect("syfthub", api_key=TOKEN)
    monkeypatch.setattr(_default_client, "_client", old)
    engine = Engine(document(SYFTHUB_SOURCE))
    made: list[sf.Client] = []

    def offline(**kwargs: Any) -> sf.Client:
        made.append(
            sf.Client(
                **kwargs,
                http_transport=httpx.MockTransport(engine),
                run_transport=Port(engine.log),
                save_results=False,
            )
        )
        return made[-1]

    monkeypatch.setattr(_default_client, "Client", offline)
    try:
        new = sf.configure(engine_url="http://engine.test", scoreboard_url="http://scoreboard.test")

        assert made == [new]
        assert old.closed
        assert new._source_connection.header() is None
        with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)):
            sf.evaluate(_source_recipe(), benchmark="fixture")
        with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)):
            _source_recipe().chat.completions.create("Hi")
    finally:
        for each in made:
            each.close()

    assert first.log == []
    assert not any(line.startswith("register") for line in engine.log)
    assert CAPABILITIES not in engine.log


# --- DC-12: the public surface (PD59, PD61) -----------------------------------------------------

_DOORS: list[Callable[..., Any]] = [
    sf.Client.evaluate,
    sf.AsyncClient.evaluate,
    sf.evaluate,
    inference.Completions.create,
    inference.AsyncCompletions.create,
    inference.RecipeCompletions.create,
    type(sf.chat.completions).create,
    sf.DataSource.fetch,
]


@pytest.mark.parametrize("door", _DOORS, ids=lambda door: door.__qualname__)
def test_dc12_no_door_has_a_keyword_of_a_source(door: Callable[..., Any]) -> None:
    """DC-12 (a): the token goes only through connect; no door has a keyword of a source."""
    names = list(inspect.signature(door).parameters)

    assert names
    assert not [name for name in names if name.startswith("source")]


def test_dc12_datasource_and_request_are_public_and_fetch_has_only_self() -> None:
    """DC-12 (b): sf.DataSource and sf.REQUEST are public; fetch() has no keyword."""
    assert {"DataSource", "REQUEST"} <= set(sf.__all__)
    assert list(inspect.signature(sf.DataSource.fetch).parameters) == ["self"]
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    members = snapshot["screamingface"]["exports"]["DataSource"]["members"]
    assert members["fetch"] == "method (self) -> 'str'"


def test_dc12_the_snapshot_has_only_the_source_names_of_today() -> None:
    """DC-12 (c): the snapshot has the two source names of the reports and no keyword of a token."""
    text = SNAPSHOT.read_text(encoding="utf-8")

    assert set(re.findall(r"\bsource_\w+", text)) == {"source_revision", "source_url"}


# --- DC-13: the Engine reads the value (spec D6) --------------------------------------------------


@pytest.mark.parametrize(
    ("setting", "host"),
    [(None, SYFTHUB_HOST), ("Hub.Test:8443", "hub.test:8443")],
    ids=["default", "setting"],
)
def test_dc13_the_engine_parser_reads_the_value_of_connect(
    setting: str | None, host: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DC-13: the header parser of the Engine reads the value that connect makes.

    WHY the Engine parser: the Engine is the authority for the header (as ST-10).
    """
    from screamingface_engine.source_credentials import parse_source_credentials

    if setting is not None:
        monkeypatch.setenv(SYFTHUB_HOST_ENV, setting)
    with recording_client(catalogue_engine, []) as door:
        door.connect("syfthub", api_key=TOKEN)
        value = door._source_connection.header()

    assert value is not None
    assert parse_source_credentials([value]) == {host: TOKEN}
