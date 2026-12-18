"""The capability gate of a chat call whose plan runs a sf.SimilarityVote (OME-2183 C7, F1).

FEATURE: OME-2183 similarity vote: a chat call is permitted as each other reducer
(prd/similarity-vote-step.md). A chat call whose url4 runs the similarity call reads
``GET /v1/capabilities`` once, fresh, before ``POST /v1/chat/completions``, and needs
``similarity-vote-v1`` as an evaluation of the same plan does.
STORY: as a developer, a similarity vote my Engine fleet cannot run is refused before the chat
call is sent, and a plain sf.Vote is sent as it was, with no extra request.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from _chat_engine import CHAT_PATH, ok
from _combine_flow_fixtures import flow_operators, flow_operators_response
from _router_capability_fixtures import CAPABILITIES, ENGINE_URL, ROUTES, Engine, document
from _router_fixtures import protocol

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.capability_requirements import (
    SIMILARITY_VOTE,
    capabilities_for,
    chat_capabilities,
)
from screamingface._inference.request import url4_text
from screamingface.errors import EngineCapabilityError

CHAT = f"POST {CHAT_PATH}"
OPERATORS = "GET /v1/operators"
_EMBEDDING = "provider/embedding"
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])


def _similarity() -> sf.Recipe:
    return sf.Fanout(list(ROUTES)) >> sf.SimilarityVote(embedding_model=_EMBEDDING, threshold=0.85)


def _vote() -> sf.Recipe:
    return sf.Fanout(list(ROUTES)) >> sf.Vote()


def _candidate(recipe: sf.Recipe) -> str:
    return compile_candidate(recipe, operators=flow_operators()).url4


def _similarity_text() -> str:
    return _candidate(_similarity())


def _similarity_evaluation() -> str:
    return protocol(_candidate(_similarity()))


def _vote_text() -> str:
    return _candidate(_vote())


# --- chat_capabilities: the IDs one chat call needs -------------------------------------------


def test_a_similarity_candidate_url4_needs_the_similarity_capability() -> None:
    assert chat_capabilities(_similarity_text()) == frozenset({SIMILARITY_VOTE})


def test_a_linked_similarity_evaluation_url4_needs_the_similarity_capability() -> None:
    # WHY url4_text first: a chat call reads the Candidate text of an evaluation url4 (P14)
    # before it asks for IDs, as for a linked sf.Router.
    assert chat_capabilities(url4_text(_similarity_evaluation())) == frozenset({SIMILARITY_VOTE})


def test_a_plain_vote_candidate_url4_needs_no_capability() -> None:
    assert chat_capabilities(_vote_text()) == frozenset()


def test_a_gateway_model_id_needs_no_capability() -> None:
    assert chat_capabilities("provider/general") == frozenset()


def test_a_chat_call_asks_for_the_ids_of_an_evaluation_of_the_same_plan() -> None:
    compiled = compile_candidate(_similarity(), operators=flow_operators())

    evaluation = capabilities_for(
        ("fusion",),
        frozen_copy=False,
        operation_kinds=[operation.kind for operation in compiled.operations],
    )

    assert evaluation == frozenset({SIMILARITY_VOTE})
    assert chat_capabilities(compiled.url4) == evaluation


# --- the chat call reads the capabilities before it sends --------------------------------------


class _ChatEngine(Engine):
    """The capability Engine fake, which also chats with `ok` and serves the operator catalogue."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == CHAT_PATH:
            self.log.append(CHAT)
            return ok(request)
        if request.url.path == "/v1/operators":
            self.log.append(OPERATORS)
            return flow_operators_response()
        return super().__call__(request)


def _client(engine: _ChatEngine) -> sf.Client:
    return sf.Client(
        engine_url=ENGINE_URL, http_transport=httpx.MockTransport(engine), save_results=False
    )


def _async_client(engine: _ChatEngine) -> sf.AsyncClient:
    return sf.AsyncClient(
        engine_url=ENGINE_URL, http_transport=httpx.MockTransport(engine), save_results=False
    )


def _outcome(engine: _ChatEngine, value: Any, *, asynchronous: bool) -> object:
    """The chat call's result, or the refusal it raised."""

    if asynchronous:
        return asyncio.run(_async_outcome(engine, value))
    with _client(engine) as client:
        try:
            return client.chat.completions.create(model=value, prompt="hi")
        except sf.ScreamingFaceError as exc:
            return exc


async def _async_outcome(engine: _ChatEngine, value: Any) -> object:
    async with _async_client(engine) as client:
        try:
            return await client.chat.completions.create(model=value, prompt="hi")
        except sf.ScreamingFaceError as exc:
            return exc


_SIMILARITY_TEXTS = pytest.mark.parametrize(
    "value",
    [_similarity_text, _similarity_evaluation],
    ids=["candidate-url4", "evaluation-url4"],
)


@_TWINS
@_SIMILARITY_TEXTS
def test_a_similarity_vote_the_engine_does_not_advertise_is_refused_before_the_chat_call(
    asynchronous: bool, value: Callable[[], str]
) -> None:
    engine = _ChatEngine(document())

    refused = _outcome(engine, value(), asynchronous=asynchronous)

    assert isinstance(refused, EngineCapabilityError), refused
    assert refused.details == {"path": "/v1/capabilities", "missing": [SIMILARITY_VOTE]}
    assert CAPABILITIES in engine.log
    assert CHAT not in engine.log


@_TWINS
@_SIMILARITY_TEXTS
def test_an_advertised_similarity_vote_is_sent_after_one_read(
    asynchronous: bool, value: Callable[[], str]
) -> None:
    engine = _ChatEngine(document(SIMILARITY_VOTE))

    sent = _outcome(engine, value(), asynchronous=asynchronous)

    assert not isinstance(sent, Exception), sent
    assert engine.log == [CAPABILITIES, CHAT]


@_TWINS
def test_a_similarity_vote_recipe_reads_the_capabilities_before_the_chat_call(
    asynchronous: bool,
) -> None:
    engine = _ChatEngine(document(SIMILARITY_VOTE))

    sent = _outcome(engine, _similarity(), asynchronous=asynchronous)

    assert not isinstance(sent, Exception), sent
    assert engine.log.index(CAPABILITIES) < engine.log.index(CHAT)


@_TWINS
def test_a_plain_vote_candidate_url4_makes_no_capability_request(asynchronous: bool) -> None:
    engine = _ChatEngine()

    sent = _outcome(engine, _vote_text(), asynchronous=asynchronous)

    assert not isinstance(sent, Exception), sent
    assert engine.log == [CHAT]
