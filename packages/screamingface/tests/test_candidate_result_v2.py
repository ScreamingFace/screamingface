"""Strict inline reading of the versioned Router-bearing Candidate result contract."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any, cast

import pytest

from screamingface._core.ports import _RunOutcome
from screamingface._evaluation.model import _compiled_candidate, _compiled_operation
from screamingface._evaluation.results import report_from_url4_outcome
from screamingface._results.result_contract import profile_stream
from screamingface.errors import ExecutionError
from screamingface.report import CandidateResult

V1 = "screamingface.candidate-result.v1"
V2 = "screamingface.candidate-result.v2"
_T = datetime(2026, 11, 29, tzinfo=UTC)
_FIXTURE = (
    Path(__file__).parents[3]
    / "apps/screamingface-engine/tests/unit/data/combine_contract/router_record_cases.json"
)


def _router_parts() -> tuple[dict[str, Any], dict[str, Any]]:
    fixture = json.loads(_FIXTURE.read_text())
    definition = fixture["definitions"]["v1"]
    record = json.loads(fixture["records"]["selected"])
    record["revision"] = definition["revision"]
    row = {
        "binding": "router_7",
        "revision": definition["revision"],
        "definition": definition["definition"],
    }
    return record, row


def _body(*, schema: str = V2, operation_router: object = ..., definitions: object = ...) -> dict:
    from recovery_fixtures import large_report

    source = large_report(1)
    case = source.candidates[0].cases[0].to_dict()
    record, row = _router_parts()
    operation: dict[str, object] = {
        "operation_id": "op_router_7",
        "output": "",
        "finish_reason": "stop",
        "accounting": None,
    }
    if operation_router is ...:
        operation["router"] = record
    elif operation_router is not None:
        operation["router"] = operation_router
    elif operation_router is None:
        operation["router"] = None
    case["operations"] = [operation]
    body = {
        "schema": schema,
        "benchmark_id": source.benchmark.id,
        "benchmark_revision": source.benchmark.revision,
        "case_count": 1,
        "score": 1.0,
        "coverage": 1.0,
        "metrics": {},
        "failures": [],
        "cases": [case],
    }
    if definitions is ...:
        body["router_definitions"] = [row]
    elif definitions is not None:
        body["router_definitions"] = definitions
    return body


def _candidate():
    return _compiled_candidate(
        name="router",
        kind="model",
        models=("demo",),
        url4="(@)!'hello'",
        operations=(
            _compiled_operation(
                id="op_router_7", kind="router", label="Router answer", depends_on=()
            ),
        ),
    )


def _read(text: str):
    outcome = _RunOutcome(
        run_id="run_router",
        started_at=_T,
        completed_at=_T,
        result_body=text,
        media_type="application/json",
        root_usage=None,
    )
    return report_from_url4_outcome(_candidate(), outcome).candidates[0]


def _json(body: dict) -> str:
    return json.dumps(body, separators=(",", ":"), ensure_ascii=True)


def test_v2_retains_immutable_router_values_and_exports_them_additively() -> None:
    candidate = _read(_json(_body()))
    operation = cast(Any, candidate.cases[0].operations)[0]

    assert candidate.router_definitions[0]["binding"] == "router_7"
    assert operation.router["router"] == "router_7"
    exported: Any = candidate.to_dict()
    assert exported["router_definitions"] == [_router_parts()[1]]
    assert exported["cases"][0]["operations"][0]["router"]["router"] == "router_7"
    definition: Any = candidate.router_definitions[0]
    router: Any = operation.router
    with pytest.raises(TypeError):
        definition["binding"] = "router_8"
    with pytest.raises(TypeError):
        router["router"] = "router_8"


def test_retained_router_values_round_trip_through_public_constructors() -> None:
    candidate = _read(_json(_body()))
    operation = cast(Any, candidate.cases[0].operations)[0]

    rebuilt_operation = replace(operation)
    rebuilt_candidate = CandidateResult(
        benchmark=candidate.benchmark,
        attempt_id=candidate.attempt_id,
        started_at=candidate.started_at,
        completed_at=candidate.completed_at,
        name=candidate.name,
        kind=candidate.kind,
        url4=candidate.url4,
        models=candidate.models,
        operations=candidate.operations,
        score=candidate.score,
        coverage=candidate.coverage,
        metrics=candidate.metrics,
        cases=candidate.cases,
        members=candidate.members,
        failures=candidate.failures,
        usage=candidate.usage,
        router_definitions=candidate.router_definitions,
    )

    assert rebuilt_operation.router == operation.router
    assert rebuilt_candidate.router_definitions == candidate.router_definitions


@pytest.mark.parametrize(
    "mutate",
    [
        lambda text: "\ufeff" + text,
        lambda text: text.replace('"metadata":{', '"metadata":{"bad":"\\ud800",', 1),
        lambda text: text.replace('"metadata":{', '"metadata":{"bad":NaN,', 1),
        lambda text: text.replace('"metadata":{', '"metadata":{"bad":1e500,', 1),
        lambda text: text.replace(
            '"status":"answered"', '"status":"answered","status":"answered"', 1
        ),
        lambda text: text + " null",
    ],
    ids=("bom", "surrogate", "nan", "overflow", "duplicate", "trailing"),
)
def test_v2_refuses_each_raw_profile_violation(mutate) -> None:
    with pytest.raises(ExecutionError):
        _read(mutate(_json(_body())))


def test_v2_contract_is_order_independent() -> None:
    body = _body()
    ordered = {key: body[key] for key in sorted(body)}

    candidate = _read(_json(ordered))

    assert candidate.router_definitions[0]["binding"] == "router_7"


@pytest.mark.parametrize("router", [None, {"bad": True}])
def test_v1_refuses_a_router_key_even_when_it_would_collapse_or_fail_later(router) -> None:
    with pytest.raises(ExecutionError, match="v1.*Router"):
        _read(_json(_body(schema=V1, operation_router=router, definitions=None)))


def test_v1_refuses_a_written_router_copy_hidden_by_a_later_null() -> None:
    text = _json(_body(schema=V1, operation_router=None, definitions=None))
    text = text.replace('"router":null', '"router":{"hidden":true},"router":null', 1)

    with pytest.raises(ExecutionError, match="v1.*Router"):
        _read(text)


def test_v2_requires_at_least_one_router_key() -> None:
    body = _body(schema=V2, operation_router=..., definitions=None)
    del body["cases"][0]["operations"][0]["router"]

    with pytest.raises(ExecutionError):
        _read(_json(body))


@pytest.mark.parametrize("definitions", [[], None], ids=("empty", "null"))
def test_v2_requires_nonempty_router_content(definitions: object) -> None:
    body = _body(definitions=[])
    del body["cases"][0]["operations"][0]["router"]
    body["router_definitions"] = definitions

    with pytest.raises(ExecutionError):
        _read(_json(body))


def test_v2_rejects_present_null_router_definitions_with_an_operation_record() -> None:
    body = _body()
    body["router_definitions"] = None

    with pytest.raises(ExecutionError, match="router_definitions"):
        _read(_json(body))


@pytest.mark.parametrize("attempt", [False, True], ids=("case", "attempt"))
def test_raw_profile_finds_operation_only_router_data(attempt: bool) -> None:
    body = _body(definitions=None)
    if attempt:
        case = body["cases"][0]
        operation = case.pop("operations")[0]
        case["attempts"] = [{"operations": [operation]}]

    profile = profile_stream(BytesIO(_json(body).encode()))

    assert profile.contract == V2
    assert profile.has_router is True


def test_raw_profile_does_not_treat_metadata_router_as_structural() -> None:
    body = _body(schema=V1, operation_router=..., definitions=None)
    del body["cases"][0]["operations"][0]["router"]
    body["cases"][0]["metadata"] = {"router": {"not": "structural"}}

    profile = profile_stream(BytesIO(_json(body).encode()))

    assert profile.contract == V1
    assert profile.has_router is False


def test_v2_checks_definition_and_record_revisions() -> None:
    body = _body()
    body["router_definitions"][0]["revision"] = "sha256:" + "0" * 64

    with pytest.raises(ExecutionError, match="router_definitions"):
        _read(_json(body))


def test_v2_retains_a_router_record_on_an_attempt_operation() -> None:
    body = _body()
    case = body["cases"][0]
    operation = case.pop("operations")[0]
    attempt = {
        "attempt": 1,
        "status": case["status"],
        "output": case["output"],
        "finish_reason": case["finish_reason"],
        "refusal": case["refusal"],
        "grade": case["grade"],
        "failures": [],
        "operations": [operation],
    }
    case["attempts"] = [attempt, {**attempt, "attempt": 2, "operations": []}]

    candidate = _read(_json(body))
    attempts = cast(Any, candidate.cases[0].attempts)

    assert candidate.cases[0].operations is None
    assert attempts[0].operations[0].router["router"] == "router_7"


def test_v1_without_router_fields_keeps_legacy_nested_duplicate_behavior() -> None:
    body = _body(schema=V1, definitions=None)
    del body["cases"][0]["operations"][0]["router"]
    text = _json(body).replace('"metadata":{', '"metadata":{"legacy":1,"legacy":2,', 1)

    candidate = _read(text)

    assert candidate.cases[0].metadata["legacy"] == 2
