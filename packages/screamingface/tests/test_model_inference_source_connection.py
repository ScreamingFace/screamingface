"""ST rows that stay after unit U14: the header of a connected client on a chat call (spec D15,
D17.1; plan U9, U14).

FEATURE: SyftHub sources in a chat call (docs/spec/2026-12-03-syfthub-search-route.md, D15 and
D17.1).

STORY: as an SDK user, I query a SyftHub source from a chat recipe. I connect my client to the
Hub one time with `connect("syfthub", api_key=...)`. Each chat call whose URL4 text calls the
route `/syfthub` sends my token in the header, and the token is never in the recipe text or in the
request body. A call with no such route sends no header.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterator

import httpx
import pytest
from _chat_engine import (
    CHAT_PATH,
    answers,
    catalogue_engine,
    envelope,
    fake_time,
    ok,
    recording_client,
    reply_body,
    sent_body,
    sse,
)
from _chat_stream import async_recording_client
from _router_capability_fixtures import document
from _source_connection_support import HOST, TOKEN, VALUE, _decoded, _secrets

import screamingface as sf
from screamingface import _default_client
from screamingface._evaluation.capability_requirements import SYFTHUB_SOURCE
from screamingface._evaluation.source_run import SOURCE_TOKEN_NEEDED
from screamingface._inference.request import chat_call, chat_headers
from screamingface._inference.source_auth import (
    SOURCE_AUTH_HEADER,
    SYFTHUB_HOST_ENV,
    source_auth,
)
from screamingface.errors import EngineCapabilityError, ExecutionError, PlanningError

# The README recipe of the Engine: two sources, then one model, in the form the chat route takes.
RECIPE = (
    "(model_1:0.0:/anthropic/claude-haiku-4-5("
    "/syfthub(nasa/news)!'$input', /syfthub(esa/news)!'$input'"
    ")!'Answer from the documents: $input')!'$model_1'"
)


@pytest.fixture(autouse=True)
def _default_hub(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test uses the default Hub host, whatever the shell of the test run sets."""

    monkeypatch.delenv(SYFTHUB_HOST_ENV, raising=False)


@pytest.fixture
def default(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[httpx.Request]]:
    """A recording client as the default client, with no SyftHub connection."""

    requests: list[httpx.Request] = []
    client = recording_client(catalogue_engine, requests)
    monkeypatch.setattr(_default_client, "_client", client)
    yield requests
    if not client.closed:
        client.close()


@pytest.fixture
def connected_default(default: list[httpx.Request]) -> list[httpx.Request]:
    """The default client of `default`, connected to SyftHub with `sf.connect`."""

    sf.connect("syfthub", api_key=TOKEN)
    return default


def _connected(client: sf.Client) -> sf.Client:
    """Connect `client` to SyftHub with TOKEN; this sends no request (PD57)."""

    client.connect("syfthub", api_key=TOKEN)
    return client


def test_the_header_has_the_host_and_the_four_keys_of_the_engine() -> None:
    """ST-1: the value is `<host>:<base64url JSON>` with the payload that the Engine reads."""
    requests: list[httpx.Request] = []
    with _connected(recording_client(ok, requests)) as client:
        client.chat.completions.create("What happened?", model=RECIPE)

    value = requests[0].headers[SOURCE_AUTH_HEADER]
    assert value == VALUE
    host, payload = _decoded(value)
    assert SOURCE_AUTH_HEADER == "URL4-Auth-Token"
    assert host == HOST
    assert payload == {
        "target_identity": HOST,
        "target_type": "http_source",
        "credential_type": "Bearer",
        "credential_value": TOKEN,
    }
    assert "=" not in value and "," not in value


def test_the_recipe_text_and_the_body_go_out_with_no_token() -> None:
    """ST-2: the model is the recipe text as it is; the token is in the header only."""
    requests: list[httpx.Request] = []
    with _connected(recording_client(ok, requests)) as client:
        client.chat.completions.create("What happened?", model=RECIPE)

    [request] = requests
    token, encoded = _secrets()
    assert sent_body(request)["model"] == RECIPE
    assert token not in request.content.decode() and encoded not in request.content.decode()
    assert token not in str(request.url) and encoded not in str(request.url)


def test_a_client_with_no_connection_sends_no_header_for_text_with_no_route() -> None:
    """ST-3: text with no call of `/syfthub` needs no connection and sends no header (PD59)."""
    requests: list[httpx.Request] = []
    with recording_client(catalogue_engine, requests) as client:
        client.chat.completions.create("Hello", model="openrouter/a")
        client.chat.completions.create("Hello", model=sf.Model("openrouter/a"))

    gateway, recipe = [r for r in requests if r.url.path == CHAT_PATH]
    assert sent_body(gateway)["model"] == "openrouter/a"
    assert SOURCE_AUTH_HEADER not in gateway.headers
    assert SOURCE_AUTH_HEADER not in recipe.headers


def test_the_header_goes_with_use_cache_false_and_with_a_stream() -> None:
    """ST-4: the header does not replace another header, and a stream call sends it too."""
    requests: list[httpx.Request] = []
    with _connected(recording_client(ok, requests)) as client:
        client.chat.completions.create("Hello", model=RECIPE, use_cache=False)
        list(client.chat.completions.create("Hello", model=RECIPE, stream=True))

    assert [r.headers[SOURCE_AUTH_HEADER] for r in requests] == [VALUE] * 2
    assert requests[0].headers["cache-control"] == "no-store"


def test_each_try_sends_the_header_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """ST-5: a second try is a new request, so it needs the token again."""
    fake_time(monkeypatch)
    requests: list[httpx.Request] = []
    handler = answers(
        envelope(503, "engine_busy", headers={"x-should-retry": "true"}), sse(reply_body())
    )
    with _connected(recording_client(handler, requests)) as client:
        reply = client.chat.completions.create("Hello", model=RECIPE, max_retries=1)

    assert reply.text == "Hello"
    assert [r.headers[SOURCE_AUTH_HEADER] for r in requests] == [VALUE] * 2


@pytest.mark.asyncio
async def test_the_async_client_sends_the_header() -> None:
    """ST-6: client.chat of an AsyncClient, plain and stream."""
    requests: list[httpx.Request] = []
    async with async_recording_client(ok, requests) as client:
        await client.connect("syfthub", api_key=TOKEN)
        await client.chat.completions.create("Hello", model=RECIPE)
        stream = await client.chat.completions.create("Hello", model=RECIPE, stream=True)
        async for _ in stream:
            pass

    assert [r.headers[SOURCE_AUTH_HEADER] for r in requests] == [VALUE] * 2


def test_the_module_sf_chat_sends_the_header(connected_default: list[httpx.Request]) -> None:
    """ST-7: sf.chat is the twin of client.chat for the default client of sf.connect."""
    sf.chat.completions.create("Hello", model=RECIPE)

    [chat] = [r for r in connected_default if r.url.path == CHAT_PATH]
    assert chat.headers[SOURCE_AUTH_HEADER] == VALUE


SOURCE = sf.DataSource("syfthub/nasa/news", query=sf.REQUEST)


def _source_recipe() -> sf.Recipe:
    return sf.Model("openrouter/a", context=[SOURCE])


def _source_engine(*ids: str) -> Callable[[httpx.Request], httpx.Response]:
    """The chat Engine of these tests, with a capability document that lists `ids`."""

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

    client = recording_client(handler, requests)
    if connected:
        _connected(client)
    monkeypatch.setattr(_default_client, "_client", client)
    return client


def test_client_chat_with_a_source_recipe_and_no_token_raises() -> None:
    """SE-6 (chat): client.chat with a source recipe and no token raises before any request."""
    requests: list[httpx.Request] = []
    with recording_client(_source_engine(SYFTHUB_SOURCE), requests) as client:
        with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)):
            client.chat.completions.create("Hello", model=_source_recipe())

    assert requests == []


def test_a_chat_recipe_with_a_source_asks_the_capability(monkeypatch: pytest.MonkeyPatch) -> None:
    """SE-8 (chat): a source recipe asks for the capability; an Engine without it refuses."""
    requests: list[httpx.Request] = []
    client = _install(monkeypatch, _source_engine("router-v1"), requests, connected=True)
    try:
        with pytest.raises(EngineCapabilityError):
            _source_recipe().chat.completions.create("Hello")
    finally:
        client.close()

    assert [r for r in requests if r.url.path == CHAT_PATH] == []
    assert [r.url.path for r in requests].count("/v1/capabilities") == 1


def test_a_chat_call_with_hand_written_url4_asks_no_capability() -> None:
    """SE-8 (chat): hand-written URL4 text with a SyftHub route asks no capability; the call of the
    route sends the header of the connection (PD59)."""
    requests: list[httpx.Request] = []
    with _connected(recording_client(ok, requests)) as client:
        client.chat.completions.create("Hello", model=RECIPE)

    assert [r.url.path for r in requests] == [CHAT_PATH]
    assert requests[0].headers[SOURCE_AUTH_HEADER] == VALUE


def test_a_recipe_with_no_source_asks_no_capability(monkeypatch: pytest.MonkeyPatch) -> None:
    """SE-8 (chat): on a connected client, a recipe with no source asks no capability and sends
    no header (PD59)."""
    requests: list[httpx.Request] = []
    client = _install(monkeypatch, _source_engine(SYFTHUB_SOURCE), requests, connected=True)
    try:
        sf.Model("openrouter/a").chat.completions.create("Hello")
    finally:
        client.close()

    assert "/v1/capabilities" not in [r.url.path for r in requests]
    [chat] = [r for r in requests if r.url.path == CHAT_PATH]
    assert SOURCE_AUTH_HEADER not in chat.headers


def test_endpoint_of_a_source_recipe_has_the_token_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review round of 2026-12-15 (replaces the rule of PD43): another OpenAI client must send
    the header too, so the endpoint values of a connected client have it. The text form of the
    endpoint hides the value. endpoint() asks the capability and makes no chat call."""
    requests: list[httpx.Request] = []
    client = _install(monkeypatch, _source_engine(SYFTHUB_SOURCE), requests, connected=True)
    try:
        endpoint = _source_recipe().chat.endpoint()
    finally:
        client.close()

    assert endpoint.headers[SOURCE_AUTH_HEADER] == VALUE
    assert not any(secret in repr(endpoint) for secret in (TOKEN, VALUE))
    paths = [r.url.path for r in requests]
    assert "/v1/capabilities" in paths
    assert CHAT_PATH not in paths


def test_endpoint_of_a_source_recipe_with_no_token_raises_before_a_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The same refusal as a chat call: without a connection each call of the other client
    would fail at the Engine with `syfthub_credential_missing`."""
    requests: list[httpx.Request] = []
    client = _install(monkeypatch, _source_engine(SYFTHUB_SOURCE), requests)
    try:
        with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)):
            _source_recipe().chat.endpoint()
    finally:
        client.close()

    assert requests == []


def test_endpoint_of_a_recipe_with_no_source_has_no_token_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[httpx.Request] = []
    client = _install(monkeypatch, _source_engine(SYFTHUB_SOURCE), requests, connected=True)
    try:
        endpoint = sf.Model("openrouter/a").chat.endpoint()
    finally:
        client.close()

    assert SOURCE_AUTH_HEADER not in endpoint.headers


@pytest.mark.asyncio
async def test_the_async_endpoint_of_a_source_recipe_has_the_token_header() -> None:
    requests: list[httpx.Request] = []
    async with async_recording_client(_source_engine(SYFTHUB_SOURCE), requests) as client:
        with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)):
            await client.chat.endpoint(_source_recipe())
        assert requests == []
        await client.connect("syfthub", api_key=TOKEN)
        endpoint = await client.chat.endpoint(_source_recipe())

    assert endpoint.headers[SOURCE_AUTH_HEADER] == VALUE


@pytest.mark.asyncio
async def test_the_async_client_refuses_a_source_recipe_with_no_token_and_sends_the_header() -> (
    None
):
    """SE-6/SE-10 (async): a client with no connection is refused before a request; after
    `connect` the same call sends the header."""
    requests: list[httpx.Request] = []
    async with async_recording_client(_source_engine(SYFTHUB_SOURCE), requests) as client:
        with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)):
            await client.chat.completions.create("Hello", model=_source_recipe())
        assert requests == []
        await client.connect("syfthub", api_key=TOKEN)
        await client.chat.completions.create("Hello", model=_source_recipe())

    [chat] = [r for r in requests if r.url.path == CHAT_PATH]
    assert chat.headers[SOURCE_AUTH_HEADER] == VALUE


@pytest.mark.parametrize("host", ["hub.test:8443", "localhost:8080", "[::1]:8080", "Hub.Test"])
def test_the_engine_reads_the_value_that_the_sdk_makes(host: str) -> None:
    """ST-10: the header parser of the Engine reads the value and gives the host and the token.

    WHY the Engine parser and not a copy of its rules: the Engine is the authority for the
    header, so a change of its rules must make this test fail.
    """
    from screamingface_engine.source_credentials import parse_source_credentials

    value = source_auth(host, TOKEN)

    assert parse_source_credentials([value]) == {host.lower(): TOKEN}


def test_the_token_is_in_no_repr_no_log_line_and_no_error_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """ST-11: the token leaves the SDK in the header only."""
    caplog.set_level(logging.DEBUG)
    token, encoded = _secrets()
    call = chat_call(
        RECIPE,
        messages=[{"role": "user", "content": "Hello"}],
        tools=None,
        stream=False,
        stream_options=None,
        use_cache=True,
        max_retries=0,
        timeout=None,
        source_auth=VALUE,
    )
    refusal = envelope(502, "syfthub_credential_refused", message="the Hub refused the token")
    requests: list[httpx.Request] = []
    with _connected(recording_client(answers(refusal), requests)) as client:
        with pytest.raises(ExecutionError) as info:
            client.chat.completions.create("Hello", model=RECIPE)

    shown = [repr(call), str(info.value), repr(info.value), caplog.text]
    assert requests[0].headers[SOURCE_AUTH_HEADER] == VALUE
    assert all(token not in text and encoded not in text for text in shown)
    assert SOURCE_AUTH_HEADER not in chat_headers(use_cache=True, source_auth=None)[0]


def test_a_refusal_of_the_route_gives_its_code_to_the_caller() -> None:
    """ST-12: the Engine answers 502 with the code of the route, or 400 for a bad header.

    Both calls use a connected client: with no connection, the SDK refuses the text that calls the
    route before a request (PD60).
    """
    missing = envelope(
        502,
        "syfthub_credential_missing",
        message="the request has no URL4-Auth-Token credential for the SyftHub Hub",
        headers={"x-should-retry": "false"},
    )
    malformed = envelope(400, "malformed_header", message="the URL4-Auth-Token header is malformed")
    requests: list[httpx.Request] = []
    with _connected(recording_client(answers(missing, malformed), requests)) as client:
        with pytest.raises(ExecutionError) as failed:
            client.chat.completions.create("Hello", model=RECIPE)
        with pytest.raises(PlanningError) as refused:
            client.chat.completions.create("Hello", model=RECIPE)

    assert (failed.value.code, failed.value.permanent) == ("syfthub_credential_missing", True)
    assert (refused.value.code, refused.value.permanent) == ("malformed_header", True)
    assert len(requests) == 2
