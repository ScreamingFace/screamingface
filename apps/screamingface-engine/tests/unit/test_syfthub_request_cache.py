"""A call that can hold text of the SyftHub route does not use the request cache of aigateway.

FEATURE: SyftHub route, plan unit U5, tests SC-21 to SC-34
(spec docs/spec/2026-12-03-syfthub-search-route.md, D14, owner decision A10).

WHY per call: the request cache of aigateway has no caller in its key, and each signed-in account
can list its stored answers. url4 gives each call the routes that its input can derive from
(`url4.current_upstream_routes`). The Engine turns the cache off for a call that has `/syfthub`
there, and for no other call of the run.

WHY a chat turn is different (SC-30 to SC-34): the caller sends the history again on each turn,
and an earlier answer in it can repeat the documents. That text has no label. So in a chat turn
whose recipe names the route, each call is off.

Offline throughout: the Hub and the Space are one `FakeHub`, and aigateway is a mock transport
that records each request body. A test finds a call by a word in its intent.
"""

from __future__ import annotations

import json
import tomllib
from typing import Any

import httpx
import pytest
from _chat_world import chat_store, ingest_chat_input
from syfthub.testing import FakeHub

from screamingface_engine import job_env
from screamingface_engine.capture_outcomes import replay_chat_path
from screamingface_engine.request_scope import RequestScope, request_scope
from screamingface_engine.world import gateway_transport
from screamingface_engine.world.chat_turn import chat_run_scope, chat_turn_target
from screamingface_engine.world.config import parse_config
from screamingface_engine.world.factory import build_world
from screamingface_engine.world.models.registry import EMPTY_MODEL_WORLD
from screamingface_engine.world.source_flow import follows_private_source, private_source_turn
from url4.dag import run as url4_run
from url4.peer import dispatch_direct
from url4.peer.server import Url4Node
from url4.streaming.protocol import CachePolicy

pytestmark = pytest.mark.asyncio

TOKEN = "syfthub-pat-SECRET-7f3a"
SPACE = "https://alice.space.test"
SOURCE = "/syfthub(alice/notes)!'what happened'"
OFF = {"use-cache": False}
_WORLD = '[aigateway]\ndefault_route = "/m"\nmodels = ["m"]\n'
_RETRIEVAL_CACHE = "/v1/retrieval/tavily/cache/"
_ANSWER = {
    "choices": [{"message": {"content": "ok"}}],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}
_TOOL_CALL = {
    "choices": [
        {
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "web_search",
                            "arguments": json.dumps({"query": "who is leo"}),
                        },
                    }
                ],
            }
        }
    ],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}


class _Gateway:
    """A mock aigateway: records each chat body and each call to the retrieval cache."""

    def __init__(self, *, tool_call_first: bool = False) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.retrieval_cache_calls: list[str] = []
        self._tool_call_next = tool_call_first

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith(_RETRIEVAL_CACHE):
            self.retrieval_cache_calls.append(path)
            stored = path.endswith("/entries")
            return httpx.Response(
                200,
                json={"outcome": "stored"}
                if stored
                else {"status": "miss", "reason": None, "result": None},
            )
        self.bodies.append(json.loads(request.content))
        if self._tool_call_next:
            self._tool_call_next = False
            return httpx.Response(200, json=_TOOL_CALL)
        return httpx.Response(200, json=_ANSWER)

    def body_with(self, word: str) -> dict[str, Any]:
        """The one chat body whose messages have `word`."""
        found = [body for body in self.bodies if word in json.dumps(body["messages"])]
        assert len(found) == 1, (word, len(found))
        return found[0]


def _fake_hub() -> FakeHub:
    fake = FakeHub()
    fake.add_source("alice", "notes")
    fake.space("alice").reply(
        "notes", documents=[{"content": "Doc text", "score": 0.9, "metadata": {"title": "Doc"}}]
    )
    return fake


async def _run(
    expression: str,
    *,
    cache: CachePolicy | None = None,
    tool_call_first: bool = False,
    chat_history: list[dict[str, Any]] | None = None,
) -> _Gateway:
    """Run `expression` on a world that has the route, a mock aigateway and a mock Tavily.

    With `chat_history`, the expression is the recipe of one chat turn on those messages.
    """
    fake = _fake_hub()
    gateway = _Gateway(tool_call_first=tool_call_first)
    config = parse_config(
        tomllib.loads(_WORLD),
        {job_env.SYFTHUB_URL: fake.url, job_env.SYFTHUB_SPACE_URL: SPACE},
        registry=EMPTY_MODEL_WORLD,
    )
    tavily = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, json={"results": [{"title": "t", "url": "u"}]})
        ),
        base_url="https://api.tavily.com",
    )
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(gateway.handle), base_url="http://aigateway.test"
    )
    async with client, tavily:
        node, aclose = await build_world(
            env={job_env.TAVILY_API_KEY: "tvly-test"},
            config=config,
            client=client,
            tavily_client=tavily,
            syfthub_transport=httpx.MockTransport(fake.handle),
        )
        assert aclose is not None
        try:
            scope = RequestScope(
                origin="run",
                source_credentials={"hub.test": TOKEN},
                cache=cache if cache is not None else CachePolicy(),
            )
            with request_scope(scope):
                if chat_history is None:
                    await url4_run(expression, io=node)
                else:
                    assert isinstance(node, Url4Node)
                    ref, reader = ingest_chat_input(chat_store()[0], chat_history)
                    with chat_run_scope(reader):
                        await dispatch_direct(node, chat_turn_target(ref, expression))
        finally:
            await aclose()
    return gateway


# --- SC-21: a call that receives the documents ---------------------------------------------------


@pytest.mark.parametrize("stated", [None, True, False])
async def test_a_model_call_that_receives_the_documents_does_not_use_the_cache(
    stated: bool | None,
) -> None:
    """SC-21: the call is off when the run says nothing, says yes, or says no."""
    gateway = await _run(f"/m({SOURCE})!'summarize-word'", cache=CachePolicy(participate=stated))

    body = gateway.body_with("summarize-word")
    assert "Doc text" in json.dumps(body["messages"])
    assert body["cache"] == OFF


# --- SC-22, SC-23: calls before the source and beside it -----------------------------------------


@pytest.mark.parametrize("stated", [None, True])
async def test_a_model_call_before_the_source_keeps_the_runs_policy(stated: bool | None) -> None:
    """SC-22: a rewrite step has no documents, so its body has no `cache` field. This is the
    body of a run that uses the cache, with the policy not stated or stated as on."""
    gateway = await _run(
        "(q:0.0:/m('user text')!'rewrite-word', d:0.0:/syfthub(alice/notes)!'$q', "
        "a:0.0:/m('$d')!'answer-word')!'$a'",
        cache=CachePolicy(participate=stated),
    )

    assert "cache" not in gateway.body_with("rewrite-word")
    assert gateway.body_with("answer-word")["cache"] == OFF


async def test_a_model_call_beside_the_source_keeps_the_runs_policy() -> None:
    """SC-23: a branch that does not read the documents has no `cache` field."""
    gateway = await _run(
        f"(a:0.0:/m({SOURCE})!'with-word', b:0.0:/m('plain')!'beside-word')!'$a $b'"
    )

    assert gateway.body_with("with-word")["cache"] == OFF
    assert "cache" not in gateway.body_with("beside-word")


async def test_a_run_without_the_route_sends_no_cache_field() -> None:
    """SC-24: the rule changes nothing for an expression that does not call the route."""
    gateway = await _run("/m(/m('plain')!'first-word')!'second-word'")

    assert all("cache" not in body for body in gateway.bodies)
    assert len(gateway.bodies) == 2


# --- SC-25, SC-26: the label follows the answer --------------------------------------------------


async def test_the_default_reduce_of_a_fan_out_with_the_source_does_not_use_the_cache() -> None:
    """SC-25: the reduce call reads each branch, so it is off; the other branch is not."""
    gateway = await _run(f"(/m({SOURCE})!'with-word', /m('plain')!'beside-word')!'combine-word'")

    assert gateway.body_with("combine-word")["cache"] == OFF
    assert "cache" not in gateway.body_with("beside-word")


async def test_a_second_model_call_on_the_answer_does_not_use_the_cache() -> None:
    """SC-26: an answer made from the documents can repeat them, so the next call is off too."""
    gateway = await _run(f"/m(/m({SOURCE})!'first-word')!'second-word'")

    assert [body["cache"] for body in gateway.bodies] == [OFF, OFF]


# --- SC-27: the web tools ----------------------------------------------------------------------


async def test_each_round_trip_of_a_tool_loop_after_the_source_does_not_use_the_cache() -> None:
    """SC-27: each request of the tool loop is off. The web search cache is not in the rule: its
    key has the caller's account, so the tool call still asks it and fills it."""
    gateway = await _run(f"/m({SOURCE})!'summarize-word'", tool_call_first=True)

    assert [body["cache"] for body in gateway.bodies] == [OFF, OFF]
    assert len(gateway.retrieval_cache_calls) == 2


# --- SC-28: a replay body does not change --------------------------------------------------------


async def test_a_replay_call_keeps_its_body(monkeypatch: pytest.MonkeyPatch) -> None:
    """SC-28: a replay asks a frozen copy, never the cache, and its body must stay the same."""
    monkeypatch.setattr(gateway_transport, "follows_private_source", lambda: True)
    sent: list[tuple[str, dict[str, Any]]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json=_ANSWER)

    body = {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), base_url="http://aigateway.test"
    ) as client:
        post = gateway_transport._post_completion  # noqa: SLF001 - the one send point
        await post(client, headers={}, body=dict(body), path=replay_chat_path("c1"))
        await post(client, headers={}, body=dict(body))

    assert sent == [
        (replay_chat_path("c1"), body),
        ("/v1/chat/completions", {**body, "cache": OFF}),
    ]


# --- SC-29: outside a run ------------------------------------------------------------------------


async def test_no_call_follows_a_private_source_outside_a_run() -> None:
    """SC-29: code that no handler call encloses has no label."""
    assert follows_private_source() is False


# --- SC-30 to SC-34: a chat turn -----------------------------------------------------------------

_HISTORY = [
    {"role": "user", "content": "first question"},
    {"role": "assistant", "content": "An earlier answer that repeats Doc text."},
    {"role": "user", "content": "second question"},
]


@pytest.mark.parametrize("stated", [None, True])
async def test_in_a_chat_turn_that_names_the_route_a_call_before_the_source_is_off(
    stated: bool | None,
) -> None:
    """SC-30: the rewrite step reads the history, and the history can repeat the documents of an
    earlier turn. The same step keeps the cache in a run that is not a chat turn (SC-22)."""
    gateway = await _run(
        "(q:0.0:/m('$input')!'rewrite-word', d:0.0:/syfthub(alice/notes)!'$q', "
        "model_1:0.0:/m('$d')!'answer-word')!'$model_1'",
        cache=CachePolicy(participate=stated),
        chat_history=_HISTORY,
    )

    rewrite = gateway.body_with("rewrite-word")
    assert "An earlier answer" in json.dumps(rewrite["messages"])
    assert rewrite["cache"] == OFF
    assert gateway.body_with("answer-word")["cache"] == OFF


async def test_in_a_chat_turn_that_names_the_route_in_a_context_a_call_beside_it_is_off() -> None:
    """SC-31: the route is only inside the context of one model call. The call beside it reads
    the history, so it is off too. In a run that is not a chat turn it keeps the cache (SC-23)."""
    gateway = await _run(
        f"(a:0.0:/m({SOURCE})!'with-word', b:0.0:/m('$input')!'beside-word', "
        "model_1:0.0:/m('$a $b')!'answer-word')!'$model_1'",
        chat_history=_HISTORY,
    )

    assert [body["cache"] for body in gateway.bodies] == [OFF, OFF, OFF]


async def test_a_chat_turn_that_does_not_name_the_route_keeps_the_runs_policy() -> None:
    """SC-32: the chat rule changes nothing for a recipe without the route."""
    gateway = await _run(
        "(model_1:0.0:/m('$input')!'plain-word')!'$model_1'", chat_history=_HISTORY
    )

    assert "cache" not in gateway.body_with("plain-word")
    assert len(gateway.bodies) == 1


async def test_in_a_chat_turn_a_data_reference_with_a_variable_path_counts_as_the_route() -> None:
    """SC-34: url4 fills in the path of a data reference at run time, so `/$x` calls the route
    here. The recipe text does not say which route that is, so each call of the turn is off."""
    gateway = await _run(
        "(x:0.0:'syfthub?q=(alice/notes)!what', d:0.0:/$x, b:0.0:/m('$input')!'beside-word', "
        "model_1:0.0:/m('$d $b')!'answer-word')!'$model_1'",
        chat_history=_HISTORY,
    )

    assert "Doc text" in json.dumps(gateway.body_with("answer-word")["messages"])
    assert gateway.body_with("beside-word")["cache"] == OFF
    assert gateway.body_with("answer-word")["cache"] == OFF


async def test_the_chat_rule_holds_only_inside_the_turn() -> None:
    """SC-33: the rule starts with the turn and stops with it. A recipe that the walk cannot
    read gets the wide answer."""
    with private_source_turn("(model_1:0.0:/m('$input')!'plain')!'$model_1'"):
        assert follows_private_source() is False
    with private_source_turn(f"/m({SOURCE})!'summarize'"):
        assert follows_private_source() is True
    assert follows_private_source() is False
    with private_source_turn("(unbalanced"):
        assert follows_private_source() is True
    assert follows_private_source() is False
