"""A chat call or endpoint of a Router by reference needs ``router-input-ref-v1`` too (C12, C14).

FEATURE: Unit 6 prepared Router inputs, the chat surfaces. A Router bound to its prepared
definition compiles to an ADMIT that carries the ``router-spec-ref.v1`` reference, and so does
its Candidate url4 text and an evaluation url4 that holds it. The Engine reads that reference only
when it advertises ``router-input-ref-v1``, so every chat surface asks for it with ``router-v1``,
in the one fresh capability read, before ``POST /v1/chat/completions`` or the endpoint handoff.
STORY: as a developer, a Router by reference that my Engine fleet cannot read is refused before
the call is sent or handed to another client.
INVARIANT: an unbound Router still needs ``router-v1`` alone (``test_router_capability_chat``).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from _prepared_input_fixtures import INPUT_REF_ID
from _router_capability_fixtures import CAPABILITIES, ROUTER_ID, document, linked, router
from test_router_capability_chat import CHAT, _Engine, _outcomes
from test_router_prepare_root_answers import minted

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface.errors import EngineCapabilityError


def _bound() -> sf.Router:
    return router().with_prepared_definition(minted(router()))


_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_MODES = pytest.mark.parametrize("mode", ["create", "stream", "endpoint"])
_BY_REFERENCE = pytest.mark.parametrize(
    "value",
    [_bound, lambda: compile_candidate(_bound()).url4, lambda: linked(_bound())],
    ids=["bound-recipe", "candidate-url4", "evaluation-url4"],
)


@_TWINS
@_MODES
@_BY_REFERENCE
@pytest.mark.parametrize(
    ("advertised", "missing"),
    [((ROUTER_ID,), [INPUT_REF_ID]), ((INPUT_REF_ID,), [ROUTER_ID])],
    ids=["no-input-ref", "no-router"],
)
def test_a_router_by_reference_is_refused_before_the_chat_call_unless_both_ids_are_advertised(
    asynchronous: bool,
    mode: str,
    value: Callable[[], Any],
    advertised: tuple[str, ...],
    missing: list[str],
) -> None:
    text = value()
    assert '"definition_ref"' in (text if isinstance(text, str) else compile_candidate(text).url4)
    engine = _Engine(document(*advertised))

    (refused,) = _outcomes(engine, [text], mode, asynchronous=asynchronous)

    assert isinstance(refused, EngineCapabilityError), refused
    assert refused.details == {"path": "/v1/capabilities", "missing": missing}
    assert engine.log == [CAPABILITIES]


@_TWINS
@_MODES
@_BY_REFERENCE
def test_a_router_by_reference_is_sent_after_one_read_that_advertises_both(
    asynchronous: bool, mode: str, value: Callable[[], Any]
) -> None:
    engine = _Engine(document(ROUTER_ID, INPUT_REF_ID))

    (sent,) = _outcomes(engine, [value()], mode, asynchronous=asynchronous)

    assert not isinstance(sent, Exception), sent
    assert engine.log == ([CAPABILITIES] if mode == "endpoint" else [CAPABILITIES, CHAT])
