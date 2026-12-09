"""A chat reply returns the reasoning text of its Final Step (OME-2160).

FEATURE: the caller pays the Final Step to write its reasoning, so the caller can read it. The
Engine keeps each model step's reasoning for the length of one chat turn, picks the Final Step's
by the operation attribution rule, and returns it as `message.reasoning` (plain reply) and
`delta.reasoning` (first stream chunk).

INVARIANT: only the Final Step's reasoning, and only when exactly one step makes that call; a
reducer answer, a shared call, a refusal and an abstention all give no reasoning, never a guess.
INVARIANT: a Benchmark run holds no reasoning, and no Benchmark record carries it.
INVARIANT: a result with no reasoning keeps its bytes (the key is left out of the record).

STORY: a researcher asks Kimi K2.6 one question through the chat API and reads the model's
reasoning next to its answer, instead of paying for text they cannot see.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
from _chat_app import answered, body, chat_app, chat_result, post
from _chat_final_world import INPUT_MESSAGES, TOOL, Reply, ToolGateway, tool_call, tools_world
from _chat_stream import data_payloads, stream_body
from _chat_world import (
    Gateway,
    chat_store,
    chat_world,
    ingest_chat_input,
    run_candidate_route,
    run_turn,
)
from pydantic import ValidationError

from screamingface_engine.chat.recipe import one_model_recipe
from screamingface_engine.chat.result import ChatResult, decode_chat_result, encode_chat_result
from screamingface_engine.world.chat_reasoning import (
    MAX_REASONING_BYTES,
    current_step_reasonings,
    record_step_reasoning,
)
from screamingface_engine.world.model_response import parse_choice
from url4 import render, text

MODEL = "prov/a"
MESSAGES = [{"role": "user", "content": "A square is cut along both diagonals. How many parts?"}]
# WHY a recognisable sentence: a test that searches stored bytes for it must not match by chance.
THINKING = "We need to parse the problem: two diagonals cross at the centre, giving four triangles."
_COMBINE_CONTRACT = Path(__file__).parent / "data" / "combine_contract"
_LOGGER = "screamingface_engine.world.chat_reasoning"


class ThinkingGateway:
    """A stub gateway that adds a reasoning text, per model, to each 200 reply of `inner`.

    `key` is the reply field the provider uses: OpenRouter sends `reasoning`, others send
    `reasoning_content`; the Engine reads both.
    """

    def __init__(
        self, inner: Gateway | ToolGateway, reasoning: dict[str, str], key: str = "reasoning"
    ) -> None:
        self.inner = inner
        self.replies = inner.replies
        self.reasoning = reasoning
        self.key = key

    @property
    def seen(self) -> list[dict[str, Any]]:
        return self.inner.seen

    async def handle(self, request: httpx.Request) -> httpx.Response:
        response = await self.inner.handle(request)
        text_ = self.reasoning.get(json.loads(request.content)["model"])
        if response.status_code != 200 or text_ is None:
            return response
        data: dict[str, Any] = response.json()
        data["choices"][0]["message"][self.key] = text_
        cache = {"X-AIGW-Cache": response.headers.get("X-AIGW-Cache", "miss")}
        return httpx.Response(200, headers=cache, json=data)


async def _turn(
    recipe: str, replies: dict[str, str], reasoning: dict[str, str], key: str = "reasoning"
) -> ChatResult:
    """Run `recipe` as one chat turn over a gateway whose replies carry `reasoning`."""
    gateway = ThinkingGateway(Gateway(replies), reasoning, key)
    store, _ = chat_store()
    ref, reader = ingest_chat_input(store, MESSAGES)
    async with chat_world(gateway) as node:  # type: ignore[arg-type]
        return await run_turn(node, recipe, ref, reader)


# --- ① the gateway reply keeps the reasoning text ----------------------------------------------


@pytest.mark.parametrize("key", ["reasoning", "reasoning_content"])
def test_parse_choice_keeps_the_reasoning_text_under_either_name(key: str) -> None:
    """Both provider spellings reach the Choice as text, not only as a yes/no flag."""
    data = {"choices": [{"message": {"content": "4", key: THINKING}, "finish_reason": "stop"}]}

    choice = parse_choice(data)

    assert choice.reasoning == THINKING
    assert choice.has_reasoning is True


@pytest.mark.parametrize("raw", [None, "", "   \n", 42])
def test_parse_choice_has_no_reasoning_for_blank_or_non_text(raw: object) -> None:
    """F1: a blank, absent or non-string reasoning is None, and the answer is unchanged."""
    data = {"choices": [{"message": {"content": "4", "reasoning": raw}, "finish_reason": "stop"}]}

    choice = parse_choice(data)

    assert choice.reasoning is None
    assert choice.has_reasoning is False
    assert choice.content == "4"


# --- ②③④ the chat turn returns the Final Step's reasoning --------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["reasoning", "reasoning_content"])
async def test_one_model_chat_turn_returns_its_reasoning(key: str) -> None:
    result = await _turn(one_model_recipe(MODEL), {MODEL: "4"}, {MODEL: THINKING}, key)

    assert result.status == "answered"
    assert result.content == "4"
    assert result.reasoning == THINKING


@pytest.mark.asyncio
async def test_a_result_with_no_reasoning_keeps_its_bytes() -> None:
    """The key is left out, not written as null, so a result with no reasoning keeps its bytes."""
    result = await _turn(one_model_recipe(MODEL), {MODEL: "4"}, {})

    assert result.reasoning is None
    assert b"reasoning" not in encode_chat_result(result)


@pytest.mark.asyncio
async def test_a_fusion_returns_the_synthesizer_reasoning_not_a_member_reasoning() -> None:
    """Only the Final Step's reasoning comes back: members think too, but the answer is the
    synthesizer's, so its reasoning is the one the reply carries."""
    recipe = (_COMBINE_CONTRACT / "model_synthesizer_candidate.url4").read_text("utf-8").strip()
    replies = {
        "prov/member-a": "4",
        "prov/member-b": "4",
        "prov/member-c": "5",
        "prov/synth": "4",
    }
    reasoning = {
        "prov/member-a": "member a thinks",
        "prov/member-b": "member b thinks",
        "prov/member-c": "member c thinks",
        "prov/synth": THINKING,
    }

    result = await _turn(recipe, replies, reasoning)

    assert result.final_step is not None and result.final_step.binding == "synthesis_1"
    assert result.reasoning == THINKING


@pytest.mark.asyncio
async def test_a_reducer_answer_has_no_reasoning() -> None:
    """F2: a Vote wrote the answer, and a reducer does not think, so the reply says null rather
    than borrowing a member's reasoning."""
    recipe = (_COMBINE_CONTRACT / "vote_candidate.url4").read_text("utf-8").strip()
    replies = {"prov/member-a": "4", "prov/member-b": "4", "prov/member-c": "5"}
    reasoning = dict.fromkeys(replies, THINKING)

    result = await _turn(recipe, replies, reasoning)

    assert result.status == "answered"
    assert result.reasoning is None


@pytest.mark.asyncio
async def test_a_final_step_that_shares_its_call_with_a_member_has_no_reasoning() -> None:
    """F2: when the synthesizer and a member make the same call (same route, same params), the
    Engine cannot tell whose reasoning is whose, so it returns none."""
    recipe = (
        (_COMBINE_CONTRACT / "model_synthesizer_candidate.url4")
        .read_text("utf-8")
        .strip()
        .replace("/prov/synth(", "/prov/member-a(")
    )
    replies = {"prov/member-a": "4", "prov/member-b": "4", "prov/member-c": "5"}

    result = await _turn(recipe, replies, dict.fromkeys(replies, THINKING))

    assert result.status == "answered"
    assert result.reasoning is None


@pytest.mark.asyncio
async def test_reasoning_over_the_cap_is_dropped_and_only_its_size_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """F3: a reasoning over 1 MiB gives null and one log line with the size, never the text."""
    huge = "x" * (MAX_REASONING_BYTES + 1)

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        result = await _turn(one_model_recipe(MODEL), {MODEL: "4"}, {MODEL: huge})

    assert result.content == "4"
    assert result.reasoning is None
    lines = [r.getMessage() for r in caplog.records if r.name == _LOGGER]
    assert lines == [
        f"chat reasoning dropped: {MAX_REASONING_BYTES + 1} bytes is over the "
        f"{MAX_REASONING_BYTES}-byte cap"
    ]
    assert "xxxx" not in caplog.text


@pytest.mark.asyncio
async def test_reasoning_at_the_cap_is_kept() -> None:
    """The cap is inclusive: exactly 1 MiB still comes back."""
    exact = "y" * MAX_REASONING_BYTES

    result = await _turn(one_model_recipe(MODEL), {MODEL: "4"}, {MODEL: exact})

    assert result.reasoning == exact


@pytest.mark.asyncio
async def test_a_tools_turn_returns_the_final_call_reasoning() -> None:
    """With client tools the Final Step runs on the final-step route; its reasoning still comes
    back, next to the tool calls it decided on."""
    reply = Reply(content=None, tool_calls=[tool_call("call_1")], finish_reason="tool_calls")
    gateway = ThinkingGateway(ToolGateway({MODEL: reply}), {MODEL: THINKING})
    store, _ = chat_store()
    ref, reader = ingest_chat_input(store, INPUT_MESSAGES, [TOOL])

    async with tools_world(gateway) as node:  # type: ignore[arg-type]
        result = await run_turn(node, one_model_recipe(MODEL), ref, reader)

    assert result.finish_reason == "tool_calls"
    assert len(result.tool_calls) == 1
    assert result.reasoning == THINKING


# --- the Benchmark path holds none --------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_benchmark_run_keeps_no_reasoning_and_its_record_has_none() -> None:
    """The collector exists only inside a chat turn: the Candidate route of a benchmark Case
    binds none, and its Candidate Invocation record never carries the text."""
    gateway = ThinkingGateway(Gateway({MODEL: "4"}), {MODEL: THINKING})

    async with chat_world(gateway) as node:  # type: ignore[arg-type]
        invocation = await run_candidate_route(node, one_model_recipe(MODEL), render(text("2+2")))

    assert invocation.output == "4"
    assert THINKING not in invocation.model_dump_json()
    assert current_step_reasonings() is None
    record_step_reasoning(THINKING)  # outside a chat turn: a no-op, never an error
    assert current_step_reasonings() is None


# --- the CHAT_RESULT rules ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "fields",
    [
        {"status": "refused", "finish_reason": "content_filter", "content": "", "refusal": "No."},
        {"status": "abstained", "finish_reason": "stop", "content": ""},
    ],
    ids=["refused", "abstained"],
)
def test_only_an_answered_result_has_reasoning(fields: dict[str, Any]) -> None:
    """F4: a refused or abstained result has no answer, so no reasoning for one."""
    with pytest.raises(ValidationError, match="only an answered result has reasoning"):
        ChatResult(**fields, reasoning=THINKING)


def test_a_result_with_reasoning_round_trips() -> None:
    result = chat_result(reasoning=THINKING)

    assert decode_chat_result(encode_chat_result(result)).reasoning == THINKING


# --- ⑤ the chat reply carries it ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_plain_reply_carries_message_reasoning() -> None:
    resp = await post(chat_app(answered(chat_result(reasoning=THINKING))).app, body())

    assert resp.status_code == 200
    assert resp.json()["choices"][0]["message"]["reasoning"] == THINKING


@pytest.mark.asyncio
async def test_the_plain_reply_has_null_reasoning_when_there_is_none() -> None:
    resp = await post(chat_app(answered(chat_result())).app, body())

    assert resp.status_code == 200
    message = resp.json()["choices"][0]["message"]
    assert "reasoning" in message
    assert message["reasoning"] is None


@pytest.mark.asyncio
async def test_the_stream_sends_the_reasoning_once_in_the_first_delta() -> None:
    resp = await post(chat_app(answered(chat_result(reasoning=THINKING))).app, stream_body())

    chunks = [p for p in data_payloads(resp.content) if isinstance(p, dict) and p.get("choices")]
    deltas = [chunk["choices"][0]["delta"] for chunk in chunks]
    assert deltas[0] == {"role": "assistant", "reasoning": THINKING, "content": "Paris"}
    assert all("reasoning" not in delta for delta in deltas[1:])


@pytest.mark.asyncio
async def test_a_stream_with_no_reasoning_sends_no_reasoning_key() -> None:
    resp = await post(chat_app(answered(chat_result())).app, stream_body())

    chunks = [p for p in data_payloads(resp.content) if isinstance(p, dict) and p.get("choices")]
    assert chunks[0]["choices"][0]["delta"] == {"role": "assistant", "content": "Paris"}
