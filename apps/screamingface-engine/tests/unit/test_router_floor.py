"""Pure contract checks of the Model-only Router FLOOR step."""

from __future__ import annotations

import pytest
from router_support import (
    ROUTER,
    SELECTOR_MODEL,
    accepted,
    answered,
    case,
    model,
    rows,
    step,
    subset_definition,
    text,
)
from routing_support import MODELS, PUBLIC

from screamingface_engine.world.router_decide import decide
from screamingface_engine.world.router_floor import floor
from screamingface_engine.world.router_steps import MAX_ROUTER_CONTEXT_BYTES, StepCall
from url4.core.errors import ResolutionError

BINDING = {"binding": ROUTER}
PANEL = "member_2: 4\nmember_3: x = 2"


def _definition():
    definition = subset_definition(default=None)
    definition["synthesizer"] = {"kind": "model", "model": model(PUBLIC)}
    return definition


def _decision(admit: str) -> str:
    step("admit", admit)
    return decide(StepCall(text({"admit": admit, "evidence": rows("code, math")}), "", BINDING))


def _records():
    return (
        *answered("selector_1", SELECTOR_MODEL, "code, math"),
        *answered("model_2", MODELS["code"], "4"),
        *answered("model_3", MODELS["math"], "x = 2"),
    )


def _call(*, panel: object = PANEL, params=None, intent: str = "", extra=None) -> StepCall:
    admit = accepted(_definition())
    context = {"admit": admit, "decision": _decision(admit), "panel": panel}
    if extra is not None:
        context["extra"] = extra
    return StepCall(text(context), intent, BINDING if params is None else params)


def test_floor_returns_the_exact_verified_panel_and_claims_once() -> None:
    with case(*_records()):
        call = _call()
        assert floor(call) == PANEL
        with pytest.raises(ResolutionError, match="floor ran twice"):
            floor(call)


@pytest.mark.parametrize(
    "call",
    [
        lambda: _call(panel="member_3: x = 2\nmember_2: 4"),
        lambda: _call(panel=1),
        lambda: _call(extra=True),
        lambda: _call(params={"other": ROUTER}),
        lambda: _call(intent="unexpected"),
    ],
)
def test_floor_refuses_panel_shape_parameter_and_intent_defects(call) -> None:
    with case(*_records()), pytest.raises(ResolutionError):
        floor(call())


def test_floor_refuses_context_over_the_router_step_bound() -> None:
    call = StepCall("x" * (MAX_ROUTER_CONTEXT_BYTES + 1), "", BINDING)
    with case(*_records()), pytest.raises(ResolutionError, match="larger than 1 MiB"):
        floor(call)
