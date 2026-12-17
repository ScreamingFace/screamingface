"""similarity_mode@1 groups the voters by their similarity matrix (OME-2183, unit 1).

FEATURE: an author gets one vote for each group of answers that are alike; a chain of similar
answers is not a group (PRD strict-group-operator, section 2.2).
STORY: as an author of a similarity vote, the answers that the embedding model holds alike count
once, and the winner is the group with the most members.
INVARIANT defended: a voter joins the first group where it is similar to every member (strict rule);
a tie keeps creation order; the output does not depend on a hash seed; a bad threshold is refused.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Sequence
from typing import Any, cast

import httpx
import pytest
from combine_golden_support import (
    FIXTURE_DIR,
    combine_input,
    member_readings,
    readings_from_rows,
)
from hash_seed_support import stdout_across_seeds

from screamingface_engine.app import create_app
from screamingface_engine.combine.builtins import BUILTIN_OPERATORS
from screamingface_engine.combine.operators.similarity import similarity_mode
from screamingface_engine.combine.ports import (
    CombineInput,
    OpArgs,
    Reduction,
    Selection,
    SelectOp,
    SimilarityMatrix,
    SpecInvalid,
    canonical_decimal,
)
from screamingface_engine.config import Settings
from screamingface_engine.testing import InMemoryEventStream

_FIXTURE = FIXTURE_DIR / "similarity" / "similarity_mode@1.json"
_THRESHOLD: OpArgs = {"threshold": 0.85}
_CHECK_ARGS = BUILTIN_OPERATORS.resolve("similarity_mode@1", "reduce").check_args
_FIRST_HOLDER = BUILTIN_OPERATORS.resolve("first_holder@1", "select")
_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["threshold"],
    "properties": {"threshold": {"type": "number", "exclusiveMinimum": 0, "maximum": 1}},
}


def _voters(values: Sequence[str | None], rows: Sequence[Sequence[float]]) -> CombineInput:
    """member_1..N with these values (None is a failed member); the matrix covers the voters."""
    voters = tuple(f"member_{index + 1}" for index, value in enumerate(values) if value is not None)
    matrix = SimilarityMatrix("m", 3, voters, tuple(tuple(row) for row in rows))
    return dataclasses.replace(combine_input(member_readings(values)), similarity=matrix)


def _tally(reduction: Reduction) -> list[dict[str, Any]]:
    assert reduction.tally is not None
    return [
        {"value": row.value, "score": canonical_decimal(row.score), "holders": list(row.holders)}
        for row in reduction.tally
    ]


def _first_holder(reduction: Reduction, combined: CombineInput) -> Selection:
    return cast("SelectOp", _FIRST_HOLDER.run)(reduction, combined, {})


def _fixture_cases() -> list[Any]:
    cases = json.loads(_FIXTURE.read_text("utf-8"))["cases"]
    return [pytest.param(case, id=case["name"]) for case in cases]


def test_the_golden_fixture_names_the_operator() -> None:
    assert json.loads(_FIXTURE.read_text("utf-8"))["op"] == "similarity_mode@1"


@pytest.mark.parametrize("case", _fixture_cases())
def test_golden_case_matches(case: dict[str, Any]) -> None:
    given = case["input"]
    sim = given["similarity"]
    matrix = SimilarityMatrix(
        sim["model"],
        sim["dimensions"],
        tuple(sim["members"]),
        tuple(tuple(float(number) for number in row) for row in sim["rows"]),
    )
    combined = dataclasses.replace(
        combine_input(readings_from_rows(given["readings"])), similarity=matrix
    )
    reduction = similarity_mode(combined, case["args"])
    assert _tally(reduction) == case["expect"]["tally"]
    assert str(reduction.failed_score) == case["expect"]["failed_score"]


def test_a_voter_joins_the_first_group_it_is_similar_to_every_member_of() -> None:
    # OP-7: member_3 is similar to the one member of both groups; it joins the first group.
    combined = _voters(["A", "B", "C"], [[1, 0.1, 0.9], [0.1, 1, 0.9], [0.9, 0.9, 1]])
    assert _tally(similarity_mode(combined, _THRESHOLD)) == [
        {"value": "A", "score": "2", "holders": ["member_1", "member_3"]},
        {"value": "B", "score": "1", "holders": ["member_2"]},
    ]


def test_groups_of_the_same_size_keep_creation_order_and_first_holder_reports_a_tie() -> None:
    # OP-8: "B" is the first answer, so its group comes first although "A" sorts before it.
    combined = _voters(["B", "A"], [[1, 0.1], [0.1, 1]])
    reduction = similarity_mode(combined, _THRESHOLD)
    assert _tally(reduction) == [
        {"value": "B", "score": "1", "holders": ["member_1"]},
        {"value": "A", "score": "1", "holders": ["member_2"]},
    ]
    selection = _first_holder(reduction, combined)
    assert (selection.chosen, selection.tie) == (("member_1",), True)


def test_two_groups_of_two_tie_and_the_first_group_wins() -> None:
    # OP-S12: four voters in two groups of two; the group of the first answer wins, with a tie.
    rows = [[1, 0.9, 0.1, 0.1], [0.9, 1, 0.1, 0.1], [0.1, 0.1, 1, 0.9], [0.1, 0.1, 0.9, 1]]
    combined = _voters(["B", "B", "A", "A"], rows)
    reduction = similarity_mode(combined, _THRESHOLD)
    assert _tally(reduction) == [
        {"value": "B", "score": "2", "holders": ["member_1", "member_2"]},
        {"value": "A", "score": "2", "holders": ["member_3", "member_4"]},
    ]
    selection = _first_holder(reduction, combined)
    assert (selection.chosen, selection.tie) == (("member_1",), True)
    assert selection.agreement == pytest.approx(2 / 4)


def test_all_agree_gives_one_row_and_one_voter_gives_one_row() -> None:
    # OP-9
    everyone = _voters(["A", "A", "A"], [[1, 1, 1], [1, 1, 1], [1, 1, 1]])
    assert _tally(similarity_mode(everyone, _THRESHOLD)) == [
        {"value": "A", "score": "3", "holders": ["member_1", "member_2", "member_3"]},
    ]
    one = _voters(["A"], [[1]])
    assert _tally(similarity_mode(one, _THRESHOLD)) == [
        {"value": "A", "score": "1", "holders": ["member_1"]},
    ]


def test_no_voter_gives_an_empty_tally() -> None:
    # OP-9: no voter and no failed member
    assert _tally(similarity_mode(_voters([], []), _THRESHOLD)) == []


def test_threshold_one_joins_only_identical_answers() -> None:
    # OP-10
    combined = _voters(["A", "A"], [[1, 1], [1, 1]])
    assert _tally(similarity_mode(combined, {"threshold": 1})) == [
        {"value": "A", "score": "2", "holders": ["member_1", "member_2"]},
    ]


def test_first_holder_agreement_counts_the_failed_members_against_the_winner() -> None:
    # OP-2: 2 of 3 voters agree; OP-3: with one more failed member the share is 2 of 4.
    combined = _voters(["A", "A", "B"], [[1, 0.93, 0.41], [0.93, 1, 0.38], [0.41, 0.38, 1]])
    selection = _first_holder(similarity_mode(combined, _THRESHOLD), combined)
    assert selection.agreement == pytest.approx(2 / 3)
    assert selection.tie is False

    with_failed = _voters(
        ["A", "A", "B", None], [[1, 0.93, 0.41], [0.93, 1, 0.38], [0.41, 0.38, 1]]
    )
    assert _first_holder(
        similarity_mode(with_failed, _THRESHOLD), with_failed
    ).agreement == pytest.approx(2 / 4)


def test_a_failed_member_counts_against_the_winner_in_the_agreement() -> None:
    # OP-S11: 2 similar voters and 1 failed member: the winner holds 2 of 3.
    combined = _voters(["A", "A", None], [[1, 0.9], [0.9, 1]])
    reduction = similarity_mode(combined, _THRESHOLD)
    assert str(reduction.failed_score) == "1"
    selection = _first_holder(reduction, combined)
    assert selection.agreement == pytest.approx(2 / 3)


def test_a_missing_matrix_is_refused() -> None:
    combined = combine_input(member_readings(["A", "B"]))
    with pytest.raises(SpecInvalid, match="needs the similarity matrix"):
        similarity_mode(combined, _THRESHOLD)


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"threshold": 0},
        {"threshold": -0.1},
        {"threshold": 1.01},
        {"threshold": float("inf")},
        {"threshold": float("nan")},
        {"threshold": True},
        {"threshold": "0.8"},
        {"threshold": 0.8, "x": 1},
    ],
)
def test_check_args_refuses_a_bad_threshold(args: OpArgs) -> None:
    # OP-11
    with pytest.raises(SpecInvalid):
        _CHECK_ARGS(args)


@pytest.mark.parametrize("args", [{"threshold": 1}, {"threshold": 0.85}])
def test_check_args_accepts_a_threshold_above_zero_and_at_most_one(args: OpArgs) -> None:
    _CHECK_ARGS(args)


def test_the_tally_is_the_same_under_every_hash_seed() -> None:
    # OP-15
    outputs = stdout_across_seeds(
        "from similarity_seed_scenario import scenario; print(scenario())", (0, 1, 2)
    )
    assert len(outputs) == 3
    assert all(outputs)
    assert len(set(outputs)) == 1


@pytest.mark.asyncio
async def test_get_v1_operators_lists_similarity_mode_with_its_args_schema() -> None:
    # OP-19 (contracts C9)
    app = create_app(Settings(jwt_secret="s"), stream=InMemoryEventStream())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://engine.test"
    ) as client:
        listed = {
            entry["id"]: entry for entry in (await client.get("/v1/operators")).json()["data"]
        }
    assert listed["similarity_mode@1"]["stage"] == "reduce"
    assert listed["similarity_mode@1"]["args_schema"] == _SCHEMA
