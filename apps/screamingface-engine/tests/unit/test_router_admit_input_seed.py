"""ADMIT carries a reserved input failure only when it is the run's verified question (C3).

FEATURE: Router Recipe extension, Unit 6 prepared question. STORY: as the Engine, only the input
reader may put ``router_input_unavailable`` or ``router_input_invalid`` at phase ``input``; a
literal or forged document naming either code never becomes a C5 input failure.

INVARIANT: the order is membership, the one-shot step claim, then input provenance; a refusal
reads nothing and records nothing.
INVARIANT: a non-reserved carried failure is carried as before (the protected ``INPUT_FAILED``
rows).
"""

from __future__ import annotations

import json

import pytest
from router_support import (
    INPUT_FAILED,
    ROUTER,
    admit_step,
    fixed_definition,
    router_gateway,
    spec_text,
)

from screamingface_engine.world.router_question import HandoffToken, QuestionHandoff, seeded_input
from screamingface_engine.world.router_steps import failed_document
from url4.core.errors import ResolutionError

_FAILED = failed_document("router_input_unavailable", True)


def _refused(context: str, *, in_case: bool = True) -> None:
    gateway = router_gateway()
    with pytest.raises(ResolutionError) as caught:
        admit_step(gateway, spec_text(fixed_definition()), context=context, in_case=in_case)
    assert (caught.value.code, caught.value.permanent) == ("benchmark_contract_error", True)
    assert gateway.calls() == []


@pytest.mark.parametrize("permanent", [True, False])
@pytest.mark.parametrize("code", ["router_input_unavailable", "router_input_invalid"])
@pytest.mark.parametrize("in_case", [True, False], ids=["in-case", "out-of-case"])
def test_an_unseeded_reserved_input_failure_is_refused_before_any_read(
    code: str, permanent: bool, in_case: bool
) -> None:
    _refused(failed_document(code, permanent), in_case=in_case)


def test_the_seeded_failure_is_carried_for_its_consumer() -> None:
    gateway = router_gateway()
    with seeded_input(QuestionHandoff(HandoffToken()), ROUTER, _FAILED):
        result = admit_step(gateway, spec_text(fixed_definition()), context=_FAILED)

    assert json.loads(result) == json.loads(_FAILED)
    assert gateway.calls() == []


@pytest.mark.parametrize(
    ("binding", "context"),
    [
        pytest.param("router_2", _FAILED, id="wrong-consumer"),
        pytest.param(ROUTER, failed_document("router_input_unavailable", False), id="forged"),
        pytest.param(ROUTER, failed_document("router_input_invalid", True), id="other-code"),
    ],
)
def test_a_seeded_scope_refuses_anything_but_its_own_document(binding: str, context: str) -> None:
    with seeded_input(QuestionHandoff(HandoffToken()), binding, _FAILED):
        _refused(context)


def test_a_revoked_handoff_spends_no_seed() -> None:
    handoff = QuestionHandoff(HandoffToken())
    with seeded_input(handoff, ROUTER, _FAILED):
        handoff.revoke()
        _refused(_FAILED)


def test_a_non_reserved_carried_failure_needs_no_seed() -> None:
    gateway = router_gateway()
    result = admit_step(gateway, "not a router spec", context=INPUT_FAILED, in_case=False)
    assert json.loads(result) == json.loads(INPUT_FAILED)
    assert gateway.calls() == []
