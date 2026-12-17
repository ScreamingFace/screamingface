"""SE rows that stay after unit U14: the header of a connected client on POST /runs (spec D16.5,
D16.6, D17.1; plan U10, U14).

FEATURE: SyftHub sources in a benchmark evaluation (docs/spec/2026-12-03-syfthub-search-route.md,
D16.5, D16.6 and D17.1; plan units U10 and U14).

STORY: as an SDK user, I run a benchmark evaluation of a recipe that reads a SyftHub source. I
connect my client to SyftHub one time with sf.connect("syfthub", api_key=...). The client sends my
Hub token to the Engine in one header of POST /runs, and never in a body, a text form, a log line
or a saved file.

Offline: the Engine is a mock or a local stub.
"""

from __future__ import annotations

import json
import re
from typing import Any, cast

import httpx
import pytest
from _router_capability_fixtures import (
    CAPABILITIES,
    Engine,
    Port,
    Reached,
    async_client,
    client,
    document,
    linked,
)
from _run_engine import RunEngine, one_candidate, run_engine
from _run_transport import RUN_ID
from _source_connection_support import (
    TOKEN,
    VALUE,
    _lower,
    _no_secret,
    _plain_recipe,
    _secrets,
    _source_body,
    _wired,
)
from test_run_transport import _candidate
from test_runs_wire import _SPEC, _record, _request

import screamingface as sf
from screamingface._core.retry import RetryingAsyncTransport, RetryingTransport
from screamingface._engine import runs as wire
from screamingface._engine.transport import AsyncUrl4CloudTransport, Url4CloudTransport
from screamingface._evaluation.capability_requirements import SYFTHUB_SOURCE
from screamingface._evaluation.source_run import (
    SOURCE_NO_CAPTURE,
    SOURCE_NO_REPLAY,
    SOURCE_TOKEN_NEEDED,
)
from screamingface._evaluation.url4 import evaluate_url4_sync
from screamingface._inference.source_auth import SOURCE_AUTH_HEADER
from screamingface._scoreboard.leaderboards import _submission
from screamingface.errors import EngineCapabilityError


@pytest.fixture(autouse=True)
def _default_hub(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each row uses the default Hub host: a value of the shell does not change the header."""

    monkeypatch.delenv("SCREAMINGFACE_SYFTHUB_HOST", raising=False)


def test_post_runs_sends_the_header_and_no_token_in_the_body() -> None:
    """SE-1 (wire): POST /runs sends the header; the body, the URL and the text hold no token."""
    seen: list[httpx.Request] = []
    wire.create_sync(
        _request(lambda _r: httpx.Response(201, json=_record()), seen), _SPEC, source_auth=VALUE
    )

    assert seen[0].headers[SOURCE_AUTH_HEADER] == VALUE
    assert json.loads(seen[0].content) == _SPEC.body()
    for secret in _secrets():
        assert secret not in seen[0].content.decode()
        assert secret not in str(seen[0].url)


def test_a_read_and_a_cancel_send_no_token_header() -> None:
    """SE-1 (wire): only POST /runs carries the header; the reads and the cancel do not."""
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(201 if request.method == "POST" else 200, json=_record())

    request = _request(answer, seen)
    wire.create_sync(request, _SPEC, source_auth=VALUE)
    wire.get_sync(request, RUN_ID)
    wire.cancel_sync(request, RUN_ID)

    assert SOURCE_AUTH_HEADER in seen[0].headers
    assert SOURCE_AUTH_HEADER not in seen[1].headers
    assert SOURCE_AUTH_HEADER not in seen[2].headers


def test_no_token_sends_no_header_and_the_same_body() -> None:
    """SE-2 (wire): None sends no header, and the body is the body of a call without the keyword."""
    seen: list[httpx.Request] = []
    request = _request(lambda _r: httpx.Response(201, json=_record()), seen)
    wire.create_sync(request, _SPEC)
    wire.create_sync(request, _SPEC, source_auth=None)

    assert SOURCE_AUTH_HEADER not in seen[0].headers
    assert SOURCE_AUTH_HEADER not in seen[1].headers
    assert seen[0].content == seen[1].content


def test_a_second_try_of_post_runs_sends_the_header_again() -> None:
    """SE-3: a retried POST /runs sends the header and the same body on each try."""
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 1:
            raise httpx.ReadError("connection reset", request=request)
        return httpx.Response(201, json=_record())

    http = httpx.Client(
        base_url="http://engine.test",
        transport=RetryingTransport(httpx.MockTransport(respond), sleep=lambda _s: None),
    )
    wire.create_sync(wire.marked_request(http), _SPEC, source_auth=VALUE)

    assert len(seen) == 2
    assert all(request.headers[SOURCE_AUTH_HEADER] == VALUE for request in seen)
    assert seen[0].content == seen[1].content


@pytest.mark.asyncio
async def test_the_async_twin_sends_the_header_on_each_try() -> None:
    """SE-3, async: a retried POST /runs sends the header on each try."""
    seen: list[httpx.Request] = []

    async def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 1:
            raise httpx.ReadError("connection reset", request=request)
        return httpx.Response(201, json=_record())

    async def no_wait(_seconds: float) -> None:
        return None

    http = httpx.AsyncClient(
        base_url="http://engine.test",
        transport=RetryingAsyncTransport(httpx.MockTransport(respond), sleep=no_wait),
    )
    await wire.create_async(wire.marked_async_request(http), _SPEC, source_auth=VALUE)

    assert len(seen) == 2
    assert all(request.headers[SOURCE_AUTH_HEADER] == VALUE for request in seen)
    assert seen[0].content == seen[1].content


def test_the_transport_sends_the_header_on_post_runs() -> None:
    """SE-1 (transport): the header goes on the registration with a token and on no other."""
    with run_engine([], {}) as engine:
        transport = Url4CloudTransport(engine.url, save_results=False)
        try:
            transport.register_run(None, (_candidate("alpha"),), source_auth=VALUE)
            transport.register_run(None, (_candidate("beta"),))
        finally:
            transport.close()

    headers = [{k.lower(): v for k, v in h.items()} for h in engine.state.post_headers]
    assert headers[0]["url4-auth-token"] == VALUE
    assert "url4-auth-token" not in headers[1]
    dumped = json.dumps(engine.state.registered)
    for secret in _secrets():
        assert secret not in dumped


@pytest.mark.asyncio
async def test_the_async_transport_sends_the_header_on_post_runs() -> None:
    """SE-1 (transport, async): the async transport sends the header on the registration."""
    with run_engine([], {}) as engine:
        transport = AsyncUrl4CloudTransport(engine.url, save_results=False)
        try:
            await transport.register_run(None, (_candidate("alpha"),), source_auth=VALUE)
            await transport.register_run(None, (_candidate("beta"),))
        finally:
            await transport.close()

    headers = [{k.lower(): v for k, v in h.items()} for h in engine.state.post_headers]
    assert headers[0]["url4-auth-token"] == VALUE
    assert "url4-auth-token" not in headers[1]
    dumped = json.dumps(engine.state.registered)
    for secret in _secrets():
        assert secret not in dumped


# --- The doors: sf.Client and sf.AsyncClient with a SyftHub connection (U10, U14) ---------------


def _source_recipe() -> sf.Recipe:
    """A recipe that reads a SyftHub source: one model with the source in its context."""

    return sf.Model(
        "provider/general", context=[sf.DataSource("syfthub/nasa/news", query=sf.REQUEST)]
    )


async def _connected_async(door: sf.AsyncClient) -> sf.AsyncClient:
    """Connect the async client to SyftHub with TOKEN, and give the same client."""

    await door.connect("syfthub", api_key=TOKEN)
    return door


def _registered_without_key(stub: RunEngine) -> list[dict[str, Any]]:
    # WHY without client_key: run_request.new_client_key makes a new key for each evaluate.
    return [{k: v for k, v in body.items() if k != "client_key"} for body in stub.state.registered]


def test_a_plain_recipe_sends_the_bytes_of_today_with_or_without_a_connection() -> None:
    """SE-2 (door): a plain recipe sends no header and the same body, with or without a SyftHub
    connection, and asks for no capability."""
    engine = Engine()
    with run_engine([], {}) as stub:
        with _wired(stub, engine, []) as wired:
            wired.evaluate(_plain_recipe(), benchmark="fixture", detach=True)
        with _wired(stub, engine, [], connected=True) as wired:
            wired.evaluate(_plain_recipe(), benchmark="fixture", detach=True)

    assert len(stub.state.post_headers) == 2
    assert all("url4-auth-token" not in headers for headers in _lower(stub.state.post_headers))
    plain, connected = _registered_without_key(stub)
    assert plain == connected
    assert CAPABILITIES not in engine.log


def test_a_replay_from_a_frozen_copy_of_a_source_is_refused() -> None:
    """SE-7: a linked URL4 with a source cannot replay a frozen copy; no request is made."""
    log: list[str] = []
    asked: list[frozenset[str]] = []
    with pytest.raises(ValueError, match=re.escape(SOURCE_NO_REPLAY)):
        evaluate_url4_sync(
            Port(log),
            linked(_source_recipe()),
            None,
            False,
            replay_frozen_copy="copy",
            require_capabilities=asked.append,
            source_auth=VALUE,
        )

    assert log == []
    assert asked == []


def test_an_engine_with_no_source_capability_refuses_before_registration() -> None:
    """SE-8: an Engine without syfthub-source-v1 gives EngineCapabilityError before POST /runs."""
    engine = Engine(document("router-v1"))
    with client(engine) as door:
        door.connect("syfthub", api_key=TOKEN)
        with pytest.raises(EngineCapabilityError) as info:
            door.evaluate(_source_recipe(), benchmark="fixture")

    assert SYFTHUB_SOURCE in str(info.value)
    assert CAPABILITIES in engine.log
    assert not any(line.startswith("register") for line in engine.log)


def test_a_recipe_with_no_source_on_a_connected_client_asks_no_capability() -> None:
    """SE-8: a recipe with no source asks for nothing, also on a client with a connection."""
    engine = Engine()
    with client(engine) as door:
        door.connect("syfthub", api_key=TOKEN)
        with pytest.raises(Reached):
            door.evaluate(_plain_recipe(), benchmark="fixture")

    assert CAPABILITIES not in engine.log
    assert engine.log[-1] == "register"


def test_a_linked_url4_with_a_source_has_the_same_checks() -> None:
    """SE-9: no connection, capture=True and a missing capability are refused before POST /runs."""
    url4 = linked(_source_recipe())
    engine = Engine(document("router-v1"))
    with client(engine) as door:
        with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)):
            door.evaluate(url4)
        door.connect("syfthub", api_key=TOKEN)
        with pytest.raises(ValueError, match=re.escape(SOURCE_NO_CAPTURE)):
            door.evaluate(url4, capture=True)
        assert engine.log == []
        with pytest.raises(EngineCapabilityError):
            door.evaluate(url4)

    assert engine.log == [CAPABILITIES]


def test_the_async_door_has_the_same_checks_for_a_linked_url4() -> None:
    """SE-9, async: the same refusals on the async URL4 path."""
    import asyncio

    url4 = linked(_source_recipe())
    engine = Engine(document("router-v1"))

    async def evaluate(*, connected: bool, **options: Any) -> None:
        async with async_client(engine) as door:
            if connected:
                await _connected_async(door)
            await door.evaluate(url4, **options)

    with pytest.raises(ValueError, match=re.escape(SOURCE_TOKEN_NEEDED)):
        asyncio.run(evaluate(connected=False))
    with pytest.raises(ValueError, match=re.escape(SOURCE_NO_CAPTURE)):
        asyncio.run(evaluate(connected=True, capture=True))
    assert engine.log == []
    with pytest.raises(EngineCapabilityError):
        asyncio.run(evaluate(connected=True))

    assert engine.log == [CAPABILITIES]


def test_the_submission_of_a_run_with_a_source() -> None:
    """SE-12: the payload has the source call, no source route, no frozen copy and no token."""
    script, results = one_candidate(_source_body())
    with run_engine(script, results) as stub:
        with _wired(stub, Engine(document(SYFTHUB_SOURCE)), [], connected=True) as wired:
            report = wired.evaluate(_source_recipe(), benchmark="fixture", progress=False)

    payload = _submission(report.candidates[0])

    assert "/syfthub" in cast(str, payload["url4_expression"])
    assert payload["models"] == ["provider/general"]
    assert "frozen_copy_id" not in payload
    _no_secret(json.dumps(payload))
