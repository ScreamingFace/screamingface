# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""A committed table whose header differs from the build is a mismatch, never a crash (OME-1821).

REGRESSION: ``_table_difference`` zipped the rows with ``strict=True`` before looking at the
header, so a committed table with another ``case_count`` or ``id_kind`` (other row count)
raised ValueError and aborted the whole image build instead of serving the Benchmark (D1).
"""

from __future__ import annotations

import os
import textwrap
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("inspect_ai")

from screamingface_engine.benchmarks.case_ids import (  # noqa: E402
    CASE_IDS_FILE,
    CASE_IDS_MISMATCH_KEY,
    CaseIdTable,
    decode_case_ids,
    encode_case_ids,
)
from screamingface_engine_inspect import task_replay  # noqa: E402
from screamingface_engine_inspect.prepare import TaskReplayCasesSpec, case_digest  # noqa: E402
from screamingface_engine_inspect.task_replay import (  # noqa: E402
    prepare_replayed_cases,
    replayed_cases,
)

_EVAL: str = textwrap.dedent(
    """
    from inspect_ai import Task, task
    from inspect_ai.dataset import MemoryDataset, Sample

    @task
    def named() -> Task:
        return Task(dataset=MemoryDataset([
            Sample(id="q-alpha", input="What is 6 times 7?", target="42"),
            Sample(id="q-beta", input="Pick the prime.", choices=["4", "5"], target="B"),
        ]))
    """
)

_KEY: str = "stand_in_header"


@pytest.fixture
def built(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[TaskReplayCasesSpec, CaseIdTable]:
    """A pinned spec and the table a first build of it makes (no committed table)."""

    (tmp_path / "case_ids_header_eval.py").write_text(_EVAL, encoding="utf-8")
    existing: str | None = os.environ.get("PYTHONPATH")
    monkeypatch.setenv(
        "PYTHONPATH", str(tmp_path) if not existing else f"{tmp_path}{os.pathsep}{existing}"
    )
    monkeypatch.setattr(task_replay, "committed_case_ids_bytes", lambda key: None)
    probe = TaskReplayCasesSpec(
        task="case_ids_header_eval:named", case_count=2, case_digest="0" * 64
    )
    spec = TaskReplayCasesSpec(
        task=probe.task, case_count=2, case_digest=case_digest(replayed_cases(probe))
    )
    first: Path = tmp_path / "first"
    prepare_replayed_cases(spec, first, benchmark_key=_KEY)
    return spec, decode_case_ids((first / CASE_IDS_FILE).read_bytes())


def _prepare_against(
    committed: CaseIdTable,
    spec: TaskReplayCasesSpec,
    out: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    raw: bytes = encode_case_ids(committed)
    monkeypatch.setattr(task_replay, "committed_case_ids_bytes", lambda key: raw)
    return prepare_replayed_cases(spec, out, benchmark_key=_KEY)


def test_a_committed_table_with_fewer_cases_is_a_mismatch_not_a_crash(
    built: tuple[TaskReplayCasesSpec, CaseIdTable],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec, table = built
    shorter = CaseIdTable(
        benchmark_key=table.benchmark_key,
        case_digest=table.case_digest,
        case_count=1,
        id_kind=table.id_kind,
        rows=table.rows[:1],
    )

    summary: dict[str, Any] = _prepare_against(shorter, spec, tmp_path / "out", monkeypatch)

    assert summary["cases"] == 2
    assert "case_count 1, this build made 2" in summary[CASE_IDS_MISMATCH_KEY]
    assert (tmp_path / "out" / "cases.json").is_file()


def test_a_committed_positional_table_against_a_dataset_build_is_a_mismatch(
    built: tuple[TaskReplayCasesSpec, CaseIdTable],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec, table = built
    positional = CaseIdTable(
        benchmark_key=table.benchmark_key,
        case_digest=table.case_digest,
        case_count=table.case_count,
        id_kind="positional",
        rows=(),
    )

    summary: dict[str, Any] = _prepare_against(positional, spec, tmp_path / "out", monkeypatch)

    assert summary["cases"] == 2
    assert "id_kind positional, this build made dataset" in summary[CASE_IDS_MISMATCH_KEY]
    assert (tmp_path / "out" / "cases.json").is_file()
