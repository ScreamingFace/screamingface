"""The similarity result of a similarity_vote step: parse, digest, check and pair summary.

FEATURE: OME-2183 similarity vote. The combine core reads the SIMILARITY_RESULT text of the
similarity source and checks it against the voters before the vote uses it (contracts C4, ERD
INV-S1..S4).

INVARIANT: pure. The module imports only the standard library and the combine ports. Every
mismatch raises SimilarityMismatch, whose code is similarity_mismatch, with a fixed message that
names the rule and never the content.

WHY: math.fsum gives the mean with one exact rounding, so the value is the same in every order.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import cast

from screamingface_engine.combine.ports import (
    Answer,
    SimilarityMatrix,
    SimilarityMismatch,
    SpecInvalid,
    loads_bounded,
)

SIMILARITY_RESULT_SCHEMA = "screamingface.similarity-result.v1"
_TOP_KEYS = frozenset({"schema", "model", "dimensions", "members", "digests", "matrix", "usage"})
_USAGE_KEYS = frozenset({"input_tokens", "cost_usd"})
_MEMBER = re.compile(r"member_[1-9][0-9]*")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_COST = re.compile(r"[0-9]+(?:\.[0-9]+)?")


def text_digest(text: str) -> str:
    """The SHA-256 (lowercase hex) of the UTF-8 bytes of a normalized voter text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class SimilarityResult:
    """One parsed SIMILARITY_RESULT, before it is checked against the voters."""

    model: str
    dimensions: int | None
    members: tuple[str, ...]
    digests: tuple[str, ...]
    matrix: tuple[tuple[float, ...], ...]
    input_tokens: int | None
    cost_usd: str


def _mismatch(rule: str) -> SimilarityMismatch:
    return SimilarityMismatch(f"the similarity result breaks the rule: {rule}")


def parse_similarity_result(text: str) -> SimilarityResult:
    """Strict shape of one SIMILARITY_RESULT (contracts C4). Every failure is a mismatch."""
    try:
        decoded = loads_bounded(text, unique_keys=True)
    except ValueError as exc:
        raise _mismatch("the text is one JSON object") from exc
    if not isinstance(decoded, dict) or set(decoded) != _TOP_KEYS:
        raise _mismatch("the top-level keys")
    if decoded["schema"] != SIMILARITY_RESULT_SCHEMA:
        raise _mismatch("the schema id")
    model = _model(decoded["model"])
    members = _members(decoded["members"])
    digests = _digests(decoded["digests"], len(members))
    matrix = _matrix(decoded["matrix"], len(members))
    return SimilarityResult(
        model=model,
        dimensions=_dimensions(decoded["dimensions"]),
        members=members,
        digests=digests,
        matrix=matrix,
        input_tokens=_input_tokens(decoded["usage"]),
        cost_usd=_cost(decoded["usage"]),
    )


def _model(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise _mismatch("the model")
    return value


def _dimensions(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise _mismatch("the dimensions")
    return value


def _members(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise _mismatch("the members")
    if not all(isinstance(member, str) and _MEMBER.fullmatch(member) for member in value):
        raise _mismatch("the members")
    if len(set(value)) != len(value):
        raise _mismatch("the members are unique")
    return tuple(cast("list[str]", value))


def _digests(value: object, count: int) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) != count:
        raise _mismatch("the digests")
    if not all(isinstance(digest, str) and _DIGEST.fullmatch(digest) for digest in value):
        raise _mismatch("the digests")
    return tuple(cast("list[str]", value))


def _matrix(value: object, count: int) -> tuple[tuple[float, ...], ...]:
    if not isinstance(value, list) or len(value) != count:
        raise _mismatch("the matrix is square")
    return tuple(_row(row, count) for row in value)


def _row(value: object, count: int) -> tuple[float, ...]:
    if not isinstance(value, list) or len(value) != count:
        raise _mismatch("the matrix is square")
    return tuple(_number(number) for number in value)


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _mismatch("the matrix numbers")
    try:
        number = float(value)
    except OverflowError as exc:
        raise _mismatch("the matrix numbers are finite") from exc
    if not math.isfinite(number):
        raise _mismatch("the matrix numbers are finite")
    # WHY + 0.0: it turns -0.0 into 0.0, so a mirror cell and the minimum never show a negative
    # zero.
    return number + 0.0


def _usage(value: object) -> dict[str, object]:
    if not isinstance(value, dict) or set(value) != _USAGE_KEYS:
        raise _mismatch("the usage keys")
    return cast("dict[str, object]", value)


def _input_tokens(value: object) -> int | None:
    tokens = _usage(value)["input_tokens"]
    if tokens is None:
        return None
    if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens < 0:
        raise _mismatch("the input tokens")
    return tokens


def _cost(value: object) -> str:
    cost = _usage(value)["cost_usd"]
    if not isinstance(cost, str) or not _COST.fullmatch(cost):
        raise _mismatch("the cost")
    return cost


def check_similarity(result: SimilarityResult, voters: Sequence[Answer]) -> SimilarityMatrix:
    """The matrix, when it describes exactly these voters (OP-4, OP-5, SC-9)."""
    if result.members != tuple(voter.member_id for voter in voters):
        raise _mismatch("the members are the voters, in order")
    texts = tuple(_value(voter) for voter in voters)
    for index, text in enumerate(texts):
        if result.digests[index] != text_digest(text):
            raise _mismatch("the digests are the voter texts")
    _check_rows(result)
    return SimilarityMatrix(
        model=result.model,
        dimensions=result.dimensions,
        members=result.members,
        rows=result.matrix,
    )


def _value(voter: Answer) -> str:
    if voter.value is None:
        raise SpecInvalid("similarity_vote needs normalized values")
    return voter.value


def _check_rows(result: SimilarityResult) -> None:
    _check_range(result.matrix)
    _check_diagonal_and_symmetry(result.matrix)
    _check_twins(result)


def _check_range(matrix: tuple[tuple[float, ...], ...]) -> None:
    for row in matrix:
        if not all(-1.0 <= number <= 1.0 for number in row):
            raise _mismatch("the matrix values are in [-1, 1]")


def _check_diagonal_and_symmetry(matrix: tuple[tuple[float, ...], ...]) -> None:
    for index, row in enumerate(matrix):
        if row[index] != 1.0:
            raise _mismatch("the diagonal is 1")
        for other in range(len(matrix)):
            if matrix[index][other] != matrix[other][index]:
                raise _mismatch("the matrix is symmetric")


def _check_twins(result: SimilarityResult) -> None:
    # WHY: two voters with one digest have one text, so they must have one row (C4).
    for first in range(len(result.members)):
        for second in range(first + 1, len(result.members)):
            if result.digests[first] == result.digests[second]:
                if result.matrix[first] != result.matrix[second]:
                    raise _mismatch("voters with one digest have one row")


def read_similarity(text: str | None, voters: Sequence[Answer]) -> SimilarityMatrix | None:
    """None when there is no similarity text; else the checked matrix of these voters."""
    if text is None:
        return None
    return check_similarity(parse_similarity_result(text), voters)


def pair_summary(
    matrix: SimilarityMatrix, asked: Sequence[str]
) -> tuple[float | None, float | None]:
    """The minimum and the mean of the pairs of the asked members (OP-22, OP-23, OP-24).

    INVARIANT: a pair with a member that has no matrix row (a failed member) counts as 0.0; with
    fewer than two asked members there is no pair, and the result is (None, None).
    """
    values = [
        _pair_value(matrix, first, second)
        for index, first in enumerate(asked)
        for second in asked[index + 1 :]
    ]
    if not values:
        return None, None
    return min(values), math.fsum(values) / len(values)


def _pair_value(matrix: SimilarityMatrix, first: str, second: str) -> float:
    if first in matrix.members and second in matrix.members:
        return matrix.value(first, second)
    return 0.0


__all__ = [
    "SIMILARITY_RESULT_SCHEMA",
    "SimilarityResult",
    "check_similarity",
    "pair_summary",
    "parse_similarity_result",
    "read_similarity",
    "text_digest",
]
