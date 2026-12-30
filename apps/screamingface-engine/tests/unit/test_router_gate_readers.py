"""The Gate runtime reads a placed Router from its completed C5 record (C18, Unit 7).

FEATURE: Router Recipe extension, placement. A Router that is a Gate branch's terminal, or the
decision call of the panel Gate that guards the stages after it in a Pipeline, ends as its JOIN's
completed C5 record says, never as its JOIN text (`""` for an abstention).
STORY: as a Recipe author, a Router that abstained inside a Gate branch or before later Pipeline
stages makes the Case abstain with the Router's own reason and opens nothing after it; a missing or
foreign record fails the Case as a contract error instead of reading as an answer.
WHY the real endpoints over recorded calls: DECIDE and JOIN are pure given their context and the
recorded calls of the Case scope (branch-core D11), so a call list is the whole input.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping
from typing import Any

import pytest
from router_decision_support import EXACT_ALL, SCORING, attempts, llm_evidence, record_document

from screamingface_engine.operation_calls import OperationCall, capture_operation_calls
from screamingface_engine.router_decision import RouterDecision, parse_router_decision
from screamingface_engine.world import branch
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.router_member import member
from screamingface_engine.world.router_steps import ROUTER_JOIN_ROUTE, StepCall, compact_json
from url4.core.errors import ResolutionError
from url4.peer.server import Request

_ROUTER = "router_1"
_BOUND = (("binding", _ROUTER),)
_TIE = {**SCORING, "scores": [{"label": "code", "score": 0.5}, {"label": "chit", "score": 0.5}]}
_KEYWORDS = json.dumps(
    {
        "summary": {"chars": 4, "sha256": "0" * 16},
        "sel_1": {"labels": ["math"], "matched": ["math"]},
    }
)
_EVIDENCE: Any = object()  # WHY any value: the reader refuses an evidence field's presence


def _record(**changes: Any) -> RouterDecision:
    """A completed C5 record through the real reader (answered, scoring, best/one by default)."""
    return parse_router_decision(compact_json(record_document(**changes)))


def _subset_vote_abstained() -> RouterDecision:
    """A selected subset whose vote synthesis abstained `no_votes` (an abstained synthesis)."""
    members = [(1, "math", "acme/math"), (0, "code", "acme/coder")]
    unbilled = attempts(upstream=0, billed=False)
    return _record(
        policy=EXACT_ALL,
        evidence=llm_evidence(["math", "code"], [], "ok"),
        reason="exact",
        selected=[{"index": i, "label": label, "model": name} for i, label, name in members],
        unknown_labels=[],
        classifier_call={"binding": "selector_1", "cost": 0.0001, **unbilled},
        branches=[
            {
                "role": "candidate",
                "index": i,
                "label": label,
                "model": name,
                "status": "answered",
                "code": None,
                **unbilled,
            }
            for i, label, name in members
        ],  # fmt: skip
        quorum={"floor": 1, "selected": 2, "answered": 2},
        synthesis={"kind": "vote", "status": "abstained", "reason": "no_votes", "code": None},
        status="abstained",
    )


_ANSWERED = _record()
_NO_SELECTION = _record(
    evidence=_TIE, outcome="no_selection", reason="tie", selected=[], branches=[],
    status="abstained",
)  # fmt: skip
_ABSTAINED = {"no_selection": (_NO_SELECTION, "no_selection"),
              "subset_vote": (_subset_vote_abstained(), "no_votes")}  # fmt: skip
_FAILED = _record(
    evidence=None, outcome="failed", reason=None, selected=[], unknown_labels=[], branches=[],
    status="failed", failure={"phase": "classify", "code": "aigateway_http_503"},
)  # fmt: skip


def _join_call(output: str, record: Any = _ANSWERED, **changes: Any) -> OperationCall:
    """One call as the Router's JOIN publishes it (`record_router_call`): no accounting."""
    call = OperationCall(ROUTER_JOIN_ROUTE, _BOUND, output, "stop", None, router=record)
    return dataclasses.replace(call, **changes)


def _model_call(binding: str, output: str) -> OperationCall:
    return OperationCall("/prov/m", (("binding", binding),), output, "stop", None)


def _branch_spec() -> dict[str, Any]:
    """An input Gate whose then branch is a recipe ending in the Router (a Gate branch)."""
    return {
        "schema": "screamingface.gate-spec.v1",
        "kind": "input",
        "when": {"observe": "label:sel_1", "cmp": "eq", "value": "math"},
        "then": "recipe",
        "otherwise": "recipe",
        "panel": None,
        "calls": {"then": {"min": 1, "max": 3}, "otherwise": {"min": 1, "max": 1}},
        "selectors": {
            "sel_1": {
                "kind": "keywords",
                "multi": False,
                "labels": ["math", "code"],
                "binding": None,
                "rules": [
                    {"label": "math", "pattern": "math"},
                    {"label": "code", "pattern": "code"},
                ],
            }
        },  # fmt: skip
        "reads": {"then": [], "otherwise": []},
        "estimate": {"then": None, "otherwise": None},
        "ancestors": [],
        "terminal": {"then": _ROUTER, "otherwise": "model_2"},
    }


def _pipeline_spec(**overrides: Any) -> dict[str, Any]:
    """The C18 Pipeline gate: the stages after a Router run only when it answered."""
    spec: dict[str, Any] = {
        **_branch_spec(),
        "kind": "panel",
        "when": {"observe": "answered", "cmp": "eq", "value": True},
        "then": "recipe",
        "otherwise": "abstain",
        "panel": {"binding": _ROUTER},
        "selectors": {},
        "calls": {"then": {"min": 1, "max": 1}, "otherwise": {"min": 0, "max": 0}},
        "terminal": {"then": "model_2", "otherwise": None},
    }
    spec.update(overrides)
    return spec


def _decide(
    spec: Mapping[str, Any], prior: tuple[OperationCall, ...] = (), *, keywords: bool = False
) -> tuple[dict[str, Any], list[OperationCall]]:
    context: dict[str, Any] = {"after": ""}
    if keywords:
        context["keywords"] = _KEYWORDS
    request = Request(
        path=branch.DECIDE_ROUTE,
        context=json.dumps(context),
        intent=json.dumps(spec),
        params={"gate": "gate_1"},
    )
    with capture_operation_calls() as calls:
        calls.extend(prior)
        text = branch._decide(request)
    return json.loads(text), list(calls)


def _join(
    spec: Mapping[str, Any],
    record: Mapping[str, Any],
    prior: tuple[OperationCall, ...],
    **rows: list[str],
) -> tuple[str, dict[str, Any] | None]:
    context: dict[str, Any] = {"decision": json.dumps(record)}
    context.update({name: json.dumps(value) for name, value in rows.items()})
    request = Request(
        path=branch.JOIN_ROUTE,
        context=json.dumps(context),
        intent=json.dumps(spec),
        params={"binding": "gate_1"},
    )
    with capture_operation_calls() as calls:
        calls.extend(prior)
        text = branch._join(request)
    joined = [call.decision for call in calls if call.decision is not None]
    published = None if not joined else joined[-1].model_dump(mode="json", by_alias=True)
    return text, published


def _taken_branch(prior: tuple[OperationCall, ...], row: str) -> tuple[str, dict[str, Any] | None]:
    """DECIDE takes then (the Router branch), then JOIN reads that branch's Router terminal."""
    record, _ = _decide(_branch_spec(), keywords=True)
    assert record["branch"] == "then"
    return _join(_branch_spec(), record, prior, then=[row], otherwise=[])


def _refused(error: ResolutionError) -> None:
    assert (error.code, error.permanent) == ("benchmark_contract_error", True)


# --- Gate branch ---------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["routed answer", ""], ids=["text", "empty"])
def test_an_answered_router_branch_is_answered_with_its_exact_text(text: str) -> None:
    joined, published = _taken_branch((_join_call(text),), text)
    assert joined == text
    assert published is not None and published["result"] == {"status": "answered", "reason": None}


@pytest.mark.parametrize(("record", "reason"), _ABSTAINED.values(), ids=_ABSTAINED.keys())
def test_an_abstained_router_branch_abstains_with_the_router_reason(
    record: RouterDecision, reason: str
) -> None:
    # C18 Gate branch: today the JOIN text "" reads as answered; the record says abstained.
    joined, published = _taken_branch((_join_call("", record),), "")
    assert joined == ""
    assert published is not None and published["result"] == {"status": "abstain", "reason": reason}


_FOREIGN = {
    "missing": (),
    "two_joins": (_join_call("a"), _join_call("a")),
    "foreign_route": (_join_call("a", path="/ensemble/router/v1/decide"),),
    "extra_param": (_join_call("a", params=(*_BOUND, ("phase", "join"))),),
    "accounted": (_join_call("a", accounting=_EVIDENCE),),
    "other_router": (
        _join_call(
            "a",
            _record(
                router="router_2",
                classifier_call={"binding": "router_2", "cost": None, **attempts()},
            ),
        ),
    ),  # fmt: skip
    "not_a_record": (_join_call("a", {"status": "answered"}),),
    "failed_record": (_join_call("", _FAILED),),
    # WHY copies that skipped validation: the reader trusts no status or reason it did not check.
    "failed_copy": (_join_call("", _NO_SELECTION.model_copy(update={"status": "failed"})),),
    "abstained_copy": (_join_call("", _ANSWERED.model_copy(update={"status": "abstained"})),),
}


@pytest.mark.parametrize("prior", _FOREIGN.values(), ids=_FOREIGN.keys())
def test_a_router_terminal_without_its_one_completed_record_is_a_contract_error(
    prior: tuple[OperationCall, ...],
) -> None:
    # C18: absent, ambiguous, foreign or malformed is a contract error, never answered.
    with pytest.raises(ResolutionError) as raised:
        _taken_branch(prior, "a")
    _refused(raised.value)


def test_a_router_record_in_an_outer_scope_is_not_read() -> None:
    # C18: the record must be in the same live capture; an outer scope is out of scope.
    record, _ = _decide(_branch_spec(), keywords=True)
    with capture_operation_calls() as outer:
        outer.append(_join_call("a"))
        with pytest.raises(ResolutionError) as raised:
            _join_call_isolated(record)
    _refused(raised.value)


def _join_call_isolated(record: Mapping[str, Any]) -> None:
    context = {"decision": json.dumps(record), "then": json.dumps(["a"]), "otherwise": "[]"}
    request = Request(
        path=branch.JOIN_ROUTE,
        context=json.dumps(context),
        intent=json.dumps(_branch_spec()),
        params={"binding": "gate_1"},
    )
    with capture_operation_calls(isolated=True):
        branch._join(request)


def test_a_router_read_outside_every_capture_scope_is_a_contract_error() -> None:
    request = Request(
        path=branch.DECIDE_ROUTE,
        context=json.dumps({"after": ""}),
        intent=json.dumps(_pipeline_spec()),
        params={"gate": "gate_1"},
    )
    with pytest.raises(ResolutionError) as raised:
        branch._decide(request)
    _refused(raised.value)


def test_a_failed_record_is_refused_by_a_gate_and_re_raised_by_the_member_read() -> None:
    # C18: a failed Router raises in its own JOIN first, so a failed record that still reaches a
    # Gate read is an invalid invocation; the member read keeps re-raising the recorded code.
    failed = _join_call("", _FAILED)
    with pytest.raises(ResolutionError) as gate:
        _decide(_pipeline_spec(), (failed,))
    _refused(gate.value)
    with capture_operation_calls() as calls:
        calls.append(failed)
        with pytest.raises(RunnerRequestError) as read:
            member(StepCall("", "", {"binding": _ROUTER}))
    assert (read.value.code, read.value.permanent) == ("aigateway_http_503", False)


# --- Pipeline stage before the last (the generated panel Gate) ----------------------------------


def test_an_answered_router_opens_the_later_stages_and_links_its_operation() -> None:
    router = _join_call("routed")
    record, calls = _decide(_pipeline_spec(), (router,))
    assert (record["observed"], record["passed"], record["wanted"], record["branch"]) == (
        True, True, "then", "then",
    )  # fmt: skip
    assert record["panel"] == {"operation_id": "op_router_1", "branch": None}
    assert len(calls) == 2  # the Router's record and DECIDE's own; DECIDE writes nothing else
    prior = (router, _model_call("model_2", "later stage"))
    joined, published = _join(_pipeline_spec(), record, prior, then=["later stage"])
    assert joined == "later stage"
    assert published is not None and published["result"] == {"status": "answered", "reason": None}


@pytest.mark.parametrize(("router", "reason"), _ABSTAINED.values(), ids=_ABSTAINED.keys())
def test_an_abstained_router_opens_nothing_and_the_gate_copies_its_reason(
    router: RouterDecision, reason: str
) -> None:
    call = _join_call("", router)
    record, _ = _decide(_pipeline_spec(), (call,))
    assert (record["observed"], record["passed"], record["wanted"], record["branch"]) == (
        False, False, None, None,
    )  # fmt: skip
    assert record["panel"] == {"operation_id": "op_router_1", "branch": None}
    joined, published = _join(_pipeline_spec(), record, (call,), then=[])
    # C18: the Router's reason, not the word branch's gate_not_met.
    assert joined == ""
    assert published is not None and published["result"] == {"status": "abstain", "reason": reason}


_SHAPES = {
    "agreement": {"when": {"observe": "agreement", "cmp": ">=", "value": 0.7}},
    "step_then": {"then": "step", "terminal": {"then": _ROUTER, "otherwise": None},
                  "calls": {"then": {"min": 0, "max": 0}, "otherwise": {"min": 0, "max": 0}}},
    "recipe_otherwise": {"otherwise": "recipe", "terminal": {"then": "model_2",
                                                             "otherwise": "model_3"},
                         "calls": {"then": {"min": 1, "max": 1},
                                   "otherwise": {"min": 1, "max": 1}}},
    "fail_closed_otherwise": {"otherwise": "fail_closed"},
}  # fmt: skip


@pytest.mark.parametrize("overrides", _SHAPES.values(), ids=_SHAPES.keys())
def test_a_router_panel_with_another_shape_is_refused(overrides: dict[str, Any]) -> None:
    # C18 Pipeline: a Router panel with any other comparison or branch shape is invalid.
    with pytest.raises(ResolutionError) as raised:
        _decide(_pipeline_spec(**overrides), (_join_call("routed"),))
    _refused(raised.value)


def test_an_answered_gate_still_refuses_a_decision_call_with_no_combine_and_no_router() -> None:
    # INVARIANT (E4c, kept by C18): only a combine result or a Router record says answered; a bare
    # model call is never read through the Model answered fallback.
    spec = _pipeline_spec(panel={"binding": "combine_1"})
    with pytest.raises(ResolutionError) as raised:
        _decide(spec, (_model_call("combine_1", "x"),))
    _refused(raised.value)


def test_join_refuses_a_router_panel_of_another_shape_too() -> None:
    # WHY JOIN too: it parses the same Gate intent; a fail_closed otherwise would otherwise turn an
    # abstained Router into a fail_closed Case instead of a contract error.
    call = _join_call("", _NO_SELECTION)
    record, _ = _decide(_pipeline_spec(), (call,))
    with pytest.raises(ResolutionError) as raised:
        _join(_pipeline_spec(otherwise="fail_closed"), record, (call,), then=[])
    _refused(raised.value)


@pytest.mark.parametrize("prior", _FOREIGN.values(), ids=_FOREIGN.keys())
def test_a_router_panel_without_its_one_completed_record_is_a_contract_error(
    prior: tuple[OperationCall, ...],
) -> None:
    with pytest.raises(ResolutionError) as raised:
        _decide(_pipeline_spec(), prior)
    _refused(raised.value)


# --- one canonical Gate intent: JOIN reads the Router DECIDE linked -----------------------------

_SUBSET_VOTE_2 = parse_router_decision(
    compact_json({**_subset_vote_abstained().document(), "router": "router_2"})
)
_ANSWERED_2 = _record(
    router="router_2", classifier_call={"binding": "router_2", "cost": None, **attempts()}
)


def _router_2(record: RouterDecision, output: str) -> OperationCall:
    """A second valid completed JOIN in the same scope: `router_2`'s."""
    return _join_call(output, record, params=(("binding", "router_2"),))


def _refused_join(
    spec: Mapping[str, Any],
    record: Mapping[str, Any],
    prior: tuple[OperationCall, ...],
    **rows: list[str],
) -> list[OperationCall]:
    """JOIN refuses as a contract error; returns the calls its scope holds afterwards."""
    context = {"decision": json.dumps(record)}
    context.update({name: json.dumps(value) for name, value in rows.items()})
    request = Request(
        path=branch.JOIN_ROUTE,
        context=json.dumps(context),
        intent=json.dumps(spec),
        params={"binding": "gate_1"},
    )
    with capture_operation_calls() as calls:
        calls.extend(prior)
        with pytest.raises(ResolutionError) as raised:
            branch._join(request)
    _refused(raised.value)
    return list(calls)


# Two valid same-scope Router records: (prior, JOIN rows, linked JOIN text, linked JOIN result).
_TWO_ROUTERS: dict[str, tuple[tuple[OperationCall, ...], dict[str, list[str]], str, Any]] = {
    "abstained_beside_abstained": (
        (_join_call("", _NO_SELECTION), _router_2(_SUBSET_VOTE_2, "")),
        {"then": []}, "", {"status": "abstain", "reason": "no_selection"},
    ),
    "abstained_beside_answered": (
        (_join_call("", _NO_SELECTION), _router_2(_ANSWERED_2, "other")),
        {"then": []}, "", {"status": "abstain", "reason": "no_selection"},
    ),
    "answered_beside_abstained": (
        (_join_call("routed"), _router_2(_SUBSET_VOTE_2, ""), _model_call("model_2", "later")),
        {"then": ["later"]}, "later", {"status": "answered", "reason": None},
    ),
}  # fmt: skip


@pytest.mark.parametrize("case", _TWO_ROUTERS.keys())
def test_join_refuses_a_router_panel_spec_naming_another_router_than_decide_linked(
    case: str,
) -> None:
    # C18: DECIDE and JOIN share one canonical Gate intent. A JOIN spec naming router_2 for the
    # op_router_1 DECIDE linked never reads router_2, and publishes no completed Gate.
    prior, rows, _, _ = _TWO_ROUTERS[case]
    record, _ = _decide(_pipeline_spec(), prior)
    assert record["panel"] == {"operation_id": "op_router_1", "branch": None}
    calls = _refused_join(_pipeline_spec(panel={"binding": "router_2"}), record, prior, **rows)
    assert calls == list(prior)


@pytest.mark.parametrize(("prior", "rows", "text", "result"), _TWO_ROUTERS.values(),
                         ids=_TWO_ROUTERS.keys())  # fmt: skip
def test_join_with_the_linked_router_reads_it_beside_another_router(
    prior: tuple[OperationCall, ...], rows: dict[str, list[str]], text: str, result: Any
) -> None:
    record, _ = _decide(_pipeline_spec(), prior)
    joined, published = _join(_pipeline_spec(), record, prior, **rows)
    assert joined == text
    assert published is not None
    assert published["panel"] == {"operation_id": "op_router_1", "branch": None}
    assert published["result"] == result


def test_join_refuses_a_router_panel_spec_for_a_decision_with_no_router_link() -> None:
    record, _ = _decide(_branch_spec(), keywords=True)
    assert (record["kind"], record["panel"], record["branch"]) == ("input", None, "then")
    prior = (_join_call("routed"), _model_call("model_2", "later"))
    calls = _refused_join(_pipeline_spec(), record, prior, then=["later"], otherwise=[])
    assert calls == list(prior)


_ONE_ROUTER = {
    "abstained": ((_join_call("", _NO_SELECTION),), {"then": []}),
    "answered": ((_join_call("routed"), _model_call("model_2", "later")), {"then": ["later"]}),
}


@pytest.mark.parametrize("link_branch", ["majority", "fallback", "band"])
@pytest.mark.parametrize("case", _ONE_ROUTER.keys())
def test_join_refuses_a_router_link_that_names_a_panel_branch(case: str, link_branch: str) -> None:
    # C18: DECIDE links a Router panel with no branch; a decision naming one is not DECIDE's.
    prior, rows = _ONE_ROUTER[case]
    record, _ = _decide(_pipeline_spec(), prior[:1])
    edited = {**record, "panel": {"operation_id": "op_router_1", "branch": link_branch}}
    calls = _refused_join(_pipeline_spec(), edited, prior, **rows)
    assert calls == list(prior)


_ROUTER_LINKED = {
    "combine_panel": (_join_call("", _NO_SELECTION), _pipeline_spec(panel={"binding": "combine_1"}),
                      {"then": []}),
    "combine_panel_fail_closed": (
        _join_call("", _NO_SELECTION),
        _pipeline_spec(panel={"binding": "combine_1"}, otherwise="fail_closed"), {"then": []},
    ),
    "input_gate_abstained": (_join_call("", _NO_SELECTION), _branch_spec(), {"then": []}),
    "input_gate_answered": (_join_call("routed"), _branch_spec(),
                            {"then": ["routed"], "otherwise": []}),
}  # fmt: skip


@pytest.mark.parametrize(("router", "spec", "rows"), _ROUTER_LINKED.values(),
                         ids=_ROUTER_LINKED.keys())  # fmt: skip
def test_join_refuses_another_spec_for_a_decision_linked_to_a_router(
    router: OperationCall, spec: dict[str, Any], rows: dict[str, list[str]]
) -> None:
    # C18: a decision DECIDE linked to op_router_1 is joined only by that Router's panel spec.
    record, _ = _decide(_pipeline_spec(), (router,))
    calls = _refused_join(spec, record, (router,), **rows)
    assert calls == [router]


@pytest.mark.parametrize("router", [record for record, _ in _ABSTAINED.values()],
                         ids=_ABSTAINED.keys())  # fmt: skip
def test_a_gate_refuses_output_beside_an_unanswered_router_record(router: RouterDecision) -> None:
    # C5: an unanswered record's JOIN publishes no text; text beside it is a corrupt JOIN, as the
    # member read refuses, never the Router's answer in a Gate branch or a Pipeline panel.
    leaked = _join_call("leak", router)
    with pytest.raises(ResolutionError) as terminal:
        _taken_branch((leaked,), "leak")
    _refused(terminal.value)
    with pytest.raises(ResolutionError) as panel:
        _decide(_pipeline_spec(), (leaked,))
    _refused(panel.value)
