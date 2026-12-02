"""A Router block's operations: the JOIN keeps its record, and only a model that ran is one (C15).

FEATURE: Router Recipe extension, C15 "Engine writer", stored operations. STORY: as a reader of a
stored Router result, I find the Router's completed C5 record on its JOIN operation `op_router_N`,
the selected candidate's model call as an operation of its own, and nothing for a candidate that
never ran.
INVARIANT: attribution enters a Router's named block `router_N_block` and its gated iterates
(`router_N_sel`, `router_N_cK`, `router_N_d`, `router_N_panel`), as it enters a Gate's. A
Router-free Candidate's operations keep their keys and carry no `router` key at all.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from router_block_support import block, run_block, selector_reply
from router_support import fixed_definition, llm_definition, router_gateway
from routing_support import CHAT_PATH, MODELS
from test_candidate_result_contract import _candidate, _scored_case
from test_router_result_reader import SELECTED

from screamingface_engine.benchmarks.contract import (
    CANDIDATE_RESULT_SCHEMA,
    CANDIDATE_RESULT_SCHEMA_V2,
    OperationOutput,
)
from screamingface_engine.benchmarks.operation_outputs import (
    attribute_operation_outputs,
    final_operation,
)
from screamingface_engine.operation_calls import OperationCall
from screamingface_engine.router_decision import parse_router_decision
from url4 import build, render

_MODEL_CALL = OperationCall("/a", (("binding", "model_1"),), "A", "stop", None)
_RECORD = parse_router_decision(SELECTED)
_JOIN = OperationCall("/j", (("binding", "router_7"),), "A", "stop", None)


def _c4(definition: dict[str, Any]) -> str:
    """The canonical C4 form: the Router block named `router_1_block`, its JOIN the root."""

    return render(build(f"(router_1_block:0.0:{block(definition)})!'$router_1_block'"))


def _by_id(operations: list[OperationOutput] | None) -> dict[str, OperationOutput]:
    assert operations is not None
    return {operation.operation_id: operation for operation in operations}


@pytest.mark.parametrize("definition", [fixed_definition(), llm_definition()], ids=["fixed", "llm"])
def test_an_executed_router_block_projects_its_record_and_the_selected_model_only(
    definition: dict[str, Any],
) -> None:
    gateway = router_gateway()
    gateway.script[(CHAT_PATH, MODELS["general"])] = selector_reply("code")
    expression = _c4(definition)

    value, recorded = asyncio.run(run_block(gateway, expression))

    records = [call.router for call in recorded if call.router is not None]
    assert len(records) == 1 and records[0] is not None
    record = records[0].document()
    labels = [row["label"] for row in definition["candidates"]]
    selected = f"op_model_{labels.index(record['selected'][0]['label']) + 1}"
    selector = {"op_selector_1"} if definition["classifier"]["source"] == "llm" else set()
    operations = _by_id(attribute_operation_outputs(expression, recorded))
    assert set(operations) == {"op_router_1", selected, *selector}
    assert operations["op_router_1"].model_dump(by_alias=True)["router"] == record
    assert operations[selected].output == operations["op_router_1"].output == value
    assert "router" not in operations[selected].model_dump(by_alias=True)
    assert final_operation(expression, list(operations.values())) is operations["op_router_1"]

    # The stored operations are Router-bearing: a v2 result, never a v1 one.
    case = _scored_case(operations=list(operations.values()))
    assert _candidate(schema=CANDIDATE_RESULT_SCHEMA_V2, cases=[case]).cases == [case]
    with pytest.raises(ValueError, match="carries no Router key"):
        _candidate(cases=[case])


def _router_block(iterate: str) -> str:
    """A minimal `router_7` block: one gated iterate named ``iterate`` and the JOIN `router_7`."""

    body = "model_1:0.0:/a?binding=model_1&q=($input)!''"
    return (
        "(router_7_block:0.0:(router_7_open:0.0:'x', "
        f"{iterate}:0.0:$router_7_open*({body})!'$model_1', "
        f"router_7:0.0:/j?binding=router_7&q=(${iterate})!'')!'$router_7')!'$router_7_block'"
    )


@pytest.mark.parametrize("slot", ["sel", "c0", "c12", "d", "panel"])
def test_a_call_inside_a_router_iterate_that_ran_is_an_operation(slot: str) -> None:
    calls = [_MODEL_CALL, replace(_JOIN, router=_RECORD)]

    operations = _by_id(attribute_operation_outputs(_router_block(f"router_7_{slot}"), calls))

    assert set(operations) == {"op_model_1", "op_router_7"}
    assert operations["op_model_1"].output == "A"
    assert operations["op_router_7"].router == _RECORD


@pytest.mark.parametrize("iterate", ["router_0_c0", "router_07_c0", "router_7_x", "router_7_cx"])
def test_an_iterate_outside_the_router_vocabulary_stays_opaque(iterate: str) -> None:
    operations = _by_id(attribute_operation_outputs(_router_block(iterate), [_MODEL_CALL, _JOIN]))

    assert set(operations) == {"op_router_7"}


def test_a_router_free_candidate_keeps_its_operation_keys_and_stays_v1() -> None:
    expression = "(model_1:0.0:/a?binding=model_1&q=($input)!'')!'$model_1'"

    [operation] = _by_id(attribute_operation_outputs(expression, [_MODEL_CALL])).values()

    # WHY model_fields_set: an explicit `router=None` would be a Router key, which v1 refuses.
    assert "router" not in operation.model_fields_set
    assert list(operation.model_dump(by_alias=True)) == [
        "operation_id",
        "output",
        "finish_reason",
        "accounting",
    ]
    payload = _candidate(cases=[_scored_case(operations=[operation])]).as_payload()
    assert payload["schema"] == CANDIDATE_RESULT_SCHEMA


def test_a_join_call_without_a_record_carries_no_router_key() -> None:
    operations = _by_id(
        attribute_operation_outputs(_router_block("router_7_c0"), [_MODEL_CALL, _JOIN])
    )

    assert "router" not in operations["op_router_7"].model_fields_set
