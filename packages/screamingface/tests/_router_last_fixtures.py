"""Recipes that end in a sf.Router: the last stage of a Pipeline (C15 rules 2f to 6d, C18).

FEATURE: Router placement, the last stage. ``LAST`` holds valid Candidates (test-plan row V9 and
the lowered form of F8.5), each with the name and the models it must have.
"""

from __future__ import annotations

from _router_member_fixtures import llm_router, regex_router, scoring_router, subset_router
from _router_stage_fixtures import (
    Case,
    _models,
    compile_stage,
    default_subset_router,
    label_gate,
    skip_block,
    vote_router,
)

import screamingface as sf
from screamingface._surface.lowering import lower

DRAFT = "acme/a"


def draft_then(router: sf.Router, name: str | None = None) -> sf.Pipeline:
    return sf.Pipeline([DRAFT, router], name=name)


def pair() -> sf.Recipe:
    return llm_router() >> llm_router("second")


def first_stage(block: sf.Recipe) -> sf.Recipe:
    """The first of the two stages that a block with a narrow step or skip members lowers to."""

    lowered = lower(block)
    assert isinstance(lowered, sf.Pipeline)
    first, _writer = lowered._stage_values()
    return first


def combined_then(router: sf.Router) -> sf.Pipeline:
    """F8.5 in its lowered form: ``Fanout >> Concat``, then the Router in the writer's place."""

    block = sf.Fanout([DRAFT, "acme/b"]) >> sf.Concat() >> sf.Synthesize("acme/writer")
    return sf.Pipeline([first_stage(block), router])


def skipped_then(router: sf.Router) -> sf.Pipeline:
    return sf.Pipeline([first_stage(skip_block()), router])


_ONE = _models("first", tail=())
_TWO = _models("first", "second", tail=())

# INVARIANT: the names and models are written by hand from the contract, never read from a compile.
LAST: dict[str, Case] = {
    "draft": Case(lambda: draft_then(llm_router()), "a->first", (DRAFT, *_ONE)),
    "draft-named": Case(lambda: draft_then(llm_router(), "mine"), "mine", (DRAFT, *_ONE)),
    "alone": Case(lambda: sf.Pipeline([llm_router()]), "first", _ONE),
    "alone-named": Case(lambda: sf.Pipeline([llm_router()], name="mine"), "mine", _ONE),
    "two-routers": Case(pair, "gate", _TWO),
    "two-routers-named": Case(
        lambda: sf.Pipeline([llm_router(), llm_router("second")], name="mine"), "mine", _TWO
    ),
    "three-routers": Case(
        lambda: sf.Pipeline([llm_router(), llm_router("second"), llm_router("third")]),
        "gate",
        _models("first", "second", "third", tail=()),
    ),
    "stage-between": Case(
        lambda: sf.Pipeline([llm_router(), "acme/b", llm_router("second")]),
        "gate",
        (*_ONE, "acme/b", *_models("second", tail=())),
    ),
    "draft-two-routers": Case(
        lambda: sf.Pipeline([DRAFT, llm_router(), llm_router("second")]),
        "a->gate",
        (DRAFT, *_TWO),
    ),
    "combined": Case(lambda: combined_then(llm_router()), "a+b->first", (DRAFT, "acme/b", *_ONE)),
    "after-a-gate": Case(
        lambda: label_gate() >> llm_router(),
        "gate->first",
        ("gate/code", "gate/math", "gate/selector", *_ONE),
    ),
    "regex": Case(lambda: draft_then(regex_router()), "a->first", (DRAFT, *_ONE)),
    "scoring": Case(lambda: draft_then(scoring_router()), "a->first", (DRAFT, *_ONE)),
    "subset": Case(
        lambda: draft_then(subset_router()), "a->first", (DRAFT, *_ONE, "first/synthesis")
    ),
    "default-subset": Case(
        lambda: draft_then(default_subset_router()),
        "a->first",
        (DRAFT, *_ONE, "first/default", "first/synthesis"),
    ),
    "vote": Case(lambda: draft_then(vote_router()), "a->first", (DRAFT, *_ONE)),
    "two-votes": Case(lambda: vote_router() >> vote_router("second"), "gate", _TWO),
}


def last_url4(name: str) -> str:
    return compile_stage(LAST[name].build()).url4
