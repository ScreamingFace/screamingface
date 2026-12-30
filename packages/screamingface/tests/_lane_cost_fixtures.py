"""Inputs for the unattributed-cost lane tests: one two-Router Fusion result, read four ways.

WHY the tests hold every expected number: this module only writes inputs. A total computed here
could move together with a wrong input and hide the defect.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from functools import cache
from pathlib import Path
from types import MappingProxyType

from url4 import Expression, Node, RelExpr, Source, Text, build, expr, render, src, text

import screamingface as sf
from screamingface import reports
from screamingface._core.ports import _RunOutcome
from screamingface._evaluation.benchmark import _BenchmarkResource
from screamingface._evaluation.compilation import compile_evaluation
from screamingface._evaluation.model import Candidate, _Evaluation
from screamingface._evaluation.results import _case_result, report_from_outcomes
from screamingface._results.store import ResultStore
from screamingface.discovery import BenchmarkInfo
from screamingface.report import CandidateResult, MemberResult, Usage

ENGINE_URL = "http://engine.invalid"
RUN_ID = "lane-cost-run"
STARTED = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
ENDED = datetime(2026, 12, 1, 9, 5, tzinfo=UTC)
BENCHMARK = BenchmarkInfo(id="lane-cost", revision="lane-cost-r1", case_count=2)
BENCHMARK_URL4 = render(expr(src(text("$candidate"), name="answer"), intent=text("$answer")))

# (Case, operation or "judge") -> USD. Each decimal place belongs to one role, so a call that is
# lost or counted twice changes a digit of its own.
PRICES: Mapping[tuple[int, str], str | None] = MappingProxyType(
    {
        (1, "op_selector_1"): "0.000001",
        (1, "op_model_1"): "0.000020",
        (1, "op_selector_2"): "0.000300",
        (1, "op_model_6"): "0.004000",
        (1, "op_synthesis_1"): "0.050000",
        (1, "judge"): "0.200000",
        (2, "op_selector_1"): "0.000002",
        (2, "op_model_3"): "0.000040",
        (2, "op_selector_2"): "0.000600",
        (2, "op_model_5"): "0.008000",
        (2, "op_synthesis_1"): "0.100000",
        (2, "judge"): "0.500000",
    }
)
_ROUTES = {
    "op_selector_1": "lab/pick-a",
    "op_model_1": "lab/tide",
    "op_model_3": "lab/quay",
    "op_selector_2": "lab/pick-b",
    "op_model_5": "lab/plum",
    "op_model_6": "lab/fig",
    "op_synthesis_1": "lab/writer",
    "judge": "lab/judge",
}


@dataclass(frozen=True, slots=True)
class Costs:
    """One run's cost evidence: the root total and what differs from ``PRICES``."""

    root: str | None
    changed: Mapping[tuple[int, str], str | None] = field(default_factory=dict)
    # A call served from the cache, and a call the Engine kept with no accounting at all.
    cached: frozenset[tuple[int, str]] = frozenset()
    unrecorded: frozenset[tuple[int, str]] = frozenset()
    # The second Router scores labels, so its classifier has no operation of its own (C2, C8).
    scoring: bool = False

    def price(self, case: int, call: str) -> str | None:
        return {**PRICES, **self.changed}[case, call]


# --- the Recipe -----------------------------------------------------------------------------------


def _router(name: str, classifier: sf.LLMClassifier | sf.ScoringClassifier) -> sf.Router:
    first, second, default = (
        ("tide", "dock", "quay") if name == "harbor" else ("pear", "plum", "fig")
    )
    return sf.Router(
        classifier=classifier,
        policy=sf.RoutingPolicy(
            match="best" if isinstance(classifier, sf.ScoringClassifier) else "exact"
        ),
        select="one",
        candidates={label: {"model": f"lab/{label}"} for label in (first, second)},
        default=f"lab/{default}",
        name=name,
    )


@cache
def evaluation(scoring: bool) -> _Evaluation:
    """The Evaluation the SDK compiles, which links the Candidate into the Benchmark url4."""

    second = (
        sf.ScoringClassifier("lab/score-b")
        if scoring
        else sf.LLMClassifier("lab/pick-b", labels=["pear", "plum"])
    )
    recipe = sf.Fusion(
        [
            _router("harbor", sf.LLMClassifier("lab/pick-a", labels=["tide", "dock"])),
            _router("orchard", second),
        ],
        synthesizer="lab/writer",
    )
    resource = _BenchmarkResource(info=BENCHMARK, case_count=2, url4=BENCHMARK_URL4)
    return compile_evaluation([recipe], resource, None)


def linked_candidate(scoring: bool) -> Candidate:
    (candidate,) = evaluation(scoring).candidates
    return candidate


def embedded_url4(linked_url4: str) -> str:
    """The bare Candidate url4 that a linked url4 carries as text."""

    root = build(linked_url4)
    assert isinstance(root, Expression)
    (embedded,) = (
        node.value.value
        for node in root.sources
        if isinstance(node, Source) and node.name == "candidate" and isinstance(node.value, Text)
    )
    return embedded


# --- the Router records ---------------------------------------------------------------------------


def _envelopes(node: Node) -> Iterator[Mapping[str, object]]:
    if isinstance(node, RelExpr) and node.path == "/ensemble/router/v1/admit":
        assert isinstance(node.intent, Text)
        yield json.loads(node.intent.value)
    elif isinstance(node, Source):
        yield from _envelopes(node.value)
    elif isinstance(node, Expression):
        for source in node.sources:
            yield from _envelopes(source)


@cache
def _revisions(scoring: bool) -> dict[object, object]:
    tree = build(embedded_url4(linked_candidate(scoring).url4))
    return {envelope["router"]: envelope["revision"] for envelope in _envelopes(tree)}


def _attempts(*, hit: bool = False) -> dict[str, object]:
    # INVARIANT: a cache hit reaches no provider, so nothing can be billed (C7, C8).
    return {"engine_attempts": 1, "upstream_attempts": int(not hit), "possibly_billed": not hit}


def _record(costs: Costs, case: int, number: int) -> dict[str, object]:
    """The C5 record: Router 1 selects in Case 1 and Router 2 in Case 2; the other defaults."""

    selects = case == number
    index, label = (0, "tide") if number == 1 else (1, "plum")
    scoring = costs.scoring and number == 2
    selected = {"index": index, "label": label, "model": f"lab/{label}"}
    branch: dict[str, object] = (
        {"role": "candidate", **selected}
        if selects
        else {
            "role": "default",
            "index": None,
            "label": None,
            "model": "lab/quay" if number == 1 else "lab/fig",
        }
    )
    price = costs.price(case, f"op_selector_{number}")
    return {
        "schema": "screamingface.router-decision.v1",
        "router": f"router_{number}",
        "revision": _revisions(costs.scoring)[f"router_{number}"],
        "revision_scheme": "router-definition-v1",
        "policy": {
            "type": "router-policy",
            "version": 1,
            "match": "best" if scoring else "exact",
            "select": "one",
        },
        "evidence": _scores(selects) if scoring else _labels(label if selects else None),
        "outcome": "selected" if selects else "default",
        "reason": _reason(selects, scoring),
        "selected": [selected] if selects else [],
        "unknown_labels": [] if selects or scoring else ["reef"],
        "classifier_call": {
            "binding": "router_2" if scoring else f"selector_{number}",
            "cost": None if price is None else float(price),
            **_attempts(hit=(case, f"op_selector_{number}") in costs.cached),
        },
        "branches": [{**branch, "status": "answered", "code": None, **_attempts()}],
        "quorum": None,
        "synthesis": None,
        "status": "answered",
        "failure": None,
    }


def _reason(selects: bool, scoring: bool) -> str:
    if scoring:
        return "unique_max" if selects else "tie"
    return "exact" if selects else "unknown_selected"


def _labels(label: str | None) -> dict[str, object]:
    return {
        "source": "llm",
        "labels": [] if label is None else [label],
        "unknown": ["reef"] if label is None else [],
        "parse": "unrecognized" if label is None else "ok",
    }


def _scores(selects: bool) -> dict[str, object]:
    return {
        "source": "scoring",
        "model": "lab/score-b",
        "contract": "classification-scores-v1",
        "scores": [
            {"label": "pear", "score": 0.25 if selects else 0.5},
            {"label": "plum", "score": 0.75 if selects else 0.5},
        ],
    }


# --- the Engine's result body ---------------------------------------------------------------------


def _accounting(costs: Costs, case: int, call: str) -> dict[str, object] | None:
    if (case, call) in costs.unrecorded:
        return None
    hit = (case, call) in costs.cached
    tokens = 0 if hit else 7
    return {
        "provider": "lab",
        "request_model": _ROUTES[call],
        "response_model": _ROUTES[call],
        "usage": {
            "input_tokens": tokens,
            "output_tokens": tokens,
            "cache_read_tokens": 0,
            "cache_creation_tokens": 0,
            "reasoning_tokens": 0,
            "cost_usd": costs.price(case, call),
        },
        "provider_latency_ms": 0 if hit else 11,
        "provider_attempts": 0 if hit else 1,
        "cache": {"hits": int(hit), "misses": int(not hit), "bypasses": 0, "unknown": 0},
    }


def _operations(costs: Costs, case: int) -> list[dict[str, object]]:
    calls = [call for number, call in PRICES if number == case and call != "judge"]
    operations: list[dict[str, object]] = [
        {
            "operation_id": call,
            "output": f"text of {call}",
            "finish_reason": "stop",
            "accounting": _accounting(costs, case, call),
        }
        for call in calls
        if not (costs.scoring and call == "op_selector_2")
    ]
    joins: list[dict[str, object]] = [
        {
            "operation_id": f"op_router_{number}",
            "output": "routed text",
            "finish_reason": None,
            "accounting": None,
            "router": _record(costs, case, number),
        }
        for number in (1, 2)
    ]
    return operations + joins


def _case(costs: Costs, case: int) -> dict[str, object]:
    evidence = {
        "sequence": 1,
        "producer": {"type": "model", "id": "lab/judge"},
        "valid": True,
        "outcome": "MET",
        "explanation": None,
        "raw_output": "MET",
        "metadata": {},
        "accounting": _accounting(costs, case, "judge"),
    }
    check = {
        "type": "criterion",
        "id": "judge",
        "label": "Judge",
        "evidence": [evidence],
        "outcome": "MET",
        "metadata": {},
    }
    return {
        "status": "scored",
        "case_id": case,
        "input": f"question {case}",
        "output": f"answer {case}",
        "finish_reason": "stop",
        "refusal": None,
        "stop_reason": None,
        "rounds_executed": None,
        "grade": {"method": "rubric", "score": 1.0, "metrics": {}, "checks": [check]},
        "failures": [],
        "metadata": {},
        "operations": _operations(costs, case),
    }


def _outcome(costs: Costs) -> _RunOutcome:
    body = {
        "schema": "screamingface.candidate-result.v2",
        "benchmark_id": BENCHMARK.id,
        "benchmark_revision": BENCHMARK.revision,
        "case_count": 2,
        "score": 1.0,
        "coverage": 1.0,
        "metrics": {},
        "cases": [_case(costs, case) for case in (1, 2)],
        "failures": [],
    }
    return _RunOutcome(
        run_id=RUN_ID,
        started_at=STARTED,
        completed_at=ENDED,
        result_body=json.dumps(body),
        media_type="application/json",
        root_usage=_usage(costs),
    )


def _usage(costs: Costs) -> Usage:
    return Usage(cost_usd=None if costs.root is None else Decimal(costs.root))


# --- the lanes ------------------------------------------------------------------------------------


def built(costs: Costs, *, linked: bool) -> CandidateResult:
    """A ``CandidateResult`` built from its parts, with the bare or the linked url4."""

    candidate = linked_candidate(costs.scoring)
    return CandidateResult(
        benchmark=BENCHMARK,
        attempt_id=RUN_ID,
        started_at=STARTED,
        completed_at=ENDED,
        name=candidate.name,
        kind=candidate.kind,
        url4=candidate.url4 if linked else embedded_url4(candidate.url4),
        models=candidate.models,
        operations=candidate.operations,
        score=1.0,
        coverage=1.0,
        metrics={},
        cases=tuple(_case_result(_case(costs, case)) for case in (1, 2)),
        members=tuple(
            MemberResult(
                operation_id=member.operation_id,
                name=member.name,
                kind=member.kind,
                models=member.models,
                failures=None,
                duration_ms=None,
                usage=None,
            )
            for member in candidate.members
        ),
        failures=(),
        usage=_usage(costs),
    )


def inline(costs: Costs) -> CandidateResult:
    """The live lane: the outcome body is still in memory, and the url4 is the linked one."""

    selected = evaluation(costs.scoring)
    report = report_from_outcomes(selected, ((linked_candidate(costs.scoring), _outcome(costs)),))
    (result,) = report.candidates
    return result


def save(costs: Costs, directory: Path) -> Path:
    """Save the finished run as the Client does; return the path of its result body."""

    saved = ResultStore(directory).record(
        ENGINE_URL, linked_candidate(costs.scoring), _outcome(costs)
    )
    saved.persist_inline()
    return saved.path


def reopened(directory: Path) -> CandidateResult:
    """Open the saved run through the public API, from its files alone."""

    (result,) = reports.get(RUN_ID, directory=directory).candidates
    return result
