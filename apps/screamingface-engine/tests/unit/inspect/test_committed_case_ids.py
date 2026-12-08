# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""The committed dataset-id tables stay sealed for their rows, offline (OME-1821, D1).

FEATURE (OME-1821): the hosted lookup answers from ``case_ids/<key>.json`` in the inspect
package. This is the offline stale guard: a row whose Case Digest or Case count moved without
its table being recommitted fails here by name, before any image build.

INVARIANT: every committed file decodes as a v1 table, names an existing Case Preparation row,
and carries that row's ``case_digest`` and ``case_count``; SeqQA, the first table, maps through
the real route end to end.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

pytest.importorskip("inspect_ai")

from screamingface_engine.app import create_app  # noqa: E402
from screamingface_engine.benchmarks import Benchmark, BenchmarkRegistry  # noqa: E402
from screamingface_engine.benchmarks.case_ids import (  # noqa: E402
    CASE_PARITY,
    CaseIdTable,
    decode_case_ids,
)
from screamingface_engine.config import Settings  # noqa: E402
from screamingface_engine.testing import InMemoryEventStream  # noqa: E402
from screamingface_engine_inspect.benchmarks import imported_benchmark  # noqa: E402
from screamingface_engine_inspect.case_id_files import (  # noqa: E402
    CommittedCaseIds,
    committed_case_id_keys,
    committed_case_ids_bytes,
)
from screamingface_engine_inspect.prepare import TASK_REPLAY_CASES  # noqa: E402

_SEQQA: str = "lab_bench_seqqa"


def test_at_least_one_table_is_committed() -> None:
    """Non-empty guard: an emptied or renamed data dir would make the checks below vacuous."""

    assert _SEQQA in committed_case_id_keys()


@pytest.mark.parametrize("key", committed_case_id_keys())
def test_each_committed_table_is_sealed_for_its_row(key: str) -> None:
    raw: bytes | None = committed_case_ids_bytes(key)
    assert raw is not None
    table: CaseIdTable = decode_case_ids(raw)

    assert key in TASK_REPLAY_CASES, f"case_ids/{key}.json names no Case Preparation row"
    row = TASK_REPLAY_CASES[key]
    assert table.benchmark_key == key
    assert table.case_digest == row.case_digest, (
        f"case_ids/{key}.json is sealed for {table.case_digest}, the row for "
        f"{row.case_digest}: re-prepare and recommit with `just engine map-dataset-ids`"
    )
    assert table.case_count == row.case_count
    assert table.id_kind == "dataset", f"case_ids/{key}.json maps nothing ({table.id_kind})"


def test_seqqa_is_served_with_its_committed_source() -> None:
    benchmark: Benchmark = imported_benchmark(_SEQQA).registration.benchmark

    assert benchmark.case_ids == CommittedCaseIds(
        _SEQQA, TASK_REPLAY_CASES[_SEQQA].case_digest, frozenset()
    )


def test_a_row_without_a_committed_table_has_a_source_that_holds_none() -> None:
    """A Task-replay Benchmark with no table yet answers 409 by name, not 'no lookup'."""

    key: str = next(key for key in TASK_REPLAY_CASES if key not in committed_case_id_keys())
    benchmark: Benchmark = imported_benchmark(key).registration.benchmark

    assert benchmark.case_ids is not None
    assert benchmark.case_ids.table() is None


def test_excluded_sample_ids_ride_the_source() -> None:
    key: str = next(
        key for key, spec in TASK_REPLAY_CASES.items() if spec.excluded_sample_ids is not None
    )
    source = imported_benchmark(key).registration.benchmark.case_ids

    assert source is not None
    assert source.excluded_ids == frozenset(TASK_REPLAY_CASES[key].excluded_sample_ids or ())


@pytest.mark.asyncio
async def test_the_route_maps_a_known_seqqa_id_to_its_case() -> None:
    """End to end over the real row and the committed table."""

    benchmark: Benchmark = imported_benchmark(_SEQQA).registration.benchmark
    app = create_app(
        Settings(jwt_secret="s"),
        stream=InMemoryEventStream(),
        benchmarks=BenchmarkRegistry((benchmark,)),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://engine.test"
    ) as client:
        response = await client.post(
            f"/v1/benchmarks/{benchmark.id}/case-ids",
            json={"dataset_ids": [_KNOWN_ID]},
        )

    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    assert body["case_digest"] == TASK_REPLAY_CASES[_SEQQA].case_digest
    assert body["parity"] == CASE_PARITY
    assert [(row["dataset_id"], row["case_id"]) for row in body["data"]] == [
        (_KNOWN_ID, _KNOWN_CASE)
    ]
    assert body["data"][0]["prompt_sha256"] == _KNOWN_PROMPT_SHA256


#: One SeqQA row, from the committed table, checked against the raw Hub row at the pinned
#: commit (futurehouse/lab-bench SeqQA @ 5c77cec6): its question ("Which of the following RNA
#: sequences contains an ORF that is …") and choices match Case 17 and no other Case. The
#: 2026-11-04 hand map was not available (OME-1821 ledger).
_KNOWN_ID: str = "a3775559-e542-4142-a882-8e87a2ef2efd"
_KNOWN_CASE: int = 17
_KNOWN_PROMPT_SHA256: str = "48f0e8d7da450f4823b30027e0982fdcc5e7e12a4736df3b5f686973031eadfa"
