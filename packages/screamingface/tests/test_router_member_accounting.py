"""Accounting of a root sf.Fusion with a sf.Router member drops only proven unopened calls (C19).

FEATURE: Router placement, the direct root Fusion member. Each member's retained record is held
to that member's own definition and calls, so it proves nothing about another Router or a sibling.
"""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from typing import Any

import _router_envelopes as env
import pytest
from _router_member_fixtures import (
    CALLS,
    ORDERS,
    SIBLING,
    WRITER,
    compiled,
    fusion,
    llm_router,
    regex_router,
    scoring_router,
    with_read,
)
from test_accounting_breakdown import accounting, replace
from test_report_panel import candidate, case

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.combine_spec import canonical_json
from screamingface._evaluation.router_member import member_envelopes
from screamingface._ui.accounting_view import case_accounting
from screamingface.case_result import CaseOperation
from screamingface.report import CandidateResult
from screamingface.url4 import _decode_candidate


def _measured(model: str) -> sf.OperationAccounting:
    return accounting("0", request_model=model)


def _call(operation: str, model: str) -> CaseOperation:
    return CaseOperation(operation, "answer", "stop", _measured(model))


def _record(name: str, number: int, *, index: int = 0) -> dict[str, Any]:
    """The decision record of the LLM Router ``name`` that opened candidate ``index``."""

    label = ("code", "math")[index]
    model = f"{name}/{label}"
    return env.decision(
        router=f"router_{number}",
        policy=dict(env.EXACT_ONE),
        evidence={"source": "llm", "labels": [label], "unknown": [], "parse": "ok"},
        reason="exact",
        selected=[{"index": index, "label": label, "model": model}],
        classifier_call=env.call(f"selector_{number}"),
        branches=[env.branch("candidate", model, index, label)],
    )


def _result(recipe: sf.Recipe, records: list[dict[str, Any]], calls: list[CaseOperation]):
    """A one-Case result whose Router records carry the revisions of their own definitions."""

    plan = compile_candidate(recipe)
    decoded = _decode_candidate(plan.url4)
    routes = {name: value.model for name, value in decoded.calls.items()}
    envelopes = member_envelopes(decoded.candidate, decoded.topology, routes)
    joins = []
    for record in records:
        envelope = envelopes[f"{record['router']}_block"]
        checked = deepcopy(record) | {
            "revision": envelope["revision"],
            "revision_scheme": envelope["revision_scheme"],
        }
        joins.append(
            CaseOperation(f"op_{record['router']}", "answer", "stop", None, router=checked)
        )
    return replace(
        candidate("panel", 1.0, cases=(replace(case(), operations=(*calls, *joins)),)),
        kind="fusion",
        url4=plan.url4,
        models=plan.models,
        operations=plan.operations,
        members=[
            sf.MemberResult(
                operation_id=item.operation_id,
                name=item.name,
                kind=item.kind,
                models=item.models,
                failures=None,
                duration_ms=None,
                usage=None,
            )
            for item in plan.members
        ],
        usage=sf.Usage(input_tokens=99, output_tokens=33, cost_usd="9"),
        run_cost_status=None,
    )


def _ids(result: CandidateResult) -> list[str]:
    return [row.operation_id for row in result.accounting.rows]


def _one_router_calls() -> list[CaseOperation]:
    return [
        _call("op_selector_1", "first/selector"),
        _call("op_model_1", "first/code"),
        _call("op_model_3", SIBLING),
        _call("op_synthesis_1", WRITER),
    ]


def test_a_members_unopened_candidate_is_no_accounting_row() -> None:
    result = _result(ORDERS["router-model"](), [_record("first", 1)], _one_router_calls())

    assert _ids(result) == ["op_selector_1", "op_model_1", "op_model_3", "op_synthesis_1"]
    generation = result.accounting.by_stage["generation"]
    assert (generation.calls, generation.usage.input_tokens) == (2, 20)
    assert "Unknown model" not in case_accounting(result)[1]


def test_each_of_two_routers_drops_only_its_own_unopened_candidate() -> None:
    calls = [
        _call("op_selector_1", "first/selector"),
        _call("op_model_1", "first/code"),
        _call("op_selector_2", "second/selector"),
        _call("op_model_4", "second/math"),
        _call("op_synthesis_1", WRITER),
    ]
    records = [_record("first", 1), _record("second", 2, index=1)]
    both = _result(ORDERS["router-router"](), records, calls)
    # A Router with no record proves nothing, and takes no proof from the other one.
    one = _result(ORDERS["router-router"](), records[1:], calls)

    assert "op_model_2" not in _ids(both) and "op_model_3" not in _ids(both)
    assert both.accounting.by_stage["generation"].calls == 2
    assert "op_model_2" in _ids(one) and "op_model_3" not in _ids(one)
    assert one.accounting.by_stage["generation"].calls is None


def test_a_missing_sibling_or_opened_call_stays_unknown() -> None:
    calls = _one_router_calls()
    result = _result(ORDERS["router-model"](), [_record("first", 1)], [calls[0], calls[3]])

    assert _ids(result) == ["op_selector_1", "op_model_1", "op_model_3", "op_synthesis_1"]
    assert result.accounting.by_stage["generation"].calls is None


@pytest.mark.parametrize(
    "change",
    [
        {"router": "router_2"},
        {"classifier_call": env.call("selector_2")},
        {"selected": [{"index": 0, "label": "code", "model": "first/other"}]},
        {"policy": dict(env.EXACT_ALL)},
    ],
    ids=["another-router", "another-classifier", "another-model", "another-policy"],
)
def test_a_record_of_another_definition_proves_nothing(change: dict[str, Any]) -> None:
    result = _result(ORDERS["router-model"](), [_record("first", 1)], _one_router_calls())
    (selected,) = result.cases
    operations = []
    for item in selected.operations or ():
        if item.router is not None:
            # WHY past the constructor: some of these records are not ones it would accept.
            object.__setattr__(item, "router", {**item.router, **change})
        operations.append(item)
    changed = replace(result, cases=(replace_operations(selected, operations),))

    assert "op_model_2" in _ids(changed)


def replace_operations(value: Any, operations: list[CaseOperation]) -> Any:
    changed = replace(value, operations=None)
    object.__setattr__(changed, "operations", tuple(operations))
    return changed


def test_an_operation_list_that_is_not_the_recipes_proves_nothing() -> None:
    result = _result(ORDERS["router-model"](), [_record("first", 1)], _one_router_calls())
    operations = tuple(
        replace(item, depends_on=("op_selector_1", "op_model_1"))
        if item.id == "op_router_1"
        else item
        for item in result.operations
    )

    assert "op_model_2" in _ids(replace(result, operations=operations))


def test_an_unreadable_url4_proves_nothing_and_fails_no_report() -> None:
    result = _result(ORDERS["router-model"](), [_record("first", 1)], _one_router_calls())
    broken = with_read(result.url4, 1, context="$router_9_block")

    with pytest.raises(ValueError, match=CALLS):
        _decode_candidate(broken)
    assert "op_model_2" in _ids(replace(result, url4=broken))


def test_a_member_default_and_no_selection_drop_what_they_never_opened() -> None:
    none = {"source": "llm", "labels": [], "unknown": ["x"], "parse": "unrecognized"}
    abstained = _record("first", 1) | {
        "evidence": none,
        "outcome": "no_selection",
        "reason": "unknown_selected",
        "unknown_labels": ["x"],
        "selected": [],
        "branches": [],
        "status": "abstained",
    }
    default = abstained | {
        "outcome": "default",
        "branches": [env.branch("default", "first/other")],
        "status": "answered",
    }
    selector, sibling = (
        _call("op_selector_1", "first/selector"),
        _call("op_model_3", SIBLING),
    )
    writer = _call("op_synthesis_1", WRITER)
    nothing = _result(ORDERS["router-model"](), [abstained], [selector, sibling, writer])
    fallback = _result(
        fusion([llm_router(default="first/other"), SIBLING]),
        [default],
        [selector, _call("op_model_3", "first/other"), _call("op_model_4", SIBLING), writer],
    )

    assert _ids(nothing) == ["op_selector_1", "op_model_3", "op_synthesis_1"]
    assert _ids(fallback) == ["op_selector_1", "op_model_3", "op_model_4", "op_synthesis_1"]


@pytest.mark.parametrize("build", [regex_router, scoring_router], ids=["regex", "scoring"])
def test_a_classifier_with_no_model_call_of_its_own_is_still_proved(
    build: Callable[[], sf.Router],
) -> None:
    changes: dict[str, Any] = (
        {
            "evidence": {"source": "regex", "labels": ["code"], "unknown": [], "parse": "ok"},
            "classifier_call": None,
        }
        if build is regex_router
        else {
            "policy": dict(env.BEST_ONE),
            "reason": "unique_max",
            "evidence": {**env.scores(0.9, 0.1), "model": "first/scores"},
            "classifier_call": env.call("router_1"),
        }
    )
    calls = [
        _call("op_model_1", "first/code"),
        _call("op_model_3", SIBLING),
        _call("op_synthesis_1", WRITER),
    ]
    result = _result(fusion([build(), SIBLING]), [_record("first", 1) | changes], calls)

    assert _ids(result) == ["op_model_1", "op_model_3", "op_synthesis_1"]


def test_an_ordinary_fusion_is_never_decoded_for_accounting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plain = _result(fusion([SIBLING, "acme/other"]), [], [])

    def decoded(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("an ordinary Fusion was decoded")

    monkeypatch.setattr("screamingface.url4._decode_candidate", decoded)

    assert _ids(plain) == ["op_model_1", "op_model_2", "op_synthesis_1"]


def test_the_member_record_is_the_canonical_definition() -> None:
    decoded = _decode_candidate(compiled(ORDERS["router-router"]()))
    routes = {name: value.model for name, value in decoded.calls.items()}

    envelopes = member_envelopes(decoded.candidate, decoded.topology, routes)

    assert list(envelopes) == ["router_1_block", "router_2_block"]
    assert '"first/code"' in canonical_json(envelopes["router_1_block"]["definition"])
    assert '"second/code"' in canonical_json(envelopes["router_2_block"]["definition"])
