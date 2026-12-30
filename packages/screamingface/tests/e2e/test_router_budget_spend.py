"""``sf.WithBudget`` around a Router: what one budget decision counts, and what it stops.

FEATURE: Router placement, the budget. STORY: as an author with a cap for each Case, I want a
Router that is too expensive never to start, and the money a Router did spend to count before the
next optional step.

Real here: the public Client, the recipe compiler and the local Engine App. Simulated: the network
and the Gateway, whose prices are synthetic. A live scoring classification states no price today,
so its cost is unknown: it adds nothing to the spend, and the decision and the log say so.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

import pytest
from _multi_router_engine import Stack, running_stack
from _multi_router_gateway import CHAT, CLASSIFY
from _router_budget_e2e import (
    BLENDER,
    CLEAR,
    CODE,
    FALLBACK,
    LATER,
    MATH,
    PRICES,
    SCORER,
    SELECTOR,
    TIED,
    PricedGateway,
    assert_budget,
    blending_router,
    classifier_cost,
    label_router,
    router_of,
    routers_of,
    scoring_router,
    then_later,
    total,
)

import screamingface as sf

pytestmark = pytest.mark.e2e

BUDGET_LOG = "screamingface_engine.world.branch"
UNKNOWN_COST = "ancestor call(s) had no known cost and count as 0"
#: A cap that no spend here reaches.
AMPLE = 8.0

Record = Callable[[str, object], None]


@pytest.fixture
def gateway() -> PricedGateway:
    return PricedGateway(scores={SCORER: dict(CLEAR)})


def _evaluate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record: Record,
    gateway: PricedGateway,
    recipe: sf.Recipe,
) -> sf.CaseResult:
    with running_stack(monkeypatch, tmp_path, record, gateway) as stack:
        return _case(stack, recipe)


def _case(stack: Stack, recipe: sf.Recipe) -> sf.CaseResult:
    case = stack.evaluate(recipe)
    assert case.failures == ()
    return case


def _unknown_cost_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        text
        for name, level, text in caplog.record_tuples
        if name == BUDGET_LOG and level == logging.WARNING and UNKNOWN_COST in text
    ]


# --- before the Router starts ---------------------------------------------------------------------


@pytest.mark.parametrize("router", [scoring_router, label_router], ids=["scoring", "label"])
@pytest.mark.parametrize(
    ("estimate", "refused"), [(0.5, False), (0.5625, True)], ids=["fits", "too-high"]
)
def test_an_estimate_above_the_cap_stops_the_router_before_any_call(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Record,
    gateway: PricedGateway,
    router: Callable[[], sf.Router],
    estimate: float,
    refused: bool,
) -> None:
    gate = sf.Gate(
        when=sf.label(sf.RegexClassifier([("planet", "planet")])) == "planet",
        then=sf.Estimate(router(), usd=estimate),
    )
    recipe = sf.WithBudget(gate, budget_usd=0.5)

    case = _evaluate(monkeypatch, tmp_path, record_property, gateway, recipe)

    # Nothing ran before this decision, so the author's estimate alone decides. An estimate equal
    # to the cap still fits.
    assert_budget(case, cap=0.5, spent=0.0, unpriced=0, refused=refused, estimate=estimate)
    if refused:
        assert gateway.started == []
        assert routers_of(case) == []
        assert case.output == ""
    else:
        assert gateway.sent(CHAT)[-1] == CODE
        assert router_of(case)["outcome"] == "selected"


# --- after the Router has spent -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("router", "scores", "labels", "outcome", "asked"),
    [
        (scoring_router, CLEAR, "", "selected", [CODE]),
        (scoring_router, TIED, "", "default", [FALLBACK]),
        (label_router, CLEAR, "math", "selected", [SELECTOR, MATH]),
        (label_router, CLEAR, "poetry", "default", [SELECTOR, FALLBACK]),
        (blending_router, CLEAR, "code, math", "selected", [SELECTOR, CODE, MATH, BLENDER]),
    ],
    ids=["scoring-selected", "scoring-default", "label-selected", "label-default", "synthesis"],
)
@pytest.mark.parametrize("refused", [True, False], ids=["cap-spent", "cap-above"])
def test_the_next_step_counts_each_call_the_router_made(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Record,
    gateway: PricedGateway,
    router: Callable[[], sf.Router],
    scores: dict[str, float],
    labels: str,
    outcome: str,
    asked: list[str],
    refused: bool,
) -> None:
    gateway.scores[SCORER] = dict(scores)
    gateway.labels = labels
    spent = total(*asked)
    # The step has no estimate, so it is refused when the spend has reached the cap.
    cap = spent if refused else spent + 0.03125

    case = _evaluate(monkeypatch, tmp_path, record_property, gateway, then_later(router(), cap))

    classified = gateway.sent(CLASSIFY)
    assert classified == ([] if SELECTOR in asked else [SCORER])
    assert_budget(case, cap=cap, spent=spent, unpriced=len(classified), refused=refused)
    assert router_of(case)["outcome"] == outcome
    assert sorted(gateway.sent(CHAT)) == sorted([*asked, *([] if refused else [LATER])])


def test_a_chat_call_without_a_price_is_unknown_and_not_free(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Record,
    gateway: PricedGateway,
) -> None:
    gateway.labels = "code, math"
    del gateway.chat_prices[MATH]
    cap = total(SELECTOR, CODE, MATH, BLENDER)

    case = _evaluate(
        monkeypatch, tmp_path, record_property, gateway, then_later(blending_router(), cap)
    )

    # The same calls as in the synthesis check above, which this cap refused. One price less, so
    # the known spend stays under the cap, and the decision counts the call it cannot price.
    assert_budget(case, cap=cap, spent=total(SELECTOR, CODE, BLENDER), unpriced=1, refused=False)
    assert LATER in gateway.sent(CHAT)


# --- what the classifier itself costs -------------------------------------------------------------


def test_a_live_scoring_classification_has_no_known_cost(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Record,
    caplog: pytest.LogCaptureFixture,
    gateway: PricedGateway,
) -> None:
    with caplog.at_level(logging.WARNING, logger=BUDGET_LOG):
        case = _evaluate(
            monkeypatch, tmp_path, record_property, gateway, then_later(scoring_router(), AMPLE)
        )

    assert gateway.sent(CLASSIFY) == [SCORER]
    assert classifier_cost(case) is None
    assert_budget(case, cap=AMPLE, spent=PRICES[CODE], unpriced=1, refused=False)
    [warning] = _unknown_cost_warnings(caplog)
    assert f"unit=usd: 1 {UNKNOWN_COST}" in warning
    # An unknown cost is not a known cost of zero.
    with pytest.raises(AssertionError):
        assert_budget(case, cap=AMPLE, spent=PRICES[CODE], unpriced=0, refused=False)


def test_a_label_classifier_is_a_priced_model_call(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record_property: Record,
    caplog: pytest.LogCaptureFixture,
    gateway: PricedGateway,
) -> None:
    with caplog.at_level(logging.WARNING, logger=BUDGET_LOG):
        case = _evaluate(
            monkeypatch, tmp_path, record_property, gateway, then_later(label_router(), AMPLE)
        )

    assert gateway.sent(CLASSIFY) == []
    assert classifier_cost(case) == PRICES[SELECTOR]
    assert_budget(case, cap=AMPLE, spent=total(SELECTOR, CODE), unpriced=0, refused=False)
    assert _unknown_cost_warnings(caplog) == []
    # The answer of the scoring check above is wrong here: this classifier is in the spend.
    with pytest.raises(AssertionError):
        assert_budget(case, cap=AMPLE, spent=PRICES[CODE], unpriced=1, refused=False)
