"""The calls whose charge a budget decision counts, with a sf.Router before it (C18 Budget).

FEATURE: Router placement, the budget. STORY: as an author, the cost of the classifier counts
against my cap, so a later optional step does not start on money that is already spent.
INVARIANT: each expected fingerprint is written by hand from the contract. The Engine matches a
recorded call by its exact path and params, so one other byte counts nothing.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from _router_branch_fixtures import input_gate
from _router_member_fixtures import llm_router, regex_router, scoring_router
from _router_stage_fixtures import compile_stage, gate_specs
from _router_tier_fixtures import LINE, OTHER
from url4 import RelExpr, build, walk

import screamingface as sf

CLASSIFY = "/ensemble/router/v1/classify"
AFTER = "acme/after"


def _call(path: str, binding: str) -> list[object]:
    return [path, [["binding", binding]]]


def _ancestors(recipe: sf.Recipe) -> list[Any]:
    """The ancestors of each decision, in the order the url4 shows the decisions."""

    url4 = compile_stage(sf.WithBudget(recipe, budget_usd=0.5)).url4
    return [json.loads(spec)["ancestors"] for spec in gate_specs(url4)]


def _first(*, start: int = 1) -> list[list[object]]:
    return [
        _call("/first/code", f"model_{start}"),
        _call("/first/math", f"model_{start + 1}"),
    ]


def test_the_decision_after_a_scoring_router_counts_its_classify_call() -> None:
    (found,) = _ancestors(scoring_router() >> sf.Model(AFTER))

    assert sorted(found) == sorted([_call(CLASSIFY, "router_1"), *_first()])


def test_the_decision_after_a_scoring_tier_counts_its_classify_call() -> None:
    (found,) = _ancestors(sf.Cascade(scoring_router(), LINE, OTHER))

    assert sorted(found) == sorted([_call(CLASSIFY, "router_1"), *_first()])


def test_each_later_decision_counts_every_router_before_it() -> None:
    chain = sf.Pipeline([scoring_router(), scoring_router("second"), AFTER])

    outer, inner = _ancestors(chain)

    assert sorted(outer) == sorted([_call(CLASSIFY, "router_1"), *_first()])
    second = [_call(CLASSIFY, "router_2"), _call("/second/code", "model_3")]
    second.append(_call("/second/math", "model_4"))
    # The decision inside the first then body follows both Routers.
    assert sorted(inner) == sorted([*outer, *second])


def test_the_decision_after_a_second_tier_counts_both_routers() -> None:
    chain = sf.Cascade(scoring_router(), LINE, scoring_router("second"), LINE, OTHER)

    found = _ancestors(chain)

    counted = [
        [params[0][1] for path, params in ancestors if path == CLASSIFY] for ancestors in found
    ]
    assert sorted(counted) == [["router_1"], ["router_1", "router_2"]]


def test_a_router_in_a_branch_is_no_ancestor_of_its_own_gate() -> None:
    assert _ancestors(input_gate(scoring_router(), OTHER)) == [[]]


@pytest.mark.parametrize("build_router", [llm_router, regex_router])
def test_a_router_with_no_scoring_classifier_adds_no_classify_call(build_router: Any) -> None:
    (found,) = _ancestors(build_router() >> sf.Model(AFTER))

    assert CLASSIFY not in [path for path, _ in found]


def test_a_selector_call_is_counted_once_as_the_model_call_it_is() -> None:
    (found,) = _ancestors(llm_router() >> sf.Model(AFTER))

    selector = ["/first/selector", [["binding", "selector_1"], ["max_tokens", "16"]]]
    assert sorted(found) == sorted([selector, *_first()])


def test_without_a_budget_no_decision_counts_a_call() -> None:
    url4 = compile_stage(scoring_router() >> sf.Model(AFTER)).url4

    assert [json.loads(spec)["ancestors"] for spec in gate_specs(url4)] == [[]]


def test_the_classify_call_itself_keeps_its_bytes() -> None:
    # INVARIANT: the fingerprint names the Router, but the call in the url4 has no param of its own.
    recipe = scoring_router() >> sf.Model(AFTER)

    for url4 in (
        compile_stage(recipe).url4,
        compile_stage(sf.WithBudget(recipe, budget_usd=0.5)).url4,
    ):
        calls = [
            node
            for node in walk(build(url4))
            if isinstance(node, RelExpr) and node.path == CLASSIFY
        ]
        assert [call.params for call in calls] == [()]
