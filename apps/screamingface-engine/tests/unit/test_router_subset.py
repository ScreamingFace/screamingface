"""A ``select="all"`` Router: decided purely, then gated into its panel (contracts C4, C5, C6).

FEATURE: Router Recipe extension. ADMIT accepts a subset Router and preflights every Model it
names; DECIDE writes its C6 decision as for any Router. OPEN takes the ``panel`` of a selected
subset and, inside it, the slot of each selected candidate; every other slot stays closed.

INVARIANT (C4): an unselected candidate is never opened, and JOIN publishes no C5 record for a
selected subset without its panel row.
"""

from __future__ import annotations

import json

import pytest
from router_support import (
    ROUTER,
    SELECTOR_MODEL,
    accepted,
    answered,
    case,
    rows,
    step,
    subset_definition,
    text,
)

from screamingface_engine.world.router_decide import decide, open_branch
from screamingface_engine.world.router_join import join
from screamingface_engine.world.router_steps import StepCall
from url4.core.errors import ResolutionError

_BINDING = {"binding": ROUTER}
_ADMIT = accepted(subset_definition())
_REPLY = "code, math"
_SELECTOR = answered("selector_1", SELECTOR_MODEL, _REPLY)


def _decided() -> str:
    """DECIDE of the subset Router whose selector named two candidates, in the current Case."""
    step("admit", _ADMIT)
    return decide(StepCall(text({"admit": _ADMIT, "evidence": rows(_REPLY)}), "", _BINDING))


def test_a_subset_is_decided_purely_with_every_selected_candidate() -> None:
    with case(*_SELECTOR) as recorded:
        draft = json.loads(_decided())

    assert (draft["outcome"], draft["reason"], draft["selected"]) == ("selected", "exact", [1, 2])
    assert recorded == []


# WHY (C4): a selected subset opens its panel, and inside it the slot of each selected candidate.
_GATES = {"c0": "[]", "c1": "[{}]", "c2": "[{}]", "default": "[]", "panel": "[{}]"}


@pytest.mark.parametrize("slot", list(_GATES))
def test_open_takes_the_panel_and_only_the_selected_members_of_a_subset(slot: str) -> None:
    with case(*_SELECTOR):
        gate = open_branch(StepCall(_decided(), slot, {}))

    assert gate == _GATES[slot]


def test_join_refuses_a_selected_subset_and_publishes_nothing() -> None:
    with case(*_SELECTOR) as recorded, pytest.raises(ResolutionError) as raised:
        # WHY only ``panel``: a subset's JOIN context names its panel slot, not one per candidate.
        context = text({"admit": _ADMIT, "decision": _decided(), "panel": "[]"})
        join(StepCall(context, "", _BINDING))

    assert raised.value.code == "benchmark_contract_error"
    assert [call for call in recorded if call.router is not None] == []
