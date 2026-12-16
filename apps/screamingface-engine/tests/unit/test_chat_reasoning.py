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
from _gate_world import fixture
from pydantic import ValidationError

import screamingface_engine.chat.result as chat_result_module
import screamingface_engine.world.chat_turn
from screamingface_engine.benchmarks.operation_outputs import final_operation_fingerprint
from screamingface_engine.chat.recipe import one_model_recipe
from screamingface_engine.chat.result import (
    CHAT_RESULT_MAX_BYTES,
    ChatResult,
    decode_chat_result,
    encode_chat_result,
)
from screamingface_engine.chat.views import RETURNED_REASONING_KEY
from screamingface_engine.chat.wire import ResponseMessage
from screamingface_engine.world.chat_reasoning import (
    MAX_REASONING_BYTES,
    StepReasonings,
    capped_reasoning,
    current_step_reasonings,
    fit_reasoning_to_result_limit,
    record_step_reasoning,
)
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.model_response import parse_choice, raise_if_unusable
from url4 import RelExpr, expr, render, src, text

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
async def test_reasoning_over_the_cap_keeps_both_ends_and_logs_only_its_size(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """F3: a 2,100,000-byte reasoning keeps its first and last 512 KiB around a marker naming
    the cut, because the conclusion is at the end and a cut text must not read as complete."""
    huge = "S" * 600_000 + "M" * 900_000 + "E" * 600_000

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        result = await _turn(one_model_recipe(MODEL), {MODEL: "4"}, {MODEL: huge})

    assert result.content == "4"
    # 1,051,424 = 2,100,000 total minus the 1,048,576 bytes kept; no byte of the middle survives.
    assert result.reasoning == (
        "S" * 524_288
        + "\n\n[… 1,051,424 bytes of reasoning cut here: "
        + "2,100,000 bytes in total, 1,048,576 bytes kept …]\n\n"
        + "E" * 524_288
    )
    lines = [r.getMessage() for r in caplog.records if r.name == _LOGGER]
    assert lines == [
        f"chat reasoning cut: 2100000 bytes is over the {MAX_REASONING_BYTES}-byte cap"
    ]
    assert "SSSS" not in caplog.text


def test_a_cut_inside_a_character_drops_the_half_character_and_counts_exactly() -> None:
    """Both cuts land inside a 2-byte "é": the half characters go, so the text stays valid UTF-8,
    and the marker counts the bytes really cut (2 more than 1 MiB short of the total)."""
    text_in = (
        "x" + "é" * 600_000 + "y"
    )  # 1,200,002 bytes; byte 524,288 and the tail start split an é

    capped = capped_reasoning(text_in)

    assert capped == (
        "x"
        + "é" * 262_143
        + "\n\n[… 151,428 bytes of reasoning cut here: "
        + "1,200,002 bytes in total, 1,048,574 bytes kept …]\n\n"
        + "é" * 262_143
        + "y"
    )


@pytest.mark.asyncio
async def test_reasoning_at_the_cap_is_kept() -> None:
    """The cap is inclusive: exactly 1 MiB still comes back."""
    exact = "y" * MAX_REASONING_BYTES

    result = await _turn(one_model_recipe(MODEL), {MODEL: "4"}, {MODEL: exact})

    assert result.reasoning == exact


def test_an_answer_that_fits_alone_keeps_it_when_its_reasoning_does_not() -> None:
    """Review blocker 1: a 7.5 MiB answer fits the 8 MiB chat result limit alone; with 1 MiB of
    reasoning the record would be refused (502 result_too_large). The reasoning gives way, both
    ends kept, and the answer comes back whole."""
    answer = "A" * 7_864_320
    reasoning = "S" * 524_288 + "E" * 524_288
    result = chat_result(content=answer, reasoning=reasoning)
    assert len(encode_chat_result(result)) > CHAT_RESULT_MAX_BYTES  # the reviewer's failure

    fitted = fit_reasoning_to_result_limit(result)

    assert len(encode_chat_result(fitted)) <= CHAT_RESULT_MAX_BYTES
    assert fitted.content == answer
    assert fitted.reasoning is not None
    assert fitted.reasoning.startswith("SSSS")
    assert fitted.reasoning.endswith("EEEE")
    assert "bytes of reasoning cut here: 1,048,576 bytes in total" in fitted.reasoning


def test_a_result_that_fits_keeps_its_reasoning_untouched() -> None:
    result = chat_result(reasoning=THINKING)

    assert fit_reasoning_to_result_limit(result) is result


def test_escaped_reasoning_still_fits_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """A newline is 1 byte of text but 2 in JSON, so the first cut can still be over; the fit
    cuts again until the record fits."""
    monkeypatch.setattr(chat_result_module, "CHAT_RESULT_MAX_BYTES", 5_000)
    result = chat_result(content="4", reasoning="\n" * 20_000)

    fitted = fit_reasoning_to_result_limit(result)

    assert len(encode_chat_result(fitted)) <= 5_000
    assert fitted.reasoning is not None and "cut here" in fitted.reasoning


def test_reasoning_with_no_room_left_is_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    """An answer that leaves no room for even the marker goes alone, still answered."""
    answer = "A" * 4_900
    monkeypatch.setattr(
        chat_result_module,
        "CHAT_RESULT_MAX_BYTES",
        len(encode_chat_result(chat_result(content=answer))),
    )

    fitted = fit_reasoning_to_result_limit(chat_result(content=answer, reasoning=THINKING))

    assert fitted.status == "answered"
    assert fitted.content == answer
    assert fitted.reasoning is None


@pytest.mark.asyncio
async def test_a_chat_turn_over_the_result_limit_still_returns_the_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The turn fits its result before it returns it, so the App never reads back a record over
    the limit because of reasoning."""
    monkeypatch.setattr(chat_result_module, "CHAT_RESULT_MAX_BYTES", 2_000)

    result = await _turn(one_model_recipe(MODEL), {MODEL: "4"}, {MODEL: THINKING * 100})

    assert result.content == "4"
    assert len(encode_chat_result(result)) <= 2_000
    assert result.reasoning is not None and "cut here" in result.reasoning


class SurrogateGateway(ThinkingGateway):
    """A stub gateway whose reasoning holds a lone UTF-16 surrogate, written as the JSON escape
    `\\ud800`: valid JSON, but not encodable as UTF-8."""

    async def handle(self, request: httpx.Request) -> httpx.Response:
        response = await super().handle(request)
        raw = response.content.replace(b"SURROGATE", b"\\ud800")
        cache = {"X-AIGW-Cache": response.headers.get("X-AIGW-Cache", "miss")}
        return httpx.Response(
            200, headers={**cache, "Content-Type": "application/json"}, content=raw
        )


@pytest.mark.asyncio
async def test_a_lone_surrogate_in_reasoning_does_not_fail_the_reply() -> None:
    """Review blocker 1: a strict UTF-8 encode of the reasoning raised and failed the whole turn.
    The bad character becomes "?" and the answer comes back."""
    gateway = SurrogateGateway(Gateway({MODEL: "4"}), {MODEL: "before SURROGATE after"})
    store, _ = chat_store()
    ref, reader = ingest_chat_input(store, MESSAGES)
    async with chat_world(gateway) as node:  # type: ignore[arg-type]
        result = await run_turn(node, one_model_recipe(MODEL), ref, reader)

    assert result.content == "4"
    assert result.reasoning == "before ? after"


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


# --- N1: the turn holds one text however many steps run ----------------------------------------


@pytest.mark.asyncio
async def test_a_fusion_turn_holds_only_the_final_steps_reasoning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Four steps write reasoning, one is read: the collector keeps that one and drops the three
    member texts as they arrive, so a turn's memory is one text, not one per step."""
    made: list[StepReasonings] = []

    def spy(target: Any) -> StepReasonings:
        collector = StepReasonings(target)
        made.append(collector)
        return collector

    monkeypatch.setattr(screamingface_engine.world.chat_turn, "StepReasonings", spy)
    recipe = (_COMBINE_CONTRACT / "model_synthesizer_candidate.url4").read_text("utf-8").strip()
    replies = {"prov/member-a": "4", "prov/member-b": "4", "prov/member-c": "5", "prov/synth": "4"}
    reasoning = {model: f"{model} thinks" for model in replies} | {"prov/synth": THINKING}

    result = await _turn(recipe, replies, reasoning)

    (collector,) = made
    assert len(collector) == 1
    assert collector.reasoning == THINKING
    assert result.reasoning == THINKING


def test_two_calls_with_the_final_steps_identity_keep_no_reasoning() -> None:
    """Review round 4: the identity is only a route and its params, so a second call on it cannot
    be told apart from the Final Step's; the collector keeps nothing rather than guess."""
    target = ("/prov/a", ())
    collector = StepReasonings(target)

    collector.add(target, "first thoughts")
    collector.add(("/prov/b", ()), "another step's thoughts")
    collector.add(target, "second thoughts")

    assert collector.reasoning is None
    assert len(collector) == 0


def test_one_call_with_the_final_steps_identity_keeps_its_reasoning() -> None:
    target = ("/prov/a", ())
    collector = StepReasonings(target)

    collector.add(("/prov/b", ()), "another step's thoughts")
    collector.add(target, "first thoughts")

    assert collector.reasoning == "first thoughts"
    assert len(collector) == 1


def test_a_collector_with_no_final_step_keeps_nothing() -> None:
    collector = StepReasonings(None)

    collector.add(("/prov/a", ()), THINKING)

    assert collector.reasoning is None
    assert len(collector) == 0


@pytest.mark.parametrize(("required", "expected"), [(True, True), (False, False)])
def test_an_optional_final_step_has_no_reasoning_identity(required: bool, expected: bool) -> None:
    """Stricter than attribution on purpose: an optional step can fail after its call was
    recorded, so its identity is None and the reply says null."""
    recipe = render(
        expr(
            src(
                RelExpr(path="/prov/a", context="$input", intent=text("Answer.")),
                name="model_1",
                weight=0.0,
                required=required,
            ),
            intent=text("$model_1"),
        )
    )

    fingerprint = final_operation_fingerprint(recipe)

    assert (fingerprint == ("/prov/a", ())) is expected
    assert (fingerprint is None) is not expected


# --- N3: a Gate or Router answer ----------------------------------------------------------------

_GATE_REPLIES = {"prov/math": "M", "prov/coder": "C", "prov/general": "G"}
_GATE_MESSAGES = [{"role": "user", "content": "An integral please: what is 2 + 2?"}]


@pytest.mark.asyncio
async def test_a_gate_answer_without_tools_has_no_reasoning() -> None:
    """The final operation of a Gate is its JOIN, not a model call, so the turn cannot tell which
    branch step wrote the answer from the recipe alone: null, never a guess."""
    gateway = ThinkingGateway(Gateway(dict(_GATE_REPLIES)), dict.fromkeys(_GATE_REPLIES, THINKING))
    store, _ = chat_store()
    ref, reader = ingest_chat_input(store, _GATE_MESSAGES)

    async with chat_world(gateway) as node:  # type: ignore[arg-type]
        result = await run_turn(node, fixture("keyword_router.url4"), ref, reader)

    assert result.content == "M"
    assert result.reasoning is None


@pytest.mark.asyncio
async def test_a_gate_answer_with_tools_returns_the_chosen_branch_reasoning() -> None:
    """With client tools the chosen branch's model step runs on the final-step route, which
    records exactly one final call, so its reasoning is known and comes back."""
    replies = {model: Reply(content=answer) for model, answer in _GATE_REPLIES.items()}
    gateway = ThinkingGateway(ToolGateway(replies), {"prov/math": THINKING})
    store, _ = chat_store()
    ref, reader = ingest_chat_input(store, _GATE_MESSAGES, [TOOL])

    async with tools_world(gateway) as node:  # type: ignore[arg-type]
        result = await run_turn(node, fixture("keyword_router.url4"), ref, reader)

    assert result.content == "M"
    assert result.reasoning == THINKING


# --- A2: the reasoning a client echoes back is not sent to the provider --------------------------


@pytest.mark.asyncio
async def test_reasoning_in_the_client_history_is_not_sent_to_the_provider() -> None:
    """A client that appends the reply message to its next request echoes `reasoning`. The final
    step drops that one key before the provider call (it would be billed again as prompt), and
    keeps every other key the client sent, such as `reasoning_details`."""
    details = [{"type": "reasoning.text", "text": "kept for tool continuity"}]
    history: list[dict[str, Any]] = [
        {"role": "user", "content": "Weather in Paris?"},
        {
            "role": "assistant",
            "content": "Sunny.",
            "reasoning": THINKING,
            "reasoning_details": details,
        },
        {"role": "user", "content": "And tomorrow?"},
    ]
    gateway = ToolGateway({MODEL: Reply(content="Rain.")})
    store, _ = chat_store()
    ref, reader = ingest_chat_input(store, history, [TOOL])

    async with tools_world(gateway) as node:
        result = await run_turn(node, one_model_recipe(MODEL), ref, reader)

    assert result.content == "Rain."
    (sent,) = gateway.seen
    (assistant,) = [m for m in sent["messages"] if m["role"] == "assistant"]
    assert assistant == {"role": "assistant", "content": "Sunny.", "reasoning_details": details}
    assert THINKING not in json.dumps(sent)


def test_the_dropped_key_is_the_reply_field() -> None:
    """The key the final step drops is the field the reply writes, so the two cannot drift."""
    assert RETURNED_REASONING_KEY in ResponseMessage.model_fields


# --- review round 4 ------------------------------------------------------------------------------


class OrderedThinkingGateway:
    """A stub gateway whose n-th reply carries the n-th answer and the n-th reasoning, so two calls
    to the same model can be told apart."""

    def __init__(self, answers: list[str], notes: list[str]) -> None:
        self.inner = Gateway({MODEL: lambda _sent: answers[len(self.inner.seen) - 1]})
        self.replies = self.inner.replies
        self.notes = notes

    @property
    def seen(self) -> list[dict[str, Any]]:
        return self.inner.seen

    async def handle(self, request: httpx.Request) -> httpx.Response:
        response = await self.inner.handle(request)
        data: dict[str, Any] = response.json()
        data["choices"][0]["message"]["reasoning"] = self.notes[len(self.inner.seen) - 1]
        return httpx.Response(200, headers={"X-AIGW-Cache": "miss"}, json=data)


# The review's recipe: `other` is not a numbered binding, so `model_1` is the only claimant of
# `/prov/a`, yet `other` calls `/prov/a` too, after `model_1` (it reads `$model_1`).
SHARED_ROUTE_RECIPE = (
    "(model_1:0.0:/prov/a($input)!'FIRST_TAG', other:0.0:/prov/a($model_1)!'LAST_TAG')!'$model_1'"
)


@pytest.mark.asyncio
async def test_a_second_call_on_the_final_steps_route_returns_no_reasoning_on_either_reply() -> (
    None
):
    """Review round 4, item 1: the reply carried `model_1`'s answer with `other`'s reasoning. Now
    the turn returns no reasoning, and so do the plain and the streamed reply built from it."""
    gateway = OrderedThinkingGateway(["answerA", "answerB"], ["noteA", "noteB"])
    store, _ = chat_store()
    ref, reader = ingest_chat_input(store, MESSAGES)
    async with chat_world(gateway) as node:  # type: ignore[arg-type]
        result = await run_turn(node, SHARED_ROUTE_RECIPE, ref, reader)

    assert len(gateway.seen) == 2  # both calls ran
    assert result.content == "answerA"
    assert result.reasoning is None
    plain = await post(chat_app(answered(result)).app, body())
    assert plain.json()["choices"][0]["message"]["reasoning"] is None
    streamed = await post(chat_app(answered(result)).app, stream_body())
    deltas = [
        p["choices"][0]["delta"]
        for p in data_payloads(streamed.content)
        if isinstance(p, dict) and p.get("choices")
    ]
    assert all("reasoning" not in delta for delta in deltas)


@pytest.mark.parametrize("first", ["   ", ["a", "list"], 42])
def test_a_blank_or_non_text_reasoning_content_does_not_hide_the_reasoning_field(
    first: object,
) -> None:
    """Review round 4, item 3: the first field present won even when it held no text."""
    data = {
        "choices": [
            {
                "message": {"content": "4", "reasoning_content": first, "reasoning": THINKING},
                "finish_reason": "stop",
            }
        ]
    }

    choice = parse_choice(data)

    assert choice.reasoning == THINKING
    assert choice.has_reasoning is True


def test_a_reasoning_only_reply_behind_a_blank_field_is_empty_content_not_malformed() -> None:
    """Review round 4, item 3: with `content` null, the blank `reasoning_content` made the reply
    read as malformed (`aigateway_bad_response`) instead of reasoning-only."""
    data = {
        "choices": [
            {
                "message": {"content": None, "reasoning_content": "   ", "reasoning": "valid"},
                "finish_reason": "stop",
            }
        ]
    }

    with pytest.raises(RunnerRequestError) as caught:
        raise_if_unusable(parse_choice(data))

    assert caught.value.code == "model_empty_content"


def test_a_room_too_small_for_any_text_drops_the_reasoning() -> None:
    """Review round 4, item 4: 999 bytes with 85 bytes of room gave a marker claiming 1 byte kept
    and no text at all. When no byte of the text fits, there is no reasoning."""
    assert capped_reasoning("x" * 999, json_room=85) is None


def test_a_cut_to_a_small_room_counts_the_bytes_really_kept() -> None:
    text_in = "S" * 500 + "E" * 499  # 999 bytes

    capped = capped_reasoning(text_in, json_room=300)

    assert capped is not None and len(capped.encode("utf-8")) + 2 <= 300
    head, _, tail = capped.partition("\n\n[… ")
    tail = tail.split(" …]\n\n")[1]
    kept = len(head) + len(tail)
    assert kept > 0
    assert head == "S" * len(head) and tail == "E" * len(tail)
    assert (
        f"{999 - kept:,} bytes of reasoning cut here: 999 bytes in total, {kept:,} bytes kept"
        in (capped)
    )


@pytest.mark.asyncio
async def test_an_over_cap_reasoning_fitted_to_a_small_room_names_the_original_total(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review round 4, item 4: the turn trimmed a long reasoning to 1 MiB when it collected it,
    then cut that again to fit the result, and the second marker named the 1 MiB text as the
    total. There is now one cut, counted against the original 2,100,000 bytes."""
    monkeypatch.setattr(chat_result_module, "CHAT_RESULT_MAX_BYTES", 5_000)
    huge = "S" * 1_050_000 + "E" * 1_050_000

    result = await _turn(one_model_recipe(MODEL), {MODEL: "4"}, {MODEL: huge})

    assert result.content == "4"
    assert len(encode_chat_result(result)) <= 5_000
    assert result.reasoning is not None
    assert result.reasoning.count("bytes of reasoning cut here") == 1
    assert "bytes of reasoning cut here: 2,100,000 bytes in total" in result.reasoning
