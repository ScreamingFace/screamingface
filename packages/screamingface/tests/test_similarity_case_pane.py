"""The Combine section of a similarity vote in the Case pane (OME-2183 unit 7, PRD report-display).

FEATURE: the Combine section of a sf.SimilarityVote step shows a group column in the member table,
one similarity table (each pair of the voters, the pairs at or above the threshold marked) and the
chips of the embedding model, the threshold, the dimensions, the minimum and the mean.
STORY: as a researcher, I see the groups and the similarity numbers of each Case, so that I can
choose a threshold and understand why a Case was kept or escalated (ans:Q15, ans:Q29).
INVARIANT defended: a Combine section with no similarity record is byte-identical to the section
before this feature (RD-1, RD-S8); every text from data is escaped (RD-9). The wires are the Engine
cases of ET/data/combine_contract/similarity_evidence_cases.json, read under requires_engine_app.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from _answer_fixtures import fixture_graph
from _combine_contract import requires_engine_app
from _similarity_fixtures import (
    CMB_N,
    CMB_NA,
    similarity_evidence,
    similarity_wire,
)

import screamingface as sf
from screamingface._ui.combine_view import combine_sections_html
from screamingface.case_result import CaseOperation
from screamingface.combine_evidence import CombineEvidence, CombineSimilarity

pytestmark = requires_engine_app

# --- builders ------------------------------------------------------------------------------------


def _case(evidence: CombineEvidence) -> sf.CaseResult:
    """op_model_1..n, then op_synthesis_1 with the evidence (the fixture_case pattern)."""

    count = len(evidence.members)
    operations = [
        CaseOperation(f"op_model_{k}", f"text {k}", "stop", None) for k in range(1, count + 1)
    ]
    operations.append(CaseOperation("op_synthesis_1", "Paris", "stop", None, combine=evidence))
    return sf.CaseResult(
        case_id=1,
        input="Question 1",
        output="Paris",
        finish_reason="stop",
        grade=sf.CaseGrade(method="fixture", score=1.0, metrics={}, checks=()),
        failures=(),
        metadata={},
        operations=operations,
    )


def _candidate(case: sf.CaseResult) -> sf.CandidateResult:
    """A scored Candidate of one Case on the plain graph (fixture_graph); it binds the graph."""

    assert case.operations is not None  # WHY: pyright narrows it
    at = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    return sf.CandidateResult(
        benchmark=sf.BenchmarkInfo(id="draco", revision="fixture-revision", case_count=1),
        attempt_id="run_similarity",
        started_at=at,
        completed_at=at,
        name="similarity",
        kind="model",
        url4="(@)!'similarity'",
        models=("provider/similarity",),
        operations=fixture_graph(len(case.operations) - 1),
        score=1.0,
        coverage=1.0,
        metrics={},
        cases=(case,),
        members=(),
        failures=(),
        usage=sf.Usage(),
    )


def _section(evidence: CombineEvidence) -> str:
    owner = _candidate(_case(evidence))
    return combine_sections_html(owner, owner.cases[0])


def _plain_vote_wire() -> dict[str, Any]:
    """RD-1: the 'similarity_vote' case as a plain sf.Vote (reducer vote, mode@1, no record)."""

    wire = similarity_wire("similarity_vote")
    wire["reducer"] = "vote"
    wire["operators"] = ["whole@1", "identity@1", "mode@1", "first_holder@1"]
    del wire["similarity"]
    return wire


# --- RD-1: CHAR ----------------------------------------------------------------------------------


def test_rd1_char_a_vote_section_is_unchanged() -> None:
    # RD-S8: pinned from the code before OME-2183 unit 7; a vote with no record keeps its bytes.
    assert _section(similarity_evidence(_plain_vote_wire())) == (
        "<div class='sf-cmb'><div class='sf-detail__k' title='op_synthesis_1'>combine · synthesis"
        "</div><div class='sf-chips'><span class='sf-chip'>reducer · vote</span>"
        "<span class='sf-chip'>rule · whole@1 → identity@1 → mode@1 → first_holder@1</span>"
        "<span class='sf-chip'>answered · member_1</span><span class='sf-chip'>agreement · "
        "<span class='sf-cmb__n' title='0.6666666666666666'>0.6667</span></span>"
        "<span class='sf-chip'>tie · no</span><span class='sf-chip'>dropped · 0</span></div>"
        "<table class='sf-cmb__t'><thead><tr><th scope='col'>member</th><th scope='col'>status</th>"
        "<th scope='col'>value</th><th scope='col'>chosen</th></tr></thead><tbody><tr><td>member_1"
        "</td><td>answered</td><td>Paris</td><td>&check;</td></tr><tr><td>member_2</td><td>answered"
        "</td><td>It is Paris</td><td></td></tr><tr><td>member_3</td><td>answered</td><td>Lyon</td>"
        "<td></td></tr></tbody></table><table class='sf-cmb__t'><thead><tr>"
        "<th scope='col'>tally value</th><th scope='col'>score</th><th scope='col'>holders</th>"
        "</tr></thead><tbody><tr><td>Paris</td><td><span class='sf-cmb__n' title='2.0'>2</span>"
        "</td><td>member_1, member_2</td></tr><tr><td>Lyon</td><td>"
        "<span class='sf-cmb__n' title='1.0'>1</span></td><td>member_3</td></tr></tbody></table>"
        "</div>"
    )


# --- RD-5, RD-6: the member table and the similarity table ----------------------------------------

_ONE = CMB_N.format(title="1.0", text="1")
_HIT = "<strong class='sf-cmb__hit' title='at or above the threshold'>{}</strong>"
_WIN = "<span class='sf-cmb__win' title='winning group'>{}</span>"
_SIM_TABLE = "<table class='sf-cmb__t sf-cmb__sim'>"
_TALLY_HEAD = "<table class='sf-cmb__t'><thead><tr><th scope='col'>tally value</th>"


def _number(value: str) -> str:
    return CMB_N.format(title=value, text=value)


def _member_head(*names: str) -> str:
    return (
        "<thead><tr>" + "".join(f"<th scope='col'>{name}</th>" for name in names) + "</tr></thead>"
    )


def _sim_row(member: str, *cells: str) -> str:
    return f"<tr><th scope='row'>{member}</th>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"


def test_rd5_the_member_table_shows_the_group_and_marks_the_winning_group() -> None:
    # RD-S1: groups {member_1, member_2} (group 1, holds the answer member_1) and {member_3}.
    section = _section(similarity_evidence(similarity_wire("similarity_vote")))

    assert _member_head("member", "status", "value", "group", "chosen") in section
    assert (
        "<tr><td>member_1</td><td>answered</td><td>Paris</td>"
        f"<td>{_WIN.format(1)}</td><td>&check;</td></tr>"
    ) in section
    assert (
        "<tr><td>member_2</td><td>answered</td><td>It is Paris</td>"
        f"<td>{_WIN.format(1)}</td><td></td></tr>"
    ) in section
    assert "<tr><td>member_3</td><td>answered</td><td>Lyon</td><td>2</td><td></td></tr>" in section


def test_rd6_the_similarity_table_marks_pairs_at_or_above_threshold_and_no_failed_member() -> None:
    # RD-S2: threshold 0.85; 0.93 is a hit, 0.41 and 0.38 are not; the diagonal is not marked.
    section = _section(similarity_evidence(similarity_wire("similarity_vote")))
    hit = _HIT.format(_number("0.93"))
    table = (
        _SIM_TABLE
        + _member_head("similarity", "member_1", "member_2", "member_3")
        + "<tbody>"
        + _sim_row("member_1", _ONE, hit, _number("0.41"))
        + _sim_row("member_2", hit, _ONE, _number("0.38"))
        + _sim_row("member_3", _number("0.41"), _number("0.38"), _ONE)
        + "</tbody></table>"
    )

    assert "</tbody></table>" + table + _TALLY_HEAD in section

    # RD-S6: member_3 failed: a dash in its group cell, no row and no column in the table.
    failed = _section(similarity_evidence(similarity_wire("similarity_vote_failed_member")))
    missing = CMB_NA.format(title="member failed: empty")
    two = (
        _SIM_TABLE
        + _member_head("similarity", "member_1", "member_2")
        + "<tbody>"
        + _sim_row("member_1", _ONE, hit)
        + _sim_row("member_2", hit, _ONE)
        + "</tbody></table>"
    )

    assert (
        "<tr class='sf-cmb__out'><td>member_3</td><td>fail · empty</td>"
        f"<td>{missing}</td><td>{missing}</td><td></td></tr>"
    ) in failed
    assert "</tbody></table>" + two + _TALLY_HEAD in failed


# --- RD-7, RD-11, RD-9: the chips -----------------------------------------------------------------


def _chip(text: str) -> str:
    return f"<span class='sf-chip'>{text}</span>"


def test_rd7_the_chips_show_model_threshold_and_dimensions() -> None:
    # RD-S3: right after the agreement chip; the tie chip follows as before.
    section = _section(similarity_evidence(similarity_wire("similarity_vote")))
    agreement = _chip("agreement · " + CMB_N.format(title="0.6666666666666666", text="0.6667"))

    assert (
        agreement
        + _chip("embedding · text-embedding-3-small")
        + _chip("threshold · " + _number("0.85"))
        + _chip("dimensions · 1536")
    ) in section
    assert section.count("tie · ") == 1
    assert section.count("agreement · ") == 1


def test_rd7_no_embedding_call_when_dimensions_is_null() -> None:
    # RD-S7: every voter gave the same text, so the Engine made no embedding call.
    wire = similarity_wire("similarity_vote")
    wire["similarity"]["dimensions"] = None
    wire["similarity"]["matrix"] = [[1.0] * 3 for _ in range(3)]
    section = _section(similarity_evidence(wire))

    assert _chip("threshold · " + _number("0.85")) + _chip("no embedding call") in section
    assert "dimensions · " not in section


def test_rd11_min_and_mean_chips_and_none_when_null() -> None:
    # RD-S11: the minimum and the mean follow the dimensions chip; null values give no chip.
    section = _section(similarity_evidence(similarity_wire("similarity_vote")))

    assert (
        _chip("dimensions · 1536")
        + _chip("min similarity · " + _number("0.38"))
        + _chip("mean similarity · " + CMB_N.format(title="0.5733333333333334", text="0.5733"))
        + _chip("tie · no")
    ) in section

    wire = similarity_wire("similarity_vote")
    wire["similarity"]["min"] = None
    wire["similarity"]["mean"] = None
    plain = _section(similarity_evidence(wire))

    assert _chip("dimensions · 1536") + _chip("tie · no") in plain
    assert "min similarity" not in plain
    assert "mean similarity" not in plain


def test_rd9_a_model_id_with_html_characters_is_escaped() -> None:
    # RD-S10: the model id is data from the Engine.
    wire = similarity_wire("similarity_vote")
    wire["similarity"]["model"] = 'm<b>&"'
    section = _section(similarity_evidence(wire))

    assert _chip("embedding · m&lt;b&gt;&amp;&quot;") in section
    assert "m<b>" not in section


# --- the size limit (NFR) and RD-8: the export ---------------------------------------------------


def _wide_wire(count: int) -> dict[str, Any]:
    """The 'similarity_vote' case with `count` members that all said Paris (one group)."""

    ids = [f"member_{k}" for k in range(1, count + 1)]
    record = CombineSimilarity(
        model="text-embedding-3-small",
        dimensions=1536,
        threshold=0.85,
        members=ids,
        matrix=[[1.0] * count for _ in range(count)],
        groups=[ids],
        min=1.0,
        mean=1.0,
    )
    wire = similarity_wire("similarity_vote")
    row = wire["members"][0]
    wire["members"] = [{**row, "member_id": member_id} for member_id in ids]
    wire["tally"] = [{"value": "Paris", "score": float(count), "holders": ids}]
    wire["agreement"] = 1.0
    wire["similarity"] = record.to_dict()
    return wire


def test_more_than_16_members_shows_16_with_a_note() -> None:
    section = _section(similarity_evidence(_wide_wire(17)))
    table = section[section.index(_SIM_TABLE) : section.index(_TALLY_HEAD)]

    assert table.count("<th scope='row'>") == 16
    assert table.count("<th scope='col'>member_") == 16
    assert "member_16" in table
    assert "member_17" not in table
    assert table.endswith(
        "</table><div class='sf-cmb__nn'>showing 16 of 17 members; the export has the full matrix"
        "</div>"
    )
    # the member table still has every member
    assert "<tr><td>member_17</td>" in section


def test_rd8_the_export_has_the_record() -> None:
    # RD-S4: the JSON export of the report holds the record with the Engine numbers.
    wire = similarity_wire("similarity_vote")
    owner = _candidate(_case(similarity_evidence(wire)))
    report = sf.Report(benchmark=owner.benchmark, case_count=1, candidates=(owner,))

    exported = json.loads(json.dumps(report.to_dict()))
    candidate: dict[str, Any] = exported["candidates"][0]
    operation: dict[str, Any] = candidate["cases"][0]["operations"][-1]

    assert operation["operation_id"] == "op_synthesis_1"
    assert operation["combine"]["similarity"] == wire["similarity"]
