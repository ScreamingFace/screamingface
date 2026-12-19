# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""A Benchmark whose Sample ids cannot form a valid table is still prepared (OME-1821).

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

_KEY: str = "stand_in_blank_id"


def test_an_empty_sample_id_still_prepares_the_cases_with_no_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "case_ids_blank_eval.py").write_text(_EVAL, encoding="utf-8")
    existing: str | None = os.environ.get("PYTHONPATH")
    monkeypatch.setenv(
        "PYTHONPATH", str(tmp_path) if not existing else f"{tmp_path}{os.pathsep}{existing}"
    )
    monkeypatch.setattr(task_replay, "committed_case_ids_bytes", lambda key: None)
    probe = TaskReplayCasesSpec(
        task="case_ids_blank_eval:blank", case_count=2, case_digest="0" * 64
    )
    spec = TaskReplayCasesSpec(
        task=probe.task, case_count=2, case_digest=case_digest(replayed_cases(probe))
    )
    out: Path = tmp_path / "out"

    summary: dict[str, Any] = prepare_replayed_cases(spec, out, benchmark_key=_KEY)

    assert summary["cases"] == 2
    assert "skipped" not in summary
    assert CASE_IDS_MISMATCH_KEY not in summary
    assert (out / "cases.json").is_file()
    assert not (out / CASE_IDS_FILE).exists()
    warnings: list[str] = [line for line in capsys.readouterr().err.splitlines() if _KEY in line]
    assert len(warnings) == 1
    assert "dataset-id table" in warnings[0]
