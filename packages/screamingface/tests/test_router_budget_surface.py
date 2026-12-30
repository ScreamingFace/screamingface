"""``sf.WithBudget`` over every root Recipe that holds a sf.Router (C15 rule 6d, C18 Budget).

FEATURE: Router placement, the budget. STORY: as an author, I cap the cost of any recipe with a
sf.Router that I can already run, and the url4 I share reads back as the same Candidate.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
import test_router_tier_surface as tier_surface
from _router_branch_fixtures import BRANCH, input_gate
from _router_fixtures import DECODERS, replayed
from _router_last_fixtures import LAST
from _router_member_fixtures import (
    ORDERS,
    fusion,
    llm_router,
    regex_router,
    router_first,
    scoring_router,
    subset_router,
)
from _router_stage_fixtures import VALID as STAGE
from _router_stage_fixtures import compile_stage, default_subset_router, vote_router
from _router_tier_fixtures import LINE, OTHER
from _router_tier_fixtures import VALID as TIER
from _router_writer_fixtures import WRITES
from url4 import Expression, Source, build

import screamingface as sf
from screamingface._surface.lowering import lower

ROOTS: dict[str, Callable[[], sf.Recipe]] = {
    "llm": llm_router,
    "regex": regex_router,
    "scoring": scoring_router,
    "default": lambda: llm_router(default="first/default"),
    "subset": subset_router,
    "default-subset": default_subset_router,
    "vote": vote_router,
}
# Every Recipe the placement leaves accept as a root, by its place and its name there.
ACCEPTED: dict[str, Callable[[], sf.Recipe]] = {
    **{f"root-{name}": build_it for name, build_it in ROOTS.items()},
    **{f"member-{name}": build_it for name, build_it in ORDERS.items()},
    **{f"branch-{name}": case.build for name, case in BRANCH.items()},
    **{f"stage-{name}": case.build for name, case in STAGE.items()},
    **{f"last-{name}": case.build for name, case in LAST.items()},
    **{f"tier-{name}": case.build for name, case in TIER.items()},
    **{f"writer-{name}": case.build for name, case in WRITES.items()},
}
_ACCEPTED = pytest.mark.parametrize("name", sorted(ACCEPTED))
_NESTED = "sf.WithBudget wraps the whole candidate: use it once, at the root"
_UNSUPPORTED = "cannot hold a sf.Router: this placement is not supported in this version"


def _budgets(url4: str) -> list[tuple[tuple[str, object], ...]]:
    root = build(url4)
    assert isinstance(root, Expression)
    return [
        tuple(source.budgets)
        for source in root.sources
        if isinstance(source, Source) and source.name == "_sf_budget"
    ]


# --- what the budget accepts ---------------------------------------------------------------------


@_ACCEPTED
def test_the_budget_keeps_the_recipe_and_its_caps(name: str) -> None:
    recipe = ACCEPTED[name]()

    budget = sf.WithBudget(recipe, budget_usd=0.5, max_tokens=900)

    assert (budget.recipe, budget.budget_usd, budget.max_tokens) == (recipe, 0.5, 900)
    assert (budget.name, budget.optional) == (recipe.name, False)
    lowered = lower(budget)
    assert isinstance(lowered, sf.WithBudget)
    assert (lowered.budget_usd, lowered.max_tokens) == (0.5, 900)
    # WHY the text: a lowered Gate is equal to itself alone.
    assert repr(lowered.recipe) == repr(lower(recipe))


@_ACCEPTED
def test_the_budget_changes_neither_the_models_nor_the_shape(name: str) -> None:
    plain = compile_stage(ACCEPTED[name]())

    value = compile_stage(sf.WithBudget(ACCEPTED[name](), max_tokens=10))

    assert (value.kind, value.models, value.members) == (plain.kind, plain.models, plain.members)
    assert value.operations == plain.operations
    assert _budgets(plain.url4) == []
    assert [[unit for unit, _ in caps] for caps in _budgets(value.url4)] == [["tokens"]]


@pytest.mark.parametrize("decoder", sorted(DECODERS))
@_ACCEPTED
def test_both_decoders_read_the_url4_that_the_compiler_writes(name: str, decoder: str) -> None:
    url4 = compile_stage(sf.WithBudget(ACCEPTED[name](), budget_usd=0.5, max_tokens=900)).url4

    assert DECODERS[decoder](url4)


@_ACCEPTED
def test_a_replay_reads_the_same_candidate(name: str) -> None:
    value = compile_stage(sf.WithBudget(ACCEPTED[name](), max_tokens=10))

    back = replayed(value.url4).candidate

    assert (back.kind, back.models, back.members) == (value.kind, value.models, value.members)
    assert {item.id: item for item in back.operations} == {
        item.id: item for item in value.operations
    }


def test_a_prepared_root_router_takes_a_budget() -> None:
    prepared = tier_surface._prepared()

    assert sf.WithBudget(prepared, max_tokens=10).recipe == prepared


def test_an_estimate_on_a_router_branch_reaches_the_gate() -> None:
    gate = input_gate(sf.Estimate(llm_router(), usd=0.01, tokens=100), OTHER)
    budget = sf.WithBudget(gate, budget_usd=0.5, max_tokens=900)
    url4 = compile_stage(budget).url4

    assert '"estimate":{"otherwise":null,"then":{"tokens":100,"usd":0.01}}' in url4
    assert replayed(url4)


def test_an_estimate_in_a_unit_with_no_cap_is_refused() -> None:
    gate = input_gate(sf.Estimate(llm_router(), usd=0.01), OTHER)

    with pytest.raises(ValueError, match="sf.Estimate names usd"):
        compile_stage(sf.WithBudget(gate, max_tokens=10))


# --- what stays refused --------------------------------------------------------------------------


@pytest.mark.parametrize("inner", ["root-llm", "member-router-model", "tier-first"])
def test_a_budget_inside_a_budget_is_refused(inner: str) -> None:
    budget = sf.WithBudget(ACCEPTED[inner](), max_tokens=10)

    with pytest.raises(ValueError) as caught:
        sf.WithBudget(budget, max_tokens=10)

    assert str(caught.value) == _NESTED


# A sf.Cascade reads the Router of its tier before the budget around it, so its message is another.
_NO_TIER = f"sf.Cascade tier {_UNSUPPORTED}"
BELOW: dict[str, tuple[Callable[[sf.Recipe], object], type[Exception], str]] = {
    "member": (lambda value: sf.Fanout([value, OTHER]), ValueError, _NESTED),
    "stage": (lambda value: sf.Model(OTHER) >> value, ValueError, _NESTED),
    "writer": (
        lambda value: sf.Fanout(["a/b", "a/c"]) >> sf.Synthesize(value),
        ValueError,
        _NESTED,
    ),
    "branch": (input_gate, ValueError, _NESTED),
    "tier": (lambda value: sf.Cascade(value, LINE, OTHER), TypeError, _NO_TIER),
    "last-tier": (lambda value: sf.Cascade(OTHER, LINE, value), TypeError, _NO_TIER),
}


@pytest.mark.parametrize("place", sorted(BELOW))
def test_a_budgeted_router_is_still_the_whole_recipe(place: str) -> None:
    build_it, error, message = BELOW[place]
    budget = sf.WithBudget(llm_router(), max_tokens=10)

    with pytest.raises(error) as caught:
        build_it(budget)

    assert str(caught.value) == message


def test_the_budget_opens_no_new_placement() -> None:
    with pytest.raises(TypeError) as caught:
        sf.WithBudget(fusion([router_first(), OTHER]), max_tokens=10)

    assert str(caught.value) == f"sf.Fanout member {_UNSUPPORTED}"


@pytest.mark.parametrize("name", ["root-llm", "member-router-model", "branch-input-then"])
def test_the_code_of_a_budgeted_router_is_still_not_written(name: str) -> None:
    url4 = compile_stage(sf.WithBudget(ACCEPTED[name](), max_tokens=10)).url4

    with pytest.raises(ValueError, match="cannot"):
        sf.Url4(url4).to_python()
