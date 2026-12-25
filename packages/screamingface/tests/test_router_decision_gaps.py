"""The parts of the link between a Gate and its Router that only one check holds (C15 rules 4d-4f).

FEATURE: Router placement, the stages after a Router. Each case changes one part of a correct
hand-built form, and one check alone refuses it, so removing that check fails its case here.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from _router_decision_fixtures import (
    READ,
    Placed,
    call,
    checked,
    gate,
    gate_node,
    model_node,
    operations,
    pipeline,
    placed,
    router_node,
    second,
    source,
    text,
    two_routers,
)
from _router_member_fixtures import DEFINITION, llm_router

import screamingface.url4 as url4
from screamingface._evaluation.router_member_accounting import _owned
from screamingface._evaluation.topology import _topology_bindings

_ROUTE = "/ensemble/branch/v1"
_OPEN = f"gate_1_open_then:0.0:{_ROUTE}/open($gate_1_decide)!'then'"
_AFTER = "gate_1_after:0.0:"
_JOIN = f"gate_1:0.0:{_ROUTE}/join"


def _one(block: str) -> Placed:
    """``router >> Model`` with ``block`` as the text of its Gate block."""

    return text(source(llm_router()), block), placed(llm_router())[1]


def _changed(old: str, new: str) -> Placed:
    block = gate(call("model_9"), "model_9")
    assert block.count(old) == 1
    return _one(block.replace(old, new))


def _refused(value: Placed) -> None:
    """The form names no Router: the call in ``then`` reads none, and no decision is found."""

    assert url4._calls(value[0])["model_9"].dependencies == ()
    with pytest.raises(ValueError, match=DEFINITION):
        checked(value)


def test_the_form_the_edits_start_from_is_accepted() -> None:
    value = _one(gate(call("model_9"), "model_9"))

    assert checked(value) == {"router_1_block": llm_router()}
    assert url4._calls(value[0])["model_9"].dependencies == ("router_1",)


# --- the three calls of the link -----------------------------------------------------------------


@pytest.mark.parametrize("step", ["after", "decide", "join"])
def test_each_call_of_the_link_is_on_its_own_route(step: str) -> None:
    _refused(_changed(f"{_ROUTE}/{step}", f"{_ROUTE}/open"))


# WHY both sides: a reader that takes the first, or the last, of two equal names is wrong on one.
_SIDES = pytest.mark.parametrize("before", [_AFTER, _JOIN], ids=["ahead", "behind"])


@_SIDES
def test_a_second_decide_call_breaks_the_link(before: str) -> None:
    extra = f"gate_1_decide:0.0:{_ROUTE}/open($gate_1_after)!'then'"

    _refused(_changed(before, f"{extra}, {before}"))


@_SIDES
def test_a_second_then_hides_the_routers_inside_it(before: str) -> None:
    candidate, topology = two_routers()
    extra = "gate_1_then:0.0:$gate_1_open_then*(model_7:0.0:/acme/x($input)!'p')!'$model_7'"
    written = url4.render(candidate)
    assert written.count(before) == 1
    sources = written.replace(before, f"{extra}, {before}")[1:].rsplit(")!'", 1)[0]
    twice = text(sources)

    with pytest.raises(ValueError, match=DEFINITION):
        checked((twice, topology))


def test_two_scopes_cannot_name_one_router() -> None:
    # Each scope is correct on its own; only the names of the two together are not.
    first = source(llm_router())
    body = f"{first}, {gate(call('model_9'), 'model_9', 2, decide=_spec_of_the_first())}"
    after = "r1:0.0:$router_1_block"
    inner = body.replace("r1:0.0:$router_2_block", after)
    tail = pipeline(gate_node(router_node(llm_router()), model_node("model_9"), 2))
    value = (
        text(first, gate(inner, "gate_2_block")),
        pipeline(gate_node(router_node(llm_router()), tail)),
    )

    with pytest.raises(ValueError, match=DEFINITION):
        checked(value)


def _spec_of_the_first() -> str:
    block = gate(call("model_9"), "model_9")
    return block.split("/decide?", 1)[1].split("!'", 1)[1].split("'", 1)[0]


# --- the edges -----------------------------------------------------------------------------------


def test_a_helper_call_of_the_gate_itself_does_not_read_the_block() -> None:
    value = _changed(_OPEN, f"{call('model_8')}, {_OPEN}")
    calls = url4._calls(value[0])

    assert (calls["model_8"].dependencies, calls["model_9"].dependencies) == ((), ("router_1",))


def test_only_an_ascii_name_is_a_reference_in_then() -> None:
    context = f"{{a: '$model_\N{ARABIC-INDIC DIGIT THREE}', b: '{READ}'}}"
    candidate, _ = _one(gate(call("model_9", context), "model_9"))

    assert url4._calls(candidate)["model_9"].dependencies == ("router_1",)


def test_only_the_join_carries_the_operations_before_a_router() -> None:
    edges = {
        name: item.operation_dependencies
        for name, item in _topology_bindings(two_routers()[1]).items()
    }
    own = ("selector_1", "model_1", "model_2", "selector_2", "model_3", "model_4")

    assert {name for name in own if {"model_8", "router_1"} & set(edges[name])} == set()
    assert (edges["router_1"][0], edges["router_2"][0]) == ("model_8", "router_1")


def test_a_repeated_join_operation_has_no_accounting_owner() -> None:
    _, topology = placed(llm_router())
    (stage,) = topology.stages
    assert stage.decision is not None and stage.decision.router is not None
    steps = operations(topology)
    (join,) = (item for item in steps if item.id == "op_router_1")

    assert _owned("router_1_block", stage.decision.router, (), steps) is not None
    for twin in (join, replace(join, depends_on=())):
        assert _owned("router_1_block", stage.decision.router, (), (*steps, twin)) is None


def test_the_second_router_text_differs_in_every_name() -> None:
    later = second(source(llm_router("second")))

    assert not any(name in later for name in ("router_1", "selector_1", "model_1:", "model_2:"))
