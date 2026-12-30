"""The inline SDK entry sends a standalone Model subset through the shared Router compiler."""

import asyncio
import json
from collections.abc import Callable
from typing import Any, Literal

import httpx
import pytest
from _inline_router_fixtures import LIMIT, MINT, QUESTION, ROOT, Root, ask, sent_q
from _router_capability_fixtures import CAPABILITIES, ROUTER_ID, document
from _router_envelopes import (
    CODE,
    EXACT_ALL,
    MATH,
    branch,
    call,
    decision,
    envelope,
    subset,
    synthesis,
)
from _router_fixtures import BYOM, NAME, _three
from _router_mutations import ADMIT, BLOCK, RECIPE, with_envelope
from test_router_subset_metadata import POSITIVES, SYNTHESIZER, _ga, _selector
from url4 import Expression, RelExpr, Source, Text, build
from url4.dag import run as url4_run
from url4.peer.server import Url4Node

import screamingface as sf
from screamingface._evaluation.inline_router_checks import ANSWER_ROUTE
from screamingface._evaluation.policy import DEFAULT_SYNTHESIS_PROMPT
from screamingface._evaluation.router_definitions import definition_revision
from screamingface.errors import EngineCapabilityError, PlanningError


def _profile(quorum: int | Literal["all"]) -> sf.Router:
    return sf.Router(
        classifier=sf.LLMClassifier("acme/selector", labels=["code", "math"], multi=True),
        policy=sf.RoutingPolicy(match="exact"),
        select="all",
        candidates={"code": {"model": CODE}, "math": {"model": MATH}},
        synthesizer=sf.Model("acme/synthesizer"),
        quorum=quorum,
        name="subset",
    )


@pytest.mark.parametrize(("quorum", "floor"), [("all", 2), (1, 1), (2, 2)])
def test_route_answer_runs_a_model_subset_once(quorum: int | Literal["all"], floor: int) -> None:
    decision = subset(synthesis("model", "answered", billed=False), "answered")
    decision["quorum"] = {"floor": floor, "selected": 2, "answered": 2}
    engine = Root(
        (),
        httpx.Response(200, text=envelope(decision, "Combined answer")),
        capabilities=(document(ROUTER_ID, "router-placement-v1"),),
    )

    answer = ask(engine, _profile(quorum), QUESTION)

    assert isinstance(answer, sf.RouterAnswer)
    assert (answer.answer, answer.run_id) == ("Combined answer", None)
    assert answer.selected == (("math", MATH), ("code", CODE))
    assert answer.selected_model is None
    assert answer.quorum == sf.RouterQuorum(floor=floor, selected=2, answered=2)
    assert engine.log == [CAPABILITIES, MINT, ROOT]
    (request,) = engine.root_requests
    expression = request.url.params["q"]
    assert "/ensemble/router/v1/floor" in expression
    assert "outputs" in expression and "$$router_1_floor" in expression
    assert "router_floor=router_1" in expression


def test_the_engine_capability_is_checked_before_executing_a_subset() -> None:
    engine = Root(capabilities=(document(),))

    refused = ask(engine, _profile("all"), QUESTION)

    assert isinstance(refused, EngineCapabilityError)
    missing = ["router-placement-v1", ROUTER_ID]
    assert refused.details == {"path": "/v1/capabilities", "missing": missing}
    assert engine.log == [CAPABILITIES]


def test_the_encoded_get_limit_also_applies_to_a_subset() -> None:
    engine = Root()

    refused = ask(engine, _profile("all"), "x" * LIMIT)

    assert isinstance(refused, PlanningError)
    assert (refused.code, refused.permanent) == ("uri_too_long", True)
    assert isinstance(refused.details, dict)
    assert refused.details["limit_bytes"] == LIMIT
    assert engine.log == []


# FEATURE: the inline Router entry runs the approved GA Model subset (C13, C4, Unit 6). The
# reference cases are the plan-named fixture's `standalone_model_subset` rows (quorum "all", 1
# and 2); each pins the root Candidate this SDK writes for the approved Engine golden.
# INVARIANT: the sent block is that pinned Candidate's Router block, byte for byte, with ADMIT
# reading the entry's bound `$input`. It is derived here from the pinned bytes, never from the
# compiler under test.
GA_CODE, GA_MATH = f"{BYOM}/code", f"{BYOM}/math"
GA_ANSWER = "Combined answer"
# WHY these floors: two of the three candidates answer; "all" needs both, a number is its floor.
FLOORS: dict[int | str, int] = {"all": 2, 1: 1, 2: 2}
CUSTOM_PROMPT = "Merge the panel answers into one reply that keeps every constraint of the request."
_ADMIT_READS_CASE = "q=({input: '$input'})"
_ADMIT_READS_ENTRY = "q=($input)"
_SYNTHESIS_END = "!'{prompt}')!'$synthesis_1'"


def _inline_block(candidate: str) -> str:
    """The pinned root Candidate's ``router_1_block`` value, as the inline entry sends it."""

    head, tail = f"({BLOCK}:0.0:", f", {RECIPE}:0.0:'"
    assert candidate.startswith(head) and candidate.endswith(f")!'${BLOCK}'")
    inner = candidate[len(head) : candidate.rindex(tail)]
    assert inner.count(_ADMIT_READS_CASE) == 1
    return inner.replace(_ADMIT_READS_CASE, _ADMIT_READS_ENTRY, 1)


async def _received(expression: str) -> tuple[str, str]:
    """What the Engine's answer route receives once the root has evaluated ``expression``."""

    node = Url4Node("seam")
    seen: list[tuple[str, str]] = []

    @node.endpoint(ANSWER_ROUTE)
    def answer(request):  # noqa: ANN001, ANN202 - the url4 handler signature
        seen.append((request.context, request.intent))
        return "{}"

    await url4_run(expression, io=node)
    (only,) = seen
    return only


def _sent(engine: Root) -> tuple[Any, str]:
    """The question document and the Router block of the one root GET the call sent."""

    context, block = asyncio.run(_received(sent_q(engine)))
    return json.loads(context), block


def _admitted(block: str) -> dict[str, Any]:
    """The ADMIT envelope a Router block carries."""

    top = build(block)
    assert isinstance(top, Expression)
    (admit,) = [s for s in top.sources if isinstance(s, Source) and s.name == ADMIT]
    assert isinstance(admit.value, RelExpr) and isinstance(admit.value.intent, Text)
    return json.loads(admit.value.intent.value)


def _revision(case: str) -> str:
    return _admitted(_inline_block(POSITIVES[case]["candidate"]))["revision"]


def _record(case: str, revision: str | None = None) -> dict[str, Any]:
    """The Engine's answered C5 record for ``case``: the selector names code and math, both
    answer, and the Model synthesizer answers. ``revision`` is the definition's, if not the
    pinned case's."""

    return decision(
        revision=revision or _revision(case),
        policy=dict(EXACT_ALL),
        evidence={"source": "llm", "labels": ["code", "math"], "unknown": [], "parse": "ok"},
        outcome="selected",
        reason="exact",
        selected=[
            {"index": 1, "label": "code", "model": GA_CODE},
            {"index": 2, "label": "math", "model": GA_MATH},
        ],
        classifier_call=call("selector_1"),
        branches=[branch("candidate", GA_CODE, 1, "code"), branch("candidate", GA_MATH, 2, "math")],
        quorum={"floor": FLOORS[POSITIVES[case]["quorum"]], "selected": 2, "answered": 2},
        synthesis=synthesis("model", "answered", billed=True),
        status="answered",
    )


def _answered(case: str, revision: str | None = None) -> Root:
    return Root(
        (),
        httpx.Response(200, text=envelope(_record(case, revision), GA_ANSWER)),
        capabilities=(document(ROUTER_ID, "router-placement-v1"),),
    )


def _ga_router(**changes: Any) -> sf.Router:
    """The GA Router with quorum "all", with ``changes`` to its authored arguments."""

    arguments: dict[str, Any] = {
        "classifier": _selector(),
        "policy": sf.RoutingPolicy(match="exact"),
        "select": "all",
        "candidates": _three(),
        "synthesizer": SYNTHESIZER,
        "quorum": "all",
        "name": NAME,
    }
    return sf.Router(**{**arguments, **changes})


def _custom_candidate(candidate: str) -> str:
    """``candidate`` with CUSTOM_PROMPT authored on its Model synthesizer.

    WHY two edits: C2 keeps the authored prompt in the definition (so its revision follows), and
    C4 makes ``model.prompt or DEFAULT_SYNTHESIS_PROMPT`` the synthesis call's intent.
    """

    def authored(value: dict[str, Any]) -> None:
        value["definition"]["synthesizer"]["model"]["prompt"] = CUSTOM_PROMPT

    edited = with_envelope(candidate, authored, recompute=True)
    default = _SYNTHESIS_END.format(prompt=DEFAULT_SYNTHESIS_PROMPT)
    assert edited.count(default) == 1
    return edited.replace(default, _SYNTHESIS_END.format(prompt=CUSTOM_PROMPT))


def test_the_router_the_cases_below_vary_is_the_pinned_ga_router() -> None:
    # A control for `_ga_router`: unchanged, it authors the pinned "all" case.
    assert _ga_router() == _ga("all")


@pytest.mark.parametrize("case", sorted(POSITIVES))
def test_a_ga_router_sends_the_pinned_block_in_one_root_get(case: str) -> None:
    engine = _answered(case)

    answer = ask(engine, _ga(POSITIVES[case]["quorum"]), QUESTION)

    assert isinstance(answer, sf.RouterAnswer), answer
    assert engine.log == [CAPABILITIES, MINT, ROOT]
    document, block = _sent(engine)
    assert document == {"input": QUESTION}
    # INVARIANT (C4): only FLOOR reads the panel; synthesis reads the verified FLOOR result. A
    # synthesis reading `$panel_1` yields the same records and calls, so only these bytes catch it.
    assert block == _inline_block(POSITIVES[case]["candidate"])


@pytest.mark.parametrize("case", sorted(POSITIVES))
def test_a_ga_answer_is_read_as_the_typed_subset_answer(case: str) -> None:
    engine = _answered(case)

    answer = ask(engine, _ga(POSITIVES[case]["quorum"]), QUESTION)

    assert answer == sf.RouterAnswer(
        status="answered",
        answer=GA_ANSWER,
        abstain_reason=None,
        route="selected",
        selected=(("code", GA_CODE), ("math", GA_MATH)),
        selected_model=None,
        evidence=sf.RouterSelectorEvidence(
            source="llm", labels=("code", "math"), unknown=(), parse="ok"
        ),
        policy=sf.RouterDecisionPolicy(match="exact", select="all"),
        reason="exact",
        quorum=sf.RouterQuorum(floor=FLOORS[POSITIVES[case]["quorum"]], selected=2, answered=2),
        synthesis=sf.RouterSynthesis(kind="model", status="answered", reason=None),
        revision=_revision(case),
        revision_scheme="router-definition-v1",
        run_id=None,
    )


def test_a_custom_synthesis_prompt_is_the_synthesis_intent_and_stays_authored() -> None:
    expected = _inline_block(_custom_candidate(POSITIVES["ga_all"]["candidate"]))
    revision = _admitted(expected)["revision"]
    # WHY a revision of its own: the authored prompt is part of the definition, so the Engine
    # echoes the custom definition's revision, never the pinned case's.
    assert revision != _revision("ga_all")
    engine = _answered("ga_all", revision)
    custom = _ga_router(synthesizer=sf.Model(SYNTHESIZER, prompt=CUSTOM_PROMPT))

    answer = ask(engine, custom, QUESTION)

    assert isinstance(answer, sf.RouterAnswer), answer
    assert answer.revision == revision
    assert engine.log == [CAPABILITIES, MINT, ROOT]
    _, block = _sent(engine)
    admitted = _admitted(block)
    assert admitted["definition"]["synthesizer"] == {
        "kind": "model",
        "model": {"model": SYNTHESIZER, "params": {}, "prompt": CUSTOM_PROMPT},
    }
    assert admitted["revision"] == definition_revision(admitted["definition"]) == revision
    assert _SYNTHESIS_END.format(prompt=CUSTOM_PROMPT) in block
    assert DEFAULT_SYNTHESIS_PROMPT not in block
    assert block == expected


# INVARIANT (C4 holds): a numeric quorum with a default, and a Model synthesizer with parameters,
# do not run. The call refuses each with the existing recipe code before any request.
# WHY before the compile: a compile refusal raised as `ValueError` would surface as
# `invalid_request`, and an Engine given a held mode bills the selected members before it fails.
HELD: dict[str, Callable[[], sf.Router]] = {
    "numeric_default": lambda: _ga_router(default=f"{BYOM}/general", quorum=2),
    "synthesizer_params": lambda: _ga_router(
        synthesizer=sf.Model(SYNTHESIZER, params={"max_tokens": 256})
    ),
    "synthesizer_router_floor": lambda: _ga_router(
        synthesizer=sf.Model(SYNTHESIZER, params={"router_floor": "router_1"})
    ),
}


@pytest.mark.parametrize("held", sorted(HELD))
def test_a_held_subset_mode_is_refused_locally_before_any_request(held: str) -> None:
    engine = Root()

    refused = ask(engine, HELD[held](), QUESTION)

    assert type(refused) is PlanningError, refused
    assert (refused.code, refused.permanent) == ("recipe_not_supported", True)
    assert (engine.log, engine.requests) == ([], [])
