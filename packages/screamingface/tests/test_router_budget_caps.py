"""A whole ``max_tokens`` cap keeps its exact value from the author to the run (E4c, C15 rule 6d).

FEATURE: Router placement, the budget.
STORY: as a researcher, the token cap I write is the cap in the url4 that I submit, store and read.
INVARIANT: the readers rebuild the Candidate from its caps and compare the bytes, so a cap that is
one token off makes the Candidate's own url4 unreadable. A float holds every whole number only up
to 2**53.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from _router_branch_fixtures import input_gate
from _router_capability_fixtures import ROUTER_ID, Engine, Port, Reached, document, model, router
from _router_fixtures import DECODERS
from _router_member_fixtures import BYTES, compiled, llm_router, subset_router
from _router_member_fixtures import scoring_router as label_router
from _router_mutations import _named, _top
from _router_stage_fixtures import swapped
from test_router_capability_gate import _submitted
from test_router_evaluation_classifier import submission
from test_router_stage_refusals import _refused

import screamingface as sf

FLOAT_WHOLE = 2**53
# The first cap that no float holds, between two neighbors that a float does hold; then a round
# number that no float holds either.
CAPS = (FLOAT_WHOLE - 1, FLOAT_WHOLE, FLOAT_WHOLE + 1, FLOAT_WHOLE + 2, 10**23)
LOST = FLOAT_WHOLE + 1

_CAPS = pytest.mark.parametrize("cap", CAPS)
_BOTH = pytest.mark.parametrize("decoder", sorted(DECODERS))
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_FORMS = pytest.mark.parametrize("raw", [False, True], ids=["recipe", "raw-url4"])
_RECIPES: dict[str, Callable[[], Any]] = {
    "root": llm_router,
    "scoring": label_router,
    "subset": subset_router,
    "stage": lambda: label_router() >> sf.Model("acme/after"),
    "branch": lambda: input_gate(llm_router()),
    "model": model,
}


def _cap_of(url4: str) -> dict[str, str]:
    return {unit: str(value) for unit, value in _named(_top(url4), "_sf_budget").budgets}


@_BOTH
@_CAPS
@pytest.mark.parametrize("name", _RECIPES)
def test_both_readers_take_the_exact_cap_the_compiler_writes(
    name: str, cap: int, decoder: str
) -> None:
    url4 = compiled(sf.WithBudget(_RECIPES[name](), max_tokens=cap))

    assert _cap_of(url4) == {"tokens": str(cap)}
    assert DECODERS[decoder](url4)


@_BOTH
def test_the_usd_cap_beside_an_exact_tokens_cap_is_read_too(decoder: str) -> None:
    url4 = compiled(sf.WithBudget(llm_router(), budget_usd=0.1, max_tokens=LOST))

    assert _cap_of(url4) == {"usd": "0.1", "tokens": str(LOST)}
    assert DECODERS[decoder](url4)


@_TWINS
@_FORMS
@_CAPS
def test_an_evaluation_registers_the_exact_cap(
    cap: int, raw: bool, asynchronous: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    registered: list[str] = []

    def register_run(self: Port, evaluation: object, candidates: Any, **options: Any) -> str:
        self.log.append("register")
        registered.extend(candidate.url4 for candidate in candidates)
        raise Reached

    monkeypatch.setattr(Port, "register_run", register_run)
    engine = Engine(document(ROUTER_ID, "router-placement-v1"))
    value = submission(sf.WithBudget(router(), max_tokens=cap), raw=raw)

    (reached,) = _submitted(engine, [value], asynchronous=asynchronous)

    assert isinstance(reached, Reached), reached
    (url4,) = registered
    assert url4.count("_sf_budget:") == url4.count(f"_sf_budget:0.0:tokens={cap}:") == 1


@_CAPS
def test_the_code_of_a_budgeted_model_keeps_the_exact_cap(cap: int) -> None:
    url4 = compiled(sf.WithBudget(model(), max_tokens=cap))

    assert f"max_tokens={cap}" in sf.Url4(url4).to_python()


@_BOTH
@pytest.mark.parametrize("spelling", [f"{LOST}.0", "1e3", "10.0", "1.5", "010", "1_0"])
@pytest.mark.parametrize("name", ["root", "model"])
def test_a_cap_spelled_another_way_is_still_refused(name: str, spelling: str, decoder: str) -> None:
    url4 = compiled(sf.WithBudget(_RECIPES[name](), max_tokens=10))

    edited = swapped(url4, "_sf_budget:0.0:tokens=10:", f"_sf_budget:0.0:tokens={spelling}:")

    assert _refused(decoder, edited) == BYTES
