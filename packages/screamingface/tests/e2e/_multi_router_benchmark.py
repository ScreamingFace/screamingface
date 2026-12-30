"""A one-turn exact-match Benchmark for the multi-Router Fusion checks (not a test module).

WHY its own Benchmark: a catalogue Benchmark may ask the Candidate more than once per Case, which
would multiply the model calls these checks count. This one asks exactly once.

The Engine needs the SDK's `runtime` extra, so its modules are imported by name, when used.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from importlib import import_module
from pathlib import Path
from typing import Any

BENCHMARK_ID = "multi-router-toy"
QUESTION = "Which planet is the largest?"
EXPECTED_ANSWER = "final answer"

_CHECK_SCHEMA = "screamingface.multi-router-toy-check.v1"
_GRADE_SCHEMA = "screamingface.multi-router-toy-grade.v1"
_LABEL = "Multi-Router toy"
_ENGINE = "screamingface_engine.benchmarks"


def write_assets(root: Path) -> None:
    """One Case and its answer key under ``root``."""

    bundle = root / BENCHMARK_ID
    (bundle / "answers").mkdir(parents=True)
    (bundle / "cases.json").write_text(json.dumps([{"id": 1, "input": QUESTION}]), "utf-8")
    (bundle / "answers" / "1.json").write_text(json.dumps({"label": EXPECTED_ANSWER}), "utf-8")


def toy_benchmark() -> Any:
    """The Benchmark, registered through the Engine's own shared serving code."""

    definition = import_module(f"{_ENGINE}.definition")
    serving = import_module(f"{_ENGINE}.shared_grading.serving")
    revision: str = serving.compute_benchmark_revision(BENCHMARK_ID, "v1")
    served = serving.ServedBenchmark(
        benchmark_id=BENCHMARK_ID,
        label=_LABEL,
        revision=revision,
        declared_case_count=1,
        preflight=_preflight,
        build_public_cases=_public_cases,
        check=_check,
        build_case_grade=_case_grade,
        reduce=_reduce,
    )

    def install(node: Any, assets: Path) -> None:
        serving.install_benchmark(node, assets / BENCHMARK_ID, served)

    return definition.Benchmark(
        id=BENCHMARK_ID,
        title=_LABEL,
        description="One question, graded by exact match.",
        revision=revision,
        case_count=1,
        build=lambda selection: _protocol(served.routes, selection),
        declaration=definition.BenchmarkDeclaration(
            failure_policy="withhold", interaction="single_shot", difficulty="easy"
        ),
        install=install,
    )


def _protocol(routes: Any, selection: Any) -> Any:
    url4 = import_module("url4")
    definition = import_module(f"{_ENGINE}.definition")
    protocol = import_module(f"{_ENGINE}.protocol")
    selected = import_module(f"{_ENGINE}.selection").CaseSelection.coerce(selection)
    checked = url4.expr(
        url4.src(
            url4.RelExpr(
                path=routes.check,
                context=url4.render(url4.struct({"answer": "$candidate_invocation"})),
                intent=url4.Text("$item.case_id"),
            ),
            name="record",
            weight=0.0,
        ),
        url4.src(
            url4.RelExpr(
                path=routes.case_evaluation,
                context=url4.render(url4.struct({"attempt_1": "$record"})),
                intent=url4.Text("$item.case_id"),
            ),
            name="case_evaluation",
            weight=0.0,
        ),
        intent=url4.Text("$case_evaluation"),
    )
    return protocol.build_evaluation_protocol(
        cases_route=routes.cases,
        case_evaluation=protocol.preserve_candidate_outcome(
            candidate_invocation=definition.candidate(
                "$item.input",
                case_id="$item.id",
                case_index="$index",
                case_count=str(selected.count),
                web_search=False,
            ),
            grading=checked,
            case_id="$item.id",
        ),
        selected_case_count=selected,
        available_case_count=1,
        aggregate_route=routes.aggregate,
    )


def _answer_key(root: Path, case_id: int) -> dict[str, Any] | None:
    path = root / "answers" / f"{case_id}.json"
    return json.loads(path.read_text("utf-8")) if path.is_file() else None


def _preflight(root: Path, case_ids: tuple[int, ...]) -> None:
    serving = import_module(f"{_ENGINE}.shared_grading.serving")
    serving.benchmark_preflight(root, case_ids, label=_LABEL, load_answer=_answer_key)


def _public_cases(root: Path, rows: list[Any]) -> list[dict[str, Any]]:
    return [{"id": row["id"], "case_id": str(row["id"]), "input": row["input"]} for row in rows]


def _check(root: Path) -> Any:
    endpoints = import_module(f"{_ENGINE}.grading_endpoints")
    serving = import_module(f"{_ENGINE}.shared_grading.serving")

    def check(request: Any) -> str:
        payload = endpoints.json_object(request.context, f"{_LABEL} check")
        reply = endpoints.candidate_answer(payload["answer"])
        record = serving.candidate_record(
            reply,
            schema=_CHECK_SCHEMA,
            case_id=endpoints.positive_case_id(request.intent),
            verdict={"answer": reply.text or ""},
            tail={"answer_output": reply.text},
        )
        return endpoints.compact_json(record)

    return check


def _case_grade(case_id: int, attempts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {"schema": _GRADE_SCHEMA, "case_id": case_id, "attempts": [dict(a) for a in attempts]}


def _decode(grading: object, expected_case_id: int) -> dict[str, Any]:
    if not isinstance(grading, Mapping) or grading.get("schema") != _GRADE_SCHEMA:
        raise ValueError(f"Case evaluation must carry schema {_GRADE_SCHEMA}")
    if grading.get("case_id") != expected_case_id:
        raise ValueError("Case evaluation belongs to another Case")
    case_records = import_module(f"{_ENGINE}.case_records")
    attempt = grading["attempts"][0]
    return {
        "case": {
            "status": attempt.get("status"),
            "output": attempt.get("answer_output"),
            "finish_reason": attempt.get("finish_reason"),
            "refusal": attempt.get("refusal"),
            "execution": attempt.get("execution"),
            "operations": attempt.get("operations"),
            **case_records.abstain_mark(attempt),
            "metadata": {},
        },
        "attempt": dict(attempt),
    }


async def _grade(request: Any) -> Any:
    aggregation = import_module(f"{_ENGINE}.shared_grading.benchmark_aggregation")
    answer = str(request.row["attempt"].get("answer") or "")
    met = answer == str(request.material["label"])
    evidence = {
        "sequence": 1,
        "producer": {"type": "deterministic", "id": "toy/exact-match"},
        "valid": True,
        "outcome": "PASS" if met else "FAIL",
        "raw_output": answer,
        "metadata": {},
        "accounting": None,
    }
    check = {
        "type": "exact",
        "id": "1",
        "label": "the answer matches the key",
        "outcome": "MET" if met else "UNMET",
        "evidence": [evidence],
        "metadata": {},
    }
    return aggregation.CaseGradeOutcome(score=1.0 if met else 0.0, metrics={}, checks=[check])


def _accuracy(cases: Sequence[Any]) -> Any:
    aggregation = import_module(f"{_ENGINE}.aggregation")
    scores = [case.grade.score or 0.0 for case in cases if case.grade is not None]
    return aggregation.CandidateScore(score=sum(scores) / len(cases), metrics={})


def _reduce(
    raw: str,
    root: Path,
    *,
    benchmark_id: str,
    benchmark_revision: str,
    case_ids: tuple[int, ...],
) -> Any:
    aggregation = import_module(f"{_ENGINE}.shared_grading.benchmark_aggregation")
    grades = import_module(f"{_ENGINE}.shared_grading.case_grades")
    path = aggregation.BenchmarkAggregation(
        reader=grades.CaseGradeReader(
            benchmark_label=_LABEL, error_type=ValueError, decode_case_grade=_decode
        ),
        grade_case=_grade,
        failure_messages={
            "missing_answer_asset": "the answer key for this Case is missing",
            "missing_case_row": "no evaluation row for this Case reached the aggregate",
            "case_error": "the Case ended in an error instead of an evaluation",
        },
        method="exact_match",
        grading_failure_code="toy_grading_failed",
        grading_failure_message="the checker could not grade this Case",
        missing_material_code="missing_answer_asset",
        failure_policy="withhold",
    )
    return path.aggregate_result(
        raw,
        benchmark_id=benchmark_id,
        benchmark_revision=benchmark_revision,
        selected_cases=grades.read_selected_cases(
            root, case_ids, benchmark_label=_LABEL, error_type=ValueError
        ),
        grading_material=lambda case_id: _answer_key(root, case_id),
        scorer=_accuracy,
        case_metadata=None,
    )
