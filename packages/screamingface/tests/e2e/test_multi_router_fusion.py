"""Several Routers in one root Fusion, run through the public evaluation path.

STORY: as a researcher, I put several Routers side by side in one Fusion, and each of them picks
its own Model for the question before one synthesizer reads the answers.

The Client and the Engine are real and run in this process; the Gateway is a fake. Nothing here
needs docker. Run it by hand::

    SCREAMINGFACE_TEST_E2E=1 uv run --extra runtime pytest tests/e2e/test_multi_router_fusion.py -v
"""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from _multi_router_benchmark import EXPECTED_ANSWER
from _multi_router_engine import Record, Stack, require_e2e_lane, running_stack
from _multi_router_gateway import CHAT, CLASSIFY, MODELS, WRITER, FakeGateway, reply_of

import screamingface as sf

pytestmark = pytest.mark.e2e

LABELS = ("first", "second", "third")
SIBLINGS = MODELS[10:12]

Start = Callable[..., AbstractContextManager[Stack]]


@pytest.fixture
def start(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, record_property: Record) -> Start:
    """Start one isolated Engine on a fake Gateway; the IDs it gives go into the test report."""

    require_e2e_lane()
    return partial(running_stack, monkeypatch, tmp_path, record_property)


def classifier_id(number: int) -> str:
    return f"acme/classifier-{number}"


def pool(number: int) -> tuple[str, ...]:
    """Router ``number``'s three candidate models; each pool shares two with the next one."""

    return MODELS[number - 1 : number + 2]


def router(number: int) -> sf.Router:
    return sf.Router(
        classifier=sf.ScoringClassifier(classifier_id(number)),
        policy=sf.RoutingPolicy(match="best"),
        select="one",
        candidates={
            label: {"model": model} for label, model in zip(LABELS, pool(number), strict=True)
        },
        name=f"router-{number}",
    )


def fusion_of(*numbers: int, **options: Any) -> sf.Recipe:
    return sf.Fusion([router(n) for n in numbers], synthesizer=WRITER, **options)


def picks(number: int) -> int:
    """Which candidate Router ``number`` selects: no two of the first eight pick one Model."""

    return number % 3


def selected(number: int) -> str:
    return pool(number)[picks(number)]


def scores(number: int, chosen: int | None = None) -> dict[str, float]:
    best = picks(number) if chosen is None else chosen
    return {label: 0.8 if i == best else 0.1 for i, label in enumerate(LABELS)}


def gateway_for(count: int, **options: Any) -> FakeGateway:
    return FakeGateway(scores={classifier_id(n): scores(n) for n in range(1, count + 1)}, **options)


def router_records(case: sf.CaseResult) -> dict[str, Any]:
    """Operation ID -> its Router decision record, for the operations that hold one."""

    return {op.operation_id: op.router for op in case.operations or () if op.router is not None}


def details_of(error: Any) -> dict[str, Any]:
    return dict(error.details)


def synthesis_inputs(gateway: FakeGateway) -> list[str]:
    """The member answers, line by line, in the one request the synthesizer received."""

    [body] = gateway.bodies(WRITER)
    return json.loads(body["messages"][-1]["content"])["outputs"].split("\n")


@pytest.mark.parametrize("count", [3, 5, 8])
def test_each_router_classifies_once_and_runs_only_its_selected_model(
    count: int, start: Start
) -> None:
    numbers = range(1, count + 1)
    gateway = gateway_for(count)

    with start(gateway) as stack:
        case = stack.evaluate(fusion_of(*numbers))

    assert case.output == EXPECTED_ANSWER
    assert sorted(gateway.sent(CLASSIFY)) == [classifier_id(n) for n in numbers]
    # INVARIANT: an unselected candidate is never called, though a neighbour's pool holds it too.
    assert sorted(gateway.sent(CHAT)) == sorted([*(selected(n) for n in numbers), WRITER])
    assert gateway.sent(CHAT)[-1] == WRITER


@pytest.mark.parametrize("count", [3, 5, 8])
def test_each_router_keeps_its_own_decision_record(count: int, start: Start) -> None:
    numbers = range(1, count + 1)

    with start(gateway_for(count)) as stack:
        case = stack.evaluate(fusion_of(*numbers))

    records = router_records(case)
    assert set(records) == {f"op_router_{n}" for n in numbers}
    assert len({record["revision"] for record in records.values()}) == count
    for n in numbers:
        record, choice = records[f"op_router_{n}"], picks(n)
        chosen = {"index": choice, "label": LABELS[choice], "model": selected(n)}
        assert record["router"] == f"router_{n}"
        assert record["evidence"]["model"] == classifier_id(n)
        returned = {row["label"]: row["score"] for row in record["evidence"]["scores"]}
        assert returned == scores(n)
        assert (record["outcome"], record["status"]) == ("selected", "answered")
        assert [dict(row) for row in record["selected"]] == [chosen]
        assert record["classifier_call"]["binding"] == f"router_{n}"
        assert record["classifier_call"]["engine_attempts"] == 1
        [branch] = record["branches"]
        assert {key: branch[key] for key in chosen} == chosen
        assert (branch["role"], branch["status"]) == ("candidate", "answered")
        assert branch["engine_attempts"] == 1


@pytest.mark.parametrize("count", [3, 5, 8])
def test_synthesis_reads_members_in_declaration_order_when_they_finish_in_reverse(
    count: int, start: Start
) -> None:
    # One Model stands between two Routers and one ends the Fusion.
    routers = [router(n) for n in range(1, count + 1)]
    members = [routers[0], SIBLINGS[0], *routers[1:], SIBLINGS[1]]
    picked = [selected(n) for n in range(1, count + 1)]
    declared = [picked[0], SIBLINGS[0], *picked[1:], SIBLINGS[1]]
    gateway = gateway_for(count, answer_after=dict(zip(declared[:-1], declared[1:], strict=True)))

    with start(gateway) as stack:
        case = stack.evaluate(sf.Fusion(members, synthesizer=WRITER))

    assert case.output == EXPECTED_ANSWER
    assert gateway.answered == [*reversed(declared), WRITER]
    assert synthesis_inputs(gateway) == [
        f"member_{position}: {reply_of(model)}" for position, model in enumerate(declared, 1)
    ]


def test_two_routers_that_select_the_same_model_call_it_once_each(start: Start) -> None:
    shared = pool(1)[2]
    gateway = FakeGateway(
        scores={classifier_id(1): scores(1, chosen=2), classifier_id(2): scores(2, chosen=1)}
    )

    with start(gateway) as stack:
        case = stack.evaluate(fusion_of(1, 2))

    assert gateway.sent(CHAT) == [shared, shared, WRITER]
    chosen = {key: record["selected"][0]["label"] for key, record in router_records(case).items()}
    assert chosen == {"op_router_1": "third", "op_router_2": "second"}


def test_an_abstained_router_ends_a_fusion_that_needs_every_answer(start: Start) -> None:
    gateway = gateway_for(3)
    gateway.scores[classifier_id(2)] = {"first": 0.5, "second": 0.5, "third": 0.0}

    with start(gateway) as stack:
        case = stack.evaluate(fusion_of(1, 2, 3))

    assert (case.status, case.output) == ("failed", None)
    assert [failure.code for failure in case.failures] == ["quorum_not_met"]
    assert WRITER not in gateway.sent(CHAT)


def test_a_met_quorum_synthesizes_only_the_routers_that_answered(start: Start) -> None:
    gateway = gateway_for(3)
    gateway.scores[classifier_id(2)] = {"first": 0.5, "second": 0.5, "third": 0.0}

    with start(gateway) as stack:
        case = stack.evaluate(fusion_of(1, 2, 3, quorum=2))

    assert case.output == EXPECTED_ANSWER
    assert synthesis_inputs(gateway) == [
        f"member_1: {reply_of(selected(1))}",
        f"member_3: {reply_of(selected(3))}",
    ]
    assert sorted(gateway.sent(CHAT)) == sorted([selected(1), selected(3), WRITER])
    records = router_records(case)
    assert {key: record["status"] for key, record in records.items()} == {
        "op_router_1": "answered",
        "op_router_2": "abstained",
        "op_router_3": "answered",
    }
    abstained = records["op_router_2"]
    assert (abstained["outcome"], abstained["reason"]) == ("no_selection", "tie")
    assert (list(abstained["selected"]), list(abstained["branches"])) == ([], [])


def test_a_failed_router_fails_the_fusion_and_keeps_its_own_record(start: Start) -> None:
    # Router 2 fails last, so what its siblings did is settled before the Fusion ends.
    gateway = gateway_for(
        3,
        refusing=frozenset({selected(2)}),
        answer_after={selected(3): selected(1), selected(2): selected(3)},
    )

    with start(gateway) as stack:
        case = stack.evaluate(fusion_of(1, 2, 3))

    assert (case.status, case.output) == ("failed", None)
    assert WRITER not in gateway.sent(CHAT)
    record = router_records(case)["op_router_2"]
    assert record["status"] == "failed"
    assert record["failure"]["phase"] == "generate"
    assert record["evidence"]["model"] == classifier_id(2)
    [branch] = record["branches"]
    assert (branch["model"], branch["status"]) == (selected(2), "failed")
    failures = [failure.code for failure in case.failures]
    assert failures == [record["failure"]["code"]] == [branch["code"]]


@pytest.mark.parametrize(
    ("advertised", "missing"),
    [
        ((), ["router-placement-v1", "router-v1"]),
        (("router-v1",), ["router-placement-v1"]),
    ],
)
def test_an_engine_without_router_placement_is_refused_before_the_run(
    advertised: tuple[str, ...], missing: list[str], start: Start
) -> None:
    gateway = gateway_for(3)

    with start(gateway, capabilities=advertised) as stack:
        with pytest.raises(sf.EngineCapabilityError) as refused:
            stack.evaluate(fusion_of(1, 2, 3))

    assert refused.value.code == "engine_capability_missing"
    assert details_of(refused.value)["missing"] == missing
    assert ("POST", "/runs") not in stack.requests
    assert gateway.started == []


def test_one_unlisted_classifier_is_refused_before_the_run(start: Start) -> None:
    gateway = gateway_for(3, unlisted=frozenset({classifier_id(2)}))

    with start(gateway) as stack:
        with pytest.raises(sf.PlanningError) as refused:
            stack.evaluate(fusion_of(1, 2, 3))

    assert refused.value.code == "routing_profile_not_found"
    assert details_of(refused.value)["classifier"] == classifier_id(2)
    assert ("POST", "/runs") not in stack.requests
    assert gateway.started == []


@pytest.mark.parametrize("count", [3, 5, 8])
def test_the_saved_report_names_the_engine_run_and_attributes_each_router(
    count: int, start: Start, record_property: Record
) -> None:
    numbers = range(1, count + 1)

    with start(gateway_for(count)) as stack:
        live = stack.evaluate(fusion_of(*numbers))
        [report] = stack.reports
        assert report.run_id is not None
        engine_run = stack.engine_run(report.run_id)

    # The report is read from the disk, by the Run's ID, after the Engine and Client are closed.
    [candidate] = sf.reports.get(report.run_id).candidates
    [case] = candidate.cases
    [engine_candidate] = engine_run["candidates"]
    assert (engine_run["id"], engine_run["state"]) == (report.run_id, "complete")
    assert engine_candidate["attempt_id"] == candidate.attempt_id
    assert (case.case_id, case.status, case.output) == (1, live.status, EXPECTED_ANSWER)

    outputs = {op.operation_id: op.output for op in case.operations or ()}
    records = router_records(case)
    for n in numbers:
        record = records[f"op_router_{n}"]
        [branch] = record["branches"]
        assert (record["router"], branch["model"]) == (f"router_{n}", selected(n))
        assert outputs[f"op_router_{n}"] == reply_of(selected(n))
        record_property(f"router_{n}", f"{record['evidence']['model']} -> {branch['model']}")
    # INVARIANT: the outer synthesizer is an operation of its own and is no Router's branch.
    assert outputs["op_synthesis_1"] == EXPECTED_ANSWER
    assert "op_synthesis_1" not in records
    assert set(records) == {f"op_router_{n}" for n in numbers}
    record_property("synthesizer", f"op_synthesis_1 -> {WRITER}")
