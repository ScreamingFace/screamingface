"""Recipes with a sf.Router as a whole branch of a sf.Gate (C15 rules 2f to 6d, C18).

FEATURE: Router placement, the Gate branch. ``BRANCH`` holds the Candidates an author can write.
``CHAINED`` holds the ones only the readers meet: a Gate that is the whole ``otherwise`` of another
Gate, which is the lowered form of a sf.Cascade. Each has the models it must have.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NamedTuple, cast

from _router_member_fixtures import llm_router, regex_router, scoring_router, subset_router
from _router_stage_fixtures import _models, compile_stage, default_subset_router, vote_router

import screamingface as sf
from screamingface._surface.lowering import lower
from screamingface.branch import BranchNode

OTHER = "acme/other"
PANEL = ("panel/a", "panel/b", "panel/c")


class Case(NamedTuple):
    build: Callable[[], sf.Recipe]
    models: tuple[str, ...]


def input_gate(then: Any, otherwise: Any = OTHER, *, label: str = "code") -> sf.Gate:
    """A Gate with no model call of its own: it reads the question."""

    choice = sf.RegexClassifier([("code", "code"), ("math", "math")])
    return sf.Gate(when=sf.label(choice) == label, then=then, otherwise=otherwise)


def llm_gate(then: Any, otherwise: Any = OTHER) -> sf.Gate:
    choice = sf.LLMClassifier("gate/selector", labels=["code", "math"])
    return sf.Gate(when=sf.label(choice) == "code", then=then, otherwise=otherwise)


def panel_gate(then: Any, otherwise: Any) -> sf.Recipe:
    """A Gate that reads the agreement of three members."""

    return sf.Fanout(PANEL) >> sf.Gate(when=sf.agreement() >= 0.7, then=then, otherwise=otherwise)


def chained(outer: sf.Recipe, inner: sf.Recipe) -> BranchNode:
    """``outer`` with ``inner``, lowered, as its whole ``otherwise``."""

    first = lower(outer)
    assert isinstance(first, BranchNode)
    return BranchNode(
        condition=first.condition,
        then=first.then,
        otherwise=lower(inner),
        panel=first.panel,
        name=first.name,
        estimates=first.estimates,
    )


def cascade_last(router: sf.Router) -> BranchNode:
    """``tier >> tier >> router``: two lines, one Gate each, and the Router as the last tier."""

    tier = sf.Fanout(PANEL) >> sf.Vote()
    line = sf.escalate_if(sf.agreement() < 0.5)
    first = cast("BranchNode", lower(sf.Cascade(tier, line, tier, line, OTHER)))
    second = cast("BranchNode", first.otherwise)
    return chained(first, chained(second, router))


_FIRST = _models("first", tail=())
_BOTH = _models("first", "second", tail=())

# INVARIANT: the models are written by hand from the contract, never read from a compile: a panel,
# then the branches in order, then the classifier of the Gate. A Router's classifier is no model.
BRANCH: dict[str, Case] = {
    "input-then": Case(lambda: input_gate(llm_router()), (*_FIRST, OTHER)),
    "input-otherwise": Case(lambda: input_gate(OTHER, llm_router()), (OTHER, *_FIRST)),
    "input-both": Case(lambda: input_gate(llm_router(), llm_router("second")), _BOTH),
    "input-abstain": Case(lambda: input_gate(llm_router(), None), _FIRST),
    "input-fail": Case(lambda: input_gate(llm_router(), sf.fail()), _FIRST),
    "llm-then": Case(lambda: llm_gate(llm_router()), (*_FIRST, OTHER, "gate/selector")),
    "llm-otherwise": Case(lambda: llm_gate(OTHER, llm_router()), (OTHER, *_FIRST, "gate/selector")),
    "regex": Case(lambda: input_gate(regex_router()), (*_FIRST, OTHER)),
    "scoring": Case(lambda: input_gate(OTHER, scoring_router()), (OTHER, *_FIRST)),
    "default": Case(
        lambda: input_gate(llm_router(default="first/default")), (*_FIRST, "first/default", OTHER)
    ),
    "subset": Case(lambda: input_gate(subset_router()), (*_FIRST, "first/synthesis", OTHER)),
    "default-subset": Case(
        lambda: input_gate(OTHER, default_subset_router()),
        (OTHER, *_FIRST, "first/default", "first/synthesis"),
    ),
    "vote": Case(lambda: input_gate(vote_router()), (*_FIRST, OTHER)),
    "two-votes": Case(lambda: input_gate(vote_router(), vote_router("second")), _BOTH),
    "panel-then": Case(lambda: panel_gate(llm_router(), sf.Vote()), (*PANEL, *_FIRST)),
    "panel-otherwise": Case(lambda: panel_gate(sf.Vote(), llm_router()), (*PANEL, *_FIRST)),
    "panel-both": Case(lambda: panel_gate(llm_router(), llm_router("second")), (*PANEL, *_BOTH)),
    "panel-subset": Case(
        lambda: panel_gate(sf.Vote(), default_subset_router()),
        (*PANEL, *_FIRST, "first/default", "first/synthesis"),
    ),
    "panel-vote": Case(lambda: panel_gate(sf.Vote(), vote_router()), (*PANEL, *_FIRST)),
}

CHAINED: dict[str, Case] = {
    "inner-then": Case(
        lambda: chained(input_gate(OTHER), input_gate(llm_router(), "acme/last", label="math")),
        (OTHER, *_FIRST, "acme/last"),
    ),
    "inner-otherwise": Case(
        lambda: chained(input_gate(OTHER), input_gate("acme/last", llm_router(), label="math")),
        (OTHER, "acme/last", *_FIRST),
    ),
    "outer-and-inner": Case(
        lambda: chained(
            input_gate(llm_router()), input_gate(OTHER, vote_router("second"), label="math")
        ),
        (*_FIRST, OTHER, *_models("second", tail=())),
    ),
    "cascade-last": Case(lambda: cascade_last(llm_router()), (*PANEL, *_FIRST)),
}

VALID = BRANCH | CHAINED


def branch_url4(name: str) -> str:
    return compile_stage(VALID[name].build()).url4
