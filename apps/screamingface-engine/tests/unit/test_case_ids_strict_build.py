"""Strict image builds fail by name on a stale committed dataset-id table (OME-1821).

FEATURE (OME-1821, D1): the table the hosted lookup answers from is committed in the package.
Case Preparation rebuilds it at every image build and compares; a difference is
``CASE_IDS_MISMATCH_KEY`` in the bundle's summary.

INVARIANT: strict mode (the PR image job) fails on a mismatch and names the bundle, so a stale
table cannot merge; the Benchmark itself still prepared, so the summary carries no
``UNCONFIRMED_CASES_KEY``.
"""

from __future__ import annotations

import pytest

from screamingface_engine.benchmarks.case_ids import CASE_IDS_MISMATCH_KEY
from screamingface_engine.benchmarks.deployment import UNCONFIRMED_CASES_KEY, BenchmarkAssetSummary
from screamingface_engine.benchmarks.prepare import _fail_benchmark_build_on_unconfirmed_cases


def test_a_mismatched_table_fails_the_strict_build_by_name(
    capsys: pytest.CaptureFixture[str],
) -> None:
    prepared: dict[str, BenchmarkAssetSummary] = {
        "inspect-lab_bench_seqqa": {
            "cases": 600,
            CASE_IDS_MISMATCH_KEY: "lab_bench_seqqa: case 17 differs",
        },
        "inspect-gsm8k": {"cases": 1319},
    }

    assert _fail_benchmark_build_on_unconfirmed_cases(prepared) == 1

    err: str = capsys.readouterr().err
    assert "inspect-lab_bench_seqqa: lab_bench_seqqa: case 17 differs" in err
    assert "inspect-gsm8k" not in err
    assert "dataset-id table" in err


def test_mismatches_and_unconfirmed_cases_are_all_listed_in_one_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    prepared: dict[str, BenchmarkAssetSummary] = {
        "inspect-a": {"cases": 0, UNCONFIRMED_CASES_KEY: "digest moved"},
        "inspect-b": {"cases": 5, CASE_IDS_MISMATCH_KEY: "case 2 differs"},
    }

    assert _fail_benchmark_build_on_unconfirmed_cases(prepared) == 1

    err: str = capsys.readouterr().err
    assert "inspect-a: digest moved" in err
    assert "inspect-b: case 2 differs" in err


def test_a_clean_build_passes() -> None:
    assert _fail_benchmark_build_on_unconfirmed_cases({"inspect-a": {"cases": 5}}) == 0
