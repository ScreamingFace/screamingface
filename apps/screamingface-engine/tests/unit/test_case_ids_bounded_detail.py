"""A 422 for unknown dataset ids names a bounded number of them (OME-1821 review finding).

REGRESSION: ``map_dataset_ids`` echoed every unknown id in full, so the problem detail grew
with the request. The selection route bounds its detail (10 ids); this one does the same,
and cuts each echoed id to 64 characters (the cap ``/runs`` uses for echoed client text).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from screamingface_engine.benchmarks.case_ids import (
    CaseIdRefusal,
    CaseIdRow,
    CaseIdTable,
    map_dataset_ids,
    prompt_sha256,
)

_DIGEST = "d" * 64


@dataclass(frozen=True)
class _Source:
    case_digest: str = _DIGEST
    excluded_ids: frozenset[str] = field(default_factory=frozenset)

    def table(self) -> CaseIdTable:
        row = CaseIdRow(1, "known", prompt_sha256("q"), None)
        return CaseIdTable("k", _DIGEST, 1, "dataset", (row,))


def _reason(ids: list[str], excluded: frozenset[str] = frozenset()) -> str:
    with pytest.raises(CaseIdRefusal) as caught:
        map_dataset_ids(_Source(excluded_ids=excluded), ids)
    assert caught.value.status == 422
    return caught.value.reason


def test_at_most_ten_unknown_ids_are_named_and_the_rest_counted() -> None:
    reason = _reason([f"nope-{n:03d}" for n in range(25)])

    assert "nope-009" in reason
    assert "nope-010" not in reason
    assert "and 15 more" in reason


def test_ten_unknown_ids_are_all_named_without_a_count() -> None:
    reason = _reason([f"nope-{n}" for n in range(10)])

    assert "nope-9" in reason
    assert "more" not in reason


def test_a_long_unknown_id_is_cut() -> None:
    reason = _reason(["x" * 5000])

    assert "x" * 64 in reason
    assert "x" * 65 not in reason
    assert len(reason) < 300


def test_excluded_ids_are_bounded_too() -> None:
    excluded = [f"gone-{n:03d}" for n in range(30)]

    reason = _reason(excluded, frozenset(excluded))

    assert "gone-009" in reason
    assert "gone-010" not in reason
    assert "and 20 more" in reason
