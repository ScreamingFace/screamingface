"""DQ-1 to DQ-8 and DQ-10: a sf.Model as the query of sf.DataSource, its compile, its metadata,
its rebuild, the results of a run with it, and the refusal of fetch() for a query that has no text.

FEATURE: SyftHub route, plan unit U13, plan decisions PD52 to PD56
(docs/spec/2026-12-03-syfthub-search-route.md, D17.3; owner decisions A25, A27 and A28). The row
DQ-9 of U13 is in other files; the rows of later units come later.

STORY: as an SDK user, I give a source a model that writes its query. A wrong value raises when I
build the source, before any compile or request. A route string stays the text of the query. A
source with a query model can follow a stage of a chain, because the query model reads it.

Offline: no request is made.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
from _combine_flow_fixtures import flow_operators
from _vote_run_fixtures import ScriptedTransport, case_wire, operation_wire
from test_operation_accounting_decode import _accounting_wire, _usage_wire
from test_source_results import _START, _candidate, _combine_operation, _members_block
from url4 import Expression, RelExpr, Source, Text, build, expr, src, text
from url4 import render as render_url4

import screamingface as sf
from screamingface._case_views import _member_ids
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.model import Candidate, _compiled_evaluation
from screamingface._evaluation.policy import DEFAULT_ANSWER_PROMPT, DEFAULT_QUERY_PROMPT
from screamingface._evaluation.results import report_from_outcomes
from screamingface._evaluation.url4 import _candidate_from_url4
from screamingface._surface.rebuild import rebuild
from screamingface._surface.render import code, render
from screamingface._surface.source_positions import SOURCE_AFTER_STAGE
from screamingface._ui.evaluation_state import _EvaluationProgress
from screamingface._ui.evaluation_view import _evaluation_fragments
from screamingface._ui.report_view import _pane_html
from screamingface.discovery import BenchmarkInfo
from screamingface.operation import OperationInfo
from screamingface.report import Usage
from screamingface.source import QUERY_MODEL_CONTEXT, QUERY_MODEL_OPTIONAL, QUERY_TYPE
from screamingface.url4 import _decode_candidate

M = "openai/gpt-4o-mini"
SRC = "syfthub/nasa/news"


# --- DQ-1: the value of the query -----------------------------------------------------------------


def test_a_query_model_is_accepted() -> None:
    """DQ-1: a sf.Model with no context and not optional is the query."""
    q = sf.Model(M, prompt="rewrite")

    source = sf.DataSource(SRC, query=q)

    assert source.query == q
    assert isinstance(source.query, sf.Model)


def test_a_route_string_stays_the_text_of_the_query() -> None:
    """DQ-1 (PD54): a string is always the text of the query, never a model route."""
    source = sf.DataSource(SRC, query=M)

    assert source.query == M
    assert type(source.query) is str
    assert repr(source) == "DataSource('syfthub/nasa/news', query='openai/gpt-4o-mini')"


@pytest.mark.parametrize(
    ("build", "error", "text"),
    [
        (
            lambda: sf.Model(M, context=[sf.DataSource(SRC, query="q")]),
            ValueError,
            re.escape(QUERY_MODEL_CONTEXT),
        ),
        (lambda: sf.Model(M, optional=True), ValueError, re.escape(QUERY_MODEL_OPTIONAL)),
        (lambda: sf.Model(M) >> sf.Model(M), TypeError, re.escape(QUERY_TYPE)),
        (lambda: sf.Fanout([M, M]) >> sf.Synthesize(M), TypeError, re.escape(QUERY_TYPE)),
        (lambda: sf.Concat(), TypeError, re.escape(QUERY_TYPE)),
        (lambda: sf.Vote(), TypeError, re.escape(QUERY_TYPE)),
        (lambda: sf.DataSource(SRC, query="q"), TypeError, re.escape(QUERY_TYPE)),
        (lambda: 7, TypeError, re.escape(QUERY_TYPE)),
    ],
    ids=[
        "context-model",
        "optional-model",
        "chain",
        "block",
        "reducer-concat",
        "reducer-vote",
        "source",
        "number",
    ],
)
def test_a_wrong_query_raises_when_the_value_is_built(
    build: Any, error: type[Exception], text: str
) -> None:
    """DQ-1: each query that is not a plain sf.Model raises when the source is built."""
    with pytest.raises(error, match=text):
        sf.DataSource(SRC, query=cast(Any, build()))


def test_equal_query_models_give_equal_sources() -> None:
    """DQ-1: two sources are equal when their query models are equal."""
    first = sf.DataSource(SRC, query=sf.Model(M, prompt="a"))

    assert first == sf.DataSource(SRC, query=sf.Model(M, prompt="a"))
    assert first != sf.DataSource(SRC, query=sf.Model(M, prompt="b"))
    assert first != sf.DataSource(SRC, query="a")


def test_the_repr_and_the_code_show_the_query_model() -> None:
    """DQ-1: the repr and the rendered code name the query model; a model with no option shows
    as its route, inside sf.Model(...)."""
    source = sf.DataSource(SRC, query=sf.Model(M, prompt="rewrite"), limit=3)

    assert repr(source) == (
        "DataSource('syfthub/nasa/news', query=Model('openai/gpt-4o-mini', prompt='rewrite'), "
        "limit=3)"
    )
    assert render(source, "sf.") == (
        "sf.DataSource('syfthub/nasa/news', query=sf.Model('openai/gpt-4o-mini', "
        "prompt='rewrite'), limit=3)"
    )
    assert eval(render(source, "sf."), {"sf": sf}) == source  # noqa: S307
    plain = sf.DataSource(SRC, query=sf.Model(M))
    assert repr(plain) == "DataSource('syfthub/nasa/news', query=Model('openai/gpt-4o-mini'))"


def test_a_query_model_in_context_shows_in_the_model_code() -> None:
    """DQ-1: a model whose context holds a source with a query model shows the code of both."""
    model = sf.Model("a/b", context=[sf.DataSource(SRC, query=sf.Model(M))])

    assert render(model, "sf.") == (
        "sf.Model('a/b', context=[sf.DataSource('syfthub/nasa/news', "
        "query=sf.Model('openai/gpt-4o-mini'))])"
    )
    assert eval(render(model, "sf."), {"sf": sf}) == model  # noqa: S307


def test_a_query_model_source_after_a_stage_builds() -> None:
    """DQ-1 (A28): a source with a query model may follow a stage, because the query model reads
    that stage; a source with a text query may not."""
    chain = (
        sf.Model(M, prompt="first")
        >> sf.DataSource(SRC, query=sf.Model(M, prompt="rewrite"))
        >> sf.Model(M, prompt="answer")
    )

    assert isinstance(chain, sf.Pipeline)
    with pytest.raises(ValueError, match=re.escape(SOURCE_AFTER_STAGE)):
        _ = (
            sf.Model(M, prompt="first")
            >> sf.DataSource(SRC, query="q")
            >> sf.Model(M, prompt="answer")
        )


# --- DQ-2 to DQ-7: the compile of a query model (PD52, PD55, PD56) --------------------------------

A27 = "Write one short search query for the request. Reply with the query only."
SCHEMA = '"schema":"screamingface.recipe.v1"'
WRITER_NODE = (
    '{"binding":"synthesis_1","kind":"model","name":"gpt-4o-mini","named":false,"role":"synthesis"}'
)


def _model_node(binding: str, role: str = "model") -> str:
    return (
        f'{{"binding":"{binding}","kind":"model","name":"gpt-4o-mini","named":false,'
        f'"role":"{role}"}}'
    )


def _source_node(binding: str, query: str) -> str:
    """The node of a source with a query model: its ``query`` key is the model node (PD56)."""

    return (
        f'{{"binding":"{binding}","kind":"source","limit":5,"name":"news","named":false,'
        f'"query":{_model_node(query, "query")},"source":"syfthub/nasa/news"}}'
    )


def _context_node(binding: str, source: str) -> str:
    """The node of a model with one source in context= (PD37)."""

    return (
        f'{{"binding":"{binding}","context":[{source}],"kind":"model","name":"gpt-4o-mini",'
        '"named":false,"role":"model"}'
    )


def _url4(recipe: sf.Recipe) -> str:
    return compile_candidate(recipe, operators=flow_operators()).url4


def _query_source(prompt: str | None = "rewrite", model: str = M) -> sf.DataSource:
    return sf.DataSource(SRC, query=sf.Model(model, prompt=prompt))


def _calls(url4: str, prefix: str) -> list[str]:
    """The names of the calls of a compiled text that start with ``prefix``, at each depth."""

    names: list[str] = []

    def visit(node: object) -> None:
        if isinstance(node, Expression):
            for child in node.sources:
                if isinstance(child, Source) and child.name is not None:
                    if child.name.startswith(prefix):
                        names.append(child.name)
                    visit(child.value)

    visit(build(url4))
    return names


def _intent(url4: str, name: str) -> str:
    """The raw intent of the call ``name`` at the top level of a compiled text."""

    root = build(url4)
    assert isinstance(root, Expression)
    (call,) = [node for node in root.sources if isinstance(node, Source) and node.name == name]
    assert isinstance(call.value, RelExpr)
    assert isinstance(call.value.intent, Text)
    return call.value.intent.value


# --- DQ-2: the compile in context= ----------------------------------------------------------------

#: Spec D17.3: the query model reads the input of the model, the source call reads its answer.
QUERY_CONTEXT = (
    "(model_1:0.0:/openai/gpt-4o-mini($input)!'rewrite', "
    "source_1:0.0:/syfthub?limit=5&q=(nasa/news)!'$model_1', "
    "model_2:0.0:/openai/gpt-4o-mini({input: '$input', outputs: {member_1: '$source_1'}})"
    "!'answer', "
    '_sf_recipe:0.0:\'{"recipe":{"binding":"model_2","context":[{"binding":"source_1",'
    '"kind":"source","limit":5,"name":"news","named":false,"query":{"binding":"model_1",'
    '"kind":"model","name":"gpt-4o-mini","named":false,"role":"query"},'
    '"source":"syfthub/nasa/news"}],"kind":"model","name":"gpt-4o-mini","named":false,'
    '"role":"model"},"schema":"screamingface.recipe.v1"}\')!\'$model_2\''
)


def _query_context(query: sf.Model | None = None) -> sf.Recipe:
    selected = sf.Model(M, prompt="rewrite") if query is None else query
    return sf.Model(M, prompt="answer", context=[sf.DataSource(SRC, query=selected)])


def test_a_query_model_in_context_compiles_to_the_form_of_d17_3() -> None:
    """DQ-2: the call of the query model reads ``$input``, the source call has the query
    ``'$model_1'``, and the model reads ``{input, outputs}``."""

    assert _url4(_query_context()) == QUERY_CONTEXT


# --- DQ-3: the prompt of a query model ------------------------------------------------------------

#: The DQ-2 recipe with a query model that has no prompt: the call gets the text of A27.
QUERY_DEFAULT = (
    "(model_1:0.0:/openai/gpt-4o-mini($input)!'Write one short search query for the request. "
    "Reply with the query only.', "
    "source_1:0.0:/syfthub?limit=5&q=(nasa/news)!'$model_1', "
    "model_2:0.0:/openai/gpt-4o-mini({input: '$input', outputs: {member_1: '$source_1'}})"
    "!'answer', "
    '_sf_recipe:0.0:\'{"recipe":{"binding":"model_2","context":[{"binding":"source_1",'
    '"kind":"source","limit":5,"name":"news","named":false,"query":{"binding":"model_1",'
    '"kind":"model","name":"gpt-4o-mini","named":false,"role":"query"},'
    '"source":"syfthub/nasa/news"}],"kind":"model","name":"gpt-4o-mini","named":false,'
    '"role":"model"},"schema":"screamingface.recipe.v1"}\')!\'$model_2\''
)


def test_a_query_model_with_no_prompt_gets_the_text_of_a27() -> None:
    """DQ-3 (A27, PD55): a query model with no prompt compiles with the default query prompt."""

    assert DEFAULT_QUERY_PROMPT == A27
    assert _url4(_query_context(sf.Model(M))) == QUERY_DEFAULT


def test_the_default_answer_prompt_is_not_in_the_call_of_a_query_model() -> None:
    """DQ-3: the intent of the query call is the text of A27, never the default answer prompt."""

    intent = _intent(_url4(_query_context(sf.Model(M))), "model_1")

    assert intent == A27
    assert DEFAULT_ANSWER_PROMPT not in intent


def test_a_query_model_with_a_prompt_keeps_it() -> None:
    """DQ-3: the prompt of the author is the intent of the query call (the DQ-2 text)."""

    url4 = _url4(_query_context(sf.Model(M, prompt="rewrite")))

    assert url4 == QUERY_CONTEXT
    assert _intent(url4, "model_1") == "rewrite"


def test_the_answer_model_with_no_prompt_still_gets_the_default_answer_prompt() -> None:
    """DQ-3: the default of a query model does not change the default of the model that reads
    the source."""

    recipe = sf.Model(M, context=[_query_source()])

    assert _intent(_url4(recipe), "model_2") == DEFAULT_ANSWER_PROMPT


# --- DQ-4: the input of a query model in each position --------------------------------------------

#: A Fanout member after a stage: the query model reads the input of the block.
QUERY_MEMBER_AFTER_STAGE = (
    "(model_1:0.0:/openai/gpt-4o-mini($input)!'first', "
    "model_2:0.0:/openai/gpt-4o-mini($model_1)!'rewrite', "
    "source_1:0.0:/syfthub?limit=5&q=(nasa/news)!'$model_2', "
    "model_3:0.0:/openai/gpt-4o-mini($model_1)!'member', "
    "synthesis_1:0.0:/openai/gpt-4o-mini({input: '$model_1', outputs: {member_1: '$source_1', "
    "member_2: '$model_3'}})!'write', "
    '_sf_recipe:0.0:\'{"recipe":{"binding":"synthesis_1","kind":"pipeline","name":'
    '"gpt-4o-mini->news+gpt-4o-mini","named":false,"stages":['
    f'{_model_node("model_1")},{{"binding":"synthesis_1","kind":"fusion","members":['
    f'{_source_node("source_1", "model_2")},{_model_node("model_3")}],"name":"news+gpt-4o-mini",'
    f"\"synthesizer\":{WRITER_NODE}}}]}},{SCHEMA}}}')!'$synthesis_1'"
)
#: A stage after a stage: the query model reads the output of that stage (A28).
QUERY_STAGE_AFTER_STAGE = (
    "(model_1:0.0:/openai/gpt-4o-mini($input)!'first', "
    "model_2:0.0:/openai/gpt-4o-mini($model_1)!'rewrite', "
    "source_1:0.0:/syfthub?limit=5&q=(nasa/news)!'$model_2', "
    "model_3:0.0:/openai/gpt-4o-mini($source_1)!'answer', "
    '_sf_recipe:0.0:\'{"recipe":{"binding":"model_3","kind":"pipeline","name":'
    '"gpt-4o-mini->news->gpt-4o-mini","named":false,"stages":['
    f"{_model_node('model_1')},{_source_node('source_1', 'model_2')},{_model_node('model_3')}]}},"
    f"{SCHEMA}}}')!'$model_3'"
)
#: context= of a model after a stage: the query model reads the input of that model.
QUERY_CONTEXT_AFTER_STAGE = (
    "(model_1:0.0:/openai/gpt-4o-mini($input)!'first', "
    "model_2:0.0:/openai/gpt-4o-mini($model_1)!'rewrite', "
    "source_1:0.0:/syfthub?limit=5&q=(nasa/news)!'$model_2', "
    "model_3:0.0:/openai/gpt-4o-mini({input: '$model_1', outputs: {member_1: '$source_1'}})"
    "!'answer', "
    '_sf_recipe:0.0:\'{"recipe":{"binding":"model_3","kind":"pipeline","name":'
    '"gpt-4o-mini->gpt-4o-mini","named":false,"stages":['
    f"{_model_node('model_1')},{_context_node('model_3', _source_node('source_1', 'model_2'))}]}},"
    f"{SCHEMA}}}')!'$model_3'"
)


def _member_after_stage() -> sf.Recipe:
    return (
        sf.Model(M, prompt="first")
        >> sf.Fanout([_query_source(), sf.Model(M, prompt="member")])
        >> sf.Synthesize(M, prompt="write")
    )


def _stage_after_stage() -> sf.Recipe:
    return sf.Model(M, prompt="first") >> _query_source() >> sf.Model(M, prompt="answer")


def _context_after_stage() -> sf.Recipe:
    return sf.Model(M, prompt="first") >> sf.Model(M, prompt="answer", context=[_query_source()])


@pytest.mark.parametrize(
    ("recipe", "expected"),
    [
        (_member_after_stage, QUERY_MEMBER_AFTER_STAGE),
        (_stage_after_stage, QUERY_STAGE_AFTER_STAGE),
        (_context_after_stage, QUERY_CONTEXT_AFTER_STAGE),
    ],
    ids=["fanout-member-after-a-stage", "stage-after-a-stage", "context-after-a-stage"],
)
def test_a_query_model_reads_the_input_of_the_step_of_its_source(
    recipe: Any, expected: str
) -> None:
    """DQ-4 (PD55): for a Fanout member the query model reads the input of the block, for a stage
    after a stage it reads that stage (no PD53 refusal), and in context= it reads the input of
    the model."""

    assert _url4(recipe()) == expected


# --- DQ-5: one call for one value at one input (PD52) ---------------------------------------------

#: One value in the context of two Fanout members: one query call and one source call.
QUERY_TWO_READERS = (
    "(model_1:0.0:/openai/gpt-4o-mini($input)!'rewrite', "
    "source_1:0.0:/syfthub?limit=5&q=(nasa/news)!'$model_1', "
    "model_2:0.0:/openai/gpt-4o-mini({input: '$input', outputs: {member_1: '$source_1'}})!'one', "
    "model_3:0.0:/openai/gpt-4o-mini({input: '$input', outputs: {member_1: '$source_1'}})!'two', "
    "synthesis_1:0.0:/openai/gpt-4o-mini({input: '$input', outputs: {member_1: '$model_2', "
    "member_2: '$model_3'}})!'write', "
    '_sf_recipe:0.0:\'{"recipe":{"binding":"synthesis_1","kind":"fusion","members":['
    f"{_context_node('model_2', _source_node('source_1', 'model_1'))},"
    f"{_context_node('model_3', _source_node('source_1', 'model_1'))}],"
    f'"name":"gpt-4o-mini+gpt-4o-mini","synthesizer":{WRITER_NODE}}},{SCHEMA}}}\')'
    "!'$synthesis_1'"
)
#: One value at two different inputs: two query calls and two source calls.
QUERY_TWO_INPUTS = (
    "(model_1:0.0:/openai/gpt-4o-mini($input)!'rewrite', "
    "source_1:0.0:/syfthub?limit=5&q=(nasa/news)!'$model_1', "
    "model_2:0.0:/openai/gpt-4o-mini({input: '$input', outputs: {member_1: '$source_1'}})!'a', "
    "model_3:0.0:/openai/gpt-4o-mini($model_2)!'rewrite', "
    "source_2:0.0:/syfthub?limit=5&q=(nasa/news)!'$model_3', "
    "model_4:0.0:/openai/gpt-4o-mini({input: '$model_2', outputs: {member_1: '$source_2'}})!'b', "
    '_sf_recipe:0.0:\'{"recipe":{"binding":"model_4","kind":"pipeline","name":'
    '"gpt-4o-mini->gpt-4o-mini","named":false,"stages":['
    f"{_context_node('model_2', _source_node('source_1', 'model_1'))},"
    f"{_context_node('model_4', _source_node('source_2', 'model_3'))}]}},{SCHEMA}}}')"
    "!'$model_4'"
)


def _two_readers(first: sf.DataSource, second: sf.DataSource) -> sf.Recipe:
    members = [
        sf.Model(M, prompt="one", context=[first]),
        sf.Model(M, prompt="two", context=[second]),
    ]
    return sf.Fanout(members) >> sf.Synthesize(M, prompt="write")


def _two_inputs(first: sf.DataSource, second: sf.DataSource) -> sf.Recipe:
    return sf.Model(M, prompt="a", context=[first]) >> sf.Model(M, prompt="b", context=[second])


def test_one_value_in_the_context_of_two_members_is_one_pair_of_calls() -> None:
    """DQ-5: the same value, and two equal values, at one input compile to one query call and
    one source call."""

    shared = _query_source()

    assert _url4(_two_readers(shared, shared)) == QUERY_TWO_READERS
    assert _url4(_two_readers(_query_source(), _query_source())) == QUERY_TWO_READERS


def test_one_value_at_two_inputs_is_two_pairs_of_calls() -> None:
    """DQ-5 (PD52): the key of a query model holds the input of the step, so the same value at
    two different inputs compiles to two query calls and two source calls."""

    shared = _query_source()
    url4 = _url4(_two_inputs(shared, shared))

    assert url4 == QUERY_TWO_INPUTS
    assert _calls(url4, "source_") == ["source_1", "source_2"]


#: Two different sources with equal query models at one input: one query call, two source calls.
_SHARED_QUERY_NODE = (
    '{"binding":"model_1","kind":"model","name":"gpt-4o-mini","named":false,"role":"query"}'
)
QUERY_SHARED_MODEL = (
    "(model_1:0.0:/openai/gpt-4o-mini($input)!'rewrite', "
    "source_1:0.0:/syfthub?limit=5&q=(nasa/news)!'$model_1', "
    "source_2:0.0:/syfthub?limit=5&q=(esa/news)!'$model_1', "
    "model_2:0.0:/openai/gpt-4o-mini({input: '$input', outputs: "
    "{member_1: '$source_1', member_2: '$source_2'}})!'a', "
    '_sf_recipe:0.0:\'{"recipe":{"binding":"model_2","context":['
    '{"binding":"source_1","kind":"source","limit":5,"name":"news","named":false,'
    f'"query":{_SHARED_QUERY_NODE},"source":"syfthub/nasa/news"}},'
    '{"binding":"source_2","kind":"source","limit":5,"name":"news","named":false,'
    f'"query":{_SHARED_QUERY_NODE},"source":"syfthub/esa/news"}}],'
    '"kind":"model","name":"gpt-4o-mini","named":false,"role":"model"},'
    f"{SCHEMA}}}')!'$model_2'"
)


def test_two_sources_with_equal_query_models_share_one_query_call() -> None:
    """DQ-5 (design review of U13, finding F10): two different sources with equal query models
    at one input ask the same question, so they share one call of the model. Each source keeps
    its own call, and the text compiles again to the same bytes."""

    recipe = sf.Model(
        M,
        prompt="a",
        context=[
            sf.DataSource(SRC, query=sf.Model(M, prompt="rewrite")),
            sf.DataSource("syfthub/esa/news", query=sf.Model(M, prompt="rewrite")),
        ],
    )
    url4 = _url4(recipe)
    compiled = compile_candidate(recipe, operators=flow_operators())

    assert url4 == QUERY_SHARED_MODEL
    assert _url4(rebuild(url4).value) == url4
    assert [(op.id, op.depends_on) for op in compiled.operations] == [
        ("op_model_1", ()),
        ("op_source_1", ("op_model_1",)),
        ("op_source_2", ("op_model_1",)),
        ("op_model_2", ("op_source_1", "op_source_2")),
    ]


@pytest.mark.parametrize(
    ("first", "second"),
    [({"seed": 1}, {"seed": "1"}), ({"flag": True}, {"flag": "true"})],
    ids=["int-and-text", "bool-and-text"],
)
def test_params_that_write_the_same_call_are_one_query_model(
    first: dict[str, Any], second: dict[str, Any]
) -> None:
    """DQ-5 (second design review of U13): the key of a query model has the params as the call
    encodes them. Two query models whose calls have the same text are one call, so the text
    compiles again to the same bytes."""

    recipe = sf.Model(
        M,
        prompt="a",
        context=[
            sf.DataSource(SRC, query=sf.Model(M, prompt="rewrite", params=first)),
            sf.DataSource("syfthub/esa/news", query=sf.Model(M, prompt="rewrite", params=second)),
        ],
    )
    url4 = _url4(recipe)

    assert _calls(url4, "model_") == ["model_1", "model_2"]
    assert _calls(url4, "source_") == ["source_1", "source_2"]
    assert url4.count("!'rewrite'") == 1
    assert _url4(rebuild(url4).value) == url4


def test_two_spellings_of_one_route_are_one_query_model() -> None:
    """DQ-5 (design review of U13, finding F1): the key of a query model has the route in the
    form that the call writes, so ``/openai/...`` and ``openai/...`` are one query call and the
    text compiles again to the same bytes."""

    first = sf.DataSource(SRC, query=sf.Model("/" + M, prompt="rewrite"))
    second = sf.DataSource(SRC, query=sf.Model(M, prompt="rewrite"))
    url4 = _url4(_two_readers(first, second))

    assert url4 == QUERY_TWO_READERS
    assert _url4(rebuild(url4).value) == url4


#: Panel form (PD35): a query model in an optional slot and in a required slot. Each slot has
#: its own pair of calls, so the pairs do not share a call.
QUERY_PANEL_SLOT = (
    "(panel_1:0.0:(member_1:1.0:(model_1:0.0:/openai/gpt-4o-mini($input)!'rew"
    "rite', source_1:0.0:/syfthub?limit=5&q=(nasa/news)!'$model_1', model_2:0"
    ".0:/openai/gpt-4o-mini({input: '$input', outputs: {member_1: '$source_1'"
    "}})!'one')!'$model_2';optional, member_2:1.0:(model_3:0.0:/openai/gpt-4o"
    "-mini($input)!'rewrite', source_2:0.0:/syfthub?limit=5&q=(nasa/news)!'$m"
    "odel_3', model_4:0.0:/openai/gpt-4o-mini({input: '$input', outputs: {mem"
    "ber_1: '$source_2'}})!'two')!'$model_4';required)!'';quorum=1, synthesis"
    "_1:0.0:/openai/gpt-4o-mini({input: '$input', outputs: '$panel_1'})!'writ"
    'e\', _sf_recipe:0.0:\'{"recipe":{"binding":"synthesis_1","kind":"fusion","'
    'members":[{"binding":"model_2","context":[{"binding":"source_1","kind":"'
    'source","limit":5,"name":"news","named":false,"query":{"binding":"model_'
    '1","kind":"model","name":"gpt-4o-mini","named":false,"role":"query"},"so'
    'urce":"syfthub/nasa/news"}],"kind":"model","name":"gpt-4o-mini","named":'
    'false,"optional":true,"role":"model"},{"binding":"model_4","context":[{"'
    'binding":"source_2","kind":"source","limit":5,"name":"news","named":fals'
    'e,"query":{"binding":"model_3","kind":"model","name":"gpt-4o-mini","name'
    'd":false,"role":"query"},"source":"syfthub/nasa/news"}],"kind":"model","'
    'name":"gpt-4o-mini","named":false,"role":"model"}],"name":"gpt-4o-mini+g'
    'pt-4o-mini","quorum":1,"synthesizer":{"binding":"synthesis_1","kind":"mo'
    'del","name":"gpt-4o-mini","named":false,"role":"synthesis"}},"schema":"s'
    "creamingface.recipe.v1\"}')!'$synthesis_1'"
)


#: A pair of calls made before a panel, at the same input: the slot reads that one pair (PD35).
QUERY_PANEL_OUTER_SCOPE = (
    "(model_1:0.0:/openai/gpt-4o-mini($input)!'rewrite', source_1:0.0:/syfthu"
    "b?limit=5&q=(nasa/news)!'$model_1', model_2:0.0:/openai/gpt-4o-mini({inp"
    "ut: '$input', outputs: {member_1: '$source_1'}})!'one', panel_1:0.0:(mem"
    "ber_1:1.0:(model_3:0.0:/openai/gpt-4o-mini({input: '$input', outputs: {m"
    "ember_1: '$source_1'}})!'two')!'$model_3';optional, member_2:1.0:(model_"
    "4:0.0:/openai/gpt-4o-mini($input)!'x')!'$model_4';required)!'';quorum=1,"
    " synthesis_1:0.0:/openai/gpt-4o-mini({input: '$input', outputs: '$panel_"
    "1'})!'inner', synthesis_2:0.0:/openai/gpt-4o-mini({input: '$input', outp"
    "uts: {member_1: '$model_2', member_2: '$synthesis_1'}})!'write', _sf_rec"
    'ipe:0.0:\'{"recipe":{"binding":"synthesis_2","kind":"fusion","members":[{'
    '"binding":"model_2","context":[{"binding":"source_1","kind":"source","li'
    'mit":5,"name":"news","named":false,"query":{"binding":"model_1","kind":"'
    'model","name":"gpt-4o-mini","named":false,"role":"query"},"source":"syft'
    'hub/nasa/news"}],"kind":"model","name":"gpt-4o-mini","named":false,"role'
    '":"model"},{"binding":"synthesis_1","kind":"fusion","members":[{"binding'
    '":"model_3","context":[{"binding":"source_1","kind":"source","limit":5,"'
    'name":"news","named":false,"query":{"binding":"model_1","kind":"model","'
    'name":"gpt-4o-mini","named":false,"role":"query"},"source":"syfthub/nasa'
    '/news"}],"kind":"model","name":"gpt-4o-mini","named":false,"optional":tr'
    'ue,"role":"model"},{"binding":"model_4","kind":"model","name":"gpt-4o-mi'
    'ni","named":false,"role":"model"}],"name":"gpt-4o-mini+gpt-4o-mini","quo'
    'rum":1,"synthesizer":{"binding":"synthesis_1","kind":"model","name":"gpt'
    '-4o-mini","named":false,"role":"synthesis"}}],"name":"gpt-4o-mini+gpt-4o'
    '-mini+gpt-4o-mini","synthesizer":{"binding":"synthesis_2","kind":"model"'
    ',"name":"gpt-4o-mini","named":false,"role":"synthesis"}},"schema":"screa'
    "mingface.recipe.v1\"}')!'$synthesis_2'"
)


def test_a_query_model_source_in_a_panel_slot_is_not_read_by_a_sibling_slot() -> None:
    """DQ-5, PD35: a pair of calls inside one slot of a panel is not visible to another slot."""

    shared = _query_source()
    members = [
        sf.Model(M, prompt="one", context=[shared], optional=True),
        sf.Model(M, prompt="two", context=[shared]),
    ]
    url4 = _url4(sf.Fanout(members, quorum=1) >> sf.Synthesize(M, prompt="write"))

    assert _calls(url4, "source_") == ["source_1", "source_2"]
    assert url4 == QUERY_PANEL_SLOT


def test_a_query_model_source_of_the_outer_scope_is_read_inside_a_panel_slot() -> None:
    """DQ-5, PD35: a pair of calls made before a panel, at the same input, is shared there."""

    shared = _query_source()
    inner = sf.Fanout(
        [sf.Model(M, prompt="two", context=[shared], optional=True), sf.Model(M, prompt="x")],
        quorum=1,
    ) >> sf.Synthesize(M, prompt="inner")
    recipe = sf.Fanout([sf.Model(M, prompt="one", context=[shared]), inner]) >> sf.Synthesize(
        M, prompt="write"
    )
    url4 = _url4(recipe)

    assert _calls(url4, "source_") == ["source_1"]
    assert url4 == QUERY_PANEL_OUTER_SCOPE


# --- DQ-6: the Candidate --------------------------------------------------------------------------

HAIKU = "anthropic/claude-3-haiku"


def test_the_candidate_has_the_route_and_the_operation_of_the_query_model() -> None:
    """DQ-6: models has the route of the query model, its operation has the kind model,
    op_source_1 depends on it, and it has a parameter record as a model leaf has."""

    query = sf.Model(HAIKU, params={"temperature": 0.1})

    compiled = compile_candidate(_query_context(query), operators=flow_operators())

    assert compiled.models == (HAIKU, M)
    assert compiled.operations == (
        OperationInfo(id="op_model_1", kind="model", label="claude-3-haiku query", depends_on=()),
        OperationInfo(
            id="op_source_1", kind="source", label="news source", depends_on=("op_model_1",)
        ),
        OperationInfo(
            id="op_model_2", kind="model", label="gpt-4o-mini answer", depends_on=("op_source_1",)
        ),
    )
    assert [(r.operation_id, r.model) for r in compiled.parameter_assignments] == [
        ("op_model_1", HAIKU)
    ]


def test_a_query_model_source_member_has_no_model_route_of_its_own() -> None:
    """DQ-6 (PD33): the member projection of the source has no models; the Candidate models
    have the route of the query model."""

    recipe = sf.Fanout([_query_source(model=HAIKU), sf.Model(M, prompt="member")]) >> sf.Synthesize(
        M, prompt="write"
    )

    compiled = compile_candidate(recipe, operators=flow_operators())

    assert compiled.models == (HAIKU, M)
    assert [(m.operation_id, m.name, m.kind, m.models) for m in compiled.members] == [
        ("op_source_1", "news", "source", ()),
        ("op_model_2", "gpt-4o-mini", "model", (M,)),
    ]


# --- DQ-7: the metadata, the rebuild and the reader -----------------------------------------------

FORMS = {
    "context": QUERY_CONTEXT,
    "no-prompt": QUERY_DEFAULT,
    "fanout-member-after-a-stage": QUERY_MEMBER_AFTER_STAGE,
    "stage-after-a-stage": QUERY_STAGE_AFTER_STAGE,
    "context-after-a-stage": QUERY_CONTEXT_AFTER_STAGE,
    "two-readers": QUERY_TWO_READERS,
    "two-inputs": QUERY_TWO_INPUTS,
    "shared-query-model": QUERY_SHARED_MODEL,
}


def _budget() -> str:
    """The DQ-2 recipe in a budget: each model call has its binding param, the source call none."""

    return _url4(sf.WithBudget(_query_context(), budget_usd=1.0))


def _forms() -> list[str]:
    return [*FORMS.values(), _budget()]


_FORM_IDS = [*FORMS, "budget"]


def _metadata(url4: str) -> dict[str, Any]:
    root = build(url4)
    assert isinstance(root, Expression)
    (node,) = [
        node for node in root.sources if isinstance(node, Source) and node.name == "_sf_recipe"
    ]
    assert isinstance(node.value, Text)
    payload: dict[str, Any] = json.loads(node.value.value)
    return payload


def _linked(candidate: str) -> str:
    return render_url4(
        expr(
            src(text(candidate), name="candidate", weight=0.0),
            src("/benchmarks/ifeval/revision-1/cases", name="rows", weight=0.0),
            intent=text("$rows"),
        )
    )


#: The budget form (DQ-2 in a budget): each model call has its binding param, the source call none.
QUERY_BUDGET = (
    "(model_1:0.0:/openai/gpt-4o-mini?binding=model_1&q=($input)!'rewrite', s"
    "ource_1:0.0:/syfthub?limit=5&q=(nasa/news)!'$model_1', model_2:0.0:/open"
    "ai/gpt-4o-mini?binding=model_2&q=({input: '$input', outputs: {member_1: "
    "'$source_1'}})!'answer', _sf_budget:0.0:usd=1.0:'budget';budget_mode=adv"
    'isory, _sf_recipe:0.0:\'{"recipe":{"binding":"model_2","context":[{"bindi'
    'ng":"source_1","kind":"source","limit":5,"name":"news","named":false,"qu'
    'ery":{"binding":"model_1","kind":"model","name":"gpt-4o-mini","named":fa'
    'lse,"role":"query"},"source":"syfthub/nasa/news"}],"kind":"model","name"'
    ':"gpt-4o-mini","named":false,"role":"model"},"schema":"screamingface.rec'
    "ipe.v1\"}')!'$model_2'"
)


def test_the_query_key_of_the_source_node_is_a_model_node() -> None:
    """DQ-7 (PD56): the query key is a model node with the role query and the five keys of a
    model leaf; the budget form gives each model call its binding param, and the source call
    none."""

    source = _metadata(QUERY_CONTEXT)["recipe"]["context"][0]

    assert source["query"] == {
        "binding": "model_1",
        "kind": "model",
        "name": "gpt-4o-mini",
        "named": False,
        "role": "query",
    }
    assert _budget() == QUERY_BUDGET


@pytest.mark.parametrize("index", range(len(_FORM_IDS)), ids=_FORM_IDS)
def test_each_query_model_form_decodes_rebuilds_and_compiles_to_the_same_bytes(index: int) -> None:
    """DQ-7: to_python, rebuild and compile again give the same bytes; the code of the rebuilt
    recipe builds an equal recipe."""

    url4 = _forms()[index]
    python = sf.Url4(url4).to_python()
    namespace: dict[str, Any] = {}
    exec(python, namespace)  # noqa: S102 - our own generated code
    rebuilt = rebuild(url4)
    again: dict[str, Any] = {"sf": sf}
    exec(code(rebuilt.value, "candidate"), again)  # noqa: S102 - our own generated code

    assert _url4(namespace["candidate"]) == url4
    assert _url4(rebuilt.value) == url4
    assert again["candidate"] == rebuilt.value


def test_a_rebuilt_query_model_with_the_default_prompt_has_no_prompt() -> None:
    """DQ-7 (A27): the rebuild gives a query model with the default prompt back with no prompt."""

    rebuilt = rebuild(QUERY_DEFAULT).value

    assert code(rebuilt, "candidate") == (
        "candidate = sf.Model('openai/gpt-4o-mini', prompt='answer', context=["
        "sf.DataSource('syfthub/nasa/news', query=sf.Model('openai/gpt-4o-mini'))])"
    )


@pytest.mark.parametrize("index", range(len(_FORM_IDS)), ids=_FORM_IDS)
def test_the_replayed_query_model_candidate_is_the_compiled_candidate(index: int) -> None:
    """DQ-7: the replay projection has the operations, models and members of the compile."""

    url4 = _forms()[index]
    compiled = compile_candidate(rebuild(url4).value, operators=flow_operators())
    replayed = _candidate_from_url4(_linked(url4))

    assert compiled.url4 == url4
    assert replayed.operations == compiled.operations
    assert replayed.models == compiled.models
    assert [(m.operation_id, m.name, m.kind, m.models) for m in replayed.members] == [
        (m.operation_id, m.name, m.kind, m.models) for m in compiled.members
    ]


_QUERY_NODE = '"binding":"model_1","kind":"model","name":"gpt-4o-mini","named":false,"role":"query"'


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("!'$model_1', model_2", "!'$input', model_2"),
        ("!'$model_1', model_2", "!'text', model_2"),
        ("!'$model_1', model_2", "!'$model_2', model_2"),
        (_QUERY_NODE, _QUERY_NODE.replace('"role":"query"', '"role":"model"')),
        (_QUERY_NODE, _QUERY_NODE.replace('"named":false', '"named":false,"extra":1')),
        (_QUERY_NODE, _QUERY_NODE.replace('"kind":"model"', '"kind":"reducer"')),
        (_QUERY_NODE, _QUERY_NODE.replace('"binding":"model_1"', '"binding":"judge_1"')),
        (_QUERY_NODE, _QUERY_NODE.replace('"binding":"model_1"', '"binding":"model_x"')),
        (_QUERY_NODE, _QUERY_NODE.replace('"named":false', '"named":0')),
        (f"{{{_QUERY_NODE}}}", f'{{{_QUERY_NODE},"optional":true}}'),
        ('"role":"model"},"schema"', '"role":"query"},"schema"'),
    ],
    ids=[
        "source-reads-the-input",
        "source-reads-a-text",
        "source-reads-another-binding",
        "query-node-role-model",
        "query-node-extra-key",
        "query-node-not-a-model",
        "query-node-not-a-model-binding",
        "query-node-binding-not-model-n",
        "query-node-named-not-a-bool",
        "query-node-optional",
        "recipe-node-role-query",
    ],
)
def test_a_hand_edit_of_a_query_model_is_refused(old: str, new: str) -> None:
    """DQ-7 (PD56): the query of the source call must be the binding of the query node, the
    query node has exactly the keys of a model leaf with the role query, and the role query is
    only for the query of a source."""

    assert old in QUERY_CONTEXT
    edited = QUERY_CONTEXT.replace(old, new, 1)

    with pytest.raises(ValueError):
        _decode_candidate(edited)
    with pytest.raises(ValueError):
        _candidate_from_url4(_linked(edited))


# --- DQ-10: fetch() refuses a query that has no text ----------------------------------------------


@pytest.fixture
def no_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """An argument error makes no default client."""

    def refuse() -> sf.Client:
        raise AssertionError("the argument check must come before the default client")

    from screamingface import _default_client

    monkeypatch.setattr(_default_client, "default_client", refuse)


@pytest.mark.usefixtures("no_client")
def test_fetch_refuses_a_query_model_before_a_request() -> None:
    """DQ-10: a query model runs only inside a recipe; fetch() refuses it before any request."""
    with pytest.raises(ValueError, match="a query model runs only inside a recipe"):
        sf.DataSource(SRC, query=sf.Model(M)).fetch()


@pytest.mark.usefixtures("no_client")
def test_fetch_refuses_request_before_a_request() -> None:
    """DQ-10: sf.REQUEST has no request outside a recipe; fetch() refuses it before any request."""
    with pytest.raises(ValueError, match="sf.REQUEST has no request outside a recipe"):
        sf.DataSource(SRC, query=sf.REQUEST).fetch()


# --- DQ-8: the results of a run with a query model ------------------------------------------------
#
# The Engine sends no operation output and no accounting for op_source_N (decision D-b, as in
# test_source_results.py). The query model is a model call: it has an accounted operation.


def _query_block() -> sf.Recipe:
    """op_model_1 (query), op_source_1, op_model_2 (member), op_synthesis_1."""

    return sf.Fanout([_query_source(), sf.Model(M)]) >> sf.Synthesize(M)


def _query_in_context() -> sf.Recipe:
    """op_model_1 (query), op_source_1, op_model_2 (the answer model)."""

    return sf.Model(M, prompt="answer", context=[_query_source()])


#: Different token counts and costs for each model call, so that each sum below shows which calls
#: it has.
_CALL_USAGE: dict[str, tuple[int, int, str]] = {
    "op_model_1": (100, 10, "0.0010000000"),
    "op_model_2": (200, 20, "0.0020000000"),
    "op_synthesis_1": (400, 40, "0.0040000000"),
}


def _accounted(operation_id: str, output: str) -> dict[str, Any]:
    tokens_in, tokens_out, cost = _CALL_USAGE[operation_id]
    usage = _usage_wire(input_tokens=tokens_in, output_tokens=tokens_out, cost_usd=cost)
    return operation_wire(
        operation_id, output, accounting=_accounting_wire(request_model=M, usage=usage)
    )


def _query_operations(selected: Candidate) -> list[dict[str, Any]]:
    # D-b: no output and no accounting for op_source_1
    if selected.kind == "fusion":
        return [
            _accounted("op_model_1", "rewritten query"),
            _accounted("op_model_2", "a model answer"),
            _accounted("op_synthesis_1", "the final answer"),
        ]
    return [
        _accounted("op_model_1", "rewritten query"),
        _accounted("op_model_2", "the final answer"),
    ]


def _engine_total(operation_ids: tuple[str, ...]) -> Usage:
    """The root usage of the Engine: the sum of the model calls of the run."""

    rows = [_CALL_USAGE[operation_id] for operation_id in operation_ids]
    return Usage(
        input_tokens=sum(row[0] for row in rows),
        output_tokens=sum(row[1] for row in rows),
        cache_read_tokens=0,
        cache_creation_tokens=None,
        reasoning_tokens=900 * len(rows),
        cost_usd=sum((Decimal(row[2]) for row in rows), Decimal(0)),
    )


def _query_report(recipe: sf.Recipe, root_usage: Usage | None = None) -> sf.Report:
    """The result of one scripted run, through the client result path (report_from_outcomes)."""

    selected = _candidate(recipe)
    transport = ScriptedTransport(
        "draco",
        "fixture-revision",
        lambda chosen: [case_wire("the final answer", _query_operations(chosen))],
    )
    outcome = replace(transport.run(selected, None), root_usage=root_usage)
    evaluation = _compiled_evaluation(
        benchmark=BenchmarkInfo("draco", "fixture-revision", 1),
        limit=None,
        case_count=1,
        candidates=(selected,),
        required_models=selected.models,
    )
    return report_from_outcomes(evaluation, ((selected, outcome),))


@pytest.mark.parametrize("recipe", [_query_block, _query_in_context], ids=["block", "context"])
def test_the_report_and_the_case_view_of_a_query_model_render(
    recipe: Callable[[], sf.Recipe],
) -> None:
    """DQ-8: the report, the Case view and the trace of a run with a query model render."""
    report = _query_report(recipe())
    candidate = report.candidates[0]
    case = candidate.cases.by_id(1)

    assert report._repr_html_()
    rows = [(entry.to_dict()["kind"], entry.to_dict()["operation_id"]) for entry in case.trace()]
    assert ("model_call", "op_model_1") in rows
    # no trace row for the source call: it has no operation output and no accounting (D-b)
    assert "op_source_1" not in [operation_id for _, operation_id in rows]
    assert "the final answer" in _pane_html(candidate, case, "")
    report.trace_dict()


def test_the_members_of_a_block_with_a_query_model() -> None:
    """DQ-8: the query model is not a member; the source member has no model and no usage."""
    report = _query_report(_query_block())
    candidate = report.candidates[0]

    assert candidate.kind == "fusion"
    source, model = candidate.members
    assert (source.operation_id, source.name, source.kind, source.models, source.usage) == (
        "op_source_1",
        "news",
        "source",
        (),
        None,
    )
    assert (model.operation_id, model.kind, model.models) == ("op_model_2", "model", (M,))
    assert model.usage is not None
    members = _members_block(report._repr_html_())
    assert "<span class='sf-member__m'>syfthub/nasa/news</span>" in members


@pytest.mark.parametrize(
    ("recipe", "calls"),
    [
        (_query_block, ("op_model_1", "op_model_2", "op_synthesis_1")),
        (_query_in_context, ("op_model_1", "op_model_2")),
    ],
    ids=["block", "context"],
)
def test_the_cost_summary_counts_the_call_of_the_query_model(
    recipe: Callable[[], sf.Recipe], calls: tuple[str, ...]
) -> None:
    """DQ-8 (PD56): the cost of the run has the call of the query model.

    WHY the root usage of the Engine: the client takes the cost summary of a Candidate from the
    root usage that the Engine sends (results.py, usage=outcome.root_usage), and does not add the
    operations. This test shows that the model_call rows of the Case, which have the query call,
    give the same total, and that no member gets the cost of the query call.
    """
    total = _engine_total(calls)
    report = _query_report(recipe(), root_usage=total)
    candidate = report.candidates[0]
    model_calls = [
        entry.to_dict()
        for entry in candidate.cases.by_id(1).trace()
        if entry.to_dict()["kind"] == "model_call"
    ]

    assert candidate.usage == total
    assert report.usage == total
    assert tuple(row["operation_id"] for row in model_calls) == calls
    assert sum(cast(int, row["tokens_in"]) for row in model_calls) == total.input_tokens
    assert sum(cast(int, row["tokens_out"]) for row in model_calls) == total.output_tokens
    assert (
        sum((Decimal(cast(str, row["cost_usd"])) for row in model_calls), Decimal(0))
        == total.cost_usd
    )
    # control: with no call of the query model, the total is less
    assert _engine_total(calls[1:]).input_tokens != total.input_tokens
    if candidate.kind == "fusion":
        source, model = candidate.members
        assert source.usage is None
        # the member model has its own call only, not the call of the query model
        assert model.usage is not None
        assert (model.usage.input_tokens, model.usage.output_tokens) == (200, 20)
        assert model.usage.cost_usd == Decimal("0.002")


def test_the_progress_panel_of_a_run_with_a_query_model_renders() -> None:
    """DQ-8: the progress panel counts each model call, also the call of the query model."""
    selected = _candidate(_query_block())
    progress = _EvaluationProgress(candidates=(selected,), case_count=1)
    events: list[sf.events.Event] = [
        sf.events.Started(
            id="started",
            run_id="run_query",
            sequence=1,
            timestamp=_START,
            source="/trace/run_query/node/root",
            url4=selected.url4,
        ),
        *(
            # the Engine names only the model calls: the query model, the member and the writer
            sf.events.Span(
                id=f"model_{sequence}",
                run_id="run_query",
                sequence=sequence,
                timestamp=_START + timedelta(seconds=sequence),
                source=f"/trace/run_query/node/{sequence}",
                name=f"/{M}",
                operation="RelUrlNode",
                start=_START,
                end=_START + timedelta(seconds=1),
                status="ok",
                request_model=M,
            )
            for sequence in (2, 3, 4)
        ),
        sf.events.Terminated(
            id="terminated",
            run_id="run_query",
            sequence=5,
            timestamp=_START + timedelta(seconds=5),
            source="/trace/run_query/node/root",
            status="succeeded",
        ),
    ]
    for event in events:
        progress.observe(selected, event)
    progress.reconcile(_query_report(_query_block()))

    assert progress.rows[0].model_calls == 3
    assert progress.rows[0].status == "finished"
    assert "".join(_evaluation_fragments(progress, "draco", 5.0, None))


def test_the_query_model_has_the_member_label_of_its_source() -> None:
    """DQ-8: the labels of the members of a combine (the _member_ids pattern of D-c).

    WHY member_1 for op_model_1: the query model is in the closure of op_source_1 only (op_source_1
    depends on op_model_1), so the count rule of _label_members gives it the label of the source
    member. Its call belongs to that member, as the context calls of a model member do.
    """
    recipe = sf.Fanout([_query_source(), sf.Model(M)]) >> sf.Concat() >> sf.Synthesize(M)
    compiled = compile_candidate(recipe, operators=flow_operators())
    graph = {operation.id: operation for operation in compiled.operations}
    combines = [key for key, node in graph.items() if node.kind == "combine"]

    assert graph["op_source_1"].depends_on == ("op_model_1",)
    assert _member_ids(cast(Any, [_combine_operation(key) for key in combines]), graph) == {
        "op_model_1": "member_1",
        "op_source_1": "member_1",
        "op_model_2": "member_2",
    }
