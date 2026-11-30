"""The Branches view names the Router that decided a panel Gate (C18, OME-2073).

FEATURE: Router Recipe extension, placement. A panel Gate that a Router decided links
``{"operation_id": "op_router_N", "branch": null}``, and that Router's JOIN operation retains its
completed C5 record (C15). The view prints ``decided by · router · <label>`` for such a link, and
`` · no evidence`` unless the Case holds that operation and its record names the same Router.
STORY: as a researcher reading a report, I see which Router decided a Gate and whether its
evidence is in the report.

INVARIANT: a link that is not a full ``op_router_N`` keeps today's combine line, byte for byte.
INVARIANT: the label is the Candidate graph's label, else the operation id, always escaped.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from html import escape
from typing import Any

import pytest
from _combine_contract import COMBINE_CONTRACT, engine_operators
from test_candidate_result_v2 import _body, _json, _read
from test_e4c_report import case, operation, record
from test_report import benchmark

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._ui.branch_view import branch_sections_html
from screamingface.case_result import CaseOperation

# WHY a panel Gate: only a panel Gate's decision carries a panel link.
_RECIPE = sf.Fanout(["prov/a", "prov/b", "prov/c"]) >> sf.Gate(
    when=sf.agreement() >= 0.8, then=sf.Vote(), otherwise="prov/large"
)
_AGREEMENT = {"observe": "agreement", "cmp": ">=", "value": 0.8}
_ROUTER_NODE = sf.OperationInfo(id="op_router_7", kind="router", label="Router answer")
_CHIP = re.compile(r"<span class='sf-chip'>(decided by[^<]*)</span>")
_RECORDS: dict[str, dict[str, Any]] = {
    name: json.loads(text)
    for name, text in json.loads((COMBINE_CONTRACT / "router_record_cases.json").read_text())[
        "records"
    ].items()
}


def _candidate(
    cases: tuple[sf.CaseResult, ...], graph: tuple[sf.OperationInfo, ...] = ()
) -> sf.CandidateResult:
    """The panel Gate Candidate, with ``graph`` added to its compiled operations."""

    compiled = compile_candidate(_RECIPE, operators=engine_operators())
    return sf.CandidateResult(
        benchmark=benchmark(),
        attempt_id="run_router_panel",
        started_at=datetime(2026, 11, 30, 12, 0, tzinfo=UTC),
        completed_at=datetime(2026, 11, 30, 12, 0, 1, tzinfo=UTC),
        name="router panel",
        kind=compiled.kind,
        url4=compiled.url4,
        models=compiled.models,
        operations=(*compiled.operations, *graph),
        score=1.0,
        coverage=1.0,
        metrics={},
        cases=cases,
        members=(),
        failures=(),
        usage=sf.Usage(input_tokens=10, output_tokens=4, cost_usd="0.01"),
    )


def _section(
    link: str,
    *operations: CaseOperation,
    graph: tuple[sf.OperationInfo, ...] = (),
    decision: dict[str, Any] | None = None,
) -> str:
    """The Branches HTML of one Case whose panel Gate links ``link``."""

    raw = decision or record(when=_AGREEMENT, observed=1.0, selectors=[])
    raw["panel"] = {"operation_id": link, "branch": None}
    raw["kind"] = "panel"
    candidate = _candidate((case(1, (operation("gate_1", raw), *operations)),), graph)
    return branch_sections_html(candidate, candidate.cases[0])


def _panel(html: str) -> str:
    """The one ``decided by`` chip, as the HTML text the view built (escapes kept)."""

    (chip,) = _CHIP.findall(html)
    return chip


def _joined(name: str = "selected", operation_id: str = "op_router_7") -> CaseOperation:
    """A Router JOIN operation that retains the fixture's ``name`` record (it names router_7)."""

    return CaseOperation(operation_id, "", "stop", None, router=_RECORDS[name])


# --- a verified Router link -----------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(_RECORDS))
def test_verified_router_link_names_the_router_for_every_retained_status(name: str) -> None:
    # WHY every status: the link resolves to the Router's record; how the Router ended is the
    # record's to show, not the link's (C18 "Result and ownership").
    html = _section("op_router_7", _joined(name), graph=(_ROUTER_NODE,))

    assert _panel(html) == "decided by · router · Router answer"


def test_router_label_is_the_operation_id_without_a_graph_node() -> None:
    assert _panel(_section("op_router_7", _joined())) == "decided by · router · op_router_7"


def test_router_label_is_escaped() -> None:
    node = sf.OperationInfo(id="op_router_7", kind="router", label="<b>R&D</b> 'x'")

    verified = _section("op_router_7", _joined(), graph=(node,))
    missing = _section("op_router_7", graph=(node,))

    assert _panel(verified) == "decided by · router · &lt;b&gt;R&amp;D&lt;/b&gt; &#x27;x&#x27;"
    assert _panel(missing) == (
        "decided by · router · &lt;b&gt;R&amp;D&lt;/b&gt; &#x27;x&#x27; · no evidence"
    )
    assert "<b>" not in verified + missing


def test_pipeline_shaped_router_decision_names_the_router() -> None:
    # C18 Pipeline: the Router abstained, so no branch opened and the Gate kept its reason.
    pipeline = record(
        when={"observe": "answered", "cmp": "eq", "value": True},
        observed=False,
        passed=False,
        branch=None,
        wanted=None,
        selectors=[],
        calls=(0, 0),
        result={"status": "abstain", "reason": "no_selection"},
    )

    html = _section("op_router_7", _joined("no_selection"), decision=pipeline)

    assert _panel(html) == "decided by · router · op_router_7"


def test_decoded_v2_case_names_the_router() -> None:
    # The whole read path: a v2 result body whose Case retains the Router record (C15) and whose
    # Gate links it. The decoder checks the record names its own operation.
    body = _body()
    gate = record(when=_AGREEMENT, observed=1.0, selectors=[])
    gate["kind"] = "panel"
    gate["panel"] = {"operation_id": "op_router_7", "branch": None}
    body["cases"][0]["operations"].append(
        {
            "operation_id": "op_gate_1",
            "output": "",
            "finish_reason": "stop",
            "accounting": None,
            "decision": gate,
        }
    )

    candidate = _read(_json(body))
    html = branch_sections_html(candidate, candidate.cases[0])

    assert _panel(html) == "decided by · router · Router answer"


# --- a Router link that does not resolve ----------------------------------------------------------


@pytest.mark.parametrize(
    ("link", "operations", "line"),
    [
        pytest.param(
            "op_router_7", (), "decided by · router · op_router_7 · no evidence", id="missing"
        ),
        pytest.param(
            "op_router_7",
            (CaseOperation("op_router_7", "", "stop", None),),
            "decided by · router · op_router_7 · no evidence",
            id="no-record",
        ),
        # WHY constructed: a decoded result refuses a record on another Router's operation, so
        # only a hand-built Case reaches the view with one.
        pytest.param(
            "op_router_3",
            (_joined("selected", "op_router_3"),),
            "decided by · router · op_router_3 · no evidence",
            id="another-router",
        ),
    ],
)
def test_unresolved_router_link_shows_no_evidence(
    link: str, operations: tuple[CaseOperation, ...], line: str
) -> None:
    assert _panel(_section(link, *operations)) == line


# --- not a Router link: the combine line, byte for byte -------------------------------------------


@pytest.mark.parametrize(
    "link",
    [
        "op_router_0",
        "op_router_01",
        "op_router_7_block",
        "op_router_7x",
        "router_7",
        "op_ROUTER_7",
        "op_router_",
        "op_router_7\n",
        "op_synthesis_5",
    ],
)
def test_a_link_that_is_no_full_router_name_keeps_the_combine_line(link: str) -> None:
    # WHY a retained record beside it: even a Router record does not turn a malformed link into
    # a Router link. WHY ids outside the graph: the label is then the id, so the whole section can
    # be compared with a plain combine link's.
    html = _section(link, _joined(operation_id=link))
    reference = _section("op_synthesis_9", _joined(operation_id="op_synthesis_9"))

    assert _panel(html) == f"decided by · combine · {escape(link)} · no evidence"
    assert html == reference.replace("op_synthesis_9", escape(link))
