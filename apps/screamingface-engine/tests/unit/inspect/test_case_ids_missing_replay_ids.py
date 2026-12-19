# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""A replay that sends no Sample ids, against a COMMITTED table, is a mismatch (OME-1821).

REGRESSION (PR #2327 review): with a committed table and a replay child that sent no
``sample_ids``/``id_kind``, the comparison returned early, so no mismatch key was set and
the strict build exited 0. The table could not be compared, which strict must fail by name.
Without a committed table, missing ids stay silent (the earlier behaviour).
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
    TaskReplay,
    prepare_replayed_cases,
    replayed_cases,
)

_EVAL: str = textwrap.dedent(
    """
    from inspect_ai import Task, task
    from inspect_ai.dataset import MemoryDataset, Sample

    @task
    def noids() -> Task:
        return Task(dataset=MemoryDataset([
            Sample(id="q-alpha", input="What is 6 times 7?", target="42"),
            Sample(id="q-beta", input="Pick the prime.", choices=["4", "5"], target="B"),
        ]))
    """
)

_KEY: str = "stand_in_missing_replay_ids"


def _spec(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TaskReplayCasesSpec:
    (tmp_path / "case_ids_noids_eval.py").write_text(_EVAL, encoding="utf-8")
    existing: str | None = os.environ.get("PYTHONPATH")
    monkeypatch.setenv(
        "PYTHONPATH", str(tmp_path) if not existing else f"{tmp_path}{os.pathsep}{existing}"
    )
    probe = TaskReplayCasesSpec(
        task="case_ids_noids_eval:noids", case_count=2, case_digest="0" * 64
    )
    return TaskReplayCasesSpec(
        task=probe.task, case_count=2, case_digest=case_digest(replayed_cases(probe))
    )


def _drop_replay_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the replay child look like one that sent no ``sample_ids``/``id_kind``."""

    real = task_replay.replay_with_provenance

    def without_ids(spec: TaskReplayCasesSpec) -> TaskReplay:
        replay: TaskReplay = real(spec)
        return replay._replace(sample_ids=None, id_kind=None)

    monkeypatch.setattr(task_replay, "replay_with_provenance", without_ids)


def _committed(spec: TaskReplayCasesSpec) -> bytes:
    rows = tuple(
        CaseIdRow(n, name, prompt_sha256(f"q{n}"), None)
        for n, name in ((1, "q-alpha"), (2, "q-beta"))
    )
    return encode_case_ids(CaseIdTable(_KEY, spec.case_digest, 2, "dataset", rows))


def test_a_committed_table_and_no_replay_ids_is_a_mismatch_that_fails_strict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    spec = _spec(tmp_path, monkeypatch)
    raw: bytes = _committed(spec)
    monkeypatch.setattr(task_replay, "committed_case_ids_bytes", lambda key: raw)
    _drop_replay_ids(monkeypatch)
    out: Path = tmp_path / "out"

    summary: dict[str, Any] = prepare_replayed_cases(spec, out, benchmark_key=_KEY)

    assert summary["cases"] == 2
    assert "skipped" not in summary
    assert (out / "cases.json").is_file()
    assert not (out / CASE_IDS_FILE).exists()
    reason: str = summary[CASE_IDS_MISMATCH_KEY]
    assert _KEY in reason
    assert "sent no Sample ids" in reason
    assert _KEY in capsys.readouterr().err
    prepared: dict[str, BenchmarkAssetSummary] = {"inspect-noids": summary}  # type: ignore[typeddict-item]
    assert _fail_benchmark_build_on_unconfirmed_cases(prepared) == 1


def test_no_committed_table_and_no_replay_ids_stays_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(tmp_path, monkeypatch)
    monkeypatch.setattr(task_replay, "committed_case_ids_bytes", lambda key: None)
    _drop_replay_ids(monkeypatch)
    out: Path = tmp_path / "out"

    summary: dict[str, Any] = prepare_replayed_cases(spec, out, benchmark_key=_KEY)

    assert summary["cases"] == 2
    assert CASE_IDS_MISMATCH_KEY not in summary
    assert not (out / CASE_IDS_FILE).exists()
    prepared: dict[str, BenchmarkAssetSummary] = {"inspect-noids": summary}  # type: ignore[typeddict-item]
    assert _fail_benchmark_build_on_unconfirmed_cases(prepared) == 0
