"""Priced fake Gateways, recipes and readers for the Router budget checks (not a test module).

Every price here is synthetic and written by the test. Each role has its own price, and each price
is a power of two, so a sum is exact and shows which calls it holds.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx
from _multi_router_gateway import MODELS, WRITER, FakeGateway
from _router_sibling_capture_replay import CopyGateway

import screamingface as sf
from screamingface._evaluation.gate_decision import GateDecision

SCORER = "test/topic-classifier"
CODE, MATH, FALLBACK, BLENDER, SELECTOR = MODELS[:5]
#: The step after the Router. Its answer is the one the Benchmark expects.
LATER = WRITER

PRICES: dict[str, float] = {
    SELECTOR: 0.03125,
    MATH: 0.0625,
    BLENDER: 0.125,
    CODE: 0.25,
    FALLBACK: 0.5,
    LATER: 1.0,
}
#: One score is the highest, so the Router selects ``code``.
CLEAR = {"code": 0.75, "math": 0.25}
#: No score is the highest, so the Router selects nothing and asks its default.
TIED = {"code": 0.5, "math": 0.5}


def total(*models: str) -> float:
    return sum(PRICES[model] for model in models)


def live_metadata(price: float) -> dict[str, Any]:
    """The metadata of a live answer whose one successful attempt states a synthetic price."""

    cost = {"status": "reported", "unit": "openrouter_credits", "amount": str(price)}
    return {
        "usage_accounting": {
            "capture_status": "complete",
            "cache": {"status": "miss", "reference": None},
            "observed_attempts": 1,
            "rendered_attempts": 1,
            "omitted_attempts": 0,
            "attempts": [{"outcome": "succeeded", "direct_cost": cost}],
        },
        "request_economics": {"observed_new_attempts": 1, "direct_cost_status": "complete"},
    }


@dataclass
class PricedGateway(FakeGateway):
    """``FakeGateway`` with priced chat answers and one model that answers with labels."""

    #: Chat model -> its price. A model left out states no price, which is not a price of zero.
    chat_prices: dict[str, float] = field(default_factory=lambda: dict(PRICES))
    #: What the ``SELECTOR`` model replies.
    labels: str = "code"

    async def _chat(self, model: str) -> httpx.Response:
        answer = await super()._chat(model)
        document = answer.json()
        if model == SELECTOR:
            document["choices"][0]["message"]["content"] = self.labels
        if model in self.chat_prices:
            document["_aigw"] = live_metadata(self.chat_prices[model])
        return httpx.Response(answer.status_code, json=document)

    def _metadata(self, path: str, model: str) -> httpx.Response:
        answer = super()._metadata(path, model)
        document = answer.json()
        if path == "/v1/model-parameters" and model == SELECTOR:
            document["parameters"] = {"max_tokens": _MAX_TOKENS}
        if path == "/v1/models":
            for row in document["data"]:
                if row["id"] == SELECTOR:
                    row["supported_parameters"] = ["max_tokens"]
        return httpx.Response(answer.status_code, json=document)


@dataclass
class PricedCopyGateway(PricedGateway, CopyGateway):
    """``PricedGateway`` that also keeps frozen copies, with the prices it answered."""


#: WHY: an ``sf.LLMClassifier`` limits its reply, and the Client refuses a parameter that the
#: Gateway does not list for the model.
_MAX_TOKENS: dict[str, object] = {
    "request_path": "max_tokens",
    "schema": {"type": "integer", "minimum": 1},
    "provider": {
        "support": "supported",
        "source": "test",
        "stale": False,
        "deprecated": None,
    },
    "gateway": {
        "status": "enabled",
        "projection": "direct",
        "reason": None,
        "cache_behavior": "keyed",
        "applicable_auth_modes": ["api_key"],
    },
}


def scoring_router() -> sf.Router:
    """One candidate by the highest score; the classifier is no chat model."""

    return sf.Router(
        classifier=sf.ScoringClassifier(SCORER),
        policy=sf.RoutingPolicy(match="best"),
        select="one",
        candidates={"code": {"model": CODE}, "math": {"model": MATH}},
        default=FALLBACK,
    )


def label_router() -> sf.Router:
    """One candidate by the label that a priced chat model replies."""

    return sf.Router(
        classifier=sf.LLMClassifier(SELECTOR, labels=["code", "math"]),
        policy=sf.RoutingPolicy(match="exact"),
        select="one",
        candidates={"code": {"model": CODE}, "math": {"model": MATH}},
        default=FALLBACK,
    )


def blending_router() -> sf.Router:
    """Every labelled candidate, then a synthesizer over their answers."""

    return sf.Router(
        classifier=sf.LLMClassifier(SELECTOR, labels=["code", "math"], multi=True),
        policy=sf.RoutingPolicy(match="exact"),
        select="all",
        candidates={"code": {"model": CODE}, "math": {"model": MATH}},
        synthesizer=BLENDER,
        quorum="all",
        default=FALLBACK,
    )


def then_later(router: sf.Router, cap: float) -> sf.WithBudget:
    """``router``, then a step that the budget may refuse after the Router has spent."""

    return sf.WithBudget(router >> sf.Model(LATER), budget_usd=cap)


def decision_of(case: sf.CaseResult) -> GateDecision:
    """The one budget decision of ``case``."""

    assert case.operations is not None
    [decision] = [item.decision for item in case.operations if item.decision is not None]
    return decision


def routers_of(case: sf.CaseResult) -> list[Mapping[str, Any]]:
    assert case.operations is not None
    return [item.router for item in case.operations if item.router is not None]


def router_of(case: sf.CaseResult) -> Mapping[str, Any]:
    [router] = routers_of(case)
    return router


def classifier_cost(case: sf.CaseResult) -> float | None:
    """What the Router's own record says its classifier call cost; None is unknown, not zero."""

    cost = router_of(case)["classifier_call"]["cost"]
    return None if cost is None else float(cost)


def assert_budget(
    case: sf.CaseResult,
    *,
    cap: float,
    spent: float,
    unpriced: int,
    refused: bool,
    estimate: float | None = None,
) -> None:
    """The decision saw exactly this spend, and the branch it wanted ran only if not refused."""

    decision = decision_of(case)
    assert decision.budget is not None
    assert [view.to_dict() for view in decision.budget] == [
        {
            "unit": "usd",
            "cap": cap,
            "spent": spent,
            "unpriced": unpriced,
            "estimate": estimate,
            "refused": refused,
        }
    ]
    assert decision.wanted == "then"
    assert decision.branch == (None if refused else "then")
    refusals = [item.branch for item in decision.not_run if item.reason == "budget_refused"]
    assert refusals == (["then"] if refused else [])
    assert decision.result is not None
    ended = (decision.result.status, decision.result.reason)
    assert ended == (("abstain", "budget_refused") if refused else ("answered", None))
    assert case.abstained is refused
