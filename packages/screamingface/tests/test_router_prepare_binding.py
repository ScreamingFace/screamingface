"""`Router.with_prepared_definition` binds only the value prepared for its Router; it sends nothing.

FEATURE: Unit 6 prepared Router inputs, binding (C14).
STORY: as a researcher, I bind the definition I prepared to my Router; binding a value prepared for
another Router, or a value that is not a prepared definition, fails at once with the field to fix.
INVARIANT: binding is inert. It never changes the authored Router, and a non-Vote Router binds only
a value whose revision and digest are those of its own definition.
"""

from __future__ import annotations

from typing import Any

import pytest
from _prepared_input_fixtures import Inputs, prepare, prompted_router

import screamingface as sf


def _definition(router: sf.Router) -> sf.PreparedRouterDefinition:
    stored = prepare(Inputs(), "sync", "prepare_router_definition", router)
    assert isinstance(stored, sf.PreparedRouterDefinition), stored
    return stored


def test_binding_returns_a_copy_and_leaves_the_authored_router_unbound() -> None:
    authored = prompted_router("a")
    ref = _definition(authored)

    bound = authored.with_prepared_definition(ref)

    assert bound is not authored
    assert authored._prepared is None
    assert bound._prepared == ref
    assert repr(bound) == repr(authored)
    assert bound != authored
    assert bound == authored.with_prepared_definition(ref)
    assert bound.with_prepared_definition(ref) == bound


def test_a_definition_prepared_for_another_router_does_not_bind() -> None:
    ref = _definition(prompted_router("a"))
    other = prompted_router("b")

    with pytest.raises(sf.PlanningError) as raised:
        other.with_prepared_definition(ref)

    assert raised.value.code == "invalid_request"
    assert raised.value.permanent is True
    assert raised.value.details == {"field": "definition"}
    assert other._prepared is None


def test_binding_takes_only_a_prepared_definition() -> None:
    question = prepare(Inputs(), "sync", "prepare_router_question", "question")
    assert isinstance(question, sf.PreparedRouterQuestion), question
    authored = prompted_router("a")
    lookalike = _definition(authored).sha256

    for value in (question, lookalike, None):
        candidate: Any = value
        with pytest.raises(TypeError, match="sf.PreparedRouterDefinition"):
            authored.with_prepared_definition(candidate)
