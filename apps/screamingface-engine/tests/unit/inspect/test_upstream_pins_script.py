# pyright: reportMissingImports=false
# WHY file-level: this suite imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""The pins script reads upstream's version and hashes a scorer package, loudly (OME-1410).

FEATURE: the two bump-guard tests lean on ``scripts/upstream_pins.py``. If it silently read
nothing, a guard would pass on an empty table, so an unreadable ``eval.yaml`` must raise.

Runs only with the `inspect` extra installed.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

pytest.importorskip("inspect_ai")
pytest.importorskip("inspect_evals")

_SCRIPT: Path = Path(__file__).resolve().parents[3] / "scripts" / "upstream_pins.py"


def _pins() -> ModuleType:
    """Load the script by path, as `just engine upstream-pins` runs it."""

    spec = importlib.util.spec_from_file_location("upstream_pins", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module: ModuleType = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reads_the_full_version_string(tmp_path: Path) -> None:
    """`version: "3-A"` is read whole, number and letter."""

    eval_yaml: Path = tmp_path / "eval.yaml"
    eval_yaml.write_text('title: x\nversion: "3-A"\n', encoding="utf-8")

    assert _pins().read_version(eval_yaml) == "3-A"


def test_missing_version_refuses_and_names_the_file(tmp_path: Path) -> None:
    """A file with no `version` field is "cannot read", never a skipped row."""

    eval_yaml: Path = tmp_path / "eval.yaml"
    eval_yaml.write_text("title: x\n", encoding="utf-8")

    with pytest.raises(ValueError, match="cannot read upstream's version") as raised:
        _pins().read_version(eval_yaml)

    assert str(eval_yaml) in str(raised.value)


def test_missing_file_refuses(tmp_path: Path) -> None:
    """No eval.yaml at all is "cannot read", not an empty table."""

    with pytest.raises(ValueError, match="cannot read upstream's version"):
        _pins().read_version(tmp_path / "eval.yaml")


@pytest.mark.parametrize("bad", ['"3"', '"3-a"', '"v3-A"', "3", "null"])
def test_malformed_version_refuses(tmp_path: Path, bad: str) -> None:
    """A value that is not `<int>-<LETTER>` is refused, naming the file."""

    eval_yaml: Path = tmp_path / "eval.yaml"
    eval_yaml.write_text(f"version: {bad}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="cannot read upstream's version") as raised:
        _pins().read_version(eval_yaml)

    assert str(eval_yaml) in str(raised.value)


def test_one_byte_scorer_edit_moves_the_digest(tmp_path: Path) -> None:
    """The scorer-source digest of a package changes on a one-byte edit."""

    from screamingface_engine_inspect.local_tasks import source_digest

    module: Path = tmp_path / "scorer.py"
    module.write_text("GRADE = 1\n", encoding="utf-8")
    before: str = source_digest(tmp_path)

    module.write_text("GRADE = 2\n", encoding="utf-8")

    assert source_digest(tmp_path) != before


def test_main_prints_paste_ready_dicts(capsys: pytest.CaptureFixture[str]) -> None:
    """The output executes into the two dicts, equal to the computed tables."""

    pins: ModuleType = _pins()

    status: int = pins.main([])

    namespace: dict[str, dict[str, str]] = {}
    exec(capsys.readouterr().out, namespace)  # noqa: S102 - our own printed literals
    assert status == 0
    assert namespace["_COMPARABILITY"] == pins.comparability_table()
    assert namespace["_SCORER_SOURCES"] == pins.scorer_source_table()
