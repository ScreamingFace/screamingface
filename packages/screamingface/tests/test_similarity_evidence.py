"""The SDK checks a similarity evidence record the way the Engine does (OME-2183; RD-2, RD-3,
RD-8, RD-11).

The wire is the Engine case file `similarity_evidence_cases.json`. Each refusal edits one copy of
the wire and must raise, so a record the Engine would refuse never decodes.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from _combine_contract import requires_engine_app
from _similarity_fixtures import similarity_wire

from screamingface._evaluation.combine_evidence import decode_combine_evidence
from screamingface.combine_evidence import CombineEvidence, CombineSimilarity
from screamingface.errors import ExecutionError
from screamingface.report import CombineSimilarity as ReportCombineSimilarity

_VOTE_OPERATORS = ["whole@1", "identity@1", "mode@1", "first_holder@1"]


def _as_vote(wire: dict[str, Any]) -> None:
    wire["reducer"] = "vote"
    wire["operators"] = list(_VOTE_OPERATORS)


def _decode(wire: dict[str, Any]) -> CombineEvidence:
    decoded = decode_combine_evidence(wire, "Engine evidence")
    assert isinstance(decoded, CombineEvidence)
    return decoded


@requires_engine_app
def test_rd2_a_vote_evidence_without_the_record_decodes_as_before() -> None:
    wire = similarity_wire()
    _as_vote(wire)
    del wire["similarity"]

    decoded = _decode(wire)

    assert decoded.similarity is None
    assert "similarity" not in decoded.to_dict()


def _drop_last_matrix_value(wire: dict[str, Any]) -> None:
    wire["similarity"]["matrix"][0].pop()


def _unknown_group_member(wire: dict[str, Any]) -> None:
    wire["similarity"]["groups"][1] = ["member_9"]


def _member_in_two_groups(wire: dict[str, Any]) -> None:
    wire["similarity"]["groups"][1] = ["member_1"]


def _similarity_on_vote(wire: dict[str, Any]) -> None:
    _as_vote(wire)


def _no_similarity_key(wire: dict[str, Any]) -> None:
    del wire["similarity"]


def _groups_not_tally_holders(wire: dict[str, Any]) -> None:
    wire["similarity"]["groups"] = [["member_3"], ["member_1", "member_2"]]


def _min_set_mean_null(wire: dict[str, Any]) -> None:
    wire["similarity"]["mean"] = None


def _min_above_one(wire: dict[str, Any]) -> None:
    wire["similarity"]["min"] = 1.5


def _dimensions_zero(wire: dict[str, Any]) -> None:
    wire["similarity"]["dimensions"] = 0


def _dimensions_true(wire: dict[str, Any]) -> None:
    wire["similarity"]["dimensions"] = True


def _threshold_zero(wire: dict[str, Any]) -> None:
    wire["similarity"]["threshold"] = 0


def _threshold_above_one(wire: dict[str, Any]) -> None:
    wire["similarity"]["threshold"] = 1.5


def _unknown_key(wire: dict[str, Any]) -> None:
    wire["similarity"]["extra"] = 1


def _missing_key(wire: dict[str, Any]) -> None:
    del wire["similarity"]["mean"]


def _matrix_text(wire: dict[str, Any]) -> None:
    wire["similarity"]["matrix"][0][0] = "1.0"


def _empty_model(wire: dict[str, Any]) -> None:
    wire["similarity"]["model"] = ""


_REFUSALS: list[tuple[str, Callable[[dict[str, Any]], None]]] = [
    ("matrix_not_square", _drop_last_matrix_value),
    ("unknown_group_member", _unknown_group_member),
    ("member_in_two_groups", _member_in_two_groups),
    ("similarity_on_vote", _similarity_on_vote),
    ("no_similarity_key", _no_similarity_key),
    ("groups_not_tally_holders", _groups_not_tally_holders),
    ("min_set_mean_null", _min_set_mean_null),
    ("min_above_one", _min_above_one),
    ("dimensions_zero", _dimensions_zero),
    ("dimensions_true", _dimensions_true),
    ("threshold_zero", _threshold_zero),
    ("threshold_above_one", _threshold_above_one),
    ("unknown_key", _unknown_key),
    ("missing_key", _missing_key),
    ("matrix_text", _matrix_text),
    ("empty_model", _empty_model),
]


@requires_engine_app
@pytest.mark.parametrize(("name", "edit"), _REFUSALS, ids=[name for name, _ in _REFUSALS])
def test_rd3_refusals(name: str, edit: Callable[[dict[str, Any]], None]) -> None:
    wire = similarity_wire()
    edit(wire)

    with pytest.raises(ExecutionError):
        decode_combine_evidence(wire, f"Engine evidence {name}")


@requires_engine_app
def test_rd11_min_and_mean_may_both_be_null() -> None:
    wire = similarity_wire()
    wire["similarity"]["min"] = None
    wire["similarity"]["mean"] = None

    decoded = _decode(wire)

    record = decoded.to_dict()["similarity"]
    assert isinstance(record, dict)
    assert record["min"] is None


@requires_engine_app
def test_rd8_to_dict_keeps_the_engine_key_order() -> None:
    decoded = _decode(similarity_wire())

    keys = list(decoded.to_dict())
    record = decoded.to_dict()["similarity"]
    assert isinstance(record, dict)
    assert keys[keys.index("median") + 1] == "similarity"
    assert keys[keys.index("similarity") + 1] == "presentation_order"
    assert "mean" not in keys
    assert list(record) == [
        "model",
        "dimensions",
        "threshold",
        "members",
        "matrix",
        "groups",
        "min",
        "mean",
    ]


def test_combine_similarity_is_exported_from_report() -> None:
    assert ReportCombineSimilarity is CombineSimilarity
