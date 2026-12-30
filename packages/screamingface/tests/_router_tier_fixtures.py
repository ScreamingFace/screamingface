"""Recipes with a sf.Router as a tier of a sf.Cascade (C15 "A Router tier", C18).

FEATURE: Router placement, the Cascade tier. A Router before a ``sf.escalate_if(sf.unanswered())``
line is the one optional member of its tier; a Router after the last line is a whole branch.
``TIERS`` holds the Candidates with a Router of the first kind, ``LAST`` the ones whose only Router
is the last tier.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import NamedTuple

from _router_member_fixtures import llm_router, regex_router, scoring_router
from _router_stage_fixtures import _models, compile_stage, default_subset_router, vote_router

import screamingface as sf

LINE = sf.escalate_if(sf.unanswered())
LOW = sf.escalate_if(sf.agreement() < 0.5)
OTHER = "acme/other"
SECOND = "acme/second"
PANEL = ("panel/a", "panel/b", "panel/c")


class Case(NamedTuple):
    build: Callable[[], sf.Recipe]
    models: tuple[str, ...]


def panel_tier() -> sf.Recipe:
    return sf.Fanout(PANEL) >> sf.Vote()


_FIRST = _models("first", tail=())
_BOTH = _models("first", "second", tail=())

# INVARIANT: the models are written by hand from the contract, never read from a compile: the
# members of each tier, then the tier after it. A Router's classifier is no model.
TIERS: dict[str, Case] = {
    "first": Case(lambda: sf.Cascade(llm_router(), LINE, OTHER), (*_FIRST, OTHER)),
    "regex": Case(lambda: sf.Cascade(regex_router(), LINE, OTHER), (*_FIRST, OTHER)),
    "scoring": Case(lambda: sf.Cascade(scoring_router(), LINE, OTHER), (*_FIRST, OTHER)),
    "default": Case(
        lambda: sf.Cascade(llm_router(default="first/default"), LINE, OTHER),
        (*_FIRST, "first/default", OTHER),
    ),
    "abstain": Case(lambda: sf.Cascade(llm_router(), LINE, sf.abstain()), _FIRST),
    "fail": Case(lambda: sf.Cascade(llm_router(), LINE, sf.fail()), _FIRST),
    "middle": Case(
        lambda: sf.Cascade(OTHER, LINE, llm_router(), LINE, SECOND), (OTHER, *_FIRST, SECOND)
    ),
    "two-tiers": Case(
        lambda: sf.Cascade(llm_router(), LINE, llm_router("second"), LINE, OTHER), (*_BOTH, OTHER)
    ),
    "tier-then-last": Case(lambda: sf.Cascade(llm_router(), LINE, llm_router("second")), _BOTH),
    "tier-then-last-vote": Case(
        lambda: sf.Cascade(llm_router(), LINE, vote_router("second")), _BOTH
    ),
    "after-a-panel": Case(
        lambda: sf.Cascade(panel_tier(), LOW, llm_router(), LINE, OTHER), (*PANEL, *_FIRST, OTHER)
    ),
    "before-a-panel": Case(
        lambda: sf.Cascade(llm_router(), LINE, panel_tier(), LOW, OTHER), (*_FIRST, *PANEL, OTHER)
    ),
}

LAST: dict[str, Case] = {
    "last": Case(lambda: sf.Cascade(OTHER, LINE, llm_router()), (OTHER, *_FIRST)),
    "third": Case(
        lambda: sf.Cascade(OTHER, LINE, SECOND, LINE, llm_router()), (OTHER, SECOND, *_FIRST)
    ),
    "last-after-a-panel": Case(
        lambda: sf.Cascade(panel_tier(), LOW, llm_router()), (*PANEL, *_FIRST)
    ),
    "last-subset": Case(
        lambda: sf.Cascade(OTHER, LINE, default_subset_router()),
        (OTHER, *_FIRST, "first/default", "first/synthesis"),
    ),
    "last-vote": Case(lambda: sf.Cascade(OTHER, LINE, vote_router()), (OTHER, *_FIRST)),
}

VALID = TIERS | LAST


def tier_url4(name: str) -> str:
    return compile_stage(VALID[name].build()).url4
