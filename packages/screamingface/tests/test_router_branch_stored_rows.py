"""A root sf.Gate takes no stored Router row, whichever branch holds the Router (C15 rule 4g).

FEATURE: Router placement, the Gate branch; the accounting of a run whose Router is inline.
STORY: as a reader of a saved run, I see which calls the Router of the taken branch never opened;
a stored prepared Router in a branch is refused, not half read.
INVARIANT: the right row of a prepared ADMIT proves it under a root Pipeline or Fusion, so only the
root kind refuses it here. The root is the one of the url4: a result that states another kind
proves no call unopened.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable, Sequence
from copy import deepcopy
from typing import Any

import _router_envelopes as env
import pytest
import test_router_accounting_prepared_reference_refusals as root
from _router_branch_fixtures import OTHER, VALID, branch_url4
from _router_fixtures import replayed
from _router_member_fixtures import DEFINITION, compiled, llm_router, with_top
from _stored_member_fixtures import Row, Stored, admit_text, row_of, stored, stored_case
from test_accounting_breakdown import replace
from test_report_panel import candidate
from test_report_panel import case as graded_case
from test_router_stage_stored_rows import READERS, RULES, _refusal, _stray
from test_router_stage_stored_rows import _case as stage_case

import screamingface as sf
from screamingface._evaluation.router_member_accounting import candidate_router_plan
from screamingface._evaluation.router_reference import inline_router_url4
from screamingface._evaluation.topology import _SOURCE_NAME
from screamingface.case_result import CaseOperation

offline = root.offline
no_io = root.no_io
_BOTH = pytest.mark.parametrize("reader", sorted(READERS))
FIRST, SECOND = "router_1", "router_2"

# The Candidate and its prepared Routers; any other Router of it stays inline.
CASES: dict[str, tuple[str, tuple[str, ...]]] = {
    "then": ("input-then", (FIRST,)),
    "otherwise": ("input-otherwise", (FIRST,)),
    "both": ("input-both", (FIRST, SECOND)),
    "prepared-then-inline": ("input-both", (FIRST,)),
    "inline-then-prepared": ("input-both", (SECOND,)),
    "vote": ("vote", (FIRST,)),
    "panel-then": ("panel-then", (FIRST,)),
    "panel-otherwise": ("panel-otherwise", (FIRST,)),
    "inner-gate": ("inner-then", (FIRST,)),
    "last-tier": ("cascade-last", (FIRST,)),
}
_EACH = pytest.mark.parametrize("case", sorted(CASES))


@functools.cache
def _case(name: str) -> Stored:
    url4, joins = CASES[name]
    return stored(branch_url4(url4), joins)


@_BOTH
@_EACH
def test_a_prepared_branch_is_refused_with_its_own_rows(
    case: str, reader: str, no_io: None
) -> None:
    value = _case(case)
    assert READERS[reader](value.inline, ())

    assert _refusal(reader, value.url4, value.rows) == (DEFINITION, RULES)


@_BOTH
@_EACH
def test_a_prepared_branch_with_no_row_is_refused(case: str, reader: str, no_io: None) -> None:
    assert _refusal(reader, _case(case).url4, ())[0] == DEFINITION


@_BOTH
@pytest.mark.parametrize("name", ["input-then", "input-otherwise", "panel-otherwise"])
def test_a_row_beside_an_inline_branch_is_refused(name: str, reader: str, no_io: None) -> None:
    url4 = branch_url4(name)

    for row in (row_of(url4, FIRST), _stray()[1]):
        assert _refusal(reader, url4, [row]) == (DEFINITION, RULES)


# --- the kind a result states and the root of its url4 --------------------------------------------

# WHY by hand: a result can state any of these kinds beside any url4.
KINDS = ("corrective_loop", "fusion", "gate", "model", "pipeline", "router", "self_corrective")
_KIND = pytest.mark.parametrize("kind", KINDS)

# The roots whose stored row proves their Router.
PROVED: dict[str, Callable[[], Stored]] = {
    "fusion": lambda: stored_case("one-beside-a-model"),
    "pipeline": lambda: stage_case("alone"),
    "router": lambda: stored(compiled(llm_router()), (FIRST,)),
}


@_KIND
@_EACH
def test_the_accounting_rebuilds_no_prepared_branch(case: str, kind: str, no_io: None) -> None:
    value = _case(case)

    assert inline_router_url4(kind, value.url4, value.rows) is None


@_KIND
@pytest.mark.parametrize("root_kind", sorted(PROVED))
def test_a_row_proves_a_router_under_the_kind_of_its_root_only(
    root_kind: str, kind: str, no_io: None
) -> None:
    value = PROVED[root_kind]()

    rebuilt = inline_router_url4(kind, value.url4, value.rows)

    assert rebuilt == (value.inline if kind == root_kind else None)


@pytest.mark.parametrize("kind", sorted(PROVED))
def test_a_text_with_no_metadata_proves_no_pipeline_and_has_no_plan(kind: str) -> None:
    value = PROVED[kind]()
    operations = replayed(value.inline).candidate.operations
    bare = with_top(value.url4, lambda sources: [s for s in sources if s.name != _SOURCE_NAME])

    rebuilt = inline_router_url4(kind, bare, value.rows)

    assert (rebuilt is None) == (kind == "pipeline")
    assert candidate_router_plan(kind, rebuilt or bare, operations).routers == ()


@_KIND
@pytest.mark.parametrize("root_kind", ["gate", *sorted(PROVED)])
def test_a_router_has_a_plan_under_the_kind_of_its_root_only(root_kind: str, kind: str) -> None:
    url4 = branch_url4("input-then") if root_kind == "gate" else PROVED[root_kind]().inline

    plan = candidate_router_plan(kind, url4, replayed(url4).candidate.operations)

    assert len(plan.routers) == (1 if kind == root_kind else 0)


_MEMBER = sf.MemberResult(
    operation_id="op_model_3",
    name="other",
    kind="model",
    models=(OTHER,),
    failures=None,
    duration_ms=None,
    usage=None,
)


def _rows_of(kind: str, url4: str, rows: Sequence[Row]) -> list[str]:
    """The accounting rows of a result whose Router opened ``op_model_1`` and not ``op_model_2``."""

    inline = branch_url4("input-then")
    compiled_twin = replayed(inline).candidate
    calls = [
        CaseOperation(item.id, "answer", "stop", None)
        for item in compiled_twin.operations
        if item.kind != "router" and item.id != "op_model_2"
    ]
    operations = (*calls, _record(inline, 1, "first"))
    result = replace(
        candidate("branch", 1.0, cases=(replace(graded_case(), operations=operations),)),
        kind=kind,
        url4=url4,
        models=compiled_twin.models,
        operations=compiled_twin.operations,
        router_definitions=rows,
        # WHY: a result of the kind ``fusion`` is refused without a direct member.
        members=[_MEMBER] if kind == "fusion" else [],
    )
    return [row.operation_id for row in result.accounting.rows if row.stage != "grading"]


# WHY four kinds: a result of any other kind has one call, or no row for a call of its loop.
@pytest.mark.parametrize("kind", ["fusion", "gate", "pipeline", "router"])
def test_a_report_keeps_every_call_its_rows_do_not_prove_unopened(kind: str, no_io: None) -> None:
    value = _case("then")
    every = ["op_selector_1", "op_model_1", "op_model_2", "op_model_3"]

    assert sorted(_rows_of(kind, value.url4, value.rows)) == sorted(every)
    # The control: the inline twin proves the call unopened, and only as the Gate it is.
    proved = {"op_model_2"} if kind == "gate" else set()
    assert set(_rows_of(kind, value.inline, ())) == set(every) - proved


# --- the calls that a Router of a branch never opened --------------------------------------------


def _record(url4: str, number: int, name: str) -> CaseOperation:
    """The checked record of the LLM Router ``name`` that opened its first candidate, ``code``."""

    envelope = json.loads(admit_text(url4, f"router_{number}"))
    model = f"{name}/code"
    value = env.decision(
        router=f"router_{number}",
        policy=dict(env.EXACT_ONE),
        evidence={"source": "llm", "labels": ["code"], "unknown": [], "parse": "ok"},
        reason="exact",
        selected=[{"index": 0, "label": "code", "model": model}],
        classifier_call=env.call(f"selector_{number}"),
        branches=[env.branch("candidate", model, 0, "code")],
    )
    checked: dict[str, Any] = deepcopy(value) | {
        "revision": envelope["revision"],
        "revision_scheme": envelope["revision_scheme"],
    }
    return CaseOperation(f"op_router_{number}", "answer", "stop", None, router=checked)


# The Candidate, the taken Router, and the one call its record proves unopened.
UNOPENED: dict[str, tuple[int, str, str]] = {
    "input-then": (1, "first", "op_model_2"),
    "input-otherwise": (1, "first", "op_model_3"),
    "panel-then": (1, "first", "op_model_5"),
    "panel-otherwise": (1, "first", "op_model_5"),
    "inner-then": (1, "first", "op_model_3"),
}


@pytest.mark.parametrize("name", sorted(UNOPENED))
def test_the_record_of_a_branch_router_proves_its_unopened_candidate(name: str) -> None:
    number, router, unopened = UNOPENED[name]
    url4 = branch_url4(name)
    operations = replayed(url4).candidate.operations
    records = [
        CaseOperation(item.id, "answer", "stop", None)
        for item in operations
        if item.kind != "router" and item.id != unopened
    ]

    plan = candidate_router_plan("gate", url4, operations)

    assert plan.proven_unopened([*records, _record(url4, number, router)]) == {unopened}
    assert plan.proven_unopened(records) == frozenset()


@pytest.mark.parametrize("name", sorted(VALID))
def test_each_router_of_a_branch_has_its_plan(name: str) -> None:
    url4 = branch_url4(name)

    plan = candidate_router_plan("gate", url4, replayed(url4).candidate.operations)

    assert len(plan.routers) == url4.count("_admit:0.0:/ensemble/router/v1/admit?") > 0
