"""A subset Router's executed members are operations; an unselected candidate is none (C15).

FEATURE: Router Recipe extension, C15 "Engine writer", stored operations of a subset Router (C4).
STORY: as a reader of a stored subset Router result, I find each selected member's answer and
accounting on its own `op_model_K`, as for a Fusion member, and nothing for a candidate the Router
did not select.
INVARIANT: attribution enters the member iterates `member_K` only inside a parsed `router_N_panel`
body; any other `member_K` iterate keeps its opaque meaning.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from router_subset_support import fixture, gateway, run_direct
from router_vote_support import gb_gateway
from routing_support import MODELS

from screamingface_engine.benchmarks.contract import OperationOutput
from screamingface_engine.benchmarks.operation_outputs import attribute_operation_outputs
from screamingface_engine.operation_calls import OperationCall

_ROUTER = {"op_router_1", "op_selector_1"}
# fixture, gateway, the executed members' replies by binding, the candidates never called
ROWS: dict[str, tuple[str, Callable[[], Any], dict[str, tuple[str, str]], set[str]]] = {
    "GA+": (
        "router_subset_ga_all",
        gateway,
        {"model_2": ("code", "4"), "model_3": ("math", "x = 2")},
        {"op_model_1"},
    ),
    "GA-floor-met": (
        "router_subset_ga_numeric_one",
        lambda: gateway("code"),
        {"model_2": ("code", "4")},
        {"op_model_1", "op_model_3"},
    ),
    "GD-selected": (
        "router_subset_gd_default",
        gateway,
        {"model_2": ("code", "4"), "model_3": ("math", "x = 2")},
        {"op_model_1", "op_model_4"},
    ),
    "GB+": (
        "router_subset_gb_numeric_two",
        lambda: gb_gateway("GB+"),
        {"model_2": ("code", "4"), "model_3": ("math", "4")},
        {"op_model_1"},
    ),
    "GB-gap-unselected": (
        "router_subset_gb_numeric_two",
        lambda: gb_gateway("GB-gap-unselected"),
        {"model_1": ("general", "5"), "model_3": ("math", "4")},
        {"op_model_2"},
    ),
}


def _by_id(operations: list[OperationOutput] | None) -> dict[str, OperationOutput]:
    assert operations is not None
    return {operation.operation_id: operation for operation in operations}


@pytest.mark.parametrize("row", list(ROWS))
def test_each_selected_member_that_ran_is_its_own_operation(row: str) -> None:
    name, build, members, unselected = ROWS[row]
    expression = fixture(name)

    _value, calls = asyncio.run(run_direct(build(), name))

    operations = _by_id(attribute_operation_outputs(expression, calls))
    assert set(operations) == {*_ROUTER, "op_synthesis_1", *(f"op_{b}" for b in members)}
    assert not unselected & operations.keys()
    for binding, (label, reply) in members.items():
        operation = operations[f"op_{binding}"]
        assert (operation.output, operation.finish_reason) == (reply, "stop")
        assert operation.accounting is not None
        assert operation.accounting.request_model == MODELS[label]
        assert operation.combine is None and "router" not in operation.model_fields_set


def test_a_member_iterate_outside_a_router_panel_stays_opaque() -> None:
    body = "model_1:0.0:/a?binding=model_1&q=($input)!''"
    expression = f"(x:0.0:'x', member_1:0.0:$x*({body})!'$model_1')!'$member_1'"
    call = OperationCall("/a", (("binding", "model_1"),), "A", "stop", None)

    assert attribute_operation_outputs(expression, [call]) is None
