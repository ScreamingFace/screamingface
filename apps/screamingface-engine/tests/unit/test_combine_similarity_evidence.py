"""The similarity record of the combine evidence (OME-2183 similarity vote, unit 1).

FEATURE: OME-2183 similarity vote, unit 1 (similarity-operator): the evidence of a similarity vote
has the key ``similarity`` with the model, the threshold, the matrix, the groups and the minimum
and the mean of the pair values (contracts C8).
STORY: as a reader of a Case result, I see why the members were grouped and how far apart the
answers were, also when a member failed.
INVARIANT defended: OP-17, OP-18, OP-22, OP-23 and OP-24; the record is set exactly for the reducer
similarity_vote, and its groups are the tally holders (ERD INV-E2).
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from typing import Any

import pytest
from combine_golden_support import builtin_vote_spec
from combine_similarity_support import similarity_context, similarity_result, similarity_spec
from combine_support import context_text, run, spec_text
from pydantic import ValidationError

from screamingface_engine.combine.builtins import BUILTIN_OPERATORS
from screamingface_engine.combine.evidence import CombineEvidence, SimilarityRecord

_TEXTS = ("Paris", "It is Paris", "Lyon")
_MATRIX = [[1.0, 0.93, 0.41], [0.93, 1.0, 0.38], [0.41, 0.38, 1.0]]
_MEMBERS = ["member_1", "member_2", "member_3"]


def _spec(member_count: int = 3) -> str:
    return spec_text(similarity_spec(member_count))


def _evidence(
    outputs: Sequence[str],
    matrix: Sequence[Sequence[float]],
    voters: Sequence[str],
    member_count: int = 3,
) -> CombineEvidence:
    texts = [outputs[int(member.rsplit("_", 1)[1]) - 1] for member in voters]
    context = similarity_context(outputs, similarity_result(texts, matrix, voters))
    outcome = run(_spec(member_count), context, registry=BUILTIN_OPERATORS)
    return outcome.evidence


def _gate_record(branch: str) -> str:
    """A whole DECIDE record of an input gate that took ``branch`` (as test_e4c_skip_members)."""
    other = "otherwise" if branch == "then" else "then"
    return json.dumps(
        {
            "schema": "screamingface.gate-decision.v1",
            "gate_id": "gate_1",
            "kind": "input",
            "when": {"observe": "budget.remaining:usd", "cmp": ">=", "value": 0.0},
            "observed": 1.0,
            "passed": branch == "then",
            "wanted": branch,
            "branch": branch,
            "selectors": [],
            "not_run": [
                {"branch": other, "reason": "not_selected", "model_calls": {"min": 0, "max": 0}}
            ],
            "budget": None,
            "result": None,
            "panel": None,
        }
    )


def _wire(evidence: CombineEvidence) -> dict[str, Any]:
    return json.loads(evidence.model_dump_json(by_alias=True))


def _validate(data: dict[str, Any]) -> CombineEvidence:
    return CombineEvidence.model_validate_json(json.dumps(data))


def _record(**overrides: Any) -> SimilarityRecord:
    fields: dict[str, Any] = {
        "model": "m",
        "dimensions": 3,
        "threshold": 0.85,
        "members": ["member_1", "member_2"],
        "matrix": [[1.0, 0.9], [0.9, 1.0]],
        "groups": [["member_1", "member_2"]],
        "min": 0.9,
        "mean": 0.9,
    }
    fields.update(overrides)
    return SimilarityRecord(**fields)


# --- OP-17, OP-22 (OP-S18, OP-S20): the record of a similarity vote ---------------------------


def test_the_evidence_records_the_matrix_and_the_groups() -> None:
    evidence = _evidence(_TEXTS, _MATRIX, _MEMBERS)

    record = evidence.similarity
    assert record is not None
    assert (record.model, record.dimensions, record.threshold) == (
        "text-embedding-3-small",
        1536,
        0.85,
    )
    assert record.members == _MEMBERS
    assert record.matrix == _MATRIX
    assert record.groups == [["member_1", "member_2"], ["member_3"]]
    assert record.groups == [row.holders for row in evidence.tally or ()]


def test_the_record_has_the_min_and_the_mean_of_the_pairs() -> None:
    record = _evidence(_TEXTS, _MATRIX, _MEMBERS).similarity

    assert record is not None
    assert record.min == 0.38
    assert record.mean == 0.5733333333333334
    assert record.mean == math.fsum([0.93, 0.41, 0.38]) / 3


def test_the_wire_record_has_the_contract_shape() -> None:
    wire = _wire(_evidence(_TEXTS, _MATRIX, _MEMBERS))

    assert wire["similarity"] == {
        "model": "text-embedding-3-small",
        "dimensions": 1536,
        "threshold": 0.85,
        "members": _MEMBERS,
        "matrix": _MATRIX,
        "groups": [["member_1", "member_2"], ["member_3"]],
        "min": 0.38,
        "mean": 0.5733333333333334,
    }


# --- OP-23, OP-24 (OP-S21, OP-S22): failed, skipped and lone members -------------------------


def test_a_failed_member_is_a_pair_value_of_zero() -> None:
    evidence = _evidence(("Paris", "It is Paris", ""), [[1.0, 0.93], [0.93, 1.0]], _MEMBERS[:2])

    record = evidence.similarity
    assert record is not None
    assert record.members == ["member_1", "member_2"]
    assert record.min == 0.0
    assert record.mean == 0.93 / 3


def test_a_skipped_member_is_in_no_pair() -> None:
    rows = [
        {"source_position": 1, "source_name": "member_1", "result": "Paris"},
        {"source_position": 2, "source_name": "member_2", "result": "It is Paris"},
        {"source_position": 3, "source_name": "member_3", "result": ""},
    ]
    context = {
        "input": "q",
        "panel": json.dumps(rows),
        "selection": {"member_3": _gate_record("otherwise")},
        "similarity": similarity_result(_TEXTS[:2], [[1.0, 0.93], [0.93, 1.0]], _MEMBERS[:2]),
    }
    evidence = run(_spec(), json.dumps(context), registry=BUILTIN_OPERATORS).evidence

    assert evidence.skipped == ["member_3"]
    record = evidence.similarity
    assert record is not None
    assert (record.min, record.mean) == (0.93, 0.93)


def test_one_asked_member_has_a_null_min_and_mean() -> None:
    evidence = _evidence(("Paris",), [[1.0]], ["member_1"], member_count=1)

    wire = _wire(evidence)["similarity"]
    assert "min" in wire and "mean" in wire
    assert (wire["min"], wire["mean"]) == (None, None)


# --- OP-18: every other reducer keeps its evidence bytes -------------------------------------


def test_a_plain_vote_evidence_has_no_similarity_key() -> None:
    spec = spec_text(builtin_vote_spec(3))
    evidence = run(spec, context_text(["1", "1", "2"]), registry=BUILTIN_OPERATORS).evidence

    wire = _wire(evidence)
    assert "similarity" not in wire
    assert _validate(wire).similarity is None


# --- the evidence model checks ----------------------------------------------------------------


def test_a_vote_evidence_with_a_similarity_record_is_refused() -> None:
    spec = spec_text(builtin_vote_spec(3))
    wire = _wire(run(spec, context_text(["1", "1", "2"]), registry=BUILTIN_OPERATORS).evidence)
    wire["similarity"] = _wire(_evidence(_TEXTS, _MATRIX, _MEMBERS))["similarity"]

    with pytest.raises(ValidationError, match="exactly when the reducer is similarity_vote"):
        _validate(wire)


def test_a_similarity_vote_evidence_without_a_record_is_refused() -> None:
    wire = _wire(_evidence(_TEXTS, _MATRIX, _MEMBERS))
    del wire["similarity"]

    with pytest.raises(ValidationError, match="exactly when the reducer is similarity_vote"):
        _validate(wire)


def test_groups_that_are_not_the_tally_holders_are_refused() -> None:
    wire = _wire(_evidence(_TEXTS, _MATRIX, _MEMBERS))
    wire["similarity"]["groups"] = [["member_1"], ["member_2", "member_3"]]

    with pytest.raises(ValidationError, match="similarity groups are the tally holders"):
        _validate(wire)


def test_the_wire_evidence_of_a_similarity_vote_validates() -> None:
    wire = _wire(_evidence(_TEXTS, _MATRIX, _MEMBERS))

    assert _validate(wire).similarity == _evidence(_TEXTS, _MATRIX, _MEMBERS).similarity


def test_a_valid_record_builds() -> None:
    assert _record().groups == [["member_1", "member_2"]]
    empty = _record(members=[], matrix=[], groups=[], min=None, mean=None, dimensions=None)
    assert empty.groups == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"matrix": [[1.0, 0.9]]},
        {"matrix": [[1.0, 0.9], [0.9]]},
        {"dimensions": 0},
        {"threshold": 0.0},
        {"threshold": 1.5},
        {"mean": None},
        {"min": None},
        {"min": -1.5},
        {"mean": 1.5},
        {"groups": [["member_1"]]},
        {"groups": [["member_1", "member_2"], ["member_1"]]},
        {"groups": [["member_1", "member_2", "member_9"]]},
        {"groups": []},
    ],
    ids=[
        "non_square_rows",
        "short_row",
        "zero_dimensions",
        "zero_threshold",
        "threshold_above_one",
        "min_without_mean",
        "mean_without_min",
        "min_below_minus_one",
        "mean_above_one",
        "groups_miss_a_member",
        "groups_repeat_a_member",
        "groups_name_a_stranger",
        "no_group_with_members",
    ],
)
def test_an_invalid_record_is_refused(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _record(**overrides)


def test_the_similarity_key_sits_between_mean_and_presentation_order() -> None:
    names = list(CombineEvidence.model_fields)

    assert names.index("mean") + 1 == names.index("similarity")
    assert names.index("similarity") + 1 == names.index("presentation_order")
