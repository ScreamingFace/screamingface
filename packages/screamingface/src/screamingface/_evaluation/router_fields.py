"""Strict field checks for the stored Router documents the SDK reads (contracts C2, C5, C15).

FEATURE: Router Recipe extension. The completed decision record (``router_records``) and the stored
definition rows (``router_definitions``) are closed JSON records; these checks read them with the
standard library only, so the base SDK gains no dependency.

INVARIANT: lock-step with the Engine's strict pydantic models: a repeated or unknown key, a wrong
type, a Boolean posing as a number or a non-finite number is refused, never coerced.
INVARIANT: a refusal raises ``ExecutionError`` naming a field and a rule, never the value.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections.abc import Callable, Mapping
from typing import Any

from screamingface._evaluation.combine_spec import _reject_constant, _reject_duplicates
from screamingface._evaluation.operation_accounting import _exact_keys, _mapping
from screamingface.errors import ExecutionError

type _Check = Callable[[object, str], None]
type _Rule = Callable[[Mapping[str, Any]], str | None]

_MAX_LABEL_BYTES = 64
_MAX_TOKEN_CHARS = 64


# --- field checks ---------------------------------------------------------------------------------


def _refuse(label: str, rule: str) -> ExecutionError:
    return ExecutionError(f"{label} is invalid ({rule})")


def _word(*words: str) -> _Check:
    def check(value: object, label: str) -> None:
        if not isinstance(value, str) or value not in words:
            raise _refuse(label, "not one of the contract's words")

    return check


def _matching(pattern: re.Pattern[str], rule: str) -> _Check:
    def check(value: object, label: str) -> None:
        if not isinstance(value, str) or pattern.fullmatch(value) is None:
            raise _refuse(label, rule)

    return check


def _integer(low: int, high: int | None = None) -> _Check:
    def check(value: object, label: str) -> None:
        # WHY the bool test: a JSON `true` is a Python int, and the Engine reads it as no integer.
        if isinstance(value, bool) or not isinstance(value, int):
            raise _refuse(label, "an integer")
        if value < low or (high is not None and value > high):
            raise _refuse(label, "an integer in its bounds")

    return check


def _number(low: float, high: float | None = None) -> _Check:
    def check(value: object, label: str) -> None:
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise _refuse(label, "a number")
        try:
            finite = math.isfinite(value)
        except OverflowError:
            # WHY: the Engine reads the number as a float, and an integer past the float range
            # is no finite float there; only the shared refusal may leave this reader.
            finite = False
        if not finite or value < low or (high is not None and value > high):
            raise _refuse(label, "a finite number in its bounds")

    return check


def _boolean(value: object, label: str) -> None:
    if not isinstance(value, bool):
        raise _refuse(label, "a boolean")


def _string(value: object, label: str) -> None:
    if not isinstance(value, str):
        raise _refuse(label, "text")


def _text(value: object, label: str, longest: int | None = None) -> str:
    """Text the Engine's JSON reader reads: non-empty, at most ``longest`` characters, UTF-8."""
    if not isinstance(value, str) or not value or (longest is not None and len(value) > longest):
        raise _refuse(label, "non-empty text in its bounds")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        # WHY: the Engine's JSON reader refuses a lone surrogate escape; Python's accepts it.
        raise _refuse(label, "UTF-8 text") from None
    return value


def _bounded(longest: int | None) -> _Check:
    def check(value: object, label: str) -> None:
        _text(value, label, longest)

    return check


_model = _bounded(None)
_token = _bounded(_MAX_TOKEN_CHARS)


def _label(value: object, label: str) -> None:
    # INVARIANT (C7): the Engine's label rule, 1-64 UTF-8 bytes and no character of the Unicode
    # `C` category (control, format, surrogate, private use, unassigned).
    text = _text(value, label)
    if len(text.encode("utf-8")) > _MAX_LABEL_BYTES or any(
        unicodedata.category(char).startswith("C") for char in text
    ):
        raise _refuse(label, "a label is 1-64 UTF-8 bytes with no control character")


def _object(value: object, label: str) -> None:
    _mapping(value, label)


def _nullable(check: _Check) -> _Check:
    def nullable(value: object, label: str) -> None:
        if value is not None:
            check(value, label)

    return nullable


def _items(check: _Check, *, low: int = 0, high: int | None = None) -> _Check:
    def items(value: object, label: str) -> None:
        if not isinstance(value, list):
            raise _refuse(label, "a list")
        if len(value) < low or (high is not None and len(value) > high):
            raise _refuse(label, "a list in its bounds")
        for index, item in enumerate(value):
            check(item, f"{label}[{index}]")

    return items


def _record(fields: Mapping[str, _Check], rule: _Rule | None = None) -> _Check:
    """A closed object: exactly ``fields``, each checked, then the object's own ``rule``."""

    def record(value: object, label: str) -> None:
        mapping = _mapping(value, label)
        _exact_keys(mapping, set(fields), label)
        for key, check in fields.items():
            check(mapping[key], f"{label}.{key}")
        if rule is not None and (broken := rule(mapping)) is not None:
            raise _refuse(label, broken)

    return record


def _tagged(tag: str, forms: Mapping[str, _Check]) -> _Check:
    """An object whose ``tag`` names its form, as the Engine's discriminated unions."""

    def tagged(value: object, label: str) -> None:
        mapping = _mapping(value, label)
        form = mapping.get(tag)
        check = forms.get(form) if isinstance(form, str) else None
        if check is None:
            raise _refuse(f"{label}.{tag}", "names a known form")
        check(mapping, label)

    return tagged


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("a JSON number is not finite")
    return value


def strict_json(text: str, label: str) -> object:
    """Decode a stored Router document strictly: no repeated key, no NaN or non-finite number."""

    try:
        return json.loads(
            text,
            parse_constant=_reject_constant,
            parse_float=_finite,
            object_pairs_hook=_reject_duplicates,
        )
    except (TypeError, ValueError, RecursionError):
        raise ExecutionError(f"{label} is not strict JSON") from None


__all__: list[str] = []
