"""The owner's dataset-id tool, ``scripts/map_dataset_ids.py`` (OME-1821).

FEATURE (OME-1821): the owner maps a researcher's ids against a locally prepared bundle, and
commits the bundle's table into the package so the hosted Engine can answer the lookup.

INVARIANT: the answer-key hash is printed only when asked for (``--answer-hash``); it never
travels through an API. INVARIANT: ``--commit`` copies only a table sealed for the row's own
Case Digest, so a stale bundle can never become the committed table.
"""

from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from screamingface_engine.benchmarks.case_ids import (
    CASE_IDS_FILE,
    CaseIdRow,
    CaseIdTable,
    choice_order_sha256,
    encode_case_ids,
    prompt_sha256,
)

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "map_dataset_ids.py"
_DIGEST = "c" * 64


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("map_dataset_ids", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _bundle(tmp_path: Path, *, key: str = "smoke") -> Path:
    """A prepared bundle with two Cases: its table and its private targets."""

    bundle: Path = tmp_path / "bundle"
    (bundle / "targets").mkdir(parents=True)
    table = CaseIdTable(
        benchmark_key=key,
        case_digest=_DIGEST,
        case_count=2,
        id_kind="dataset",
        rows=(
            CaseIdRow(1, "q-alpha", prompt_sha256("first?"), choice_order_sha256(["x", "y"])),
            CaseIdRow(2, "q-beta", prompt_sha256("second?"), None),
        ),
    )
    (bundle / CASE_IDS_FILE).write_bytes(encode_case_ids(table))
    (bundle / "targets" / "1.json").write_text('{"target":"B","choices":["x","y"]}')
    (bundle / "targets" / "2.json").write_text('{"target":"42"}')
    return bundle


def _ids(tmp_path: Path, *ids: str) -> Path:
    path: Path = tmp_path / "ids.txt"
    path.write_text("\n".join(ids) + "\n", encoding="utf-8")
    return path


def test_the_tool_maps_ids_in_file_order_with_both_hashes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _bundle(tmp_path)

    code: int = _script().main(
        ["--bundle", str(bundle), "--ids", str(_ids(tmp_path, "q-beta", "q-alpha"))]
    )

    assert code == 0
    lines: list[str] = capsys.readouterr().out.splitlines()
    assert [line.split("\t") for line in lines] == [
        ["q-beta", "2", prompt_sha256("second?"), "-"],
        ["q-alpha", "1", prompt_sha256("first?"), choice_order_sha256(["x", "y"])],
    ]


def test_an_unknown_id_is_refused_by_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _bundle(tmp_path)

    code: int = _script().main(["--bundle", str(bundle), "--ids", str(_ids(tmp_path, "q-zeta"))])

    assert code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "q-zeta" in captured.err


def test_the_answer_hash_is_printed_only_when_asked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _bundle(tmp_path)
    ids: Path = _ids(tmp_path, "q-alpha", "q-beta")
    module: ModuleType = _script()

    assert module.main(["--bundle", str(bundle), "--ids", str(ids)]) == 0
    plain: list[str] = capsys.readouterr().out.splitlines()
    assert module.main(["--bundle", str(bundle), "--ids", str(ids), "--answer-hash"]) == 0
    with_key: list[str] = capsys.readouterr().out.splitlines()

    assert all(len(line.split("\t")) == 4 for line in plain)
    assert [line.split("\t")[4] for line in with_key] == [
        hashlib.sha256(b'"B"').hexdigest(),
        hashlib.sha256(b'"42"').hexdigest(),
    ]


def test_commit_copies_a_table_sealed_for_the_rows_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = _bundle(tmp_path)
    module: ModuleType = _script()
    committed: Path = tmp_path / "committed"
    committed.mkdir()
    monkeypatch.setattr(module, "COMMITTED_DIR", committed)
    monkeypatch.setattr(module, "row_case_digest", lambda key: _DIGEST)

    assert module.main(["--bundle", str(bundle), "--commit", "smoke"]) == 0

    assert (committed / "smoke.json").read_bytes() == (bundle / CASE_IDS_FILE).read_bytes()


def test_commit_refuses_a_table_sealed_for_another_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _bundle(tmp_path)
    module: ModuleType = _script()
    committed: Path = tmp_path / "committed"
    committed.mkdir()
    monkeypatch.setattr(module, "COMMITTED_DIR", committed)
    monkeypatch.setattr(module, "row_case_digest", lambda key: "e" * 64)

    assert module.main(["--bundle", str(bundle), "--commit", "smoke"]) == 1

    assert list(committed.iterdir()) == []
    assert "e" * 64 in capsys.readouterr().err


def test_commit_refuses_a_table_built_for_another_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _bundle(tmp_path, key="other")
    module: ModuleType = _script()
    committed: Path = tmp_path / "committed"
    committed.mkdir()
    monkeypatch.setattr(module, "COMMITTED_DIR", committed)
    monkeypatch.setattr(module, "row_case_digest", lambda key: _DIGEST)

    assert module.main(["--bundle", str(bundle), "--commit", "smoke"]) == 1

    assert list(committed.iterdir()) == []
    assert "other" in capsys.readouterr().err


def test_a_bundle_without_a_table_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    empty: Path = tmp_path / "empty"
    empty.mkdir()

    assert _script().main(["--bundle", str(empty), "--ids", str(_ids(tmp_path, "q"))]) == 1
    assert CASE_IDS_FILE in capsys.readouterr().err


def test_the_row_digest_comes_from_the_case_preparation_declaration() -> None:
    """The real lookup, not a stand-in: SeqQA's sealed digest (prepare.py)."""

    assert _script().row_case_digest("lab_bench_seqqa") == (
        "b11b60d26139ccf4d937cb48ddcaa84c5d931cb838e857c1cab0b4ff8ce89c0d"
    )


@pytest.mark.parametrize("id_kind", ["positional", "repeated"])
def test_commit_refuses_a_table_that_maps_no_dataset_ids(
    id_kind: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """PR #2327 review: the command agrees with the committed-table test, which rejects any
    ``id_kind`` but ``dataset`` (tests/unit/inspect/test_committed_case_ids.py)."""

    bundle: Path = tmp_path / "bundle"
    bundle.mkdir()
    table = CaseIdTable(
        benchmark_key="smoke",
        case_digest=_DIGEST,
        case_count=2,
        id_kind=id_kind,  # type: ignore[arg-type]
        rows=(),
    )
    (bundle / CASE_IDS_FILE).write_bytes(encode_case_ids(table))
    module: ModuleType = _script()
    committed: Path = tmp_path / "committed"
    committed.mkdir()
    monkeypatch.setattr(module, "COMMITTED_DIR", committed)
    monkeypatch.setattr(module, "row_case_digest", lambda key: _DIGEST)

    assert module.main(["--bundle", str(bundle), "--commit", "smoke"]) == 1

    assert list(committed.iterdir()) == []
    assert id_kind in capsys.readouterr().err
