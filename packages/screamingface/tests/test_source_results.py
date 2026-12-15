"""SV-16, DS-8 and decision D-c: the results of a run with a SyftHub source member.

FEATURE: a SyftHub source in the recipes of the sf client
(docs/spec/2026-12-03-syfthub-search-route.md, D16.4 and D11; plan unit U9, PD33 and PD39).

STORY: as an SDK user, I run a recipe with a source member and read its result. The member list
shows the source with the label ``source`` and its source id, and no model route or usage, because
the route calls no model and records no cost. The Case views, the progress panel and the cards
render the run with no error.

WHY no operation output for the source: the Engine sends no operation output and no accounting for
``op_source_N`` (decision D-b), so each view must read a Case whose source operation is absent.

D-c: a ``sf.Fanout`` with the member ``s`` and a member that reads ``s`` in ``context=`` stays one
call. The direct source member always owns its own producer operation, and the labels of each form
with no source do not change.

Offline: no request is made.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
from _combine_contract import engine_operators
from _combine_flow_fixtures import flow_operators
from _vote_run_fixtures import ScriptedTransport, case_wire, operation_wire
from test_operation_accounting_decode import _accounting_wire
from test_router_candidate_result import _result

import screamingface as sf
from screamingface._case_views import _member_ids
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.compilation import _known_operation_ids
from screamingface._evaluation.model import Candidate, _compiled_candidate, _compiled_evaluation
from screamingface._evaluation.operators import _OperatorCatalog
from screamingface._evaluation.results import report_from_outcomes
from screamingface._ui import report_view
from screamingface._ui.evaluation_state import _EvaluationProgress
from screamingface._ui.evaluation_view import _evaluation_fragments
from screamingface._ui.report_view import _pane_html
from screamingface.discovery import BenchmarkInfo

M = "openai/gpt-4o-mini"
_START = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
#: The concat evidence of the Engine fixture "concat_collision" (combine_contract), for two members.
_CONCAT_EVIDENCE: dict[str, Any] = {
    "schema": "screamingface.combine-evidence.v1",
    "kind": "selection",
    "reducer": "concat",
    "operators": ["join@1", "all@1"],
    "members": [
        {
            "member_id": member,
            "raw": None,
            "value": None,
            "status": "answered",
            "reason": None,
            "signals": {},
            "weight": None,
            "score": None,
        }
        for member in ("member_1", "member_2")
    ],
    "tally": None,
    "judge": None,
    "fields": None,
    "chosen": ["member_1", "member_2"],
    "built": True,
    "agreement": None,
    "tie": False,
    "median": None,
    "presentation_order": None,
    "separator_collision": False,
    "signal": None,
    "result": {"member_id": None, "value": None, "status": "answered", "reason": None},
    "dropped": 0,
    "finish_reason": "stop",
}


def _source() -> sf.DataSource:
    return sf.DataSource("syfthub/nasa/news", query="what happened")


def _block() -> sf.Recipe:
    """A fanout block with a source member: its result has members (kind ``fusion``)."""

    return sf.Fanout([_source(), sf.Model(M)]) >> sf.Synthesize(M)


def _chain() -> sf.Recipe:
    """The block with ``sf.Concat`` and then a writer: a chain, with a combine operation."""

    return sf.Fanout([_source(), sf.Model(M)]) >> sf.Concat() >> sf.Synthesize(M)


def _candidate(recipe: sf.Recipe) -> Candidate:
    # the Candidate as the evaluate path makes it (_evaluation/compilation.py), with no benchmark
    value = compile_candidate(recipe, operators=flow_operators())
    return _compiled_candidate(
        name=recipe.name,
        kind=value.kind,
        models=value.models,
        url4=value.url4,
        operations=value.operations,
        members=value.members,
        parameter_assignments=value.parameter_assignments,
        known_operation_ids=_known_operation_ids(value),
    )


def _report(recipe: sf.Recipe, operations: list[dict[str, Any]]) -> sf.Report:
    """The result of one scripted run, through the client result path (report_from_outcomes)."""

    selected = _candidate(recipe)
    transport = ScriptedTransport(
        "draco", "fixture-revision", lambda _: [case_wire("the final answer", operations)]
    )
    outcome = transport.run(selected, None)
    evaluation = _compiled_evaluation(
        benchmark=BenchmarkInfo("draco", "fixture-revision", 1),
        limit=None,
        case_count=1,
        candidates=(selected,),
        required_models=selected.models,
    )
    return report_from_outcomes(evaluation, ((selected, outcome),))


def _model_operation(operation_id: str, output: str) -> dict[str, Any]:
    return operation_wire(operation_id, output, accounting=_accounting_wire(request_model=M))


def _block_report() -> sf.Report:
    # D-b: the Engine sends no output and no accounting for op_source_1
    return _report(
        _block(),
        [
            _model_operation("op_model_1", "a model answer"),
            _model_operation("op_synthesis_1", "the final answer"),
        ],
    )


def _chain_report() -> sf.Report:
    return _report(
        _chain(),
        [
            _model_operation("op_model_1", "a model answer"),
            operation_wire(
                "op_synthesis_1", "the joined text", combine=copy.deepcopy(_CONCAT_EVIDENCE)
            ),
            _model_operation("op_model_2", "the final answer"),
        ],
    )


# --- SV-16: the member result ---------------------------------------------------------------------


def _member(**overrides: Any) -> sf.MemberResult:
    fields: dict[str, Any] = {
        "operation_id": "op_source_1",
        "name": "news",
        "kind": "source",
        "models": (),
        "failures": None,
        "duration_ms": None,
        "usage": None,
    }
    fields.update(overrides)
    return sf.MemberResult(**fields)


def test_a_source_member_has_no_models_and_no_usage() -> None:
    member = _member()

    assert (member.kind, member.models, member.usage) == ("source", (), None)
    assert member.to_dict()["models"] == []
    with pytest.raises(ValueError, match="a source Member has no model routes"):
        _member(models=("x/y",))
    with pytest.raises(TypeError, match="Member models must be an ordered sequence"):
        _member(models="nasa/news")
    # control: a model member keeps the rule that it has a model route
    with pytest.raises(ValueError, match="Member models must not be empty"):
        _member(operation_id="op_model_1", kind="model")


def test_a_source_is_never_a_candidate_kind() -> None:
    with pytest.raises(ValueError, match="never a Candidate"):
        _result(kind="source")


def test_the_result_of_a_run_with_a_source_member() -> None:
    candidate = _block_report().candidates[0]

    assert candidate.kind == "fusion"
    source, model = candidate.members
    assert (source.operation_id, source.kind, source.models, source.usage) == (
        "op_source_1",
        "source",
        (),
        None,
    )
    assert (model.operation_id, model.kind, model.models) == ("op_model_1", "model", (M,))
    assert model.usage is not None
    assert candidate.models == (M,)


# --- SV-16: the views of a run whose source operation has no output -------------------------------


def _members_block(html: str) -> str:
    start = html.index("<div class='sf-members'>")
    return html[start : html.index("</div></div>", start)]


def test_the_report_view_and_the_cards_show_the_source() -> None:
    report = _block_report()
    candidate = report.candidates[0]

    members = _members_block(report._repr_html_())
    assert "<span class='sf-member__n'>news</span>" in members
    assert "<span class='sf-member__k'>source</span>" in members
    assert "<span class='sf-member__m'>syfthub/nasa/news</span>" in members
    assert f"<span class='sf-member__m'>{M}</span>" in members

    case = candidate.cases.by_id(1)
    assert [entry.to_dict()["kind"] for entry in case.trace()] == ["model_call", "model_call"]
    assert case.answers() == ()
    assert "the final answer" in _pane_html(candidate, case, "")


def test_the_case_views_of_a_chain_with_a_source_render() -> None:
    report = _chain_report()
    candidate = report.candidates[0]
    case = candidate.cases.by_id(1)

    entries = [entry.to_dict() for entry in case.trace()]
    # no trace row for the source call: it has no operation output and no accounting
    rows = [(entry["kind"], entry["operation_id"], entry.get("member_id")) for entry in entries]
    assert rows == [
        ("model_call", "op_model_1", "member_2"),
        ("extract", "op_synthesis_1", "member_1"),
        ("extract", "op_synthesis_1", "member_2"),
        ("reduce", "op_synthesis_1", None),
        ("model_call", "op_model_2", None),
    ]
    answers = case.answers()
    # the source member has no operation output (D-b): its text is unknown, not an error
    assert [(answer.member_id, answer.text) for answer in answers] == [
        ("member_1", None),
        ("member_2", "a model answer"),
        (None, "the joined text"),
    ]
    assert "<div class='sf-cmb'>" in _pane_html(candidate, case, "")
    assert "<span class='sf-step__k'>source</span>" in report._repr_html_()
    report.trace_dict()


def test_the_progress_panel_of_a_run_with_a_source_renders() -> None:
    selected = _candidate(_block())
    progress = _EvaluationProgress(candidates=(selected,), case_count=1)
    events: list[sf.events.Event] = [
        sf.events.Started(
            id="started",
            run_id="run_source",
            sequence=1,
            timestamp=_START,
            source="/trace/run_source/node/root",
            url4=selected.url4,
        ),
        *(
            # the Engine names only the model calls; the source call has no model span
            sf.events.Span(
                id=f"model_{sequence}",
                run_id="run_source",
                sequence=sequence,
                timestamp=_START + timedelta(seconds=sequence),
                source=f"/trace/run_source/node/{sequence}",
                name=f"/{M}",
                operation="RelUrlNode",
                start=_START,
                end=_START + timedelta(seconds=1),
                status="ok",
                request_model=M,
            )
            for sequence in (2, 3)
        ),
        sf.events.Terminated(
            id="terminated",
            run_id="run_source",
            sequence=4,
            timestamp=_START + timedelta(seconds=4),
            source="/trace/run_source/node/root",
            status="succeeded",
        ),
    ]
    for event in events:
        progress.observe(selected, event)
    progress.reconcile(_block_report())

    assert progress.rows[0].model_calls == 2
    assert progress.rows[0].status == "finished"
    assert "".join(_evaluation_fragments(progress, "draco", 4.0, None))


def test_the_cards_show_the_source() -> None:
    block = (sf.Fanout([_source(), sf.Model(M)]) >> sf.Synthesize(M))._repr_html_()
    chain = (_source() >> sf.Model(M))._repr_html_()

    detail = (
        "<div class='sf-detail__route'>syfthub/nasa/news</div>"
        "<div class='sf-card__hint'>source</div>"
    )
    assert detail in chain
    assert "nested source" not in block + chain


def test_the_card_of_a_source_with_a_query_model_shows_the_query_route() -> None:
    chain = (sf.DataSource("syfthub/nasa/news", query=sf.Model(M)) >> sf.Model(M))._repr_html_()

    assert "<div class='sf-card__hint'>query: openai/gpt-4o-mini</div>" in chain
    assert "<div class='sf-detail__route'>syfthub/nasa/news</div>" in chain


def test_the_card_of_a_text_query_source_is_unchanged() -> None:
    chain = (sf.DataSource("syfthub/nasa/news", query="news") >> sf.Model(M))._repr_html_()

    detail = (
        "<div class='sf-detail__route'>syfthub/nasa/news</div>"
        "<div class='sf-card__hint'>source</div>"
    )
    assert detail in chain
    assert "query:" not in chain


def test_the_source_column_of_a_text_that_cannot_be_read_is_empty() -> None:
    # INVARIANT: a view never fails a run that was already paid for
    assert report_view._source_ids("(unclosed") == {}
    assert report_view._source_ids(
        compile_candidate(_block(), operators=flow_operators()).url4
    ) == {"op_source_1": "syfthub/nasa/news"}


def test_a_report_with_no_source_keeps_its_html(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(url4_text: str) -> dict[str, str]:
        raise AssertionError("a report with no source member never reads source ids")

    monkeypatch.setattr(report_view, "_source_ids", refuse)
    report = _report(
        sf.Fanout(["prov/a", sf.Model(M)]) >> sf.Synthesize(M),
        [
            _model_operation("op_model_2", "a model answer"),
            _model_operation("op_synthesis_1", "the final answer"),
        ],
    )

    members = _members_block(report._repr_html_())
    assert "<span class='sf-member__m'>prov/a</span>" in members
    assert f"<span class='sf-member__m'>{M}</span>" in members


# --- D-c: the member labels -----------------------------------------------------------------------


def _combine_operation(operation_id: str) -> Any:
    # _member_ids reads only the operation id and the member count of the combine evidence
    members = SimpleNamespace(members=(object(), object()))
    return SimpleNamespace(operation_id=operation_id, combine=members)


def _labels(recipe: sf.Recipe, operators: _OperatorCatalog) -> dict[str, str]:
    compiled = compile_candidate(recipe, operators=operators)
    graph = {operation.id: operation for operation in compiled.operations}
    combines = [key for key, node in graph.items() if node.kind == "combine"]
    return _member_ids(cast(Any, [_combine_operation(key) for key in combines]), graph)


def test_a_direct_source_member_owns_its_operation_when_a_sibling_reads_it() -> None:
    source = _source()
    recipe = sf.Fanout([source, sf.Model(M, context=[source])]) >> sf.Concat() >> sf.Synthesize(M)
    compiled = compile_candidate(recipe, operators=flow_operators())

    assert compiled.url4.count("/syfthub") == 1
    graph = {operation.id: operation for operation in compiled.operations}
    assert graph["op_synthesis_1"].depends_on == ("op_source_1", "op_model_1")
    labels = _labels(recipe, flow_operators())
    assert labels["op_source_1"] == "member_1"
    assert labels["op_model_1"] == "member_2"


def _nested_fusion() -> sf.Recipe:
    inner_a = sf.Fanout(
        ["prov/alpha", "prov/beta"], signals={"cons": sf.Consistency(n=2)}, name="ia"
    ) >> sf.ArgMax("cons")
    inner_b = sf.Fanout(["prov/gamma", "prov/delta"], name="ib") >> sf.Vote()
    return sf.Fanout([inner_a, inner_b], name="outer") >> sf.Vote()


_NO_SOURCE_FORMS: dict[str, tuple[Callable[[], sf.Recipe], Callable[[], _OperatorCatalog]]] = {
    "vote": (lambda: sf.Fanout(["prov/a", "prov/b"]) >> sf.Vote(), flow_operators),
    "nested fusion": (_nested_fusion, engine_operators),
    "chain member": (
        lambda: sf.Fanout(["prov/a", sf.Model("prov/a") >> sf.Model("prov/b")]) >> sf.Vote(),
        flow_operators,
    ),
    "concat writer": (
        lambda: sf.Fanout(["prov/a", "prov/b"]) >> sf.Concat() >> sf.Synthesize("prov/c"),
        flow_operators,
    ),
}
#: Observed with the _label_members of before D-c; the D-c rule must not change them.
_NO_SOURCE_LABELS: dict[str, dict[str, str]] = {
    "vote": {"op_model_1": "member_1", "op_model_2": "member_2"},
    "nested fusion": {
        "op_model_1": "member_1",
        "op_model_2": "member_2",
        "op_model_7": "member_1",
        "op_model_8": "member_2",
        "op_synthesis_1": "member_1",
        "op_synthesis_2": "member_2",
    },
    "chain member": {"op_model_1": "member_1", "op_model_2": "member_2", "op_model_3": "member_2"},
    "concat writer": {"op_model_1": "member_1", "op_model_2": "member_2"},
}


@pytest.mark.parametrize("form", list(_NO_SOURCE_FORMS))
def test_member_labels_of_forms_with_no_source_do_not_change(form: str) -> None:
    recipe, operators = _NO_SOURCE_FORMS[form]

    assert _labels(recipe(), operators()) == _NO_SOURCE_LABELS[form]


def test_a_producer_that_is_not_a_source_and_is_in_two_members_keeps_no_label() -> None:
    """Review round of 2026-12-15: the D-c rule is for a source producer only.

    WHY a graph made by hand: a recipe object cannot make this form (each use of a model is an
    operation of its own, and ``context=`` takes only sources). URL4 text written by hand can:
    member 2 reads the answer of member 1. Before D-c such a producer had no member label, and a
    report with no source must keep its Case view.
    """
    graph = {
        "op_model_1": sf.OperationInfo(id="op_model_1", kind="model", label="a"),
        "op_model_2": sf.OperationInfo(
            id="op_model_2", kind="model", label="b", depends_on=("op_model_1",)
        ),
        "op_synthesis_1": sf.OperationInfo(
            id="op_synthesis_1",
            kind="combine",
            label="vote",
            depends_on=("op_model_1", "op_model_2"),
        ),
    }

    labels = _member_ids(cast(Any, [_combine_operation("op_synthesis_1")]), graph)

    assert labels == {"op_model_2": "member_2"}
