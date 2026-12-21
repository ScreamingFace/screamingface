"""Similarity operator: the strict group rule of the similarity vote (OME-2183, unit 1).

FEATURE: a similarity vote counts one vote for each group of answers that the embedding model holds
alike (PRD strict-group-operator, section 2.2). A chain of similar answers is not a group.
STORY: as an author of a similarity vote, the answers that mean the same count once, and the
winning group is the one with the most members.

Mental model: a sorting tray. Each voter is put in the first tray whose every member it is similar
to; when no tray fits, it opens a new tray. The trays are listed from most to fewest members, and
equal trays keep the order in which they were opened. A failed member drops a blank ballot: it is in
no row, but it counts against the winner (`failed_score`, OME-2182).

INVARIANT: the operator is pure and holds no state; voters are read in author order, and the sort is
stable. The combine core checks the matrix before this runs (P10); the operator only reads it.
"""

from __future__ import annotations

from decimal import Decimal
from types import MappingProxyType
from typing import cast

from screamingface_engine.combine.ports import (
    Answer,
    CombineInput,
    OpArgs,
    OperatorDescriptor,
    Reduction,
    SpecInvalid,
    TallyRow,
)


def _check_threshold_args(args: OpArgs) -> None:
    threshold = args.get("threshold")
    # WHY the chained comparison: it refuses NaN and both infinities, with no float conversion.
    if (
        set(args) != {"threshold"}
        or isinstance(threshold, bool)
        or not isinstance(threshold, (int, float))
        or not 0 < threshold <= 1
    ):
        raise SpecInvalid('similarity_mode@1 takes {"threshold": a number above 0 and at most 1}')


def _row(group: list[Answer]) -> TallyRow:
    first = group[0]
    if first.value is None:
        raise SpecInvalid("similarity_mode@1 needs normalized values")
    return TallyRow(first.value, Decimal(len(group)), tuple(answer.member_id for answer in group))


def similarity_mode(combine_input: CombineInput, args: OpArgs, /) -> Reduction:
    """One vote per group: a voter joins the first group it is similar to every member of."""
    matrix = combine_input.similarity
    if matrix is None:
        raise SpecInvalid("similarity_mode@1 needs the similarity matrix")
    threshold = cast("float", args["threshold"])  # check_args ran first
    groups: list[list[Answer]] = []
    for voter in combine_input.voters:
        for group in groups:
            if all(matrix.value(voter.member_id, held.member_id) >= threshold for held in group):
                group.append(voter)
                break
        else:
            groups.append([voter])
    rows = [_row(group) for group in groups]
    # WHY: the sort is stable, so an equal score keeps creation order.
    rows.sort(key=lambda row: row.score, reverse=True)
    return Reduction(tally=tuple(rows), failed_score=Decimal(len(combine_input.failed)))


OPERATORS: tuple[OperatorDescriptor, ...] = (
    OperatorDescriptor(
        "similarity_mode",
        1,
        "reduce",
        "Groups the voters whose answers are similar to every member of the group; one vote each.",
        similarity_mode,
        # AIDEV-NOTE: the top level is read-only; the nested "properties" stays a plain dict because
        # ports.catalog_entry deep-copies the schema and a mappingproxy cannot be deep-copied.
        args_schema=MappingProxyType(
            {
                "type": "object",
                "additionalProperties": False,
                "required": ("threshold",),
                "properties": {
                    "threshold": {"type": "number", "exclusiveMinimum": 0, "maximum": 1}
                },
            }
        ),
        check_args=_check_threshold_args,
    ),
)

__all__ = ["OPERATORS"]
