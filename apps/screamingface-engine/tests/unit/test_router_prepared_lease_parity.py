"""Prepared ADMIT and the Candidate result read one frozen definition under one lease (C14, C15).

FEATURE: Router Recipe extension, Unit 6 prepared definition. STORY: as the Engine running a
prepared Router, the `D` that ADMIT rebuilds `R` from is the `D` the result stores as its row, so a
stored result rebuilds exactly the Router that ran.
INVARIANT: within one run lease, the binding's stored row carries the accepted spec's `router`,
`revision` and `definition`, for the held and the parked result alike.
WHY both sides are read from the lease: neither reads a source; the run's declaration is its only
copy of `D` (`router_ref_support.lease` builds it by hand until a reader is wired in).
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from router_ref_support import lease, reference, transport
from router_support import ROUTER, admit_step, choice_definition, fixed_definition, router_gateway
from test_candidate_result_contract import _scored_case
from test_router_prepared_result_binding import _builder, _model, _text

from screamingface_engine.benchmarks.contract import CANDIDATE_RESULT_SCHEMA_V2
from screamingface_engine.world.router_definition_set import bind_declarations


@pytest.mark.parametrize("parked", [False, True], ids=["held", "parked"])
@pytest.mark.parametrize(
    "definition",
    [
        pytest.param(fixed_definition(), id="fixed-scoring"),
        pytest.param(choice_definition(), id="choice-scoring"),
    ],
)
def test_prepared_admit_and_the_result_builder_share_one_frozen_definition(
    definition: dict[str, Any], parked: bool
) -> None:
    intent = transport(reference(definition))
    case = _scored_case(operations=[_model()])

    with bind_declarations(lease(intent, definition), terminal=True):
        accepted = json.loads(admit_step(router_gateway(), intent))["spec"]
        stored = json.loads(_text(_builder(case, parked=parked), parked=parked))

    assert stored["schema"] == CANDIDATE_RESULT_SCHEMA_V2
    assert accepted["router"] == ROUTER
    assert stored["router_definitions"] == [
        {
            "binding": accepted["router"],
            "revision": accepted["revision"],
            "definition": accepted["definition"],
        }
    ]
