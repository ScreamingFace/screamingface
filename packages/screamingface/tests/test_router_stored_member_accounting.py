"""A stored Fusion with prepared sf.Router members accounts like its inline twin (C15 rule 4b).

FEATURE: prepared-in-Fusion read-back. Accounting rebuilds each member's inline ``R`` from its own
row, so a proven unopened call leaves the report for a prepared member as for an inline one.
STORY: as a researcher, my saved run shows the same cost rows whichever carrier held a Router, and
a damaged stored result never hides a call.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from _router_fixtures import protocol
from _router_member_fixtures import ORDERS, WRITER
from _stored_member_fixtures import Row, Stored, stored
from test_accounting_breakdown import replace
from test_router_accounting_retained_definition import _body, _cold, _inline
from test_router_member_accounting import _call, _ids, _record, _result

from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.model import Candidate, _compiled_candidate
from screamingface._results.accounting import saved_accounting_context
from screamingface._ui.accounting_view import case_accounting
from screamingface.report import CandidateResult

_DECLARED = [
    "op_selector_1",
    "op_model_1",
    "op_model_2",
    "op_selector_2",
    "op_model_3",
    "op_model_4",
    "op_synthesis_1",
]
# Each Router opened one candidate: the first its `code`, the second its `math`.
_OPENED = [item for item in _DECLARED if item not in {"op_model_2", "op_model_3"}]
_LANES = pytest.mark.parametrize("lane", ["direct", "linked", "inline", "cold"])
_PREPARED = pytest.mark.parametrize(
    "joins",
    [("router_1", "router_2"), ("router_1",), ("router_2",)],
    ids=["both", "first", "second"],
)


def _source() -> CandidateResult:
    calls = [
        _call("op_selector_1", "first/selector"),
        _call("op_model_1", "first/code"),
        _call("op_selector_2", "second/selector"),
        _call("op_model_4", "second/math"),
        _call("op_synthesis_1", WRITER),
    ]
    records = [_record("first", 1), _record("second", 2, index=1)]
    return _result(ORDERS["router-router"](), records, calls)


def _plan(url4: str) -> Candidate:
    plan = compile_candidate(ORDERS["router-router"]())
    return _compiled_candidate(
        name="panel",
        kind=plan.kind,
        models=plan.models,
        url4=url4,
        operations=plan.operations,
        members=plan.members,
        parameter_assignments=plan.parameter_assignments,
    )


def _read(lane: str, url4: str, rows: list[Row], directory: Path) -> CandidateResult:
    source = _source()
    if lane in {"direct", "linked"}:
        text = url4 if lane == "direct" else protocol(url4)
        return replace(source, url4=text, router_definitions=tuple(rows))
    body = _body(source)
    if rows:
        body["router_definitions"] = rows
    if lane == "inline":
        return _inline(_plan(url4), body)
    return _cold(directory, _plan(url4), body)


@_LANES
@_PREPARED
def test_prepared_members_account_like_their_inline_twin(
    lane: str, joins: tuple[str, ...], tmp_path: Path
) -> None:
    value = stored(_source().url4, joins)

    result = _read(lane, value.url4, value.rows, tmp_path / "prepared")

    twin = _read(lane, value.inline, [], tmp_path / "twin")
    assert [row["binding"] for row in result.router_definitions] == list(joins)
    assert sorted(_ids(result)) == sorted(_OPENED)
    assert result.accounting.rows == twin.accounting.rows
    assert result.accounting.by_stage["generation"].calls == 2
    assert saved_accounting_context(result) == saved_accounting_context(twin)
    assert case_accounting(result) == case_accounting(twin)


DAMAGED: dict[str, Callable[[Stored], tuple[str, list[Row]]]] = {
    "a-row-is-missing": lambda value: (value.url4, value.rows[:1]),
    "a-row-is-extra": lambda value: (
        value.url4,
        [*value.rows, {**value.rows[0], "binding": "router_3"}],
    ),
    "the-members-are-inline": lambda value: (value.inline, value.rows),
    "no-rows": lambda value: (value.url4, []),
}


@pytest.mark.parametrize("lane", ["direct", "linked"])
@pytest.mark.parametrize("name", sorted(DAMAGED))
def test_rows_that_do_not_match_keep_every_declared_call(
    name: str, lane: str, tmp_path: Path
) -> None:
    url4, rows = DAMAGED[name](stored(_source().url4, ("router_1", "router_2")))

    result = _read(lane, url4, rows, tmp_path)

    # INVARIANT: one unproved member leaves no plan at all, so the proved one hides nothing too.
    assert sorted(_ids(result)) == sorted(_DECLARED)
    assert result.accounting.by_stage["generation"].calls is None
