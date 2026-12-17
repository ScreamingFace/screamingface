"""SV-17: each compiled form of a SyftHub source passes the Engine check and runs on a url4 node.

FEATURE: a SyftHub source in the recipes of the sf client
(docs/spec/2026-12-03-syfthub-search-route.md, D16.3; plan unit U9, SV-17; plan unit U12, DS-8).

DS-8: the cross-check with Engine code of SV-17 holds for each form. The source is written
`sf.DataSource("syfthub/owner/slug", ...)`, and the call bytes do not change: the Hub call still
has the context `owner/slug`.

STORY: as an SDK user, I put a SyftHub source in a block, a pipeline stage or the context of a
model. The text that the client compiles passes the Engine recipe check, the Engine sees the
SyftHub route in it, and it runs on a url4 node: the route gets the source id, the query and the
limit, and one shared source value makes one call.

WHY the Engine is the authority: the Engine decides what it accepts and which text names the
route, so a change of its rules must make this test fail. The client writes the canonical
spelling `/syfthub?limit=5&q=(owner/slug)!'...'`, and the chat cache rule of D14 must find it.

DQ-9 (plan U13): a source whose query is a sf.Model. The text passes the same Engine check and runs.
The /syfthub handler gets the answer of the query model as its query, and one shared value is one
query call and one Hub call.

Offline: in-process url4 node with test handlers, no Engine server, no Hub, no model.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from _combine_flow_fixtures import flow_operators
from url4.peer.server import Request, Url4Node

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.policy import DEFAULT_QUERY_PROMPT

M = "openai/gpt-4o-mini"
QUESTION = "the question"
ANSWER = "answer"
DOCUMENTS = "[1] (nasa/news) Doc\nDoc text"
NEWS = ("nasa/news", "what happened", {"limit": "5"})
ESCAPED_QUERY = "cost $5 for 'x' \\ y"
REWRITE = "rewrite"
REWRITTEN = "rewritten query"
#: The Hub call of a source whose query model wrote REWRITTEN (DQ-9).
NEWS_REWRITTEN = ("nasa/news", REWRITTEN, {"limit": "5"})


def _text_source(**options: Any) -> sf.DataSource:
    return sf.DataSource("syfthub/nasa/news", query="what happened", **options)


def _query_source() -> sf.DataSource:
    return sf.DataSource("syfthub/nasa/news", query=sf.Model(M, prompt=REWRITE))


def _url4(recipe: sf.Recipe) -> str:
    return compile_candidate(recipe, operators=flow_operators()).url4


def _run(text: str) -> tuple[Any, list[tuple[str, str, dict[str, str]]]]:
    """Evaluate a compiled text on a url4 node; return the result and the calls to /syfthub."""
    calls: list[tuple[str, str, dict[str, str]]] = []
    node = Url4Node("t", default_processor="/" + M)

    @node.endpoint("/syfthub")
    async def syfthub(request: Request) -> str:
        calls.append((request.context, request.intent, dict(request.params)))
        return DOCUMENTS

    @node.endpoint("/" + M)
    async def model(request: Request) -> str:
        # DQ-9: a query model (its prompt, or the default of A27) writes the query.
        return REWRITTEN if request.intent in (REWRITE, DEFAULT_QUERY_PROMPT) else ANSWER

    @node.endpoint("/ensemble/combine/v1")
    async def combine(request: Request) -> str:
        return "combined"

    return asyncio.run(node.evaluate(text, env={"input": QUESTION})), calls


#: Each form: its builder and the Hub calls that the test node must see (SV-4 to SV-10).
FORMS: dict[str, tuple[Callable[[], sf.Recipe], list[tuple[str, str, dict[str, str]]]]] = {
    "block": (lambda: sf.Fanout([_text_source(), sf.Model(M)]) >> sf.Synthesize(M), [NEWS]),
    "block-concat": (
        lambda: sf.Fanout([_text_source(), sf.Model(M)]) >> sf.Concat() >> sf.Synthesize(M),
        [NEWS],
    ),
    "escaped-query": (
        lambda: sf.DataSource("syfthub/nasa/news", query=ESCAPED_QUERY) >> sf.Model(M),
        [("nasa/news", ESCAPED_QUERY, {"limit": "5"})],
    ),
    "request-at-the-start": (
        lambda: sf.DataSource("syfthub/nasa/news", query=sf.REQUEST) >> sf.Model(M),
        [("nasa/news", QUESTION, {"limit": "5"})],
    ),
    # DS-8 and PD52: one request value in two positions is ONE call. The form "model >> source >>
    # model" is gone: the client refuses it (A28, DS-6, see test_source_compile.py).
    "request-at-two-positions": (
        lambda: (
            sf.Model(M, context=[sf.DataSource("syfthub/nasa/news", query=sf.REQUEST)])
            >> sf.Model(
                M, prompt="b", context=[sf.DataSource("syfthub/nasa/news", query=sf.REQUEST)]
            )
        ),
        [("nasa/news", QUESTION, {"limit": "5"})],
    ),
    "optional-with-quorum": (
        lambda: sf.Fanout([_text_source(optional=True), sf.Model(M)], quorum=1) >> sf.Synthesize(M),
        [NEWS],
    ),
    "stage": (lambda: _text_source() >> sf.Model(M), [NEWS]),
    "flat-member": (
        lambda: (
            sf.Fanout([_text_source() >> sf.Model(M), sf.Model(M, prompt="b")]) >> sf.Synthesize(M)
        ),
        [NEWS],
    ),
    "context": (lambda: sf.Model(M, context=[_text_source()]), [NEWS]),
    "context-input": (
        lambda: sf.Model(M, context=[sf.DataSource("syfthub/nasa/news", query=sf.REQUEST)]),
        [("nasa/news", QUESTION, {"limit": "5"})],
    ),
    "two-contexts": (
        lambda: sf.Model(
            M, context=[_text_source(), sf.DataSource("syfthub/nasa/other", query="more")]
        ),
        [NEWS, ("nasa/other", "more", {"limit": "5"})],
    ),
    "one-call-for-one-value": (
        lambda: (
            sf.Fanout(
                [
                    sf.Model(M, context=[_text_source()]),
                    sf.Model(M, prompt="b", context=[_text_source()]),
                ]
            )
            >> sf.Synthesize(M)
        ),
        [NEWS],
    ),
    # SV-6 and PD51: a source member of a block that follows a stage reads the request of the run,
    # not the answer of the stage: sf.REQUEST compiles to '$input' in each position.
    "member-request-after-a-stage": (
        lambda: (
            sf.Model(M)
            >> sf.Fanout([sf.DataSource("syfthub/nasa/news", query=sf.REQUEST), sf.Model(M)])
            >> sf.Synthesize(M)
        ),
        [("nasa/news", QUESTION, {"limit": "5"})],
    ),
    # SV-9: a model with context after a stage, with a text query and with sf.REQUEST.
    "context-after-a-stage": (
        lambda: sf.Model(M) >> sf.Model(M, context=[_text_source()]),
        [NEWS],
    ),
    # PD51: a context of a model after a stage reads the request of the run, not the answer.
    "context-request-after-a-stage": (
        lambda: (
            sf.Model(M)
            >> sf.Model(M, context=[sf.DataSource("syfthub/nasa/news", query=sf.REQUEST)])
        ),
        [("nasa/news", QUESTION, {"limit": "5"})],
    ),
    # D-c: the same source as a direct member and in the context of a sibling: one call.
    "direct-member-and-context": (
        lambda: (
            sf.Fanout([_text_source(), sf.Model(M, context=[_text_source()])]) >> sf.Synthesize(M)
        ),
        [NEWS],
    ),
    # DQ-9 (plan U13, spec D17.3): a model writes the query; the Hub gets its answer.
    "query-model-context": (lambda: sf.Model(M, context=[_query_source()]), [NEWS_REWRITTEN]),
    "query-model-default-prompt": (
        lambda: sf.Model(M, context=[sf.DataSource("syfthub/nasa/news", query=sf.Model(M))]),
        [NEWS_REWRITTEN],
    ),
    "query-model-member": (
        lambda: sf.Fanout([_query_source(), sf.Model(M)]) >> sf.Synthesize(M),
        [NEWS_REWRITTEN],
    ),
    "query-model-stage": (lambda: _query_source() >> sf.Model(M), [NEWS_REWRITTEN]),
    "query-model-after-a-stage": (
        lambda: sf.Model(M) >> _query_source() >> sf.Model(M),
        [NEWS_REWRITTEN],
    ),
    "query-model-member-after-a-stage": (
        lambda: sf.Model(M) >> sf.Fanout([_query_source(), sf.Model(M)]) >> sf.Synthesize(M),
        [NEWS_REWRITTEN],
    ),
    "query-model-context-after-a-stage": (
        lambda: sf.Model(M) >> sf.Model(M, context=[_query_source()]),
        [NEWS_REWRITTEN],
    ),
    "query-model-one-call": (
        lambda: (
            sf.Fanout(
                [
                    sf.Model(M, context=[_query_source()]),
                    sf.Model(M, prompt="b", context=[_query_source()]),
                ]
            )
            >> sf.Synthesize(M)
        ),
        [NEWS_REWRITTEN],
    ),
}


@pytest.mark.parametrize("form", list(FORMS), ids=list(FORMS))
def test_each_form_passes_the_engine_recipe_check(form: str) -> None:
    """SV-17 (a), DS-8: the Engine check of chat recipes accepts the compiled text of each form."""
    from screamingface_engine.chat.recipe import check_recipe

    check_recipe(_url4(FORMS[form][0]()), with_tools=False)


@pytest.mark.parametrize("form", list(FORMS), ids=list(FORMS))
def test_the_engine_sees_the_route_in_each_form(form: str) -> None:
    """SV-17 (b): the Engine sees that the compiled text names the SyftHub route.

    WHY: the client writes the canonical spelling `/syfthub?limit=5&q=(owner/slug)!'...'`, and
    the chat cache rule of D14 must find the route in it. The test compares behaviour only, not
    the Engine spelling of the text.
    """
    from screamingface_engine.world.source_flow import follows_private_source, private_source_turn

    text = _url4(FORMS[form][0]())
    with private_source_turn(text):
        assert follows_private_source()


def test_a_recipe_with_no_source_does_not_name_the_route() -> None:
    """SV-17 (b), control: a recipe with no source does not name the route, and makes no call."""
    from screamingface_engine.world.source_flow import follows_private_source, private_source_turn

    recipe = sf.Fanout([sf.Model(M), sf.Model(M, prompt="b")]) >> sf.Synthesize(M)
    text = _url4(recipe)
    with private_source_turn(text):
        assert not follows_private_source()

    _, calls = _run(text)
    assert calls == []


@pytest.mark.parametrize("form", list(FORMS), ids=list(FORMS))
def test_each_form_runs_on_a_url4_node_with_test_handlers(form: str) -> None:
    """SV-17 (c), DS-8: each form runs on a url4 node with test handlers, and the calls are right.

    The /syfthub handler gets three things: exactly the source id as its context, the query as
    its intent, and ONLY the param `limit`. A value that is shared by two members is ONE call,
    so the sorted calls equal the expected calls of the form.
    """
    builder, expected = FORMS[form]
    # Url4Result has no error field: a failed call raises from evaluate, so a returned result
    # is the no-error case.
    result, calls = _run(_url4(builder()))

    assert result.text == ANSWER
    assert sorted(calls, key=repr) == sorted(expected, key=repr)
