"""The similarity result reader and checker (OME-2183, similarity vote, contracts C4).

FEATURE: the combine core reads the similarity result of a similarity_vote step and checks it
against the voters before the vote uses it (contracts C4, ERD INV-S1..S4).
STORY: as a benchmark author, a similarity vote fails loudly when the matrix does not describe the
answers it was asked about.
INVARIANT defended: every mismatch is the permanent code similarity_mismatch, and a pair summary
counts a member with no matrix row as 0.0 (Q25 to Q29).
"""

from __future__ import annotations

import json
import math
from typing import Any

import pytest

from screamingface_engine.combine.ports import (
    Answer,
    SimilarityMatrix,
    SimilarityMismatch,
    SpecInvalid,
)
from screamingface_engine.combine.similarity import (
    SIMILARITY_RESULT_SCHEMA,
    check_similarity,
    pair_summary,
    parse_similarity_result,
    read_similarity,
    text_digest,
)

_VALUES = ("alpha text", "beta text", "gamma text")
_MEMBERS = ["member_1", "member_2", "member_3"]
_MATRIX = [[1.0, 0.93, 0.41], [0.93, 1.0, 0.38], [0.41, 0.38, 1.0]]
_UPPER_DIGESTS = [text_digest(value).upper() for value in _VALUES]


def _answer(member_id: str, value: str | None) -> Answer:
    return Answer(member_id=member_id, raw=value, value=value, status="answered", reason=None)


def _fail(member_id: str) -> Answer:
    return Answer(member_id=member_id, raw=None, value=None, status="fail", reason="empty")


def _voters() -> list[Answer]:
    return [_answer(f"member_{index + 1}", value) for index, value in enumerate(_VALUES)]


def _payload(**changes: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema": SIMILARITY_RESULT_SCHEMA,
        "model": "text-embedding-3-small",
        "dimensions": 1536,
        "members": list(_MEMBERS),
        "digests": [text_digest(value) for value in _VALUES],
        "matrix": [list(row) for row in _MATRIX],
        "usage": {"input_tokens": 1500, "cost_usd": "0.00003"},
    }
    payload.update(changes)
    return payload


def _text(payload: dict[str, Any]) -> str:
    return json.dumps(payload)


def _voted_matrix() -> SimilarityMatrix:
    return check_similarity(parse_similarity_result(_text(_payload())), _voters())


def _check_refused(text: str, voters: list[Answer] | None = None) -> None:
    with pytest.raises(SimilarityMismatch) as info:
        check_similarity(parse_similarity_result(text), _voters() if voters is None else voters)
    assert info.value.code == "similarity_mismatch"


def _parse_refused(text: str) -> None:
    with pytest.raises(SimilarityMismatch) as info:
        parse_similarity_result(text)
    assert info.value.code == "similarity_mismatch"


def test_a_valid_result_parses_and_checks() -> None:
    result = parse_similarity_result(_text(_payload()))
    assert result.model == "text-embedding-3-small"
    assert result.dimensions == 1536
    assert result.members == ("member_1", "member_2", "member_3")
    assert result.input_tokens == 1500
    assert result.cost_usd == "0.00003"
    matrix = check_similarity(result, _voters())
    assert matrix.members == ("member_1", "member_2", "member_3")
    assert matrix.rows == ((1.0, 0.93, 0.41), (0.93, 1.0, 0.38), (0.41, 0.38, 1.0))


def test_other_member_ids_are_refused() -> None:
    _check_refused(_text(_payload(members=["member_1", "member_2", "member_9"])))


def test_another_member_order_is_refused() -> None:
    _check_refused(_text(_payload(members=["member_2", "member_1", "member_3"])))


def test_a_wrong_digest_is_refused() -> None:
    digests = [text_digest("other text"), text_digest(_VALUES[1]), text_digest(_VALUES[2])]
    _check_refused(_text(_payload(digests=digests)))


def test_a_missing_member_is_refused() -> None:
    payload = _payload(
        members=["member_1", "member_2"],
        digests=[text_digest(_VALUES[0]), text_digest(_VALUES[1])],
        matrix=[[1.0, 0.93], [0.93, 1.0]],
    )
    _check_refused(_text(payload))


def test_a_matrix_that_is_not_square_is_refused() -> None:
    _parse_refused(_text(_payload(matrix=[[1.0, 0.93, 0.41], [0.93, 1.0], [0.41, 0.38, 1.0]])))


def test_a_matrix_that_is_not_symmetric_is_refused() -> None:
    _check_refused(
        _text(_payload(matrix=[[1.0, 0.93, 0.41], [0.92, 1.0, 0.38], [0.41, 0.38, 1.0]]))
    )


def test_a_value_above_one_is_refused() -> None:
    _check_refused(_text(_payload(matrix=[[1.0, 1.5, 0.41], [1.5, 1.0, 0.38], [0.41, 0.38, 1.0]])))


def test_a_diagonal_that_is_not_one_is_refused() -> None:
    _check_refused(
        _text(_payload(matrix=[[0.99, 0.93, 0.41], [0.93, 1.0, 0.38], [0.41, 0.38, 1.0]]))
    )


def test_a_nan_in_the_matrix_is_refused() -> None:
    nan = float("nan")
    matrix = [[1.0, nan, 0.41], [nan, 1.0, 0.38], [0.41, 0.38, 1.0]]
    text = json.dumps(_payload(matrix=matrix), allow_nan=True)
    _parse_refused(text)


def test_a_bool_in_the_matrix_is_refused() -> None:
    _parse_refused(
        _text(_payload(matrix=[[1.0, True, 0.41], [True, 1.0, 0.38], [0.41, 0.38, 1.0]]))
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"extra": 1},
        {"schema": "screamingface.similarity-result.v0"},
        {"model": ""},
        {"dimensions": 0},
        {"dimensions": True},
        {"dimensions": "3"},
        {"members": ["member_1", "member_1", "member_3"]},
        {"members": ["member_0", "member_2", "member_3"]},
        {"digests": _UPPER_DIGESTS},
        {"usage": {"input_tokens": 1, "cost_usd": "0", "extra": 1}},
        {"usage": {"input_tokens": 1, "cost_usd": "1e-3"}},
        {"usage": {"input_tokens": 1, "cost_usd": "-1"}},
        {"usage": {"input_tokens": -1, "cost_usd": "0"}},
        {"usage": None},
    ],
    ids=[
        "extra-top-key",
        "wrong-schema",
        "empty-model",
        "dimensions-zero",
        "dimensions-bool",
        "dimensions-text",
        "duplicate-member",
        "member-zero",
        "upper-case-digest",
        "usage-extra-key",
        "cost-exponent",
        "cost-negative",
        "input-tokens-negative",
        "usage-not-object",
    ],
)
def test_a_result_with_a_wrong_shape_is_refused(changes: dict[str, Any]) -> None:
    _parse_refused(_text(_payload(**changes)))


@pytest.mark.parametrize("text", ["not json", "[]"], ids=["not-json", "not-object"])
def test_text_that_is_not_one_object_is_refused(text: str) -> None:
    _parse_refused(text)


def test_null_dimensions_and_null_input_tokens_are_accepted() -> None:
    payload = _payload(dimensions=None, usage={"input_tokens": None, "cost_usd": "0"})
    result = parse_similarity_result(_text(payload))
    assert result.dimensions is None
    assert result.input_tokens is None
    assert check_similarity(result, _voters()).dimensions is None


def test_two_voters_with_one_digest_need_identical_rows() -> None:
    values = ("alpha text", "alpha text", "beta text")
    voters = [_answer(f"member_{index + 1}", value) for index, value in enumerate(values)]
    digests = [text_digest(value) for value in values]
    different = [[1.0, 1.0, 0.41], [1.0, 1.0, 0.38], [0.41, 0.38, 1.0]]
    _check_refused(_text(_payload(digests=digests, matrix=different)), voters)


def test_two_voters_with_one_digest_and_one_row_are_accepted() -> None:
    values = ("alpha text", "alpha text", "beta text")
    voters = [_answer(f"member_{index + 1}", value) for index, value in enumerate(values)]
    digests = [text_digest(value) for value in values]
    same = [[1.0, 1.0, 0.41], [1.0, 1.0, 0.41], [0.41, 0.41, 1.0]]
    matrix = check_similarity(
        parse_similarity_result(_text(_payload(digests=digests, matrix=same))), voters
    )
    assert matrix.rows[0] == matrix.rows[1]


def test_a_voter_without_a_value_is_spec_invalid() -> None:
    voters = _voters()
    voters[1] = Answer(member_id="member_2", raw="x", value=None, status="answered", reason=None)
    with pytest.raises(SpecInvalid, match="similarity_vote needs normalized values"):
        check_similarity(parse_similarity_result(_text(_payload())), voters)


def test_read_similarity_of_no_text_is_none() -> None:
    assert read_similarity(None, _voters()) is None


def test_read_similarity_checks_the_matrix_against_the_voters_given() -> None:
    answers = [_voters()[0], _voters()[2]]
    payload = _payload(
        members=["member_1", "member_3"],
        digests=[text_digest(_VALUES[0]), text_digest(_VALUES[2])],
        matrix=[[1.0, 0.41], [0.41, 1.0]],
    )
    matrix = read_similarity(_text(payload), answers)
    assert matrix is not None
    assert matrix.members == ("member_1", "member_3")
    assert matrix.value("member_1", "member_3") == 0.41


def test_the_pair_summary_of_three_members() -> None:
    low, mean = pair_summary(_voted_matrix(), ["member_1", "member_2", "member_3"])
    assert low == 0.38
    assert mean == math.fsum([0.93, 0.41, 0.38]) / 3
    assert mean == 0.5733333333333334


def test_a_failed_member_counts_as_zero_in_its_pairs() -> None:
    asked = ["member_1", "member_2", "member_3", "member_4"]
    low, mean = pair_summary(_voted_matrix(), asked)
    assert low == 0.0
    assert mean == math.fsum([0.93, 0.41, 0.38, 0.0, 0.0, 0.0]) / 6


def test_a_member_left_out_of_asked_is_in_no_pair() -> None:
    assert pair_summary(_voted_matrix(), ["member_1", "member_2"]) == (0.93, 0.93)


@pytest.mark.parametrize("asked", [[], ["member_1"]], ids=["none", "one"])
def test_fewer_than_two_asked_members_have_no_pair(asked: list[str]) -> None:
    assert pair_summary(_voted_matrix(), asked) == (None, None)


# --- design review 2026-12-17: the reader does not trust the writer (contracts C4) ------------


def test_a_duplicate_key_is_refused() -> None:
    doubled = _text(_payload())[:-1] + ', "members": ["member_1", "member_2", "member_3"]}'
    assert json.loads(doubled)["members"] == _MEMBERS  # the plain decoder keeps the last key

    _parse_refused(doubled)


def test_a_negative_zero_is_read_as_zero() -> None:
    payload = _payload(
        members=_MEMBERS[:2],
        digests=[text_digest(value) for value in _VALUES[:2]],
        matrix=[[1.0, -0.0], [0.0, 1.0]],
    )

    result = parse_similarity_result(_text(payload))

    assert math.copysign(1.0, result.matrix[0][1]) == 1.0


def test_a_result_with_no_member_parses_and_checks() -> None:
    # OP-S14: with no voter the similarity source makes no call; the step then abstains no_votes.
    payload = _payload(
        dimensions=None,
        members=[],
        digests=[],
        matrix=[],
        usage={"input_tokens": None, "cost_usd": "0"},
    )

    result = parse_similarity_result(_text(payload))

    assert (result.members, result.matrix, result.dimensions) == ((), (), None)
    assert check_similarity(result, []).rows == ()
