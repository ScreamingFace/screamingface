"""loads_bounded reads JSON numbers with a fraction as exact decimals on request (OME-2183, unit 3).

STORY: the embedding reply cost is a JSON number that can be in exponent form (7.5e-7); the Engine
reads it as an exact Decimal, never as a float (plan section 12, L3).
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from screamingface_engine.combine.ports import loads_bounded


def test_parse_float_decimal_reads_an_exponent_number_exactly() -> None:
    value = loads_bounded("[7.5e-7, 1]", parse_float=Decimal)
    assert value == [Decimal("7.5E-7"), 1]
    assert isinstance(value, list)
    assert isinstance(value[0], Decimal)
    assert type(value[1]) is int


def test_without_parse_float_a_fraction_is_a_float() -> None:
    value = loads_bounded("[0.5]")
    assert value == [0.5]
    assert isinstance(value, list)
    assert type(value[0]) is float


def test_parse_float_decimal_still_refuses_nan() -> None:
    with pytest.raises(ValueError):
        loads_bounded("[NaN]", parse_float=Decimal)
