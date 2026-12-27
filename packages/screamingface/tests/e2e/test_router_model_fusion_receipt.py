"""One Router and one ordinary Model in a root Fusion, checked in what the evaluation stored.

STORY: as a researcher, I compare a Router alone with a Fusion that also asks a second Model, on
the same Case, and I read from the saved report which operation gave which answer.

The Client and the Engine are real and run in this process; the Gateway is a fake. Nothing here
needs docker. Run it by hand::

    SCREAMINGFACE_TEST_E2E=1 uv run --extra runtime pytest \
        tests/e2e/test_router_model_fusion_receipt.py -v
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from contextlib import AbstractContextManager
from functools import partial
from pathlib import Path

import pytest
from _multi_router_benchmark import EXPECTED_ANSWER, QUESTION
from _multi_router_engine import Record, Stack, require_e2e_lane, running_stack
from _multi_router_gateway import CHAT, CLASSIFY, WRITER, reply_of
from _router_model_fusion_receipt import (
    CANDIDATES,
    CLASSIFIER,
    MEMBER,
    MEMBER_OPERATION,
    cold_report,
    decision,
    evaluate,
    fusion,
    gateway_choosing,
    outputs,
    raw_outputs,
    router,
    saved_digests,
)

pytestmark = pytest.mark.e2e

Start = Callable[..., AbstractContextManager[Stack]]


@pytest.fixture
def start(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, record_property: Record) -> Start:
    """Start one isolated Engine on a fake Gateway."""

    require_e2e_lane()
    return partial(running_stack, monkeypatch, tmp_path, record_property)


@pytest.mark.parametrize("label", CANDIDATES)
def test_the_saved_fusion_gives_each_answer_to_its_own_operation(
    label: str, start: Start, tmp_path: Path
) -> None:
    chosen = CANDIDATES[label]
    gateway = gateway_choosing(label)

    with start(gateway) as stack:
        stored = evaluate(stack, [fusion()])
    [candidate] = cold_report(stored, tmp_path).candidates
    [case] = candidate.cases

    assert gateway.sent(CLASSIFY) == [CLASSIFIER]
    # INVARIANT: the two candidates the Router did not select are never called.
    assert sorted(gateway.sent(CHAT)) == sorted([chosen, MEMBER, WRITER])
    answers = {
        "op_router_1": reply_of(chosen),
        MEMBER_OPERATION: reply_of(MEMBER),
        "op_synthesis_1": EXPECTED_ANSWER,
    }
    saved = outputs(case)
    assert {operation: saved[operation] for operation in answers} == answers
    assert set(saved.values()) <= {*answers.values(), None}
    # The Engine's own bytes say the same without the Client's decoder.
    assert raw_outputs(stored.results[0]) == saved
    [synthesis] = [item for item in candidate.operations if item.id == "op_synthesis_1"]
    assert synthesis.depends_on == ("op_router_1", MEMBER_OPERATION)
    record = decision(case)
    assert (record["outcome"], record["status"]) == ("selected", "answered")
    assert [(row["label"], row["model"]) for row in record["selected"]] == [(label, chosen)]


def test_the_saved_reports_are_the_results_the_engine_run_names(
    start: Start, tmp_path: Path, record_property: Record
) -> None:
    with start(gateway_choosing("second")) as stack:
        stored = evaluate(stack, [router(), fusion()])
    cold = cold_report(stored, tmp_path)

    run = stored.run
    assert (run["id"], run["state"], run["case_count"]) == (stored.live.run_id, "complete", 1)
    assert run["benchmark"] == cold.benchmark.id
    attempts = [row["attempt_id"] for row in run["candidates"]]
    assert len(set(attempts)) == 2
    assert [candidate.attempt_id for candidate in cold.candidates] == attempts
    # INVARIANT: the Run, the Engine's result route and the Client's files hold the same bytes.
    named = [stored.reference(index) for index in range(2)]
    assert [(row["size_bytes"], row["sha256"]) for row in named] == [
        (len(result), hashlib.sha256(result).hexdigest()) for result in stored.results
    ]
    assert saved_digests() == {row["sha256"] for row in named}
    assert [candidate.to_dict() for candidate in cold.candidates] == [
        candidate.to_dict() for candidate in stored.live.candidates
    ]
    record_property("run_id", stored.run_id)
    record_property("attempt_ids", attempts)


def test_a_router_alone_and_in_a_fusion_answer_the_same_case_differently(
    start: Start, tmp_path: Path
) -> None:
    chosen = CANDIDATES["second"]
    gateway = gateway_choosing("second")

    with start(gateway) as stack:
        stored = evaluate(stack, [router(), fusion()])
    cold = cold_report(stored, tmp_path)
    [alone, fused] = cold.candidates
    [alone_case], [fused_case] = alone.cases, fused.cases

    assert (alone.name, alone.kind, fused.name, fused.kind) == (
        "alone",
        "router",
        "fused",
        "fusion",
    )
    assert alone.benchmark == fused.benchmark
    assert [(case.case_id, case.input) for case in (alone_case, fused_case)] == [(1, QUESTION)] * 2
    # Both Routers met the same evidence and chose the same Model, so only the Fusion differs.
    assert gateway.sent(CLASSIFY) == [CLASSIFIER] * 2
    assert decision(alone_case)["evidence"]["scores"] == decision(fused_case)["evidence"]["scores"]
    assert outputs(alone_case)["op_router_1"] == outputs(fused_case)["op_router_1"]
    assert {MEMBER_OPERATION, "op_synthesis_1"}.isdisjoint(outputs(alone_case))
    # The answer key holds the synthesizer's answer and not the Router's.
    assert (alone_case.output, fused_case.output) == (reply_of(chosen), EXPECTED_ANSWER)
    assert (alone.score, fused.score) == (0.0, 1.0)
    grades = [case.grade.score if case.grade else None for case in (alone_case, fused_case)]
    assert grades == [0.0, 1.0]
