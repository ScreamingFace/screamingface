"""The similarity voters of one call, read by the route and the combine call (OME-2183 unit 3).

FEATURE: OME-2183 similarity vote, unit 3 (similarity-route): the route reads the voters and their
normalized values through the same code path as the combine call.
STORY: as the Engine, a similarity call embeds the same texts that the vote then reads, so the
matrix and the vote describe the same answers (SC-9).
INVARIANT defended: one voter rule (CombineInput.voters), one size cap, one context parser.
"""

from __future__ import annotations

import json

import pytest
from combine_similarity_support import (
    similarity_context,
    similarity_intent,
    similarity_result,
    similarity_spec,
    step,
)
from combine_support import context_text, run, spec_text

from screamingface_engine.combine.builtins import BUILTIN_OPERATORS
from screamingface_engine.combine.endpoint import (
    MAX_SPEC_BYTES,
    read_similarity_voters,
)
from screamingface_engine.combine.ports import MAX_OUTPUT_READ_BYTES, CombineError


def _read(intent: str, outputs: list[str]):
    return read_similarity_voters(BUILTIN_OPERATORS, intent, context_text(outputs))


def _code(intent: str, context: str) -> str:
    with pytest.raises(CombineError) as caught:
        read_similarity_voters(BUILTIN_OPERATORS, intent, context)
    return caught.value.code


def test_the_voters_are_the_members_that_answered():
    _, voters = _read(similarity_intent(), ["Paris", "   ", "Lyon"])

    assert tuple(voter.member_id for voter in voters) == ("member_1", "member_3")
    assert tuple(voter.value for voter in voters) == ("Paris", "Lyon")


def test_the_values_are_normalized():
    _, voters = _read(
        similarity_intent(member_count=2, normalize=step("text@1")),
        ["  Paris   Is Nice. ", "Lyon"],
    )

    assert voters[0].value == "paris is nice"


def test_an_oversize_output_is_not_a_voter():
    _, voters = _read(
        similarity_intent(member_count=2), ["x" * (MAX_OUTPUT_READ_BYTES + 1), "Lyon"]
    )

    assert "member_1" not in [voter.member_id for voter in voters]


def test_the_route_voters_match_the_combine_call():
    outputs = ["Paris", "Lyon", "Paris"]
    spec, voters = _read(similarity_intent(), outputs)
    result = similarity_result(
        [voter.value or "" for voter in voters],
        [[1.0, 0.5, 1.0], [0.5, 1.0, 0.5], [1.0, 0.5, 1.0]],
        [voter.member_id for voter in voters],
    )

    outcome = run(
        spec_text(similarity_spec()),
        similarity_context(outputs, result),
        registry=BUILTIN_OPERATORS,
    )

    assert spec.members == ("member_1", "member_2", "member_3")
    assert outcome.output == "Paris"


def test_an_unknown_extract_operator_is_combine_operator_unknown():
    code = _code(similarity_intent(extract=step("nope@1")), context_text(["Paris"]))

    assert code == "combine_operator_unknown"


def test_bad_operator_args_are_combine_spec_invalid():
    code = _code(similarity_intent(extract=step("whole@1", {"x": 1})), context_text(["Paris"]))

    assert code == "combine_spec_invalid"


@pytest.mark.parametrize("key", ["similarity", "sources"])
def test_a_context_with_similarity_or_sources_is_refused(key: str):
    body = json.loads(context_text(["Paris", "Lyon"]))
    body[key] = "{}" if key == "similarity" else {}

    assert _code(similarity_intent(member_count=2), json.dumps(body)) == "combine_spec_invalid"


def test_a_spec_over_64_kib_is_combine_input_too_large():
    intent = similarity_intent(model="m" * MAX_SPEC_BYTES)

    assert _code(intent, context_text(["Paris"])) == "combine_input_too_large"


def test_more_than_256_members_is_combine_input_too_large():
    intent = similarity_intent(member_count=257)

    assert _code(intent, context_text(["Paris"] * 257)) == "combine_input_too_large"


def test_a_spec_over_64_kib_names_the_similarity_spec():
    intent = similarity_intent(model="m" * MAX_SPEC_BYTES)

    with pytest.raises(CombineError) as caught:
        read_similarity_voters(BUILTIN_OPERATORS, intent, context_text(["Paris"]))

    assert str(caught.value) == "the similarity spec exceeds 64 KiB"
