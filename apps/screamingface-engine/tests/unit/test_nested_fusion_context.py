"""A Fusion used as another Fusion's synthesizer sees the Case's pictures too (OME-1741).

``sf.Fusion([a], synthesizer=sf.Fusion([b], synthesizer=sf.Model(s)))``: the last synthesizer
``s`` reads ``{"input": <A's context>, "outputs": …}``. Once the SDK compiles that ``input`` as
JSON text (spec ``docs/spec/2026-11-30-OME-1741-nested-fusion-pictures.md``), the engine's Fusion
reader unwraps one layer at a time, at most ``MAX_FUSION_LAYERS``, down to the Case. These tests
pin that reader, and that every shape today's SDK sends keeps today's bytes.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from test_aigateway_connector import _MODEL, _MockAigateway
from test_fusion_context import (
    _IMAGE,
    _OUTPUTS,
    _envelope,
    _fusion_context,
    _picture_case,
    _sent_messages,
    _shown_case,
)

from screamingface_engine.benchmarks.contract import CANDIDATE_INPUT_SCHEMA
from screamingface_engine.benchmarks.invocation import evaluate_candidate_recipe
from screamingface_engine.grading_call_scope import grading_call_scope
from screamingface_engine.world.connector import (
    AigatewayConfig,
    _messages,
    build_aigateway_world,
)
from screamingface_engine.world.fusion_context import MAX_FUSION_LAYERS
from url4.core.errors import ResolutionError

pytestmark = pytest.mark.asyncio

_INNER_OUTPUTS = {"member_1": "about 42"}


def _nested(case_input: str, layers: int) -> str:
    """``layers`` Fusion contexts, each the ``input`` of the one above, as JSON text (spec)."""

    text: str = case_input
    for _ in range(layers):
        text = _fusion_context(text, outputs=_INNER_OUTPUTS)
    return text


@pytest.mark.parametrize("layers", [2, 3])
async def test_every_nested_synthesizer_gets_the_picture(layers: int) -> None:
    # STORY: as a researcher whose Fusion's synthesizer is itself a Fusion, the last model that
    # writes the answer looks at the chart, not at its base64.
    messages = await _sent_messages(_nested(_picture_case(), layers))

    content = messages[1]["content"]
    assert content[0] == _IMAGE
    assert len(content) == 2
    # INVARIANT (spec step 4): every layer is rebuilt as url4 renders it, the deepest input
    # replaced by the shown Case; member outputs untouched.
    assert content[1] == {"type": "text", "text": _nested(_shown_case(), layers)}
    assert "base64," not in content[1]["text"]


async def test_the_reader_unwraps_up_to_its_bound() -> None:
    messages = await _sent_messages(_nested(_picture_case(), MAX_FUSION_LAYERS))

    assert messages[1]["content"][0] == _IMAGE
    assert "base64," not in messages[1]["content"][1]["text"]


@pytest.mark.parametrize("case_input", ["What is 6 times 7?", _picture_case()])
def test_a_fusion_nested_past_the_bound_is_refused_by_name(case_input: str) -> None:
    # INVARIANT (spec step 3): past the bound the reader cannot know whether a picture lies
    # below, and sending base64 as text is what OME-1741 forbids, so it refuses by name.
    context = _nested(case_input, MAX_FUSION_LAYERS + 1)

    with pytest.raises(ResolutionError) as caught:
        _messages(context, None)

    assert caught.value.code == "invalid_candidate_input"
    assert f"nests more than {MAX_FUSION_LAYERS} Fusions" in str(caught.value)


async def test_a_single_level_fusion_request_body_is_unchanged() -> None:
    # INVARIANT (spec, byte-identical): the OME-1679 path sends exactly what it did.
    messages = await _sent_messages(_fusion_context(_picture_case()))

    assert messages == [
        {"role": "system", "content": "Synthesize."},
        {
            "role": "user",
            "content": [
                _IMAGE,
                {"type": "text", "text": json.dumps({"input": _shown_case(), "outputs": _OUTPUTS})},
            ],
        },
    ]


@pytest.mark.parametrize("layers", [1, 2, 3])
@pytest.mark.parametrize(
    "case_input",
    [
        "What is 6 times 7?",
        _envelope(CANDIDATE_INPUT_SCHEMA, {"role": "user", "content": "What is 6 times 7?"}),
    ],
    ids=["plain prompt", "v1 conversation"],
)
async def test_a_text_only_nested_case_is_sent_as_written(case_input: str, layers: int) -> None:
    # INVARIANT (owner decision 2026-11-30): only a picture Case changes what is sent.
    context = _nested(case_input, layers)

    assert await _sent_messages(context) == [
        {"role": "system", "content": "Synthesize."},
        {"role": "user", "content": context},
    ]


def _todays_nested_context(case_input: str) -> str:
    """What today's SDK hands the last synthesizer: the inner input is url4 struct text."""

    inner = "{input: '" + case_input.replace("\\", "\\\\").replace("'", "\\'") + "', "
    inner += "outputs: {member_1: '42'}}"
    return json.dumps({"input": inner, "outputs": {"member_1": "42"}})


@pytest.mark.parametrize(
    "context",
    [
        _todays_nested_context(_picture_case()),
        _todays_nested_context("What is 6 times 7?"),
        # Malformed inner JSON that opens like a Fusion layer.
        _fusion_context('{"input": "unterminated'),
        # An inner object under input breaks the combine parser's "input is text" rule.
        json.dumps(
            {"input": json.dumps({"input": {"x": _picture_case()}, "outputs": {}}), "outputs": {}}
        ),
        # Inner JSON of another shape: no Fusion writes it, so it is not unwrapped.
        _fusion_context(json.dumps({"input": _picture_case(), "metadata": "custom"})),
    ],
    ids=[
        "today's nested picture",
        "today's nested text",
        "inner JSON malformed",
        "inner input an object",
        "inner not a Fusion layer",
    ],
)
def test_any_other_nested_text_is_sent_as_written(context: str) -> None:
    # WHY (spec step 5): an engine with this reader serves today's SDK exactly as before, so it
    # deploys first; anything not of the Fusion shape at a layer ends the unwrap there.
    assert _messages(context, None) == [{"role": "user", "content": context}]


def test_a_broken_picture_in_a_nested_case_is_refused_by_name() -> None:
    # INVARIANT: the deepest input is read by the members' rules, at any depth.
    case = _picture_case().replace("data:image/png", "https://insecure-website.com/a.png#")

    with pytest.raises(ResolutionError) as caught:
        _messages(_nested(case, 2), None)

    assert caught.value.code == "invalid_candidate_input"
    assert "the Fusion input, message 1 part 1" in str(caught.value)


def test_a_grading_call_with_a_nested_picture_context_is_refused() -> None:
    # INVARIANT (spec D6): a judge reads text only, nested or not.
    with grading_call_scope("case-1"), pytest.raises(ResolutionError) as caught:
        _messages(_nested(_picture_case(), 2), None)

    assert "judges read text only" in str(caught.value)


def _nested_recipe() -> str:
    """The spec's wire shape built by url4: A's context bound as its own struct source, and
    handed to B's synthesizer as a quoted reference, so ``s`` reads it as JSON text."""

    route = f"/{_MODEL}"
    return (
        f"(model_1:0.0:{route}($input)!'Answer.', "
        "context_1:0.0:{input: '$input', outputs: {member_1: '$model_1'}}, "
        f"model_2:0.0:{route}($context_1)!'Answer.', "
        f"synthesis_2:0.0:{route}({{input: '$context_1', outputs: {{member_1: '$model_2'}}}})"
        "!'Synthesize.')!'$synthesis_2'"
    )


async def test_the_wire_shape_url4_builds_sends_the_picture_to_every_model() -> None:
    # WHY end to end: proves the run-time text the SDK will emit (spec wire shape) is what this
    # reader reads, through url4's own struct rendering and $ substitution.
    gw = _MockAigateway((_MODEL,), responses={_MODEL: "42"}, web_search=False)
    cfg = AigatewayConfig(models=gw.models, default_model=_MODEL)
    async with gw.client() as client:
        world = await build_aigateway_world(cfg, client=client)
        try:
            await evaluate_candidate_recipe(world.node, _nested_recipe(), _picture_case())
        finally:
            await world.aclose()

    posts: list[Any] = [json.loads(post.content)["messages"][-1] for post in gw.posts_to(_MODEL)]
    assert len(posts) == 3
    member_a, member_b, synthesizer = (post["content"] for post in posts)
    assert member_a[-1] == _IMAGE
    assert member_b[0] == _IMAGE
    assert synthesizer[0] == _IMAGE
    assert json.loads(json.loads(synthesizer[1]["text"])["input"]) == {
        "input": _shown_case(),
        "outputs": {"member_1": "42"},
    }
    assert "base64," not in synthesizer[1]["text"]
