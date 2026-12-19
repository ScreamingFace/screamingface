# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""Case Preparation writes the dataset-id table beside the sealed Cases (OME-1821).

FEATURE (OME-1821): after the Case Digest check passes, ``prepare_replayed_cases`` writes
``case_ids.json`` (before ``cases.json``, the completion marker), then compares it with the
table committed in the package (D1); a difference is ``CASE_IDS_MISMATCH_KEY`` in the summary.

INVARIANT: the table is a sidecar. ``board.json``, ``cases.offsets``, ``cases.json``,
``targets/`` and the Case Digest are byte-identical to what the writer wrote before it existed.
"""

from __future__ import annotations

import json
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
    choice_order_sha256,
    decode_case_ids,
    encode_case_ids,
    prompt_sha256,
)
from screamingface_engine.benchmarks.deployment import UNCONFIRMED_CASES_KEY  # noqa: E402
from screamingface_engine_inspect import task_replay  # noqa: E402
from screamingface_engine_inspect.prepare import (  # noqa: E402
    SKIPPED_MARKER,
    PreparedCase,
    PrepareError,
    TaskReplayCasesSpec,
    _write_cases,
    case_digest,
)
from screamingface_engine_inspect.task_replay import (  # noqa: E402
    TaskReplay,
    TaskReplayError,
    prepare_replayed_cases,
    replay_with_provenance,
    replayed_cases,
)

#: A stand-in eval whose Samples carry the dataset's own ids, one with choices.
ID_EVAL: str = textwrap.dedent(
    """
    from inspect_ai import Task, task
    from inspect_ai.dataset import MemoryDataset, Sample

    @task
    def named() -> Task:
        return Task(dataset=MemoryDataset([
            Sample(id="q-alpha", input="What is 6 times 7?", target="42"),
            Sample(id="q-beta", input="Pick the prime.", choices=["4", "5"], target="B"),
        ]))

    @task
    def numbered() -> Task:
        return Task(dataset=MemoryDataset([
            Sample(id=1, input="What is 6 times 7?", target="42"),
            Sample(id=2, input="What is 2 plus 2?", target="4"),
        ]))
    """
)

_KEY: str = "stand_in_named"
_UNPINNED: str = "0" * 64


@pytest.fixture
def id_eval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Write the stand-in eval where the child process can import it; no committed table."""

    (tmp_path / "case_ids_stand_in_eval.py").write_text(ID_EVAL, encoding="utf-8")
    existing: str | None = os.environ.get("PYTHONPATH")
    monkeypatch.setenv(
        "PYTHONPATH", str(tmp_path) if not existing else f"{tmp_path}{os.pathsep}{existing}"
    )
    monkeypatch.setattr(task_replay, "committed_case_ids_bytes", lambda key: None)
    return "case_ids_stand_in_eval"


def _pinned(module: str, function: str = "named") -> TaskReplayCasesSpec:
    probe = TaskReplayCasesSpec(task=f"{module}:{function}", case_count=2, case_digest=_UNPINNED)
    return TaskReplayCasesSpec(
        task=probe.task, case_count=2, case_digest=case_digest(replayed_cases(probe))
    )


def _tree(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


# ── what is written ──────────────────────────────────────────────────────────


def test_the_table_maps_each_case_to_its_dataset_id_with_both_hashes(
    id_eval: str, tmp_path: Path
) -> None:
    spec = _pinned(id_eval)
    out: Path = tmp_path / "out"

    summary: dict[str, Any] = prepare_replayed_cases(spec, out, benchmark_key=_KEY)

    assert summary["cases"] == 2
    assert CASE_IDS_MISMATCH_KEY not in summary
    table: CaseIdTable = decode_case_ids((out / CASE_IDS_FILE).read_bytes())
    assert table.benchmark_key == _KEY
    assert table.case_digest == spec.case_digest
    assert table.case_count == 2
    assert table.id_kind == "dataset"
    assert [row.as_json() for row in table.rows] == [
        {
            "case_id": 1,
            "dataset_id": "q-alpha",
            "prompt_sha256": prompt_sha256("What is 6 times 7?"),
            "choice_order_sha256": None,
        },
        {
            "case_id": 2,
            "dataset_id": "q-beta",
            "prompt_sha256": prompt_sha256(
                json.loads((out / "cases.json").read_text(encoding="utf-8"))[1]["input"]
            ),
            "choice_order_sha256": choice_order_sha256(["4", "5"]),
        },
    ]


def test_the_prompt_hash_is_the_input_as_sealed_in_cases_json(id_eval: str, tmp_path: Path) -> None:
    """D3: the hash a researcher recomputes from the served cases.json text (no envelope)."""

    out: Path = tmp_path / "out"
    prepare_replayed_cases(_pinned(id_eval), out, benchmark_key=_KEY)

    rows: list[dict[str, Any]] = json.loads((out / "cases.json").read_text(encoding="utf-8"))
    table: CaseIdTable = decode_case_ids((out / CASE_IDS_FILE).read_bytes())
    assert [row.prompt_sha256 for row in table.rows] == [prompt_sha256(r["input"]) for r in rows]


def test_positional_ids_write_a_table_with_no_rows(id_eval: str, tmp_path: Path) -> None:
    out: Path = tmp_path / "out"

    prepare_replayed_cases(_pinned(id_eval, "numbered"), out, benchmark_key=_KEY)

    table: CaseIdTable = decode_case_ids((out / CASE_IDS_FILE).read_bytes())
    assert table.id_kind == "positional"
    assert table.rows == ()


def test_the_table_is_written_before_the_cases(
    id_eval: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """INVARIANT: cases.json is the completion marker; a finished bundle has its table."""

    seen: list[bool] = []
    real_write_cases = task_replay._write_cases

    def watched(prepared: list[PreparedCase], out: Path) -> None:
        seen.append((out / CASE_IDS_FILE).is_file())
        real_write_cases(prepared, out)

    monkeypatch.setattr(task_replay, "_write_cases", watched)

    prepare_replayed_cases(_pinned(id_eval), tmp_path / "out", benchmark_key=_KEY)

    assert seen == [True]


def test_the_sealed_files_are_byte_identical_to_the_writer_without_the_table(
    id_eval: str, tmp_path: Path
) -> None:
    """INVARIANT: the seal does not move. The writer's own output over the same replay is the
    'before'; only case_ids.json and provenance.json (timed) are new or differ."""

    spec = _pinned(id_eval)
    out: Path = tmp_path / "out"
    before: Path = tmp_path / "before"

    summary: dict[str, Any] = prepare_replayed_cases(spec, out, benchmark_key=_KEY)
    _write_cases(replayed_cases(spec), before)

    after_files: dict[str, bytes] = _tree(out)
    assert summary["case_digest"] == spec.case_digest
    assert set(after_files) - set(_tree(before)) == {CASE_IDS_FILE, "provenance.json"}
    assert {name: after_files[name] for name in _tree(before)} == _tree(before)


def test_without_a_benchmark_key_no_table_is_written(id_eval: str, tmp_path: Path) -> None:
    """The table names its row; a caller that names none (a test, the import path) gets none."""

    out: Path = tmp_path / "out"

    summary: dict[str, Any] = prepare_replayed_cases(_pinned(id_eval), out)

    assert summary["cases"] == 2
    assert not (out / CASE_IDS_FILE).exists()


# ── what is refused or skipped ───────────────────────────────────────────────


def test_a_skipped_benchmark_writes_no_table(id_eval: str, tmp_path: Path) -> None:
    pinned = _pinned(id_eval)
    resealed = TaskReplayCasesSpec(task=pinned.task, case_count=2, case_digest="f" * 64)
    out: Path = tmp_path / "out"

    summary: dict[str, Any] = prepare_replayed_cases(resealed, out, benchmark_key=_KEY)

    assert UNCONFIRMED_CASES_KEY in summary
    assert (out / SKIPPED_MARKER).is_file()
    assert not (out / CASE_IDS_FILE).exists()


def test_a_used_directory_holding_only_a_table_is_refused(id_eval: str, tmp_path: Path) -> None:
    out: Path = tmp_path / "out"
    out.mkdir()
    (out / CASE_IDS_FILE).write_bytes(b"{}\n")

    with pytest.raises(PrepareError, match="non-empty directory"):
        prepare_replayed_cases(_pinned(id_eval), out, benchmark_key=_KEY)

    assert (out / CASE_IDS_FILE).read_bytes() == b"{}\n"


# ── the committed table (D1) ─────────────────────────────────────────────────


def test_a_table_equal_to_the_committed_one_sets_no_mismatch(
    id_eval: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _pinned(id_eval)
    first: Path = tmp_path / "first"
    prepare_replayed_cases(spec, first, benchmark_key=_KEY)
    committed: bytes = (first / CASE_IDS_FILE).read_bytes()
    monkeypatch.setattr(task_replay, "committed_case_ids_bytes", lambda key: committed)

    summary: dict[str, Any] = prepare_replayed_cases(spec, tmp_path / "second", benchmark_key=_KEY)

    assert CASE_IDS_MISMATCH_KEY not in summary


def test_a_table_that_differs_from_the_committed_one_sets_the_mismatch(
    id_eval: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _pinned(id_eval)
    first: Path = tmp_path / "first"
    prepare_replayed_cases(spec, first, benchmark_key=_KEY)
    stale: dict[str, Any] = json.loads((first / CASE_IDS_FILE).read_bytes())
    stale["rows"][1]["dataset_id"] = "q-renamed"
    monkeypatch.setattr(
        task_replay, "committed_case_ids_bytes", lambda key: json.dumps(stale).encode("utf-8")
    )
    out: Path = tmp_path / "second"

    summary: dict[str, Any] = prepare_replayed_cases(spec, out, benchmark_key=_KEY)

    reason: str = summary[CASE_IDS_MISMATCH_KEY]
    assert reason.startswith(f"{_KEY}: ")
    assert "case 2" in reason
    # The Benchmark still serves: its Cases are sealed by the digest either way.
    assert summary["cases"] == 2
    assert UNCONFIRMED_CASES_KEY not in summary
    assert (out / "cases.json").is_file()


def test_an_unreadable_committed_table_is_a_mismatch_by_name(
    id_eval: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(task_replay, "committed_case_ids_bytes", lambda key: b"not json")

    summary: dict[str, Any] = prepare_replayed_cases(
        _pinned(id_eval), tmp_path / "out", benchmark_key=_KEY
    )

    assert "unreadable" in summary[CASE_IDS_MISMATCH_KEY]


def test_a_committed_table_for_another_digest_is_a_mismatch(
    id_eval: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _pinned(id_eval)
    first: Path = tmp_path / "first"
    prepare_replayed_cases(spec, first, benchmark_key=_KEY)
    table: CaseIdTable = decode_case_ids((first / CASE_IDS_FILE).read_bytes())
    older: bytes = encode_case_ids(
        CaseIdTable(
            benchmark_key=table.benchmark_key,
            case_digest="a" * 64,
            case_count=table.case_count,
            id_kind=table.id_kind,
            rows=table.rows,
        )
    )
    monkeypatch.setattr(task_replay, "committed_case_ids_bytes", lambda key: older)

    summary: dict[str, Any] = prepare_replayed_cases(spec, tmp_path / "second", benchmark_key=_KEY)

    assert "a" * 64 in summary[CASE_IDS_MISMATCH_KEY]


# ── the child's result ───────────────────────────────────────────────────────


def test_the_child_sends_the_ids_and_their_kind(id_eval: str) -> None:
    replay: TaskReplay = replay_with_provenance(_pinned(id_eval))

    assert replay.sample_ids == ["q-alpha", "q-beta"]
    assert replay.id_kind == "dataset"


def test_a_child_result_without_ids_still_prepares(
    id_eval: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An older child (or any replay that sends no ids) prepares as before, with no table."""

    spec = _pinned(id_eval)
    real: TaskReplay = replay_with_provenance(spec)
    monkeypatch.setattr(
        task_replay,
        "replay_with_provenance",
        lambda declaration: TaskReplay(cases=real.cases, provenance=real.provenance),
    )
    out: Path = tmp_path / "out"

    summary: dict[str, Any] = prepare_replayed_cases(spec, out, benchmark_key=_KEY)

    assert summary["cases"] == 2
    assert (out / "cases.json").is_file()
    assert not (out / CASE_IDS_FILE).exists()


@pytest.mark.parametrize(
    "extra",
    [
        {"sample_ids": "q-alpha"},
        {"sample_ids": ["q-alpha"], "id_kind": "dataset"},
        {"sample_ids": ["q-alpha", 2], "id_kind": "dataset"},
        {"sample_ids": ["q-alpha", "q-beta"], "id_kind": "hand"},
        {"sample_ids": ["q-alpha", "q-beta"]},
    ],
)
def test_a_result_with_malformed_ids_is_the_wrong_shape(extra: dict[str, Any]) -> None:
    loaded: dict[str, Any] = {
        "prepared": [{"case": {}, "grading_material": {}}] * 2,
        "provenance": {},
        **extra,
    }

    with pytest.raises(TaskReplayError, match="wrong shape"):
        task_replay.replay_result("t:t", loaded, started=0.0)
