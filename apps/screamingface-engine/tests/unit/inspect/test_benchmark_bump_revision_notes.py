# pyright: reportMissingImports=false
# WHY file-level: this suite imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""The bump command prints the two revision-history lines a move needs (OME-2001).

FEATURE: revision notes. The Engine refuses a Benchmark that lists a previous id with no note
on its current one, so a move needs the old id in `previous_revisions` and a note on the new id.
The bump checklist is where a developer learns the move's edits, so it prints both lines with
the real ids filled in.

Runs only with the `inspect` extra installed.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

pytest.importorskip("inspect_ai")
pytest.importorskip("inspect_evals")

from screamingface_engine_inspect.benchmarks import imported_benchmark  # noqa: E402

_ENGINE: Path = Path(__file__).resolve().parents[3]
_SCRIPT: Path = _ENGINE / "scripts" / "benchmark_bump.py"


def _bump() -> ModuleType:
    """Load the command by path, as `just engine benchmark-bump` runs it."""

    spec = importlib.util.spec_from_file_location("benchmark_bump", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module: ModuleType = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_move_prints_the_previous_revision_and_a_note_stub_on_the_new_id(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """paws publishes 8f4e0e9c0864a6e7 and computes a new fingerprint: the checklist prints the
    old id as a previous revision and a note keyed by the new id, the two lines without which
    the Engine refuses the moved row."""

    fingerprint: str = imported_benchmark("paws").fingerprint

    status: int = _bump().main(["paws"])

    out: str = capsys.readouterr().out
    assert status == 0
    assert 'previous_revisions=("8f4e0e9c0864a6e7",),' in out
    assert f'revision_notes=(("{fingerprint}", "<what changed>"),),' in out
