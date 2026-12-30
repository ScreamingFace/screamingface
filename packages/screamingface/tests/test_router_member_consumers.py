"""What reads a compiled sf.Router member of the root sf.Fusion (C12, C15, C18, C19).

FEATURE: Router placement, the direct root Fusion member. The whole plan needs the placement
capability, chat refuses the recipe before any request, the code rendering refuses it, a seed on
the classifier is no answer seed, and accounting drops only the calls a member's record proves
were never opened.
STORY: as a researcher, a Fusion with a Router member runs only on an Engine that can run it, and
its report never shows an unopened candidate as a paid call of unknown cost.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from _router_capability_fixtures import (
    BENCHMARK,
    CAPABILITIES,
    FROZEN_ID,
    MODELS,
    ROUTER_ID,
    Engine,
    Reached,
    document,
    linked,
    router,
)
from _router_fixtures import protocol, replayed
from _router_member_fixtures import (
    ORDERS,
    SIBLING,
    compiled,
    fusion,
    llm_router,
    with_read,
)
from _router_mutations import with_node
from test_router_capability_chat import CHAT
from test_router_capability_chat import _Engine as ChatEngine
from test_router_capability_chat import _outcomes as chat_outcomes
from test_router_capability_gate import _missing, _submitted
from test_router_capability_replay import _Engine as ReplayEngine
from test_router_capability_replay import _forms, _outcome

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.capability_requirements import _router_below_root
from screamingface._evaluation.model import _compiled_candidate
from screamingface._evaluation.runner import _own_seed_calls
from screamingface.errors import EngineCapabilityError, PlanningError
from screamingface.url4 import _to_python

PLACEMENT_ID = "router-placement-v1"
_PLACED = (ROUTER_ID, PLACEMENT_ID)
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_MODES = pytest.mark.parametrize("mode", ["create", "stream", "endpoint"])


def _served() -> sf.Recipe:
    """A Fusion of a Router and a Model whose routes the fake Engine lists."""

    return fusion([router(), "provider/general"], "provider/code")


# --- the whole plan needs the placement capability -----------------------------------------------

_MATRIX = pytest.mark.parametrize(
    ("capture", "advertised", "missing"),
    [
        (False, (), [PLACEMENT_ID, ROUTER_ID]),
        (False, (ROUTER_ID,), [PLACEMENT_ID]),
        (False, (PLACEMENT_ID,), [ROUTER_ID]),
        (True, _PLACED, [FROZEN_ID]),
        (True, (ROUTER_ID, FROZEN_ID), [PLACEMENT_ID]),
    ],
    ids=["none", "root-only", "placement-only", "capture-placed", "capture-root-only"],
)


@_TWINS
@_MATRIX
@pytest.mark.parametrize("raw", [False, True], ids=["recipe", "raw-url4"])
def test_a_plan_missing_an_id_stops_before_the_model_listing_and_registration(
    asynchronous: bool, raw: bool, capture: bool, advertised: tuple[str, ...], missing: list[str]
) -> None:
    engine = Engine(document(*advertised))
    value = (
        {"candidates": linked(_served())}
        if raw
        else {"candidates": _served(), "benchmark": "fixture"}
    )

    (refused,) = _submitted(engine, [{**value, "capture": capture}], asynchronous=asynchronous)

    assert _missing(refused) == missing
    assert isinstance(refused, EngineCapabilityError)
    assert refused.code == "engine_capability_missing"
    assert engine.log == ([CAPABILITIES] if raw else [BENCHMARK, CAPABILITIES])


@_TWINS
@pytest.mark.parametrize("capture", [False, True])
def test_the_advertised_ids_let_the_plan_reach_registration(
    asynchronous: bool, capture: bool
) -> None:
    engine = Engine(document(*_PLACED, *((FROZEN_ID,) if capture else ())))
    submission = {"candidates": _served(), "benchmark": "fixture", "capture": capture}

    (reached,) = _submitted(engine, [submission], asynchronous=asynchronous)

    assert isinstance(reached, Reached), reached
    assert engine.log[:3] == [BENCHMARK, CAPABILITIES, MODELS]
    assert engine.log[-1] == "register"


@_TWINS
def test_one_placed_candidate_needs_the_id_for_the_whole_plan(asynchronous: bool) -> None:
    engine = Engine(document(ROUTER_ID))
    submission = {"candidates": [router(), _served()], "benchmark": "fixture"}

    (refused,) = _submitted(engine, [submission], asynchronous=asynchronous)

    assert _missing(refused) == [PLACEMENT_ID]


@_TWINS
def test_a_root_router_and_a_plain_fusion_never_need_the_placement_id(asynchronous: bool) -> None:
    plain = fusion(["provider/general", "provider/code"], "provider/code")
    engine = Engine(document(ROUTER_ID))
    submission = {"candidates": [router(), plain], "benchmark": "fixture"}

    (reached,) = _submitted(engine, [submission], asynchronous=asynchronous)

    assert isinstance(reached, Reached), reached


@_TWINS
@pytest.mark.parametrize("form", ["unsubmitted-capture", "published-score", "regrade"])
def test_a_replay_from_the_frozen_copy_needs_all_three_ids(asynchronous: bool, form: str) -> None:
    replay = _forms(_served())[form]
    short = ReplayEngine(document(ROUTER_ID, FROZEN_ID))
    full = ReplayEngine(document(*_PLACED, FROZEN_ID))

    refused = _outcome(short, replay, asynchronous=asynchronous)
    reached = _outcome(full, replay, asynchronous=asynchronous)

    assert _missing(refused) == [PLACEMENT_ID]
    assert short.log == [*replay.planning, CAPABILITIES]
    assert isinstance(reached, Reached), reached


# --- chat runs a Router only at the root ---------------------------------------------------------


def _without_metadata(url4: str) -> str:
    """The Candidate with no Recipe node to read: only its calls show the Router."""

    return with_node(url4, lambda recipe: recipe.update(kind="unknown"))


def _second_is_malformed(url4: str) -> str:
    return with_node(url4, lambda recipe: recipe["members"][1].update(kind="unknown"))


_CHAT_TEXT: dict[str, Callable[[], str]] = {
    "router-model": lambda: compiled(ORDERS["router-model"]()),
    "model-router": lambda: compiled(ORDERS["model-router"]()),
    "router-router": lambda: compiled(ORDERS["router-router"]()),
    "no-readable-metadata": lambda: _without_metadata(compiled(ORDERS["router-model"]())),
    "malformed-later-member": lambda: _second_is_malformed(compiled(ORDERS["router-model"]())),
    "changed-member-read": lambda: with_read(
        compiled(ORDERS["router-model"]()), 1, context="$router_9_block"
    ),
}


def _refused_with_no_request(outcome: object, engine: ChatEngine) -> None:
    assert isinstance(outcome, PlanningError), outcome
    assert not isinstance(outcome, EngineCapabilityError)
    assert (outcome.code, outcome.permanent) == ("recipe_not_supported", True)
    assert "a sf.Router runs only at the root" in outcome.message
    assert engine.log == []


@_TWINS
@_MODES
@pytest.mark.parametrize("form", [str, protocol], ids=["candidate-url4", "evaluation-url4"])
@pytest.mark.parametrize("name", sorted(_CHAT_TEXT))
def test_chat_refuses_url4_text_with_a_router_member(
    asynchronous: bool, mode: str, form: Callable[[str], str], name: str
) -> None:
    engine = ChatEngine(document(*_PLACED))

    (outcome,) = chat_outcomes(engine, [form(_CHAT_TEXT[name]())], mode, asynchronous=asynchronous)

    _refused_with_no_request(outcome, engine)


def _beside_a_vote() -> sf.Recipe:
    """The sibling needs the operator listing, itself a request, before it can compile."""

    vote = sf.Fanout([SIBLING, "acme/other", "acme/third"]) >> sf.Vote()
    return fusion([llm_router(), vote])


_CHAT_RECIPES: dict[str, Callable[[], sf.Recipe]] = {**ORDERS, "beside-a-vote": _beside_a_vote}


@_TWINS
@_MODES
@pytest.mark.parametrize("name", sorted(_CHAT_RECIPES))
def test_chat_refuses_an_authored_recipe_with_a_router_member(
    asynchronous: bool, mode: str, name: str
) -> None:
    engine = ChatEngine(document(*_PLACED))

    (outcome,) = chat_outcomes(engine, [_CHAT_RECIPES[name]()], mode, asynchronous=asynchronous)

    _refused_with_no_request(outcome, engine)


@_TWINS
@_MODES
def test_chat_sends_an_ordinary_fusion_as_before(asynchronous: bool, mode: str) -> None:
    engine = ChatEngine()
    plain = fusion([SIBLING, "acme/other"])

    outcomes = chat_outcomes(engine, [plain, compiled(plain)], mode, asynchronous=asynchronous)

    assert not any(isinstance(item, Exception) for item in outcomes), outcomes
    assert engine.log == ([] if mode == "endpoint" else [CHAT, CHAT])


# --- the code rendering --------------------------------------------------------------------------


@pytest.mark.parametrize("order", sorted(ORDERS))
def test_the_code_rendering_refuses_a_router_member(order: str) -> None:
    with pytest.raises(ValueError, match="has a recipe this SDK version cannot rebuild"):
        _to_python(compiled(ORDERS[order]()))


# --- models and seeds ----------------------------------------------------------------------------


def _seeded(place: str) -> sf.Recipe:
    if place == "classifier":
        return fusion([llm_router(seed=7), SIBLING])
    return fusion([llm_router(), sf.Model(SIBLING, params={"seed": 7})])


@pytest.mark.parametrize(
    ("place", "expected"),
    [("classifier", ()), ("sibling", ("op_model_3 (sibling answer)",))],
)
def test_only_an_answer_seed_is_named_in_the_seed_warning(
    place: str, expected: tuple[str, ...]
) -> None:
    plan = compile_candidate(_seeded(place))
    value = _compiled_candidate(
        name="panel",
        kind=plan.kind,
        models=plan.models,
        url4=plan.url4,
        operations=plan.operations,
        members=plan.members,
        parameter_assignments=plan.parameter_assignments,
    )

    assert _own_seed_calls(value) == expected
    assert replayed(plan.url4).seeded == expected


@pytest.mark.parametrize("order", sorted(ORDERS))
def test_a_replay_keeps_the_classifiers_out_of_the_models(order: str) -> None:
    plan = compile_candidate(ORDERS[order]())
    back = replayed(plan.url4).candidate

    assert not any(model.endswith("/selector") for model in back.models)
    assert back.models == plan.models
    assert [item.models for item in back.members] == [item.models for item in plan.members]


def test_a_sibling_gates_seeded_selector_keeps_its_warning_beside_a_router() -> None:
    choice = sf.LLMClassifier("gate/selector", labels=["code", "math"], params={"seed": 7})
    gate = sf.Gate(when=sf.label(choice) == "code", then="gate/code", otherwise="gate/math")
    plan = compile_candidate(fusion([llm_router(seed=7), sf.Pipeline(["gate/draft", gate])]))
    (named,) = replayed(plan.url4).seeded

    # Decision 2A covers a Router's classifier only; a Gate's selector keeps today's warning.
    assert named.startswith("op_selector_2 ")


@pytest.mark.parametrize("name", sorted(_CHAT_TEXT.keys() - {"no-readable-metadata"}))
def test_the_metadata_rule_recognizes_a_router_member(name: str) -> None:
    assert _router_below_root(_CHAT_TEXT[name]()) == "metadata"


def test_the_executable_rule_recognizes_a_member_with_no_readable_metadata() -> None:
    assert _router_below_root(_CHAT_TEXT["no-readable-metadata"]()) == "executable"
