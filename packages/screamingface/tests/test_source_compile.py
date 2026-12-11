"""SV-3, SV-4, SV-7 to SV-10, SV-12, SV-15 and DS-3 to DS-6: the compiled text and the
Candidate of a recipe with a sf.DataSource.

FEATURE: a data source in the recipes of the sf client
(docs/spec/2026-12-03-syfthub-search-route.md,
D16.3, D16.4, D17.2 and D17.3; plan unit U9, PD33 to PD35 and PD37, and plan unit U12, PD49 to
PD53). The rows DS-4, DS-5 and DS-6 of U12 replace the rows SV-6 and SV-11 of U9, and the
compile of a source after a stage.

STORY: as an SDK user, I put a source in a recipe as a block member, a pipeline stage or the
context of a model. The client compiles it to the forms that the Engine runs (the U8 forms of
apps/screamingface-engine/tests/unit/test_syfthub_benchmark_candidate.py), and the bytes of a
recipe with no source do not change.

WHY the canonical spelling: the url4 renderer writes a call with params in its canonical form
(url4 spec 8.1.4), ``/syfthub?limit=5&q=(nasa/news)!'...'``. The Engine forms are written as
``/syfthub(nasa/news)!'...';limit=5``. The two texts parse to the same node, and
``test_the_canonical_spelling_is_the_engine_form`` proves it.

Each test of an emitted text compares the full text. Offline: no request is made.
"""

from __future__ import annotations

import re
import warnings
from typing import Any, cast

import pytest
from _combine_flow_fixtures import flow_operators
from url4 import Expression, Source, build, render

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.model import _compiled_candidate, _member_projection
from screamingface._surface.source_positions import SOURCE_AFTER_STAGE
from screamingface.fusion import FusionNode
from screamingface.operation import OperationInfo

M = "openai/gpt-4o-mini"
SCHEMA = '"schema":"screamingface.recipe.v1"'
#: The source call of PD34 with a text query, and its metadata node (PD38).
SRC = "source_1:0.0:/syfthub?limit=5&q=(nasa/news)!'what happened'"
SRC_NODE = (
    '{"binding":"source_1","kind":"source","limit":5,"name":"news","named":false,'
    '"query":"what happened","source":"syfthub/nasa/news"}'
)
#: The source call with sf.REQUEST, and its node (the request mark is null). It is the same call in
#: each position (PD51).
SRC_REQUEST = "source_1:0.0:/syfthub?limit=5&q=(nasa/news)!'$input'"
SRC_REQUEST_NODE = (
    '{"binding":"source_1","kind":"source","limit":5,"name":"news","named":false,'
    '"query":null,"source":"syfthub/nasa/news"}'
)
WRITER_NODE = (
    '{"binding":"synthesis_1","kind":"model","name":"gpt-4o-mini","named":false,"role":"synthesis"}'
)


def _model_node(binding: str) -> str:
    return (
        f'{{"binding":"{binding}","kind":"model","name":"gpt-4o-mini","named":false,'
        '"role":"model"}'
    )


def _url4(recipe: sf.Recipe) -> str:
    return compile_candidate(recipe, operators=flow_operators()).url4


def _text_source(**options: Any) -> sf.DataSource:
    return sf.DataSource("syfthub/nasa/news", query="what happened", **options)


def _request_source() -> sf.DataSource:
    return sf.DataSource("syfthub/nasa/news", query=sf.REQUEST)


def _source_calls(url4: str) -> list[str]:
    """The names of the source calls of a compiled text, at each depth, in text order."""

    names: list[str] = []

    def visit(node: object) -> None:
        if isinstance(node, Expression):
            for child in node.sources:
                if isinstance(child, Source) and child.name is not None:
                    if child.name.startswith("source_"):
                        names.append(child.name)
                    visit(child.value)

    visit(build(url4))
    return names


# --- SV-3: no source, no change -------------------------------------------------------------

#: The three texts of the compiler before unit U9 (run on 2026-12-08, before the change).
GOLDEN_MODEL = (
    '(model_1:0.0:/openai/gpt-4o-mini($input)!\'p\', _sf_recipe:0.0:\'{"recipe":{"binding":'
    '"model_1","kind":"model","name":"gpt-4o-mini","named":false,"role":"model"},'
    '"schema":"screamingface.recipe.v1"}\')!\'$model_1\''
)
GOLDEN_BLOCK = (
    "(model_1:0.0:/openai/gpt-4o-mini($input)!'a', model_2:0.0:/anthropic/claude-3-haiku($input)"
    "!'b', synthesis_1:0.0:/openai/gpt-4o-mini({input: '$input', outputs: {member_1: '$model_1', "
    "member_2: '$model_2'}})!'Produce the final answer to the original request. Synthesize the "
    "strongest supported answer from the panel responses, and follow every instruction and "
    'formatting constraint in the original request.\', _sf_recipe:0.0:\'{"recipe":{"binding":'
    '"synthesis_1","kind":"fusion","members":[{"binding":"model_1","kind":"model","name":'
    '"gpt-4o-mini","named":false,"role":"model"},{"binding":"model_2","kind":"model","name":'
    '"claude-3-haiku","named":false,"role":"model"}],"name":"gpt-4o-mini+claude-3-haiku",'
    '"synthesizer":{"binding":"synthesis_1","kind":"model","name":"gpt-4o-mini","named":false,'
    '"role":"synthesis"}},"schema":"screamingface.recipe.v1"}\')!\'$synthesis_1\''
)
GOLDEN_PIPELINE = (
    "(model_1:0.0:/openai/gpt-4o-mini($input)!'first', model_2:0.0:/anthropic/claude-3-haiku("
    '$model_1)!\'second\', _sf_recipe:0.0:\'{"recipe":{"binding":"model_2","kind":'
    '"pipeline","name":"gpt-4o-mini->claude-3-haiku","named":false,"stages":[{"binding":'
    '"model_1","kind":"model","name":"gpt-4o-mini","named":false,"role":"model"},{"binding":'
    '"model_2","kind":"model","name":"claude-3-haiku","named":false,"role":"model"}]},'
    '"schema":"screamingface.recipe.v1"}\')!\'$model_2\''
)


def _golden_block() -> sf.Recipe:
    members = [sf.Model(M, prompt="a"), sf.Model("anthropic/claude-3-haiku", prompt="b")]
    return sf.Fanout(members) >> sf.Synthesize(M)


def _golden_pipeline() -> sf.Recipe:
    return sf.Model(M, prompt="first") >> sf.Model("anthropic/claude-3-haiku", prompt="second")


@pytest.mark.parametrize(
    ("recipe", "golden"),
    [
        (lambda: sf.Model(M, prompt="p"), GOLDEN_MODEL),
        (_golden_block, GOLDEN_BLOCK),
        (_golden_pipeline, GOLDEN_PIPELINE),
    ],
    ids=["model", "block", "pipeline"],
)
def test_a_recipe_with_no_source_keeps_its_bytes(recipe: Any, golden: str) -> None:
    """SV-3: a model, a block and a pipeline with no source compile to the bytes of before U9."""

    assert compile_candidate(recipe()).url4 == golden


# --- SV-4: a source as a Fanout member ---------------------------------------------------------

BLOCK = (
    f"({SRC}, model_1:0.0:/openai/gpt-4o-mini($input)!'member', "
    "synthesis_1:0.0:/openai/gpt-4o-mini({input: '$input', outputs: {member_1: '$source_1', "
    "member_2: '$model_1'}})!'write', "
    '_sf_recipe:0.0:\'{"recipe":{"binding":"synthesis_1","kind":"fusion","members":'
    f'[{SRC_NODE},{_model_node("model_1")}],"name":"news+gpt-4o-mini","synthesizer":'
    f"{WRITER_NODE}}},{SCHEMA}}}')!'$synthesis_1'"
)
# The Concat spec as the client writes it (the Engine form _CONCAT_SPEC of U8).
CONCAT_SPEC = (
    r'{"extract":null,"members":["member_1","member_2"],"normalize":null,'
    r'"reduce":{"args":{"label":true,"separator":"\\n\\n---\\n\\n"},"op":"join@1"},'
    r'"reducer":"concat","schema":"screamingface.combine-spec.v1",'
    r'"select":{"args":{},"op":"all@1"},"weights":null}'
)
CONCAT = (
    f"({SRC}, model_1:0.0:/openai/gpt-4o-mini($input)!'member', "
    "synthesis_1:0.0:/ensemble/combine/v1?binding=synthesis_1&q=({input: '$input', outputs: "
    f"{{member_1: '$source_1', member_2: '$model_1'}}}})!'{CONCAT_SPEC}', "
    "model_2:0.0:/openai/gpt-4o-mini($synthesis_1)!'write', "
    '_sf_recipe:0.0:\'{"recipe":{"binding":"model_2","kind":"pipeline","name":'
    '"news+gpt-4o-mini->gpt-4o-mini","named":false,"stages":[{"binding":"synthesis_1",'
    f'"kind":"fusion","members":[{SRC_NODE},{_model_node("model_1")}],"name":'
    '"news+gpt-4o-mini","synthesizer":{"binding":"synthesis_1","kind":"reducer","name":'
    f"\"concat\"}}}},{_model_node('model_2')}]}},{SCHEMA}}}')!'$model_2'"
)


def _block() -> sf.Recipe:
    return sf.Fanout([_text_source(), sf.Model(M, prompt="member")]) >> sf.Synthesize(
        M, prompt="write"
    )


def _concat() -> sf.Recipe:
    return (
        sf.Fanout([_text_source(), sf.Model(M, prompt="member")])
        >> sf.Concat()
        >> sf.Synthesize(M, prompt="write")
    )


def test_a_source_member_closed_by_synthesize_gives_the_block_form() -> None:
    """SV-4: the call ``source_1`` and the writer reads ``$source_1`` in the slot of the member."""

    assert _url4(_block()) == BLOCK


def test_a_source_member_closed_by_concat_gives_the_concat_form() -> None:
    """SV-4: the combine call joins ``$source_1`` and the member, then the writer reads it."""

    assert _url4(_concat()) == CONCAT


# --- SV-5: the escape of a query text ----------------------------------------------------------

ESCAPED = (
    r"(source_1:0.0:/syfthub?limit=5&q=(nasa/news)!'it\'s $$5 a\\b', "
    r"model_1:0.0:/openai/gpt-4o-mini($source_1)!'answer', "
    r"_sf_recipe:0.0:'{"
    r'"recipe":{"binding":"model_1","kind":"pipeline","name":"news->gpt-4o-mini","named":false,'
    r'"stages":[{"binding":"source_1","kind":"source","limit":5,"name":"news","named":false,'
    r'"query":"it\'s $5 a\\\\b","source":"syfthub/nasa/news"},'
    r'{"binding":"model_1","kind":"model","name":"gpt-4o-mini","named":false,"role":"model"}]},'
    r'"schema":"screamingface.recipe.v1"}' + r"')!'$model_1'"
)


def test_a_query_text_is_escaped_as_a_prompt() -> None:
    """SV-5: a ``$`` is doubled, a quote and a backslash get a backslash: text stays text."""

    recipe = sf.DataSource("syfthub/nasa/news", query="it's $5 a\\b") >> sf.Model(
        M, prompt="answer"
    )

    assert _url4(recipe) == ESCAPED


# --- DS-4 and SV-8: sf.REQUEST, and a source as a stage -----------------------------------------

SOURCE_PIPELINE = (
    f"({SRC_REQUEST}, model_1:0.0:/openai/gpt-4o-mini($source_1)!'answer', "
    '_sf_recipe:0.0:\'{"recipe":{"binding":"model_1","kind":"pipeline","name":'
    f'"news->gpt-4o-mini","named":false,"stages":[{SRC_REQUEST_NODE},{_model_node("model_1")}]}},'
    f"{SCHEMA}}}')!'$model_1'"
)
#: A block that follows a stage: its source member with sf.REQUEST reads the request (PD51).
AFTER_STAGE = (
    "(model_1:0.0:/openai/gpt-4o-mini($input)!'rewrite', "
    f"{SRC_REQUEST}, "
    "model_2:0.0:/openai/gpt-4o-mini($model_1)!'member', "
    "synthesis_1:0.0:/openai/gpt-4o-mini({input: '$model_1', outputs: {member_1: '$source_1', "
    "member_2: '$model_2'}})!'write', "
    '_sf_recipe:0.0:\'{"recipe":{"binding":"synthesis_1","kind":"pipeline","name":'
    '"gpt-4o-mini->news+gpt-4o-mini","named":false,"stages":['
    f'{_model_node("model_1")},{{"binding":"synthesis_1","kind":"fusion","members":['
    f'{SRC_REQUEST_NODE},{_model_node("model_2")}],"name":"news+gpt-4o-mini","synthesizer":'
    f"{WRITER_NODE}}}]}},{SCHEMA}}}')!'$synthesis_1'"
)
#: A Pipeline with a source stage as a Fanout member is made flat; the slot reads its last stage.
FLAT = (
    f"({SRC}, model_1:0.0:/openai/gpt-4o-mini($source_1)!'read', "
    "model_2:0.0:/openai/gpt-4o-mini($input)!'member', "
    "synthesis_1:0.0:/openai/gpt-4o-mini({input: '$input', outputs: {member_1: '$model_1', "
    "member_2: '$model_2'}})!'write', "
    '_sf_recipe:0.0:\'{"recipe":{"binding":"synthesis_1","kind":"fusion","members":['
    '{"binding":"model_1","kind":"pipeline","name":"news->gpt-4o-mini","named":false,"stages":['
    f'{SRC_NODE},{_model_node("model_1")}]}},{_model_node("model_2")}],"name":'
    f'"news->gpt-4o-mini+gpt-4o-mini","synthesizer":{WRITER_NODE}}},{SCHEMA}}}\')'
    "!'$synthesis_1'"
)


def _source_pipeline() -> sf.Recipe:
    return _request_source() >> sf.Model(M, prompt="answer")


def _after_stage() -> sf.Recipe:
    return (
        sf.Model(M, prompt="rewrite")
        >> sf.Fanout([_request_source(), sf.Model(M, prompt="member")])
        >> sf.Synthesize(M, prompt="write")
    )


def _flat() -> sf.Recipe:
    member = _text_source() >> sf.Model(M, prompt="read")
    return sf.Fanout([member, sf.Model(M, prompt="member")]) >> sf.Synthesize(M, prompt="write")


def test_a_source_stage_gives_the_next_model_its_documents() -> None:
    """SV-8: the next model reads ``($source_1)``, not the request input."""

    assert _url4(_source_pipeline()) == SOURCE_PIPELINE


def test_a_pipeline_with_a_source_stage_as_a_member_is_made_flat() -> None:
    """SV-8: the stages of a member Pipeline are calls of the block; the slot reads the last one."""

    assert _url4(_flat()) == FLAT


# --- SV-7: an optional source member and a quorum ----------------------------------------------

PANEL = (
    f"(panel_1:0.0:(member_1:1.0:({SRC})!'$source_1';optional, "
    "member_2:1.0:(model_1:0.0:/openai/gpt-4o-mini($input)!'member')!'$model_1';required)!'';"
    "quorum=1, synthesis_1:0.0:/openai/gpt-4o-mini({input: '$input', outputs: '$panel_1'})"
    '!\'write\', _sf_recipe:0.0:\'{"recipe":{"binding":"synthesis_1","kind":"fusion",'
    '"members":[{"binding":"source_1","kind":"source","limit":5,"name":"news","named":false,'
    '"optional":true,"query":"what happened","source":"syfthub/nasa/news"},'
    f'{_model_node("model_1")}],"name":"news+gpt-4o-mini","quorum":1,"synthesizer":'
    f"{WRITER_NODE}}},{SCHEMA}}}')!'$synthesis_1'"
)


def _panel() -> sf.Recipe:
    members = [_text_source(optional=True), sf.Model(M, prompt="member")]
    return sf.Fanout(members, quorum=1) >> sf.Synthesize(M, prompt="write")


def test_an_optional_source_member_with_a_quorum_gives_the_panel_form() -> None:
    """SV-7: the slot of the source has ``;optional`` and the panel has the quorum."""

    assert _url4(_panel()) == PANEL


# --- SV-9: context= on a model ----------------------------------------------------------------

CONTEXT = (
    f"({SRC_REQUEST}, model_1:0.0:/openai/gpt-4o-mini({{input: '$input', outputs: "
    "{member_1: '$source_1'}})!'answer', "
    '_sf_recipe:0.0:\'{"recipe":{"binding":"model_1","context":['
    f'{SRC_REQUEST_NODE}],"kind":"model","name":"gpt-4o-mini","named":false,"role":"model"}},'
    f"{SCHEMA}}}')!'$model_1'"
)
CONTEXT_TWO = (
    f"({SRC_REQUEST}, source_2:0.0:/syfthub?limit=3&q=(esa/news)!'launch', "
    "model_1:0.0:/openai/gpt-4o-mini({input: '$input', outputs: {member_1: '$source_1', "
    "member_2: '$source_2'}})!'answer', "
    '_sf_recipe:0.0:\'{"recipe":{"binding":"model_1","context":['
    f'{SRC_REQUEST_NODE},{{"binding":"source_2","kind":"source","limit":3,"name":"news",'
    '"named":false,"query":"launch","source":"syfthub/esa/news"}],"kind":"model","name":"gpt-4o-mini",'
    f'"named":false,"role":"model"}},{SCHEMA}}}\')!\'$model_1\''
)
CONTEXT_AFTER = (
    "(model_1:0.0:/openai/gpt-4o-mini($input)!'rewrite', "
    f"{SRC_REQUEST}, "
    "model_2:0.0:/openai/gpt-4o-mini({input: '$model_1', outputs: {member_1: '$source_1'}})"
    '!\'answer\', _sf_recipe:0.0:\'{"recipe":{"binding":"model_2","kind":"pipeline",'
    '"name":"gpt-4o-mini->gpt-4o-mini","named":false,"stages":['
    f'{_model_node("model_1")},{{"binding":"model_2","context":[{SRC_REQUEST_NODE}],"kind":'
    f'"model","name":"gpt-4o-mini","named":false,"role":"model"}}]}},{SCHEMA}}}\')!\'$model_2\''
)


def _context() -> sf.Recipe:
    return sf.Model(M, prompt="answer", context=[_request_source()])


def _context_two() -> sf.Recipe:
    second = sf.DataSource("syfthub/esa/news", query="launch", limit=3)
    return sf.Model(M, prompt="answer", context=[_request_source(), second])


def _context_after() -> sf.Recipe:
    return sf.Model(M, prompt="rewrite") >> sf.Model(
        M, prompt="answer", context=[_request_source()]
    )


@pytest.mark.parametrize(
    ("recipe", "expected"),
    [(_context, CONTEXT), (_context_two, CONTEXT_TWO), (_context_after, CONTEXT_AFTER)],
    ids=["one-source", "two-sources", "after-a-stage"],
)
def test_context_gives_the_model_the_input_and_the_documents(recipe: Any, expected: str) -> None:
    """SV-9: the model call reads ``{input, outputs}``; each source has its own slot."""

    assert _url4(recipe()) == expected


@pytest.mark.parametrize(
    ("recipe", "expected"),
    [
        (_source_pipeline, SOURCE_PIPELINE),
        (_after_stage, AFTER_STAGE),
        (_context_after, CONTEXT_AFTER),
    ],
    ids=["at-the-start", "block-member-after-a-stage", "context-after-a-stage"],
)
def test_request_compiles_to_input_in_each_position(recipe: Any, expected: str) -> None:
    """DS-4 (replaces SV-6): sf.REQUEST is '$input' at the start, for a member of a block that
    follows a stage, and in the context= of a model that follows a stage (PD51)."""

    assert _url4(recipe()) == expected


# --- SV-10 and DS-5: one call for one value ----------------------------------------------------

TWO_READERS = (
    f"({SRC_REQUEST}, model_1:0.0:/openai/gpt-4o-mini({{input: '$input', outputs: "
    "{member_1: '$source_1'}})!'one', "
    "model_2:0.0:/openai/gpt-4o-mini({input: '$input', outputs: {member_1: '$source_1'}})!'two', "
    "synthesis_1:0.0:/openai/gpt-4o-mini({input: '$input', outputs: {member_1: '$model_1', "
    "member_2: '$model_2'}})!'write', "
    '_sf_recipe:0.0:\'{"recipe":{"binding":"synthesis_1","kind":"fusion","members":['
    f'{{"binding":"model_1","context":[{SRC_REQUEST_NODE}],"kind":"model","name":"gpt-4o-mini",'
    f'"named":false,"role":"model"}},{{"binding":"model_2","context":[{SRC_REQUEST_NODE}],'
    '"kind":"model","name":"gpt-4o-mini","named":false,"role":"model"}],"name":'
    f'"gpt-4o-mini+gpt-4o-mini","synthesizer":{WRITER_NODE}}},{SCHEMA}}}\')!\'$synthesis_1\''
)


def _two_readers(first: sf.DataSource, second: sf.DataSource) -> sf.Recipe:
    members = [
        sf.Model(M, prompt="one", context=[first]),
        sf.Model(M, prompt="two", context=[second]),
    ]
    return sf.Fanout(members) >> sf.Synthesize(M, prompt="write")


def test_one_source_value_in_the_context_of_two_members_is_one_call() -> None:
    """SV-10: the same value, and two equal values, compile to one ``source_1`` call."""

    shared = _request_source()

    assert _url4(_two_readers(shared, shared)) == TWO_READERS
    assert _url4(_two_readers(_request_source(), _request_source())) == TWO_READERS


@pytest.mark.parametrize(
    "second",
    [
        sf.DataSource("syfthub/nasa/news", query="another query"),
        sf.DataSource("syfthub/nasa/news", query="what happened", limit=6),
        sf.DataSource("syfthub/nasa/news", query="what happened", name="docs"),
        sf.DataSource("syfthub/nasa/news", query="what happened", name="news"),
        sf.DataSource("syfthub/esa/news", query="what happened"),
        sf.DataSource("syfthub/nasa/news", query=sf.REQUEST),
    ],
    ids=["query", "limit", "name", "explicit-name", "source", "request-mark"],
)
def test_two_different_values_are_two_calls(second: sf.DataSource) -> None:
    """DS-5: a value that differs in its query (also text against sf.REQUEST), limit, name or
    source id is its own call."""

    url4 = _url4(_two_readers(_text_source(), second))

    assert _source_calls(url4) == ["source_1", "source_2"]


REQUEST_AT_TWO_POSITIONS = (
    f"({SRC_REQUEST}, model_1:0.0:/openai/gpt-4o-mini({{input: '$input', outputs: "
    "{member_1: '$source_1'}})!'rewrite', "
    "model_2:0.0:/openai/gpt-4o-mini({input: '$model_1', outputs: {member_1: '$source_1'}})"
    '!\'answer\', _sf_recipe:0.0:\'{"recipe":{"binding":"model_2","kind":"pipeline",'
    '"name":"gpt-4o-mini->gpt-4o-mini","named":false,"stages":[{"binding":"model_1","context":'
    f'[{SRC_REQUEST_NODE}],"kind":"model","name":"gpt-4o-mini","named":false,"role":"model"}},'
    f'{{"binding":"model_2","context":[{SRC_REQUEST_NODE}],"kind":"model","name":'
    f'"gpt-4o-mini","named":false,"role":"model"}}]}},{SCHEMA}}}\')!\'$model_2\''
)


def _two_positions(first: sf.DataSource, second: sf.DataSource) -> sf.Recipe:
    rewrite = sf.Model(M, prompt="rewrite", context=[first])
    return rewrite >> sf.Model(M, prompt="answer", context=[second])


def test_one_request_value_at_two_positions_is_one_call() -> None:
    """DS-5 (replaces SV-11): sf.REQUEST is the request in each position, so the memo key has
    no input part, and one value at the start and after a stage is one call (PD52)."""

    shared = _request_source()
    recipe = sf.Model(M, prompt="rewrite", context=[shared]) >> sf.Model(
        M, prompt="answer", context=[shared]
    )
    url4 = _url4(recipe)

    assert url4 == REQUEST_AT_TWO_POSITIONS
    assert _source_calls(url4) == ["source_1"]


def test_one_text_query_value_at_two_positions_is_one_call() -> None:
    """DS-5: a text query is the same text in each position, so it is one call too (PD52)."""

    shared = _text_source()

    assert _source_calls(_url4(_two_positions(shared, shared))) == ["source_1"]
    assert _source_calls(_url4(_two_positions(_text_source(), _text_source()))) == ["source_1"]


def test_a_source_in_a_panel_slot_is_not_read_by_a_sibling_slot() -> None:
    """DS-5, PD35: a call inside one slot of a panel is not visible to another slot, so an
    equal value there gets its own call."""

    shared = _request_source()
    members = [
        sf.Model(M, prompt="one", context=[shared], optional=True),
        sf.Model(M, prompt="two", context=[shared]),
    ]
    recipe = sf.Fanout(members, quorum=1) >> sf.Synthesize(M, prompt="write")

    assert _source_calls(_url4(recipe)) == ["source_1", "source_2"]


def test_a_source_of_the_outer_scope_is_read_inside_a_panel_slot() -> None:
    """SV-10, PD35: a call made before a panel is visible inside its slots, so it is shared."""

    shared = _request_source()
    inner = sf.Fanout(
        [sf.Model(M, prompt="two", context=[shared], optional=True), sf.Model(M, prompt="x")],
        quorum=1,
    ) >> sf.Synthesize(M, prompt="inner")
    recipe = sf.Fanout([sf.Model(M, prompt="one", context=[shared]), inner]) >> sf.Synthesize(
        M, prompt="write"
    )

    assert _source_calls(_url4(recipe)) == ["source_1"]


# --- SV-12 (PD33): a source is never the answer ------------------------------------------------


@pytest.mark.parametrize(
    "recipe",
    [
        _text_source,
        lambda: sf.Pipeline([_text_source()], name="named"),
    ],
    ids=["alone", "named-pipeline-of-one-source"],
)
def test_a_recipe_that_ends_with_a_source_is_refused(recipe: Any) -> None:
    """SV-12: a source alone, and a recipe that ends with a source, raise at compile time. (A
    source as the last stage after a stage is refused before, when the chain is built: DS-6.)"""

    with pytest.raises(ValueError, match="a sf.DataSource is not an answer"):
        compile_candidate(recipe())


# --- DS-6 (PD53, owner decision A28): a source after a stage is refused -------------------------


@pytest.mark.parametrize(
    "build",
    [
        lambda: sf.Model(M, prompt="rewrite") >> _text_source() >> sf.Model(M, prompt="answer"),
        lambda: sf.Model(M, prompt="rewrite") >> _request_source() >> sf.Model(M, prompt="answer"),
        lambda: sf.Pipeline([sf.Model(M), _request_source(), sf.Model(M)]),
        lambda: sf.Model(M) >> (_text_source() >> sf.Model(M)),
        lambda: sf.Fanout([M, M]) >> sf.Synthesize(M) >> _text_source() >> sf.Model(M),
        lambda: sf.Model(M) >> _text_source(),
        lambda: sf.Fanout([sf.Model(M) >> _request_source(), M]),
        lambda: (
            sf.Model(M, prompt="rewrite")
            >> sf.Pipeline([_request_source(), sf.Model(M, prompt="answer")], name="p")
        ),
        lambda: (
            sf.Model(M)
            >> sf.Pipeline(
                [sf.Pipeline([_text_source(), sf.Model(M)], name="inner"), sf.Model(M)],
                name="outer",
            )
        ),
    ],
    ids=[
        "text-query",
        "request",
        "pipeline-list",
        "flattened",
        "after-a-block",
        "last-stage",
        "member-chain",
        "named-sub-pipeline",
        "nested-named-sub-pipeline",
    ],
)
def test_a_source_after_a_stage_is_refused_when_the_chain_is_built(build: Any) -> None:
    """DS-6: a source after a stage does not read that stage, because its query is text or
    sf.REQUEST. The chain raises when it is built, before a request, and the text names the two
    forms that keep the output of the stage."""

    with pytest.raises(ValueError, match=re.escape(SOURCE_AFTER_STAGE)) as caught:
        build()

    assert "query=sf.Model(...)" in str(caught.value)
    assert "context=" in str(caught.value)


@pytest.mark.parametrize(
    "build",
    [
        lambda: _request_source() >> sf.Model(M),
        lambda: _text_source() >> sf.Model(M),
        lambda: sf.Fanout([_request_source() >> sf.Model(M), M]) >> sf.Synthesize(M),
        lambda: sf.Pipeline([_request_source(), sf.Model(M)], name="p") >> sf.Model(M),
    ],
    ids=[
        "request-first-stage",
        "text-first-stage",
        "fanout-member-first-stage",
        "named-pipeline-first-stage",
    ],
)
def test_a_source_as_the_first_stage_still_compiles(build: Any) -> None:
    """DS-6 control: a source as the first stage reads the request, so it compiles."""

    assert _source_calls(compile_candidate(build()).url4) == ["source_1"]


def test_a_source_with_a_query_model_after_a_stage_compiles() -> None:
    """DS-6 / A28: a source with a query model after a stage compiles, because the query model
    reads that stage."""

    recipe = sf.Model(M) >> sf.DataSource("syfthub/nasa/news", query=sf.Model(M)) >> sf.Model(M)

    assert _source_calls(compile_candidate(recipe).url4) == ["source_1"]


# --- SV-15: the Candidate ----------------------------------------------------------------------


def test_the_candidate_has_model_routes_only_and_a_source_operation() -> None:
    """SV-15: models, operations, parameter records and member projections of a source block."""

    member = sf.Model(M, prompt="member", params={"temperature": 0.2})
    recipe = sf.Fanout([_text_source(), member]) >> sf.Synthesize(
        "anthropic/claude-3-haiku", prompt="write"
    )

    compiled = compile_candidate(recipe)

    assert compiled.models == ("openai/gpt-4o-mini", "anthropic/claude-3-haiku")
    assert compiled.operations == (
        OperationInfo(id="op_source_1", kind="source", label="news source", depends_on=()),
        OperationInfo(id="op_model_1", kind="model", label="gpt-4o-mini answer", depends_on=()),
        OperationInfo(
            id="op_synthesis_1",
            kind="synthesis",
            label="news+gpt-4o-mini synthesis",
            depends_on=("op_source_1", "op_model_1"),
        ),
    )
    assert [record.operation_id for record in compiled.parameter_assignments] == ["op_model_1"]
    assert [(m.operation_id, m.name, m.kind, m.models) for m in compiled.members] == [
        ("op_source_1", "news", "source", ()),
        ("op_model_1", "gpt-4o-mini", "model", ("openai/gpt-4o-mini",)),
    ]
    candidate = _compiled_candidate(
        name="block",
        kind=compiled.kind,
        models=compiled.models,
        url4=compiled.url4,
        operations=compiled.operations,
        members=compiled.members,
        parameter_assignments=compiled.parameter_assignments,
    )
    assert candidate.members[0].kind == "source"
    assert candidate.members[0].models == ()


@pytest.mark.parametrize(
    ("recipe", "operations"),
    [
        (
            _context_after,
            (
                ("op_model_1", "model", ()),
                ("op_source_1", "source", ()),
                ("op_model_2", "model", ("op_model_1", "op_source_1")),
            ),
        ),
        (
            _after_stage,
            (
                ("op_model_1", "model", ()),
                ("op_source_1", "source", ()),
                ("op_model_2", "model", ("op_model_1",)),
                ("op_synthesis_1", "synthesis", ("op_source_1", "op_model_2")),
            ),
        ),
        (
            lambda: _two_readers(_request_source(), _request_source()),
            (
                ("op_source_1", "source", ()),
                ("op_model_1", "model", ("op_source_1",)),
                ("op_model_2", "model", ("op_source_1",)),
                ("op_synthesis_1", "synthesis", ("op_model_1", "op_model_2")),
            ),
        ),
    ],
    ids=["context-after-a-stage", "block-member-after-a-stage", "two-readers"],
)
def test_each_source_operation_has_the_dependencies_of_its_step(
    recipe: Any, operations: tuple[tuple[str, str, tuple[str, ...]], ...]
) -> None:
    """SV-15: a source with a text query or sf.REQUEST depends on no operation, also after a
    stage (PD51, PD52); a model with context depends on it, and a writer on its members."""

    compiled = compile_candidate(recipe())

    assert tuple((op.id, op.kind, op.depends_on) for op in compiled.operations) == operations
    assert compiled.models == ("openai/gpt-4o-mini",)
    assert compiled.parameter_assignments == ()


def test_the_canonical_spelling_is_the_engine_form() -> None:
    """SV-4: the text of the client parses to the same node as the U8 spelling of the Engine."""

    engine = "(source_1:0.0:/syfthub(nasa/news)!'what happened';limit=5)!'$source_1'"
    client = f"({SRC})!'$source_1'"

    assert render(build(engine)) == client
    assert build(engine) == build(client)


def test_a_source_compiles_with_no_warning() -> None:
    """SV-10: one value read by two members is not a duplicate member."""

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        _url4(_two_readers(_request_source(), _request_source()))
        _url4(_block())


def test_a_source_member_projection_has_no_model_route() -> None:
    """SV-15: a member of the kind source has no model route; each other kind needs one."""

    with pytest.raises(ValueError, match="no model routes"):
        _member_projection(operation_id="op_source_1", name="news", kind="source", models=(M,))
    with pytest.raises(ValueError, match="Member models"):
        _member_projection(operation_id="op_model_1", name="m", kind="model", models=())


# --- SV-12 (PD36, PD37): the positions that refuse a source ------------------------------------

_REFUSED = "cannot hold a sf.DataSource or a sf.Model with context="
CONF_PATTERN = "Confidence: ([0-9]+)"


def _with_context() -> sf.Model:
    return sf.Model(M, context=[_text_source()])


def _label_condition() -> Any:
    return sf.label(sf.LLMClassifier(M, labels=["a", "b"])) == "a"


def _router(**options: Any) -> sf.Router:
    fields: dict[str, Any] = {
        "classifier": sf.LLMClassifier(M, labels=["a", "b"]),
        "policy": sf.RoutingPolicy(match="exact"),
        "select": "one",
        "candidates": {"a": {"model": M}, "b": {"model": M}},
    }
    fields.update(options)
    return sf.Router(**fields)


@pytest.mark.parametrize(
    ("build", "error", "message"),
    [
        (lambda: sf.Synthesize(_text_source()), ValueError, f"sf.Synthesize model {_REFUSED}"),
        (
            lambda: sf.Fanout([M, M]) >> sf.Synthesize(_text_source()),
            ValueError,
            f"sf.Synthesize model {_REFUSED}",
        ),
        (
            lambda: sf.Fusion([M, M], synthesizer=_text_source()),
            ValueError,
            f"sf.Synthesize model {_REFUSED}",
        ),
        (lambda: sf.Synthesize(_with_context()), ValueError, f"sf.Synthesize model {_REFUSED}"),
        (
            lambda: sf.Synthesize(_text_source() >> sf.Model(M)),
            ValueError,
            f"sf.Synthesize model {_REFUSED}",
        ),
        (
            lambda: sf.Judge(cast(Any, _text_source()), rubric="r"),
            TypeError,
            "sf.Judge model must be a model route",
        ),
        (
            lambda: sf.JudgePick(cast(Any, _text_source()), rubric="r"),
            TypeError,
            "sf.JudgePick model must be a model route",
        ),
        (
            lambda: sf.CorrectiveLoop([M, M], judge=_text_source()),
            ValueError,
            f"CorrectiveLoop judge {_REFUSED}",
        ),
        (
            lambda: sf.CorrectiveLoop([M, M], judge=_with_context()),
            ValueError,
            f"CorrectiveLoop judge {_REFUSED}",
        ),
        (
            lambda: sf.CorrectiveLoop([_text_source(), M], judge=M),
            ValueError,
            f"CorrectiveLoop member {_REFUSED}",
        ),
        (
            lambda: sf.SelfCorrective(_with_context()),
            ValueError,
            f"SelfCorrective model {_REFUSED}",
        ),
        (
            lambda: sf.Gate(when=_label_condition(), then=_text_source(), otherwise=M),
            ValueError,
            f"sf.Gate then= {_REFUSED}",
        ),
        (
            lambda: sf.Gate(when=_label_condition(), then=M, otherwise=_with_context()),
            ValueError,
            f"sf.Gate otherwise= {_REFUSED}",
        ),
        (
            lambda: sf.Cascade(_with_context(), sf.escalate_if(sf.unanswered()), M),
            ValueError,
            f"sf.Cascade tier 1 {_REFUSED}",
        ),
        (
            lambda: sf.Cascade(M, sf.escalate_if(sf.unanswered()), _text_source() >> sf.Model(M)),
            ValueError,
            f"sf.Cascade tier 2 {_REFUSED}",
        ),
        (
            lambda: _router(candidates={"a": {"model": _with_context()}, "b": {"model": M}}),
            ValueError,
            f"sf.Router candidate 'a' model {_REFUSED}",
        ),
        (lambda: _router(default=_with_context()), ValueError, f"sf.Router default= {_REFUSED}"),
        (
            lambda: _router(candidates={"a": {"model": _text_source()}, "b": {"model": M}}),
            TypeError,
            "must be a model route or a sf.Model",
        ),
        (
            lambda: sf.LLMClassifier(_with_context(), labels=["a", "b"]),
            ValueError,
            f"sf.LLMClassifier model {_REFUSED}",
        ),
        (
            lambda: sf.LLMClassifier(cast(Any, _text_source()), labels=["a", "b"]),
            TypeError,
            "sf.LLMClassifier takes a model route or a sf.Model",
        ),
        (
            lambda: sf.Gate(
                when=_label_condition(),
                then=sf.Fanout([_text_source(), M]) >> sf.Synthesize(M),
                otherwise=M,
            ),
            ValueError,
            f"sf.Gate then= {_REFUSED}",
        ),
        (
            lambda: sf.Gate(
                when=_label_condition(),
                then=M,
                otherwise=sf.Fanout([_with_context(), M]) >> sf.Vote(),
            ),
            ValueError,
            f"sf.Gate otherwise= {_REFUSED}",
        ),
        (
            lambda: sf.Cascade(
                sf.Fanout([_with_context(), M]) >> sf.Vote(),
                sf.escalate_if(sf.unanswered()),
                M,
            ),
            ValueError,
            f"sf.Cascade tier 1 {_REFUSED}",
        ),
        (
            lambda: sf.Cascade(
                M,
                sf.escalate_if(sf.unanswered()),
                sf.Fanout([_text_source(), M]) >> sf.Synthesize(M),
            ),
            ValueError,
            f"sf.Cascade tier 2 {_REFUSED}",
        ),
        (
            lambda: (
                sf.Fanout([M, sf.Model(M, prompt="b")])
                >> sf.Synthesize(sf.Fanout([_text_source(), M]) >> sf.Synthesize(M))
            ),
            ValueError,
            f"sf.Synthesize model {_REFUSED}",
        ),
        (
            lambda: sf.CorrectiveLoop(
                [sf.Fanout([_text_source(), M]) >> sf.Synthesize(M), M], judge=M
            ),
            ValueError,
            f"CorrectiveLoop member {_REFUSED}",
        ),
        (
            lambda: sf.SelfCorrective(sf.Fanout([_text_source(), M]) >> sf.Synthesize(M)),
            ValueError,
            f"SelfCorrective model {_REFUSED}",
        ),
    ],
    ids=[
        "synthesize",
        "synthesize-after-a-fanout",
        "fusion-writer",
        "synthesize-model-with-context",
        "synthesize-chain-with-a-source",
        "judge",
        "judge-pick",
        "corrective-judge",
        "corrective-judge-with-context",
        "corrective-member",
        "self-corrective",
        "gate-then",
        "gate-otherwise",
        "cascade-tier-1",
        "cascade-tier-2",
        "router-candidate",
        "router-default",
        "router-candidate-source",
        "classifier-with-context",
        "classifier-source",
        "gate-then-block",
        "gate-otherwise-context-member",
        "cascade-tier-1-context-member",
        "cascade-tier-2-block",
        "synthesize-block-writer",
        "corrective-member-block",
        "self-corrective-block",
    ],
)
def test_a_source_in_a_refused_position_raises_before_a_request(
    build: Any, error: type[Exception], message: str
) -> None:
    """SV-12 (spec D16.3, PD36, PD37): each refused position raises when the value is built,
    with a message that names the piece and the position."""

    with pytest.raises(error, match=re.escape(message)):
        build()


def _source_block() -> sf.Fanout:
    return sf.Fanout([_text_source(), M])


@pytest.mark.parametrize(
    ("build", "name"),
    [
        (lambda: _source_block() >> sf.Vote(), "Vote"),
        (lambda: _source_block() >> sf.Median(), "Median"),
        (lambda: _source_block() >> sf.Mean(), "Mean"),
        (
            lambda: _source_block() >> sf.First(where=sf.field("answer", normalize="text") == "y"),
            "First",
        ),
        (
            lambda: (
                _source_block() >> sf.Merge({"answer": sf.FieldRule.majority(normalize="text")})
            ),
            "Merge",
        ),
        (lambda: _source_block() >> sf.ArgMax("cost_usd"), "ArgMax"),
        (lambda: _source_block() >> sf.JudgePick(M, rubric="r"), "JudgePick"),
        (
            lambda: _source_block() >> sf.Rank(1, by="cost_usd") >> sf.Synthesize(M),
            "Rank",
        ),
        (
            lambda: _source_block() >> sf.Filter(where=sf.matches("x")) >> sf.Synthesize(M),
            "Filter",
        ),
        (
            lambda: _source_block() >> sf.Judge(M, rubric="r") >> sf.ArgMax("score:judge"),
            "Judge",
        ),
        (
            lambda: _source_block() >> sf.Gate(when=sf.agreement() >= 0.7, then=sf.Vote()),
            "Gate",
        ),
        (
            lambda: sf.Fanout([sf.Pipeline([_request_source()], name="docs"), M]) >> sf.Vote(),
            "Vote",
        ),
    ],
    ids=[
        "vote",
        "median",
        "mean",
        "first",
        "merge",
        "argmax",
        "judge-pick",
        "rank",
        "filter",
        "judge",
        "gate",
        "chain-that-ends-with-a-source",
    ],
)
def test_a_block_with_a_source_member_is_closed_only_by_concat_or_synthesize(
    build: Any, name: str
) -> None:
    """SV-12 (spec D16.3, N17, PD36): each other step compares or scores model answers."""

    with pytest.raises(
        ValueError, match=re.escape(f"closed only by sf.Concat and sf.Synthesize, not sf.{name}")
    ):
        build()


def test_signals_with_a_source_member_are_refused() -> None:
    """SV-12 (spec D16.3): a source has no log probabilities and no cost."""

    with pytest.raises(
        ValueError,
        match=re.escape("sf.Fanout signals= reads the answers of model members: member 1"),
    ):
        sf.Fanout([_text_source(), M], signals={"v": sf.Verbalized(CONF_PATTERN)})


def test_fanout_prompt_with_a_source_member_keeps_rule_fa1() -> None:
    """SV-12 (spec D16.3): sf.Fanout(prompt=...) keeps its rule FA-1 for a source member."""

    with pytest.raises(ValueError, match=re.escape("member 1 is not a model")):
        sf.Fanout([_text_source(), M], prompt="p")


# --- SV-12, decision D-a (spec N20): the same source two times in one Fanout -------------------

REPEATED = "a sf.Fanout cannot have the same sf.DataSource two times: equal sources give one call"


@pytest.mark.parametrize(
    "build",
    [
        lambda: sf.Fanout([_text_source(), _text_source(), sf.Model(M)]),
        lambda: sf.Fanout(
            [_text_source(optional=True), _text_source(optional=True), sf.Model(M)], quorum=1
        ),
    ],
    ids=["no-quorum", "quorum"],
)
def test_the_same_source_two_times_in_one_fanout_is_refused(build: Any) -> None:
    """D-a: two equal direct members are one call that cannot fill two member places."""

    with pytest.raises(ValueError, match=re.escape(REPEATED)):
        build()


def test_two_sources_that_are_not_equal_stay_two_members() -> None:
    """D-a: two sources that differ (here in the name) are two calls, as DS-5 says."""

    recipe = sf.Fanout([_text_source(), _text_source(name="other"), sf.Model(M)]) >> sf.Synthesize(
        M
    )

    assert _source_calls(_url4(recipe)) == ["source_1", "source_2"]


# --- PD37: an allowed position keeps the context of its model ----------------------------------

_SLOT = "outputs: {member_1: '$source_1'}"


def test_samples_keep_the_context_of_the_model() -> None:
    """PD37: sf.samples rebuilds the model with its sources, so a member never loses them."""

    shared = _text_source()
    models = sf.samples(sf.Model(M, context=[shared]), 2)

    assert [model.context for model in models] == [(shared,), (shared,)]
    url4 = _url4(sf.Fanout(list(models)) >> sf.Synthesize(M))
    assert _source_calls(url4) == ["source_1"]
    assert url4.count(_SLOT) == 2


def test_fanout_prompt_keeps_the_context_of_a_member() -> None:
    """PD37: the prompt of a Fanout is set on a member with its sources kept."""

    recipe = sf.Fanout([sf.Model(M, context=[_text_source()])], prompt="p") >> sf.Synthesize(M)
    url4 = _url4(recipe)

    assert _source_calls(url4) == ["source_1"]
    assert f"model_1:0.0:/openai/gpt-4o-mini({{input: '$input', {_SLOT}}})!'p'" in url4


def test_a_budget_keeps_a_block_with_a_source() -> None:
    """Spec D16.3 does not refuse a budget: it wraps the whole candidate."""

    recipe = sf.WithBudget(
        sf.Fanout([_text_source(), sf.Model(M)]) >> sf.Synthesize(M), budget_usd=1.0
    )
    url4 = _url4(recipe)

    assert _source_calls(url4) == ["source_1"]
    assert f"{SRC}," in url4


def test_the_writer_context_can_never_be_dropped() -> None:
    """PD37: a writer with context= is refused when it is built; it is never compiled without
    its sources (the gap of wave 1)."""

    with pytest.raises(ValueError, match=re.escape(f"sf.Synthesize model {_REFUSED}")):
        _ = sf.Fanout([M, sf.Model(M, prompt="b")]) >> sf.Synthesize(
            sf.Model(M, context=[_text_source()])
        )


# --- SV-12 control: the same closed blocks without a source build -------------------------------


@pytest.mark.parametrize(
    "build",
    [
        lambda: sf.Gate(
            when=_label_condition(),
            then=sf.Fanout([M, M]) >> sf.Synthesize(M),
            otherwise=M,
        ),
        lambda: sf.Gate(
            when=_label_condition(),
            then=M,
            otherwise=sf.Fanout([sf.Model(M, prompt="c"), M]) >> sf.Vote(),
        ),
        lambda: sf.Cascade(
            sf.Fanout([sf.Model(M, prompt="c"), M]) >> sf.Vote(),
            sf.escalate_if(sf.unanswered()),
            M,
        ),
        lambda: sf.Cascade(
            M,
            sf.escalate_if(sf.unanswered()),
            sf.Fanout([M, M]) >> sf.Synthesize(M),
        ),
        lambda: (
            sf.Fanout([M, sf.Model(M, prompt="b")])
            >> sf.Synthesize(sf.Fanout([M, M]) >> sf.Synthesize(M))
        ),
        lambda: sf.CorrectiveLoop([sf.Fanout([M, M]) >> sf.Synthesize(M), M], judge=M),
        lambda: sf.SelfCorrective(sf.Fanout([M, M]) >> sf.Synthesize(M)),
    ],
    ids=[
        "gate-then-block",
        "gate-otherwise-context-member",
        "cascade-tier-1-context-member",
        "cascade-tier-2-block",
        "synthesize-block-writer",
        "corrective-member-block",
        "self-corrective-block",
    ],
)
def test_each_closed_block_form_builds_without_a_source(build: Any) -> None:
    """The refusal of the 7 rows above comes from the source, not from the form: the same
    forms with no source (and a model with a prompt in place of the context) build."""

    build()


@pytest.mark.parametrize(
    "build",
    [
        lambda: (
            sf.Fanout([sf.Fanout([_text_source(), M]) >> sf.Synthesize(M), sf.Model(M, prompt="b")])
            >> sf.Synthesize(M)
        ),
        lambda: sf.Model(M) >> sf.Fanout([_text_source(), M]) >> sf.Synthesize(M),
    ],
    ids=["block-as-a-fanout-member", "block-after-a-stage"],
)
def test_a_closed_block_with_a_source_stays_allowed_in_the_allowed_positions(build: Any) -> None:
    """A closed block with a source is allowed as a Fanout member and after a stage (guards
    against a refusal that is too wide)."""

    recipe = build()

    assert _source_calls(_url4(recipe)) == ["source_1"]


# --- F3: the context is part of the duplicate key (PD37) -----------------------------------------


def test_a_context_member_is_not_a_duplicate_of_the_same_model_without_context() -> None:
    """A model with context= sends its documents, so it is not the same request as the model
    without them: no DuplicateMembersWarning."""

    recipe = sf.Fanout([_with_context(), sf.Model(M)]) >> sf.Vote()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        _url4(recipe)

    assert not [w for w in caught if issubclass(w.category, sf.DuplicateMembersWarning)]


def test_two_members_with_the_same_context_are_still_duplicates() -> None:
    """Equal context on both members is still one identical request: the warning stays."""

    shared = _text_source()
    recipe = sf.Fanout([sf.Model(M, context=[shared]), sf.Model(M, context=[shared])]) >> sf.Vote()
    with pytest.warns(sf.DuplicateMembersWarning, match="members 1 and 2 send the same request"):
        _url4(recipe)


# --- F11: the writer guard holds when the build check is bypassed (python -O) --------------------


def test_the_compiler_refuses_a_writer_with_context_when_the_build_check_is_bypassed() -> None:
    """The compiler guard is an error, not an assert: it raises even when the build check is
    skipped (as under python -O), so the writer's sources are never dropped."""

    recipe = sf.Fanout([M, sf.Model(M, prompt="b")]) >> sf.Synthesize(M)
    node = cast(Any, recipe)._stages[0].node
    assert isinstance(node, FusionNode)
    object.__setattr__(node, "synthesizer", _with_context())

    with pytest.raises(ValueError, match=re.escape(f"sf.Synthesize model {_REFUSED}")):
        compile_candidate(node, operators=flow_operators())
