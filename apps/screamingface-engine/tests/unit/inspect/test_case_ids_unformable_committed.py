# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""Unformable ids against a COMMITTED table are a mismatch (OME-1821, owner 2026-12-08).

REGRESSION: a Sample whose id is the empty string is kept as ``""`` (not None), so the Task
was ``dataset``; ``CaseIdRow`` refuses ``""``, and the unfenced table write raised out of
``prepare_replayed_cases``, aborting the image build for every Benchmark. Now the Benchmark
gets its Cases and no ``case_ids.json``, and one WARNING line names it and why.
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
    CaseIdRow,
    CaseIdTable,
    encode_case_ids,
    prompt_sha256,
)
from screamingface_engine.benchmarks.deployment import BenchmarkAssetSummary  # noqa: E402
from screamingface_engine.benchmarks.prepare import (  # noqa: E402
    _fail_benchmark_build_on_unconfirmed_cases,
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
    def blank() -> Task:
        return Task(dataset=MemoryDataset([
            Sample(id="q-alpha", input="What is 6 times 7?", target="42"),
            Sample(id="", input="Pick the prime.", choices=["4", "5"], target="B"),
        ]))
    """
)

_KEY: str = "stand_in_blank_committed"


def _spec(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TaskReplayCasesSpec:
    (tmp_path / "case_ids_blank_eval.py").write_text(_EVAL, encoding="utf-8")
    existing: str | None = os.environ.get("PYTHONPATH")
    monkeypatch.setenv(
        "PYTHONPATH", str(tmp_path) if not existing else f"{tmp_path}{os.pathsep}{existing}"
    )
    probe = TaskReplayCasesSpec(
        task="case_ids_blank_eval:blank", case_count=2, case_digest="0" * 64
    )
    return TaskReplayCasesSpec(
        task=probe.task, case_count=2, case_digest=case_digest(replayed_cases(probe))
    )


def _committed(spec: TaskReplayCasesSpec) -> bytes:
    rows = tuple(
        CaseIdRow(n, name, prompt_sha256(f"q{n}"), None)
        for n, name in ((1, "q-alpha"), (2, "q-beta"))
    )
    return encode_case_ids(CaseIdTable(_KEY, spec.case_digest, 2, "dataset", rows))


def test_a_committed_table_and_unformable_ids_is_a_mismatch_that_fails_strict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    spec = _spec(tmp_path, monkeypatch)
    raw: bytes = _committed(spec)
    monkeypatch.setattr(task_replay, "committed_case_ids_bytes", lambda key: raw)
    out: Path = tmp_path / "out"

    summary: dict[str, Any] = prepare_replayed_cases(spec, out, benchmark_key=_KEY)

    assert summary["cases"] == 2
    assert "skipped" not in summary
    assert (out / "cases.json").is_file()
    assert not (out / CASE_IDS_FILE).exists()
    reason: str = summary[CASE_IDS_MISMATCH_KEY]
    assert _KEY in reason
    assert "can no longer form a table" in reason
    assert _KEY in capsys.readouterr().err
    prepared: dict[str, BenchmarkAssetSummary] = {"inspect-blank": summary}  # type: ignore[typeddict-item]
    assert _fail_benchmark_build_on_unconfirmed_cases(prepared) == 1


def test_no_committed_table_and_unformable_ids_is_a_warning_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    spec = _spec(tmp_path, monkeypatch)
    monkeypatch.setattr(task_replay, "committed_case_ids_bytes", lambda key: None)
    out: Path = tmp_path / "out"

    summary: dict[str, Any] = prepare_replayed_cases(spec, out, benchmark_key=_KEY)

    assert summary["cases"] == 2
    assert CASE_IDS_MISMATCH_KEY not in summary
    assert not (out / CASE_IDS_FILE).exists()
    assert _KEY in capsys.readouterr().err
    prepared: dict[str, BenchmarkAssetSummary] = {"inspect-blank": summary}  # type: ignore[typeddict-item]
    assert _fail_benchmark_build_on_unconfirmed_cases(prepared) == 0
