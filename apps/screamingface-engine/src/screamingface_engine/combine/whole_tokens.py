"""The exact form of a whole token number that a float cannot hold.

FEATURE: sf.Budgeted token caps. A float holds every whole number up to 2**53; above it some whole
numbers have no float, so a cap or a remaining budget would move by some tokens.
INVARIANT: a whole token number above the limit is an int in memory and digits in JSON; every other
number stays a float, so its JSON text does not change.
INVARIANT: this module imports pydantic and the standard library and nothing else, because
``combine.decision`` and ``budget`` import it.
"""

from __future__ import annotations

from decimal import Decimal

from pydantic import PlainSerializer, ValidatorFunctionWrapHandler

FLOAT_WHOLE_LIMIT = 2**53


def token_number(number: Decimal) -> float:
    """``number`` as an int when it is whole and above the limit, else as a float."""

    if number > FLOAT_WHOLE_LIMIT and number == number.to_integral_value():
        return int(number)
    return float(number)


def keep_large_int(value: object, handler: ValidatorFunctionWrapHandler) -> float:
    """The number ``handler`` accepts; an int above the limit stays that int, not its float."""

    number: float = handler(value)
    return value if type(value) is int and value > FLOAT_WHOLE_LIMIT else number


# WHY: the float serializer writes a kept int back as a rounded float. WHY a lambda: pydantic writes
# a declared return type into the JSON Schema; without one the field keeps the schema of a float.
AS_IS = PlainSerializer(lambda value: value)


__all__ = ["AS_IS", "FLOAT_WHOLE_LIMIT", "keep_large_int", "token_number"]
