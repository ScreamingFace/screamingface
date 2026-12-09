"""The inspect suites run in CI with only the extra a deployed Engine installs.

FEATURE: Engine CI (`.github/workflows/screamingface-engine-tests.yml`).
STORY: as an Engine developer, a module the Engine imports at run time that needs a build-only
package (pypdf, pdfplumber, python-docx, PDFium) fails my pull request, instead of merging green
and dying in the deployed Engine with `ModuleNotFoundError`.

INVARIANT: one step runs `tests/unit/inspect` with `--extra inspect` and no other extra, the
same extra the Engine's Dockerfile installs. The GDP.pdf shrink's suites, which need the
build-stage `benchmarks` extra, are left out of that step and run in a step of their own. Both
steps refuse a run that proved nothing (a skipped import, an empty target).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

_REPO: Path = Path(__file__).resolve().parents[4]
_ENGINE: Path = _REPO / "apps" / "screamingface-engine"
_WORKFLOW: Path = _REPO / ".github" / "workflows" / "screamingface-engine-tests.yml"
#: What both steps grep their pytest output for: a skipped import, or nothing collected.
_GUARD: str = 'grep -qE "could not import|no tests ran"'
#: The file-name pattern of the suites that need the `benchmarks` extra.
_SHRINK_SUITES: str = "tests/unit/inspect/test_pdf_shrink*.py"


def _inspect_runs() -> list[str]:
    """The script of every workflow step that runs pytest on the inspect suites."""

    document: dict[Any, Any] = yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))
    return [
        str(step["run"])
        for job in document["jobs"].values()
        for step in job.get("steps", [])
        if "pytest" in str(step.get("run", "")) and "tests/unit/inspect" in str(step["run"])
    ]


def test_the_inspect_suites_run_with_only_the_extra_the_deployed_engine_installs() -> None:
    """The deployed image installs `inspect` alone; a lane that installs more hides a run-time
    import of a build-only package."""

    assert "uv sync --frozen --no-dev --extra inspect" in (_ENGINE / "Dockerfile").read_text(
        encoding="utf-8"
    )
    [run] = [r for r in _inspect_runs() if "pytest -q -rs tests/unit/inspect " in r]
    assert "uv run --extra inspect pytest" in run
    assert "benchmarks" not in run
    assert f"--ignore-glob='{_SHRINK_SUITES}'" in run
    assert _GUARD in run


def test_the_pdf_shrink_suites_run_in_their_own_step_with_the_benchmarks_extra() -> None:
    """Left out of the `inspect` step, they must still run somewhere, and loudly."""

    [run] = [r for r in _inspect_runs() if "--extra benchmarks" in r]
    assert f"pytest -q -rs {_SHRINK_SUITES}" in run
    assert _GUARD in run
    shrink_suites: list[Path] = sorted(
        (_ENGINE / "tests" / "unit" / "inspect").glob("test_pdf_shrink*.py")
    )
    assert len(shrink_suites) >= 3
