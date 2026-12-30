"""A stored Fusion with Router definition rows proves no member call unopened (C15 rules 4, 4b).

FEATURE: Router placement, the direct root Fusion member. A member's ADMIT is inline, so a
definition row belongs to no Router of a Fusion and both URL4 readers refuse it. Accounting reads
the same stored result and never raises, so there it must build no plan: every declared call keeps
its row, and one with no evidence stays unknown.
STORY: as a researcher, a damaged stored result never hides a call from the cost of my run.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from _router_fixtures import DECODERS, protocol, replayed
from _router_member_fixtures import DEFINITION, ORDERS, SIBLING, WRITER
from test_accounting_breakdown import replace
from test_router_accounting_retained_definition import _body, _cold, _inline
from test_router_member_accounting import _ids, _one_router_calls, _record, _result

from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.model import Candidate, _compiled_candidate
from screamingface._evaluation.router_member import member_envelopes
from screamingface._evaluation.url4 import _replayed_url4
from screamingface._results.accounting import saved_accounting_context
from screamingface._ui.accounting_view import case_accounting
from screamingface.report import CandidateResult
from screamingface.url4 import _decode_candidate

_UNOPENED = ("generation", "op_model_2")
_DECLARED = ["op_selector_1", "op_model_1", "op_model_2", "op_model_3", "op_synthesis_1"]
_OPENED = [item for item in _DECLARED if item != "op_model_2"]

_LANES = pytest.mark.parametrize("lane", ["direct", "linked", "inline", "cold"])
_ROWS = pytest.mark.parametrize(
    "bindings",
    [("router_1",), ("router_99",), ("router_1", "router_99")],
    ids=["its-own", "foreign", "both"],
)


def _stored() -> CandidateResult:
    """One Router beside a Model; the record proves that ``op_model_2`` was never opened."""

    return _result(ORDERS["router-model"](), [_record("first", 1)], _one_router_calls())


def _rows(source: CandidateResult, bindings: tuple[str, ...]) -> list[dict[str, Any]]:
    """Rows that carry the member's own checked definition, so only their presence is wrong."""

    decoded = _decode_candidate(source.url4)
    routes = {name: value.model for name, value in decoded.calls.items()}
    envelope = member_envelopes(decoded.candidate, decoded.topology, routes)["router_1_block"]
    row = {"revision": envelope["revision"], "definition": envelope["definition"]}
    return [{"binding": binding, **row} for binding in bindings]


def _plan() -> Candidate:
    compiled = compile_candidate(ORDERS["router-model"]())
    return _compiled_candidate(
        name="panel",
        kind=compiled.kind,
        models=compiled.models,
        url4=compiled.url4,
        operations=compiled.operations,
        members=compiled.members,
        parameter_assignments=compiled.parameter_assignments,
    )


def _read(lane: str, bindings: tuple[str, ...], directory: Path) -> CandidateResult:
    source = _stored()
    rows = _rows(source, bindings)
    if lane in {"direct", "linked"}:
        url4 = source.url4 if lane == "direct" else protocol(source.url4)
        return replace(source, url4=url4, router_definitions=tuple(rows))
    body = _body(source)
    if rows:
        body["router_definitions"] = rows
    if lane == "inline":
        return _inline(_plan(), body)
    return _cold(directory, _plan(), body)


@_LANES
@_ROWS
def test_a_fusion_with_definition_rows_keeps_every_declared_call(
    lane: str, bindings: tuple[str, ...], tmp_path: Path
) -> None:
    result = _read(lane, bindings, tmp_path)
    assert [row["binding"] for row in result.router_definitions] == list(bindings)

    view = result.accounting

    assert _ids(result) == _DECLARED
    unopened = view.by_operation[_UNOPENED]
    assert (unopened.calls, unopened.usage.cost_usd) == (None, None)
    # INVARIANT: an unknown call makes each total that holds it unknown, never smaller.
    assert view.by_stage["generation"].calls is None
    # WHY every Model: a Fusion result names only its direct members, so the Router choice behind
    # the kept call has no declared Model, and that call may belong to any of them.
    assert None in view.by_model
    assert {name: value.calls for name, value in view.by_model.items() if value.calls} == {}


@_LANES
def test_the_same_fusion_without_rows_drops_only_its_unopened_call(
    lane: str, tmp_path: Path
) -> None:
    result = _read(lane, (), tmp_path)
    assert result.router_definitions == ()

    view = result.accounting

    assert _ids(result) == _OPENED
    assert view.by_stage["generation"].calls == 2
    assert {name: value.calls for name, value in view.by_model.items()} == {
        "first/selector": 1,
        "first/code": 1,
        SIBLING: 1,
        WRITER: 1,
    }


@_LANES
@_ROWS
def test_the_saved_context_and_the_case_view_count_the_kept_call(
    lane: str, bindings: tuple[str, ...], tmp_path: Path
) -> None:
    marked = _read(lane, bindings, tmp_path / "marked")
    clean = _read(lane, (), tmp_path / "clean")

    context = saved_accounting_context(marked)
    case_id = marked.cases[0].case_id

    # The Case view shows one more call, and it says that nothing is known about it.
    assert case_accounting(marked)[case_id].count("Unknown model") == 1
    assert "Unknown model" not in case_accounting(clean)[case_id]
    # INVARIANT: ignored rows disable only the omission. The rest of the accounting stays usable.
    assert context.consistent
    assert context == saved_accounting_context(clean)


@_ROWS
def test_both_url4_readers_refuse_the_rows_that_accounting_ignores(
    bindings: tuple[str, ...],
) -> None:
    source = _stored()
    rows = tuple(_rows(source, bindings))

    for reader in DECODERS.values():
        reader(source.url4)
    with pytest.raises(ValueError, match=DEFINITION):
        _decode_candidate(source.url4, router_definitions=rows)
    with pytest.raises(ValueError, match=DEFINITION):
        _replayed_url4(protocol(source.url4), router_definitions=rows)
    assert replayed(source.url4) is not None
