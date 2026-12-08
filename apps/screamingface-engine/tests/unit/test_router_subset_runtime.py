"""Real direct and C13 execution of the approved Model-only Router subset fixture."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest
from router_block_support import QUESTION
from router_subset_support import (
    chat_models,
    expected,
    expected_gb_gd,
    fixture,
    gateway,
    router_records,
    run_direct,
    run_inline,
    run_source,
    writer_outputs,
    writer_request,
)
from router_support import envelope, model, subset_definition
from routing_support import MODELS, PUBLIC

from screamingface_engine.operation_provenance import record_step
from screamingface_engine.world import attempt_facts, connector, router_floor, router_join
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.router_floor import FloorProof
from url4.core.errors import ResolutionError
from url4.wire.subrequest import quote_prompt


@pytest.mark.parametrize(
    ("row", "fixture_name", "selector", "members", "writer"),
    [
        ("GA-member", "router_subset_ga_all", "code, math", {"code": 503, "math": 403}, "unused"),
        ("GA-synth", "router_subset_ga_all", "code, math", {"code": "4", "math": "x = 2"}, 503),
        ("GA-empty", "router_subset_ga_all", "code, math", {"code": "4", "math": "x = 2"}, ""),
        (
            "GA-order",
            "router_subset_ga_all",
            "math, code",
            {"code": "4", "math": "x = 2"},
            "written",
        ),
        (
            "GA-floor",
            "router_subset_ga_numeric_two",
            "code, math",
            {"code": "4", "math": 403},
            "unused",
        ),
        (
            "GA-floor-met",
            "router_subset_ga_numeric_one",
            "code, math",
            {"code": "4", "math": 403},
            "written",
        ),
    ],
)
def test_approved_ga_record_rows_are_published_exactly(
    row: str,
    fixture_name: str,
    selector: str,
    members: dict[str, str | int],
    writer: str | int,
) -> None:
    upstream = gateway(selector, members, writer)

    _, calls = asyncio.run(run_direct(upstream, fixture_name))

    [record] = router_records(calls)
    assert record.document() == json.loads(expected(row)["expected"]["record"])


def test_model_subset_dispatches_selected_members_and_one_checked_synthesis() -> None:
    upstream = gateway()

    value, calls = asyncio.run(run_direct(upstream, "router_subset_ga_all"))

    [record] = router_records(calls)
    wanted = json.loads(expected("GA+")["expected"]["record"])
    assert value == "written"
    assert chat_models(upstream) == [MODELS["general"], MODELS["code"], MODELS["math"], PUBLIC]
    assert writer_outputs(upstream) == "member_2: 4\nmember_3: x = 2"
    assert not {"binding", "router_floor"} & writer_request(upstream).keys()
    synthesis = next(call for call in calls if ("binding", "synthesis_1") in call.params)
    assert ("router_floor", "router_1") in synthesis.params
    assert record.document() == wanted


@pytest.mark.parametrize(
    ("members", "outputs"),
    [
        ({"code": "4", "math": "4"}, "member_2: 4\nmember_3: 4"),
        (
            {"code": "4", "math": '{"k":"é"}'},
            'member_2: 4\nmember_3: {"k": "\\u00e9"}',
        ),
    ],
)
def test_model_panel_preserves_multiplicity_and_url4_reencoding(
    members: dict[str, str], outputs: str
) -> None:
    upstream = gateway(members=members)

    value, _ = asyncio.run(run_direct(upstream, "router_subset_ga_all"))

    assert value == "written"
    assert writer_outputs(upstream) == outputs


def test_member_completion_order_does_not_change_lowest_index_failure() -> None:
    members = {"code": 503, "math": 403}
    first = gateway(members=members, after={"math": "model_2"})
    second = gateway(members=members, after={"code": "model_3"})

    first_value, first_calls = asyncio.run(run_direct(first, "router_subset_ga_all"))
    second_value, second_calls = asyncio.run(run_direct(second, "router_subset_ga_all"))

    [first_record], [second_record] = router_records(first_calls), router_records(second_calls)
    assert isinstance(first_value, ResolutionError) and isinstance(second_value, ResolutionError)
    assert first_value.code == second_value.code == "aigateway_http_503"
    assert first_record.document() == second_record.document()


def test_inline_model_subset_returns_one_closed_answer_and_record() -> None:
    upstream = gateway()

    value, accounting, calls = asyncio.run(run_inline(upstream, fixture("router_subset_ga_all")))

    assert isinstance(value, str)
    document = json.loads(value)
    assert (document["contract"], document["status"], document["answer"]) == (
        "router-answer.v1",
        "answered",
        "written",
    )
    assert document["decision"]["quorum"] == {"floor": 2, "selected": 2, "answered": 2}
    assert document["decision"]["synthesis"]["status"] == "answered"
    assert router_records(calls) == []  # C13 keeps its one JOIN record in an isolated capture.
    assert [entry.accounting and entry.accounting.request_model for entry in accounting] == [
        MODELS["general"],
        MODELS["code"],
        MODELS["math"],
        PUBLIC,
    ]


@pytest.mark.parametrize("fixture_name", ["router_subset_gb_numeric_two"])
def test_inline_vote_subset_answers_and_keeps_paid_member_accounting(fixture_name: str) -> None:
    case = expected_gb_gd("GB+")
    upstream = gateway(case["injection"]["selector_reply"], members=case["injection"]["members"])

    value, accounting, calls = asyncio.run(run_inline(upstream, fixture(fixture_name)))

    assert isinstance(value, str), value
    document = json.loads(value)
    assert (document["status"], document["answer"]) == ("answered", "4")
    assert document["decision"] == json.loads(case["expected"]["record"])
    assert chat_models(upstream) == [MODELS["general"], MODELS["code"], MODELS["math"]]
    assert [entry.accounting and entry.accounting.request_model for entry in accounting] == [
        MODELS["general"],
        MODELS["code"],
        MODELS["math"],
    ]
    assert router_records(calls) == []  # C13 keeps its one JOIN record in an isolated capture.


def test_inline_tampered_model_panel_refuses_without_writer_or_record() -> None:
    upstream = gateway()
    source = fixture("router_subset_ga_all").replace(
        "outputs: '$router_1_floor'", "outputs: 'tampered$router_1_floor'", 1
    )

    value, accounting, calls = asyncio.run(run_inline(upstream, source))

    assert isinstance(value, ResolutionError) and value.code == "benchmark_contract_error"
    assert chat_models(upstream) == [MODELS["general"], MODELS["code"], MODELS["math"]]
    assert len(accounting) == 3
    assert router_records(calls) == []


def test_inline_floor_failure_returns_closed_failure_with_billing_evidence() -> None:
    upstream = gateway(members={"code": "4", "math": 403})

    value, _, _ = asyncio.run(run_inline(upstream, fixture("router_subset_ga_numeric_two")))

    assert isinstance(value, str)
    document = json.loads(value)
    assert document["status"] == "failed"
    assert document["failure"] == {
        "phase": "synthesize",
        "code": "quorum_not_met",
        "may_have_billed": True,
    }


def test_numeric_floor_runs_only_after_one_selected_member_answered() -> None:
    upstream = gateway(members={"code": "4", "math": 403})

    value, calls = asyncio.run(run_direct(upstream, "router_subset_ga_numeric_one"))

    [record] = router_records(calls)
    assert value == "written"
    assert writer_outputs(upstream) == "member_2: 4"
    assert record.document()["quorum"] == {"floor": 1, "selected": 2, "answered": 1}
    assert [(branch.index, branch.status) for branch in record.branches] == [
        (1, "answered"),
        (2, "failed"),
    ]


def test_numeric_floor_failure_publishes_once_without_synthesis_dispatch() -> None:
    upstream = gateway(members={"code": "4", "math": 403})

    value, calls = asyncio.run(run_direct(upstream, "router_subset_ga_numeric_two"))

    [record] = router_records(calls)
    assert isinstance(value, ResolutionError)
    assert (value.code, value.permanent) == ("quorum_not_met", True)
    assert chat_models(upstream) == [MODELS["general"], MODELS["code"], MODELS["math"]]
    document = record.document()
    assert document["quorum"] == {"floor": 2, "selected": 2, "answered": 1}
    assert document["synthesis"] is None
    assert document["failure"] == {"phase": "synthesize", "code": "quorum_not_met"}


def test_well_formed_vote_subset_publishes_its_approved_record() -> None:
    case = expected_gb_gd("GB+")
    upstream = gateway(case["injection"]["selector_reply"], members=case["injection"]["members"])

    value, calls = asyncio.run(run_direct(upstream, "router_subset_gb_numeric_two"))

    assert value == "4"
    # WHY: a Vote synthesizer is the Engine-local combine, so only selector and members POST.
    assert chat_models(upstream) == [MODELS["general"], MODELS["code"], MODELS["math"]]
    [record] = router_records(calls)
    assert record.document() == json.loads(case["expected"]["record"])


def test_existing_subset_default_path_stays_byte_exact() -> None:
    upstream = gateway("unknown", members={}, writer="default-answer")

    value, calls = asyncio.run(run_direct(upstream, "router_subset_gd_default"))

    [record] = router_records(calls)
    assert value == "default-answer"
    assert record.document() == json.loads(expected_gb_gd("GD-default")["expected"]["record"])


def test_selected_subset_with_default_publishes_its_approved_record() -> None:
    upstream = gateway()

    value, calls = asyncio.run(run_direct(upstream, "router_subset_gd_default"))

    [record] = router_records(calls)
    assert value == "written"
    assert chat_models(upstream) == [MODELS["general"], MODELS["code"], MODELS["math"], PUBLIC]
    assert writer_outputs(upstream) == "member_2: 4\nmember_3: x = 2"
    # WHY: the default Model shares the synthesizer's route; only its binding tells them apart.
    assert not any(("binding", "model_4") in call.params for call in calls)
    assert record.document() == json.loads(expected_gb_gd("GD-selected")["expected"]["record"])


def test_gd_admit_reserves_unmarked_synthesizer_without_changing_default() -> None:
    definition = subset_definition(default=model(PUBLIC))
    definition["synthesizer"] = {"kind": "model", "model": model(PUBLIC)}
    spec = quote_prompt(json.dumps(envelope(definition), separators=(",", ":")))
    question = quote_prompt(QUESTION)
    source = (
        f"(question:0.0:{question}, "
        f"router_1_admit:0.0:/ensemble/router/v1/admit?binding=router_1"
        f"&q=({{input: '$question'}})!{spec}, "
        f"rogue:0.0:/{PUBLIC}?binding=synthesis_1"
        "&q=({input: '$router_1_admit.input', outputs: 'forged'})!'')!'$rogue'"
    )
    upstream = gateway()

    value, calls = asyncio.run(run_source(upstream, source))

    assert isinstance(value, ResolutionError) and value.code == "benchmark_contract_error"
    assert chat_models(upstream) == []
    assert router_records(calls) == []


def test_reserved_synthesis_without_marker_refuses_before_writer_or_publication() -> None:
    upstream = gateway()
    source = fixture("router_subset_ga_all").replace("&router_floor=router_1", "", 1)

    value, calls = asyncio.run(run_source(upstream, source))

    assert isinstance(value, ResolutionError)
    assert (value.code, value.permanent) == ("benchmark_contract_error", True)
    assert chat_models(upstream) == [MODELS["general"], MODELS["code"], MODELS["math"]]
    assert router_records(calls) == []


def test_changed_checked_panel_refuses_before_writer_or_publication() -> None:
    upstream = gateway()
    source = fixture("router_subset_ga_all").replace(
        "outputs: '$router_1_floor'", "outputs: 'tampered$router_1_floor'", 1
    )

    value, calls = asyncio.run(run_source(upstream, source))

    assert isinstance(value, ResolutionError)
    assert (value.code, value.permanent) == ("benchmark_contract_error", True)
    assert chat_models(upstream) == [MODELS["general"], MODELS["code"], MODELS["math"]]
    assert router_records(calls) == []


def test_changed_checked_question_refuses_before_writer_or_publication() -> None:
    upstream = gateway()
    source = fixture("router_subset_ga_all").replace(
        "input: '$router_1_admit.input'", "input: 'different question'", 1
    )

    value, calls = asyncio.run(run_source(upstream, source))

    assert isinstance(value, ResolutionError)
    assert (value.code, value.permanent) == ("benchmark_contract_error", True)
    assert chat_models(upstream) == [MODELS["general"], MODELS["code"], MODELS["math"]]
    assert router_records(calls) == []


def test_model_synthesizer_pre_attempt_failure_publishes_null_synthesis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = connector._attachment_parts

    async def fail_before_attempt(request):
        if request.params.get("binding") == "synthesis_1":
            raise ResolutionError("local refusal", code="aigateway_http_503", permanent=True)
        return await original(request)

    monkeypatch.setattr(connector, "_attachment_parts", fail_before_attempt)
    upstream = gateway()

    value, calls = asyncio.run(run_direct(upstream, "router_subset_ga_all"))

    [record] = router_records(calls)
    assert isinstance(value, ResolutionError) and value.code == "aigateway_http_503"
    assert chat_models(upstream) == [MODELS["general"], MODELS["code"], MODELS["math"]]
    document = record.document()
    assert document["synthesis"] is None
    assert document["failure"] == {"phase": "synthesize", "code": "aigateway_http_503"}


def test_inline_pre_attempt_synthesis_failure_keeps_prior_billing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = connector._attachment_parts

    async def fail_before_attempt(request):
        if request.params.get("binding") == "synthesis_1":
            raise ResolutionError("local refusal", code="aigateway_http_503", permanent=True)
        return await original(request)

    monkeypatch.setattr(connector, "_attachment_parts", fail_before_attempt)
    upstream = gateway()

    value, _, _ = asyncio.run(run_inline(upstream, fixture("router_subset_ga_all")))

    assert isinstance(value, str)
    document = json.loads(value)
    assert document["decision"]["synthesis"] is None
    assert document["failure"] == {
        "phase": "synthesize",
        "code": "aigateway_http_503",
        "may_have_billed": True,
    }


def test_attempt_without_fact_refuses_without_misleading_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = attempt_facts.record_attempt_fact

    def suppress_synthesizer_fact(fact) -> None:
        if fact.binding != "synthesis_1":
            original(fact)

    monkeypatch.setattr(attempt_facts, "record_attempt_fact", suppress_synthesizer_fact)
    upstream = gateway()

    value, calls = asyncio.run(run_direct(upstream, "router_subset_ga_all"))

    assert isinstance(value, ResolutionError)
    assert value.code == "benchmark_contract_error"
    assert chat_models(upstream) == [MODELS["general"], MODELS["code"], MODELS["math"], PUBLIC]
    assert router_records(calls) == []


def test_missing_terminal_receipt_refuses_after_dispatch_without_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(connector, "finish_model_synthesis", lambda checked, outcome: None)
    upstream = gateway()

    value, calls = asyncio.run(run_direct(upstream, "router_subset_ga_all"))

    assert isinstance(value, ResolutionError) and value.code == "benchmark_contract_error"
    assert chat_models(upstream) == [MODELS["general"], MODELS["code"], MODELS["math"], PUBLIC]
    assert router_records(calls) == []


def test_failed_floor_with_unexpected_proof_refuses_without_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = router_floor.floor

    def planted(call):
        try:
            return original(call)
        except RunnerRequestError:
            proof = FloorProof(2, 2, 1, 0, "0" * 64)
            record_step("floor", "router_1", proof.document(), proof)
            raise

    monkeypatch.setattr(router_floor, "floor", planted)
    upstream = gateway(members={"code": "4", "math": 403})

    value, calls = asyncio.run(run_direct(upstream, "router_subset_ga_numeric_two"))

    assert isinstance(value, ResolutionError) and value.code == "benchmark_contract_error"
    assert router_records(calls) == []


def test_join_recomputed_proof_mismatch_refuses_after_dispatch_without_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = router_join.verdict

    def changed(admission, draft):
        found = original(admission, draft)
        return replace(found, answered=found.answered - 1)

    monkeypatch.setattr(router_join, "verdict", changed)
    upstream = gateway()

    value, calls = asyncio.run(run_direct(upstream, "router_subset_ga_all"))

    assert isinstance(value, ResolutionError) and value.code == "benchmark_contract_error"
    assert chat_models(upstream) == [MODELS["general"], MODELS["code"], MODELS["math"], PUBLIC]
    assert router_records(calls) == []
