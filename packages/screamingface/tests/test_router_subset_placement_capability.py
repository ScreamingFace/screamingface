"""A root ``select="all"`` sf.Router asks for the placement capability on every path (C12, C19).

FEATURE: the root subset Router. Its block marks each panel slot ``expand.at_most_one=true`` (C19),
and ``router-placement-v1`` covers the reader of that mark. So a subset Router with no
budget needs ``router-v1`` and ``router-placement-v1`` together, whether its synthesizer is a Model
or a Vote. A root ``select="one"`` Router writes no mark and still needs ``router-v1`` alone.
STORY: as a researcher, a subset Router my Engine fleet cannot read is refused before it costs
anything, however I submit it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import httpx
import pytest
from _inline_router_fixtures import MINT, QUESTION, ROOT, Root, answered, ask, client
from _prepared_input_fixtures import INPUT_REF_ID, Inputs, prepare
from _router_capability_fixtures import (
    BENCHMARK,
    CAPABILITIES,
    FROZEN_ID,
    ROUTER_ID,
    Engine,
    Reached,
    document,
    router,
)
from _router_envelopes import envelope, subset, synthesis
from _router_fixtures import protocol
from test_reproduce import COPY
from test_router_capability_gate import _submitted
from test_router_capability_replay import LOOKUP, _Form, _forms, _lookup, _outcome
from test_router_capability_replay import _Engine as ReplayEngine
from test_router_vote_compile import CATALOG, CHAT, VoteEngine, _chat, model_router, vote_router

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface.errors import EngineCapabilityError, PlanningError

PLACEMENT_ID = "router-placement-v1"
BOTH = (ROUTER_ID, PLACEMENT_ID)


def default_subset() -> sf.Router:
    return vote_router(
        synthesizer="provider/general", quorum="all", default="provider/general", name="defaulted"
    )


SUBSETS: dict[str, Callable[[], sf.Router]] = {
    "model": model_router,
    "model-default": default_subset,
    "vote": vote_router,
}
_SUBSETS = pytest.mark.parametrize("name", sorted(SUBSETS))
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_MODES = pytest.mark.parametrize("mode", ["create", "stream", "endpoint"])
_FORMS = pytest.mark.parametrize("raw", [False, True], ids=["recipe", "url4"])
# What the Engine advertises, and the IDs the refusal then names.
_LACKS = pytest.mark.parametrize(
    ("advertised", "missing"),
    [
        ((ROUTER_ID,), [PLACEMENT_ID]),
        ((PLACEMENT_ID,), [ROUTER_ID]),
        ((), [PLACEMENT_ID, ROUTER_ID]),
    ],
    ids=["router-only", "placement-only", "none"],
)


def _url4(value: sf.Router) -> str:
    return compile_candidate(value, operators=CATALOG).url4


def _missing(refused: object) -> object:
    assert isinstance(refused, EngineCapabilityError), refused
    assert isinstance(refused.details, Mapping)
    return refused.details["missing"]


def _submission(value: sf.Router, *, raw: bool, **options: Any) -> dict[str, Any]:
    if raw:
        return {"candidates": protocol(_url4(value)), **options}
    return {"candidates": value, "benchmark": "fixture", **options}


@_SUBSETS
def test_the_block_of_a_root_subset_carries_the_mark_that_needs_the_capability(name: str) -> None:
    value = SUBSETS[name]()

    assert _url4(value).count(";expand.at_most_one=true") == len(value.candidates)


def test_the_block_of_a_root_select_one_carries_no_such_mark() -> None:
    assert "at_most_one" not in _url4(router())


# --- an evaluation: a Recipe and a linked url4 ---------------------------------------------------


@_TWINS
@_FORMS
@_SUBSETS
@_LACKS
def test_an_evaluation_missing_an_id_stops_before_registration(
    name: str, raw: bool, asynchronous: bool, advertised: tuple[str, ...], missing: list[str]
) -> None:
    engine = VoteEngine(document(*advertised))

    (refused,) = _submitted(
        engine, [_submission(SUBSETS[name](), raw=raw)], asynchronous=asynchronous
    )

    assert _missing(refused) == missing
    assert engine.log[-1] == CAPABILITIES
    assert engine.log[0] == (CAPABILITIES if raw else BENCHMARK)


@_TWINS
@_FORMS
@_SUBSETS
def test_an_evaluation_with_both_ids_registers_after_one_read(
    name: str, raw: bool, asynchronous: bool
) -> None:
    engine = VoteEngine(document(*BOTH))

    (reached,) = _submitted(
        engine, [_submission(SUBSETS[name](), raw=raw)], asynchronous=asynchronous
    )

    assert isinstance(reached, Reached), reached
    assert engine.log.count(CAPABILITIES) == 1
    assert engine.log[-1] == "register"


@_TWINS
@_FORMS
@_SUBSETS
def test_a_captured_subset_needs_the_frozen_copy_id_too(
    name: str, raw: bool, asynchronous: bool
) -> None:
    submission = _submission(SUBSETS[name](), raw=raw, capture=True)

    (refused,) = _submitted(VoteEngine(document()), [submission], asynchronous=asynchronous)

    assert _missing(refused) == [FROZEN_ID, PLACEMENT_ID, ROUTER_ID]


@_TWINS
def test_a_subset_beside_a_select_one_router_needs_the_id_for_the_submission(
    asynchronous: bool,
) -> None:
    engine = Engine(document(ROUTER_ID))
    subset_beside = vote_router(synthesizer="provider/general", name="subset")
    submission = {"candidates": [router(), subset_beside], "benchmark": "fixture"}

    (refused,) = _submitted(engine, [submission], asynchronous=asynchronous)

    assert _missing(refused) == [PLACEMENT_ID]
    assert engine.log == [BENCHMARK, CAPABILITIES]


# --- a replay from a frozen copy -----------------------------------------------------------------


def _replay(name: str, form: str) -> _Form:
    if form == "regrade":
        return _forms(SUBSETS[name]())[form]
    url4 = protocol(_url4(SUBSETS[name]()))
    if form == "capture":
        return _Form({}, url4, (LOOKUP,))
    return _Form({LOOKUP: _lookup(url4)}, None, (LOOKUP,))


_REPLAYS = pytest.mark.parametrize(
    ("name", "form"),
    [
        *((name, form) for name in sorted(SUBSETS) for form in ("capture", "published")),
        ("model", "regrade"),
        ("model-default", "regrade"),
    ],
)


@_TWINS
@_REPLAYS
def test_a_replay_without_the_placement_id_stops_after_planning(
    name: str, form: str, asynchronous: bool
) -> None:
    replay = _replay(name, form)
    engine = ReplayEngine(document(ROUTER_ID, FROZEN_ID))

    refused = _outcome(engine, replay, asynchronous=asynchronous)

    assert _missing(refused) == [PLACEMENT_ID]
    assert engine.log == [*replay.planning, CAPABILITIES]


@_TWINS
@_REPLAYS
def test_a_replay_with_every_id_is_registered(name: str, form: str, asynchronous: bool) -> None:
    replay = _replay(name, form)
    engine = ReplayEngine(document(*BOTH, FROZEN_ID))

    reached = _outcome(engine, replay, asynchronous=asynchronous)

    assert isinstance(reached, Reached), reached
    assert engine.log == [*replay.planning, CAPABILITIES, "register"]


# --- chat ----------------------------------------------------------------------------------------


@_TWINS
@_MODES
@_FORMS
@_SUBSETS
@_LACKS
def test_a_chat_call_missing_an_id_is_never_sent(
    name: str,
    raw: bool,
    mode: str,
    asynchronous: bool,
    advertised: tuple[str, ...],
    missing: list[str],
) -> None:
    engine = VoteEngine(document(*advertised))
    value = SUBSETS[name]()

    with pytest.raises(EngineCapabilityError) as caught:
        _chat(engine, _url4(value) if raw else value, mode, asynchronous=asynchronous)

    assert _missing(caught.value) == missing
    assert engine.log[-1] == CAPABILITIES


@_TWINS
@_MODES
@_FORMS
@_SUBSETS
def test_a_chat_call_with_both_ids_is_sent_after_one_read(
    name: str, raw: bool, mode: str, asynchronous: bool
) -> None:
    engine = VoteEngine(document(*BOTH))
    value = SUBSETS[name]()

    _chat(engine, _url4(value) if raw else value, mode, asynchronous=asynchronous)

    assert engine.log.count(CAPABILITIES) == 1
    assert engine.log[-1] == (CAPABILITIES if mode == "endpoint" else CHAT)


# --- a prepared definition -----------------------------------------------------------------------


def _bound(value: sf.Router) -> sf.Router:
    # WHY the default advertisement: preparing stores the definition and runs no Router, so it
    # still needs `router-v1` and `router-input-ref-v1` alone.
    ref = prepare(Inputs(), "sync", "prepare_router_definition", value)
    assert isinstance(ref, sf.PreparedRouterDefinition), ref
    return value.with_prepared_definition(ref)


@_TWINS
def test_a_bound_subset_evaluation_needs_the_placement_id_too(asynchronous: bool) -> None:
    submission = _submission(_bound(model_router()), raw=False)
    refusing = Engine(document(ROUTER_ID, INPUT_REF_ID))
    passing = Engine(document(*BOTH, INPUT_REF_ID))

    (refused,) = _submitted(refusing, [submission], asynchronous=asynchronous)
    (reached,) = _submitted(passing, [submission], asynchronous=asynchronous)

    assert _missing(refused) == [PLACEMENT_ID]
    assert refusing.log == [BENCHMARK, CAPABILITIES]
    assert isinstance(reached, Reached), reached


@_TWINS
@_MODES
def test_a_bound_subset_chat_call_needs_the_placement_id_too(mode: str, asynchronous: bool) -> None:
    engine = VoteEngine(document(ROUTER_ID, INPUT_REF_ID))

    with pytest.raises(EngineCapabilityError) as caught:
        _chat(engine, _bound(model_router()), mode, asynchronous=asynchronous)

    assert _missing(caught.value) == [PLACEMENT_ID]
    assert engine.log == [CAPABILITIES]


# --- the inline call -----------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["model", "model-default"])
@_LACKS
def test_an_inline_subset_missing_an_id_is_refused_before_the_mint_and_the_get(
    name: str, advertised: tuple[str, ...], missing: list[str]
) -> None:
    engine = Root(capabilities=(document(*advertised),))

    refused = ask(engine, SUBSETS[name](), QUESTION)

    assert _missing(refused) == missing
    assert engine.log == [CAPABILITIES]


@pytest.mark.parametrize("name", ["model", "model-default"])
def test_an_inline_subset_with_both_ids_sends_its_one_get(name: str) -> None:
    record = subset(synthesis("model", "answered", billed=False), "answered")
    reply = httpx.Response(200, text=envelope(record, "Combined"))
    engine = Root((), reply, capabilities=(document(*BOTH),))

    answer = ask(engine, SUBSETS[name](), QUESTION)

    assert isinstance(answer, sf.RouterAnswer), answer
    assert engine.log == [CAPABILITIES, MINT, ROOT]


@pytest.mark.parametrize(
    "mode", [{"capture": True}, {"pinned_cache": COPY}], ids=["capture", "pin"]
)
def test_an_inline_capture_or_replay_of_a_subset_needs_the_placement_id_too(
    mode: dict[str, Any],
) -> None:
    engine = Root(capabilities=(document(ROUTER_ID, FROZEN_ID),))

    with client(engine) as session, pytest.raises(EngineCapabilityError) as caught:
        session.route_answer(model_router(), QUESTION, **mode)

    assert _missing(caught.value) == [PLACEMENT_ID]
    assert engine.log == [CAPABILITIES]


def test_an_inline_call_of_a_bound_subset_needs_the_placement_id_too() -> None:
    engine = Root(capabilities=(document(ROUTER_ID, INPUT_REF_ID),))

    assert _missing(ask(engine, _bound(model_router()), QUESTION)) == [PLACEMENT_ID]
    assert engine.log == [CAPABILITIES]


def test_an_inline_vote_is_still_refused_with_no_request() -> None:
    engine = Root(capabilities=(document(*BOTH),))

    refused = ask(engine, vote_router(), QUESTION)

    assert type(refused) is PlanningError
    assert (refused.code, engine.log) == ("recipe_not_supported", [])


# --- the control: a root select="one" ------------------------------------------------------------


@_TWINS
@_FORMS
def test_a_select_one_evaluation_still_needs_the_router_id_alone(
    raw: bool, asynchronous: bool
) -> None:
    engine = Engine(document(ROUTER_ID))

    (reached,) = _submitted(engine, [_submission(router(), raw=raw)], asynchronous=asynchronous)

    assert isinstance(reached, Reached), reached


@_TWINS
@_MODES
@_FORMS
def test_a_select_one_chat_call_still_needs_the_router_id_alone(
    raw: bool, mode: str, asynchronous: bool
) -> None:
    engine = VoteEngine(document(ROUTER_ID))
    value = router()

    _chat(engine, _url4(value) if raw else value, mode, asynchronous=asynchronous)

    assert engine.log.count(CAPABILITIES) == 1


def test_an_inline_select_one_call_still_needs_the_router_id_alone() -> None:
    engine = Root((), answered(), capabilities=(document(ROUTER_ID),))

    assert isinstance(ask(engine, router(), QUESTION), sf.RouterAnswer)
    assert engine.log == [CAPABILITIES, MINT, ROOT]
