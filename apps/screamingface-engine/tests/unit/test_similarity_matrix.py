"""The pure similarity arithmetic of the similarity vote (OME-2183, units 3 and 4).

FEATURE: the distinct texts, the cosine matrix, the cost rule and the SIMILARITY_RESULT text of
one similarity_vote step (PRD similarity-call section 2.1 steps 2, 3 and 5, section 4; contracts
C2 and C4; plan P1, P12 and P16; live facts L3).
SC-8: the matrix is symmetric with a diagonal of one. SC-10: fewer than two texts need no vector.
SC-11: duplicate texts share one row. SC-12: an empty text is one to empty and zero to others.
SC-13: a price with prompt tokens gives the estimated cost. SC-19: the same vectors give the same
bytes. SC-31: a price that is not set and no reply cost gives zero. SC-32: a price with no token
count is not computable. SC-34: a reply cost wins over the estimate.
"""

from __future__ import annotations

import json
from decimal import Decimal, localcontext

import pytest
from combine_similarity_support import SIMILARITY_MODEL

from screamingface_engine.combine.ports import canonical_decimal
from screamingface_engine.combine.similarity import (
    SIMILARITY_RESULT_SCHEMA,
    parse_similarity_result,
    text_digest,
)
from screamingface_engine.world.similarity_matrix import (
    MAX_DISTINCT_TEXTS,
    call_cost,
    cosine,
    distinct_texts,
    result_text,
    similarity_rows,
)


def test_distinct_texts_keep_first_appearance_order_and_drop_empty() -> None:
    assert distinct_texts(["b", "a", "b", "", "a", "c"]) == ("b", "a", "c")


def test_the_distinct_text_limit_is_sixteen() -> None:
    assert MAX_DISTINCT_TEXTS == 16


def test_cosine_of_simple_vectors() -> None:
    assert cosine([1.0, 0.0], [0.0, 1.0]) == 0.0
    assert cosine([1.0, 0.0], [2.0, 0.0]) == 1.0
    assert cosine([1.0, 0.0], [-1.0, 0.0]) == -1.0
    assert cosine([3.0, 4.0], [4.0, 3.0]) == pytest.approx(24 / 25)


def test_cosine_of_a_zero_vector_raises() -> None:
    with pytest.raises(ValueError):
        cosine([0.0, 0.0], [1.0, 0.0])


def test_three_texts_give_a_symmetric_matrix_with_a_diagonal_of_one() -> None:
    # SC-8
    rows = similarity_rows(
        ("x", "y", "z"),
        ("x", "y", "z"),
        [[1.0, 0.0], [0.6, 0.8], [0.0, 1.0]],
    )
    for index in range(3):
        assert rows[index][index] == 1.0
        for other in range(3):
            assert rows[index][other] == rows[other][index]
    assert rows[0][1] == pytest.approx(0.6)


def test_duplicates_share_one_row() -> None:
    # SC-11
    rows = similarity_rows(("x", "y", "x"), ("x", "y"), [[1.0, 0.0], [0.0, 1.0]])
    assert rows[0] == rows[2]
    assert rows[0][2] == 1.0


def test_an_empty_text_is_one_to_empty_and_zero_to_others() -> None:
    # SC-12
    rows = similarity_rows(("", "x", "", "y"), ("x", "y"), [[1.0, 0.0], [0.0, 1.0]])
    assert rows[0][2] == 1.0
    assert rows[0][1] == 0.0
    assert rows[0][3] == 0.0


def test_fewer_than_two_texts_need_no_vectors() -> None:
    # SC-10
    rows = similarity_rows(("x", "x", "x"), ("x",), [])
    assert rows == ((1.0, 1.0, 1.0), (1.0, 1.0, 1.0), (1.0, 1.0, 1.0))
    assert similarity_rows(("", "x"), ("x",), []) == ((1.0, 0.0), (0.0, 1.0))


def test_the_same_vectors_give_the_same_bytes() -> None:
    # SC-19
    first = result_text(
        model=SIMILARITY_MODEL,
        dimensions=2,
        members=("member_1", "member_2"),
        values=("a", "b"),
        rows=((1.0, 0.5), (0.5, 1.0)),
        input_tokens=5,
        cost_usd="0.00000075",
    )
    second = result_text(
        model=SIMILARITY_MODEL,
        dimensions=2,
        members=("member_1", "member_2"),
        values=("a", "b"),
        rows=((1.0, 0.5), (0.5, 1.0)),
        input_tokens=5,
        cost_usd="0.00000075",
    )
    assert first == second


def test_the_values_are_clamped() -> None:
    # INVARIANT: a rounding error must not take a cosine above 1 or below -1.
    rows = similarity_rows(("a", "b"), ("a", "b"), [[0.1] * 7, [0.1] * 7])
    assert rows[0][1] <= 1.0
    assert rows[0][1] >= -1.0
    assert cosine([0.1] * 7, [0.1] * 7) <= 1.0


@pytest.mark.parametrize(
    ("reply_cost", "prompt_tokens", "price", "expected"),
    [
        # SC-34: the reply cost wins.
        (Decimal("0.000225"), 1500, Decimal("0.02"), Decimal("0.000225")),
        # L3: an exponent cost is kept as an exact value.
        (Decimal("7.5E-7"), None, None, "0.00000075"),
        # SC-13: the estimate from the token count and the price.
        (None, 1500, Decimal("0.02"), "0.00003"),
        # SC-31: no price and no reply cost is zero.
        (None, 5, None, Decimal(0)),
        (None, None, None, Decimal(0)),
        (None, 1500, Decimal("0"), "0"),
        # SC-32: a price with no token count is not computable.
        (None, None, Decimal("0.02"), None),
    ],
)
def test_call_cost(
    reply_cost: Decimal | None,
    prompt_tokens: int | None,
    price: Decimal | None,
    expected: Decimal | str | None,
) -> None:
    cost = call_cost(reply_cost, prompt_tokens, price)
    if expected is None:
        assert cost is None
    elif isinstance(expected, str):
        assert cost is not None
        assert canonical_decimal(cost) == expected
    else:
        assert cost == expected


def test_call_cost_estimate_is_exact_and_has_no_exponent() -> None:
    cost = call_cost(None, 123456789, Decimal("0.123456789123"))
    with localcontext() as context:
        context.prec = 200
        expected = (Decimal(123456789) * Decimal("0.123456789123")).scaleb(-6)
    assert cost == expected
    assert cost == Decimal("15.241578765375706047")
    assert cost is not None
    assert "E" not in canonical_decimal(cost)


def test_the_result_text_is_a_similarity_result() -> None:
    text = result_text(
        model=SIMILARITY_MODEL,
        dimensions=3072,
        members=("member_1", "member_2"),
        values=("a", "b"),
        rows=((1.0, 0.5), (0.5, 1.0)),
        input_tokens=5,
        cost_usd="0.00000075",
    )
    decoded = json.loads(text)
    assert list(decoded) == [
        "schema",
        "model",
        "dimensions",
        "members",
        "digests",
        "matrix",
        "usage",
    ]
    assert decoded["schema"] == SIMILARITY_RESULT_SCHEMA
    assert decoded["digests"] == [text_digest("a"), text_digest("b")]
    assert '"a"' not in text
    assert '"b"' not in text
    parsed = parse_similarity_result(text)
    assert parsed.model == SIMILARITY_MODEL
    assert parsed.members == ("member_1", "member_2")


def test_a_null_dimensions_is_written_as_null() -> None:
    text = result_text(
        model="m",
        dimensions=None,
        members=("member_1",),
        values=("a",),
        rows=((1.0,),),
        input_tokens=None,
        cost_usd="0",
    )
    assert json.loads(text)["dimensions"] is None
    assert '"dimensions":null' in text
