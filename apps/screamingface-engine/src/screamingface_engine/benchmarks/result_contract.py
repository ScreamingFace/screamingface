"""The stored contract a finished Candidate result takes (C15, Engine writer).

FEATURE: Router Recipe extension, C15. The held and the parked builder store a Router-bearing
result as ``candidate-result.v2`` and every other result as ``candidate-result.v1``.
INVARIANT: the contract follows the result's Router data (a non-empty ``router_definitions`` or a
retained record), never a caller's label; a v2 result holds no non-finite number.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, cast

from screamingface_engine.benchmarks.contract import (
    CANDIDATE_RESULT_SCHEMA,
    CANDIDATE_RESULT_SCHEMA_V2,
    check_result_partition,
)
from screamingface_engine.router_definition import check_record_revisions


class NonFiniteRouterResultError(ValueError):
    """A Router-bearing result holds a non-finite number, which `candidate-result.v2` never stores.

    WHY ValueError: it is a refusal of the finished result, like a CandidateResult validation
    error, so the aggregate endpoints report both the same way (``benchmark_unavailable``).
    """

    def __init__(self) -> None:
        super().__init__(
            "a Router-bearing Candidate result holds a non-finite number (NaN, Infinity or "
            "-Infinity), which candidate-result.v2 never stores"
        )


def stored_schema(
    rows: Sequence[Mapping[str, Any]],
    *,
    keyed: bool,
    records: Sequence[tuple[str, str | None]],
) -> str:
    """The contract of a result with these ``router_definitions`` rows, keys and record pairs.

    ``keyed``: an operation carries a ``router`` key, ``null`` included. ``records``: the
    ``(router, revision)`` pair of each retained record.

    Raises:
        ValueError: a ``null`` Router key with no Router data (v1 refuses the key, v2 the lack of
            data), or a record naming another revision than its binding's row.
    """

    data = bool(rows or records)
    schema = CANDIDATE_RESULT_SCHEMA_V2 if data else CANDIDATE_RESULT_SCHEMA
    check_result_partition(schema, keyed=keyed or bool(rows), data=data)
    check_record_revisions(rows, records)
    return schema


def refuse_nonfinite(schema: str, value: object, *, found: bool = False) -> None:
    """Refuse by name a v2 result whose ``value`` holds a non-finite number, or that ``found`` one.

    WHY by name, and before validation: CandidateResult refuses such a number with a generic
    validation error, and a scorer's CandidateScore is never validated before it.

    Raises:
        NonFiniteRouterResultError: ``schema`` is ``candidate-result.v2`` and there is one.
    """

    if schema == CANDIDATE_RESULT_SCHEMA_V2 and (found or holds_nonfinite(value)):
        raise NonFiniteRouterResultError()


def holds_nonfinite(value: object) -> bool:
    """True when a decoded JSON value (dicts, lists, scalars) holds NaN, Infinity or -Infinity."""

    pending: list[object] = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, float) and not math.isfinite(item):
            return True
        if isinstance(item, dict):
            pending.extend(cast(dict[object, object], item).values())
        elif isinstance(item, list | tuple):
            pending.extend(cast(Sequence[object], item))
    return False


__all__ = ["NonFiniteRouterResultError", "holds_nonfinite", "refuse_nonfinite", "stored_schema"]
