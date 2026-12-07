"""The capability gate of a Router chat call and endpoint (C12), on every chat surface.

FEATURE: the capability gate for the first authored sf.Router (root ``select="one"``, Unit 6). A
chat call whose model is a Router, as a Recipe or as its Candidate url4 text, reads
``GET /v1/capabilities`` once, fresh, after it compiled and before ``POST /v1/chat/completions``;
the endpoint reads it before it hands the Router to another client. A Router chat call is never
a frozen-copy replay, so it needs ``router-v1`` alone.
STORY: as a developer, a Router my Engine fleet cannot run is refused before the call is sent,
and a Model, a Gate or a gateway id is sent as it was, with no extra request.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from _chat_engine import CHAT_PATH, ok
from _router_capability_fixtures import (
    CAPABILITIES,
    ENGINE_URL,
    FROZEN_ID,
    ROUTER_ID,
    document,
    gate,
    linked,
    model,
    router,
    signature,
)

import screamingface as sf
from screamingface import _default_client
from screamingface._evaluation.candidate import compile_candidate
from screamingface.errors import EngineCapabilityError

CHAT = f"POST {CHAT_PATH}"


class _Engine:
    """The chat Engine: logs each request, answers capabilities from a script, chats with `ok`."""

    def __init__(self, *answers: httpx.Response | Exception) -> None:
        self.log: list[str] = []
        self._answers = list(answers)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.log.append(f"{request.method} {request.url.path}")
        if request.url.path == "/v1/capabilities":
            answer = self._answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        if request.url.path == CHAT_PATH:
            return ok(request)
        return httpx.Response(404)


def _client(engine: _Engine) -> sf.Client:
    return sf.Client(
        engine_url=ENGINE_URL, http_transport=httpx.MockTransport(engine), save_results=False
    )


def _async_client(engine: _Engine) -> sf.AsyncClient:
    return sf.AsyncClient(
        engine_url=ENGINE_URL, http_transport=httpx.MockTransport(engine), save_results=False
    )


def _sync_call(client: sf.Client, value: Any, mode: str) -> object:
    if mode == "endpoint":
        return client.chat.endpoint(value)
    if mode == "stream":
        with client.chat.completions.create(model=value, prompt="hi", stream=True) as stream:
            return stream
    return client.chat.completions.create(model=value, prompt="hi")


async def _async_call(client: sf.AsyncClient, value: Any, mode: str) -> object:
    if mode == "endpoint":
        return await client.chat.endpoint(value)
    if mode == "stream":
        async with await client.chat.completions.create(
            model=value, prompt="hi", stream=True
        ) as stream:
            return stream
    return await client.chat.completions.create(model=value, prompt="hi")


def _outcomes(engine: _Engine, values: list[Any], mode: str, *, asynchronous: bool) -> list:
    """Each call's outcome through one Client: its result, or the refusal it raised."""

    if asynchronous:
        return asyncio.run(_async_outcomes(engine, values, mode))
    outcomes: list[object] = []
    with _client(engine) as client:
        for value in values:
            try:
                outcomes.append(_sync_call(client, value, mode))
            except sf.ScreamingFaceError as exc:
                outcomes.append(exc)
    return outcomes


async def _async_outcomes(engine: _Engine, values: list[Any], mode: str) -> list:
    outcomes: list[object] = []
    async with _async_client(engine) as client:
        for value in values:
            try:
                outcomes.append(await _async_call(client, value, mode))
            except sf.ScreamingFaceError as exc:
                outcomes.append(exc)
    return outcomes


def _candidate_text() -> str:
    return compile_candidate(router()).url4


_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_MODES = pytest.mark.parametrize("mode", ["create", "stream", "endpoint"])
_ROUTERS = pytest.mark.parametrize(
    "value",
    [router, _candidate_text, lambda: linked(router())],
    ids=["recipe", "candidate-url4", "evaluation-url4"],
)


@_TWINS
@_MODES
@_ROUTERS
@pytest.mark.parametrize("advertised", [(), (FROZEN_ID,)], ids=["none", "dependent-only"])
def test_a_router_the_engine_does_not_advertise_is_refused_before_the_chat_call(
    asynchronous: bool, mode: str, value: Callable[[], Any], advertised: tuple[str, ...]
) -> None:
    engine = _Engine(document(*advertised))

    (refused,) = _outcomes(engine, [value()], mode, asynchronous=asynchronous)

    assert isinstance(refused, EngineCapabilityError), refused
    assert refused.details == {"path": "/v1/capabilities", "missing": [ROUTER_ID]}
    assert engine.log == [CAPABILITIES]


@_TWINS
@_MODES
@_ROUTERS
def test_an_advertised_router_is_sent_after_one_read(
    asynchronous: bool, mode: str, value: Callable[[], Any]
) -> None:
    engine = _Engine(document(ROUTER_ID))

    (sent,) = _outcomes(engine, [value()], mode, asynchronous=asynchronous)

    assert not isinstance(sent, Exception), sent
    assert engine.log == ([CAPABILITIES] if mode == "endpoint" else [CAPABILITIES, CHAT])


@_TWINS
def test_each_chat_call_reads_afresh_and_a_withdrawn_id_refuses_the_next(
    asynchronous: bool,
) -> None:
    engine = _Engine(document(ROUTER_ID), document(), document(ROUTER_ID))

    first, second, third = _outcomes(
        engine, [router(), router(), _candidate_text()], "create", asynchronous=asynchronous
    )

    assert not isinstance(first, Exception) and not isinstance(third, Exception)
    assert isinstance(second, EngineCapabilityError)
    assert engine.log == [CAPABILITIES, CHAT, CAPABILITIES, CAPABILITIES, CHAT]


def test_the_default_client_surfaces_read_before_they_send(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _Engine(document(), document(), document())

    with _client(engine) as client:
        monkeypatch.setattr(_default_client, "default_client", lambda: client)
        refusals = []
        for call in (
            lambda: router().chat.completions.create(prompt="hi"),
            lambda: router().chat.endpoint(),
            lambda: sf.chat.completions.create(model=router(), prompt="hi"),
        ):
            with pytest.raises(EngineCapabilityError) as caught:
                call()
            refusals.append(caught.value.details)

    assert refusals == [{"path": "/v1/capabilities", "missing": [ROUTER_ID]}] * 3
    assert engine.log == [CAPABILITIES] * 3


# --- a failed discovery keeps the reader's own diagnostic and sends nothing ----------------------

_DISCOVERY = pytest.mark.parametrize(
    "answer",
    [
        lambda: httpx.Response(200, content=b"{not json"),
        lambda: httpx.Response(404),
        lambda: httpx.Response(401),
        lambda: httpx.Response(503),
        lambda: httpx.ConnectError("refused"),
    ],
    ids=["not-json", "404", "401", "503", "offline"],
)


@_TWINS
@_DISCOVERY
@pytest.mark.parametrize("mode", ["create", "endpoint"])
def test_a_failed_discovery_is_the_readers_refusal_and_nothing_is_sent(
    asynchronous: bool, answer: Callable[[], httpx.Response | Exception], mode: str
) -> None:
    engine = _Engine(answer())
    with _client(_Engine(answer())) as direct, pytest.raises(sf.ScreamingFaceError) as expected:
        direct._capabilities.require(frozenset({ROUTER_ID}))

    (refused,) = _outcomes(engine, [router()], mode, asynchronous=asynchronous)

    assert isinstance(refused, sf.ScreamingFaceError)
    assert signature(refused) == signature(expected.value)
    assert engine.log == [CAPABILITIES]


# --- the models that need no capability never ask -----------------------------------------------


@_TWINS
@_MODES
@pytest.mark.parametrize(
    "value",
    [
        model,
        gate,
        lambda: compile_candidate(model()).url4,
        lambda: compile_candidate(gate()).url4,
        lambda: linked(gate()),
        lambda: "provider/general",
        lambda: "(candidate:0.0:/prov/a($input)!'x')!'$candidate'",
        # WHY: text that does not parse is sent as it is; the Engine is its authority (P14).
        lambda: "(candidate:0.0:",
    ],
    ids=[
        "model",
        "gate",
        "model-url4",
        "gate-url4",
        "gate-evaluation",
        "gateway-id",
        "bare-url4",
        "malformed-url4",
    ],
)
def test_a_model_gate_gateway_id_or_plain_url4_makes_no_capability_request(
    asynchronous: bool, mode: str, value: Callable[[], Any]
) -> None:
    engine = _Engine()

    (sent,) = _outcomes(engine, [value()], mode, asynchronous=asynchronous)

    assert not isinstance(sent, Exception), sent
    assert CAPABILITIES not in engine.log
