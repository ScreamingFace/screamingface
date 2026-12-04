"""A compiled Router's kind is a report Candidate kind, so a Router run can build its result.

FEATURE: sf.Router, root ``select="one"`` slice (Unit 6, C15 kinds). ``router`` joins every closed
kind consumer that the E4c ``gate`` kind joins, the report's ``RecipeKind`` included; like a Gate,
a Router Candidate has no direct fanout members.
STORY: as a benchmark author, a finished Router run gives me a CandidateResult like any other.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from test_e4c_report import case
from test_report import benchmark

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate

_ROUTER = sf.Router(
    classifier=sf.LLMClassifier("provider/selector", labels=["general", "code"]),
    policy=sf.RoutingPolicy(match="exact"),
    select="one",
    candidates={"general": {"model": "provider/general"}, "code": {"model": "provider/code"}},
)


def _result(**overrides: Any) -> sf.CandidateResult:
    compiled = compile_candidate(_ROUTER)
    fields: dict[str, Any] = {
        "benchmark": benchmark(),
        "attempt_id": "run_router_result",
        "started_at": datetime(2026, 12, 2, 12, 0, tzinfo=UTC),
        "completed_at": datetime(2026, 12, 2, 12, 0, 1, tzinfo=UTC),
        "name": _ROUTER.name,
        "kind": compiled.kind,
        "url4": compiled.url4,
        "models": compiled.models,
        "operations": compiled.operations,
        "score": 1.0,
        "coverage": 1.0,
        "metrics": {},
        "cases": (case(1, None),),
        "members": (),
        "failures": (),
        "usage": sf.Usage(input_tokens=10, output_tokens=4, cost_usd="0.01"),
    }
    fields.update(overrides)
    return sf.CandidateResult(**fields)


def test_a_compiled_router_builds_a_router_candidate_result() -> None:
    result = _result()

    assert result.kind == "router"
    assert result.models == ("provider/general", "provider/code")


def test_a_router_candidate_result_takes_no_direct_members() -> None:
    member = sf.MemberResult(
        operation_id="op_model_1",
        name="general",
        kind="model",
        models=("provider/general",),
        failures=None,
        duration_ms=None,
        usage=None,
    )

    with pytest.raises(ValueError, match="a Router Candidate cannot contain direct fanout members"):
        _result(members=(member,))
