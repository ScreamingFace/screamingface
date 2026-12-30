"""A Model node whose ``role`` is no text is refused as invalid Model metadata (C15 rule 2c, C12).

INVARIANT: ``role`` is any JSON value of a stored Candidate. An array or an object cannot be
looked up in a set, so without a type check first it raises TypeError, which no caller of the
readers expects: the refusal loses its message, and chat loses the place of the Router.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from _router_capability_fixtures import ROUTER_ID, document
from _router_fixtures import DECODERS, protocol
from _router_member_fixtures import ORDERS, SIBLING, WRITER, compiled, fusion
from _router_mutations import with_node
from test_router_capability_chat import CHAT
from test_router_capability_chat import _Engine as ChatEngine
from test_router_capability_chat import _outcomes as chat_outcomes

import screamingface as sf
from screamingface._evaluation.capability_requirements import _router_below_root
from screamingface._evaluation.topology import _RouterBelowRootError
from screamingface.errors import EngineCapabilityError, PlanningError

_INVALID = "URL4 Candidate has invalid Model topology metadata"

# "bogus" is the control: a wrong text was always refused, so each other value must match it.
_ROLES: dict[str, object] = {
    "bogus": "bogus",
    "array": [],
    "array-of-a-role": ["model"],
    "object": {},
    "object-of-a-role": {"model": 1},
    "null": None,
    "number": 1,
    "boolean": True,
}
_PLACES: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "sibling": lambda recipe: recipe["members"][1],
    "writer": lambda recipe: recipe["synthesizer"],
}

_BOTH = pytest.mark.parametrize("decoder", sorted(DECODERS))
_ROLE = pytest.mark.parametrize("role", sorted(_ROLES))
_PLACE = pytest.mark.parametrize("place", sorted(_PLACES))
_FORMS = pytest.mark.parametrize("form", [str, protocol], ids=["candidate-url4", "evaluation-url4"])
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_MODES = pytest.mark.parametrize("mode", ["create", "stream", "endpoint"])


def _with_role(recipe: sf.Recipe, place: str, role: str) -> str:
    return with_node(compiled(recipe), lambda node: _PLACES[place](node).update(role=_ROLES[role]))


def _beside_a_router(place: str, role: str) -> str:
    return _with_role(ORDERS["router-model"](), place, role)


def _ordinary(place: str, role: str) -> str:
    return _with_role(fusion(["acme/other", SIBLING]), place, role)


@_BOTH
@_ROLE
@_PLACE
def test_after_a_router_member_the_refusal_says_where_the_router_is(
    decoder: str, role: str, place: str
) -> None:
    with pytest.raises(_RouterBelowRootError) as caught:
        DECODERS[decoder](_beside_a_router(place, role))

    assert str(caught.value) == _INVALID


@_BOTH
@_ROLE
@_PLACE
def test_an_ordinary_fusion_gives_the_same_message_as_a_plain_value_error(
    decoder: str, role: str, place: str
) -> None:
    with pytest.raises(ValueError) as caught:
        DECODERS[decoder](_ordinary(place, role))

    assert (type(caught.value), str(caught.value)) == (ValueError, _INVALID)


@_BOTH
@_ROLE
def test_a_model_at_the_root_is_refused_the_same_way(decoder: str, role: str) -> None:
    url4 = with_node(compiled(sf.Model(WRITER)), lambda node: node.update(role=_ROLES[role]))

    with pytest.raises(ValueError) as caught:
        DECODERS[decoder](url4)

    assert (type(caught.value), str(caught.value)) == (ValueError, _INVALID)


@_ROLE
@_PLACE
def test_the_metadata_rule_still_finds_the_router(role: str, place: str) -> None:
    assert _router_below_root(_beside_a_router(place, role)) == "metadata"
    assert _router_below_root(_ordinary(place, role)) is None


@_TWINS
@_MODES
@_FORMS
@_ROLE
@_PLACE
def test_chat_refuses_the_router_member_before_any_request(
    asynchronous: bool, mode: str, form: Callable[[str], str], role: str, place: str
) -> None:
    engine = ChatEngine(document(ROUTER_ID, "router-placement-v1"))

    (outcome,) = chat_outcomes(
        engine, [form(_beside_a_router(place, role))], mode, asynchronous=asynchronous
    )

    assert isinstance(outcome, PlanningError), outcome
    assert not isinstance(outcome, EngineCapabilityError)
    assert (outcome.code, outcome.permanent) == ("recipe_not_supported", True)
    assert outcome.hint == "Use the sf.Router as the whole recipe."
    assert engine.log == []


@_TWINS
@_MODES
@_ROLE
def test_chat_leaves_an_ordinary_fusion_text_to_the_engine(
    asynchronous: bool, mode: str, role: str
) -> None:
    # WHY no refusal: with no Router, the SDK does not judge the metadata of chat text (P14).
    engine = ChatEngine()

    (outcome,) = chat_outcomes(
        engine, [_ordinary("sibling", role)], mode, asynchronous=asynchronous
    )

    assert not isinstance(outcome, Exception), outcome
    assert engine.log == ([] if mode == "endpoint" else [CHAT])
