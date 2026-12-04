"""A workflow step that pipes a test run fails when the test run fails.

FEATURE: CI lanes (every `.github/workflows/*.yml`), OME-2103.
STORY: as an Engine developer, a pull request whose inspect tests fail shows a red check, not a
green one, so the failure is fixed before it merges.

WHY: GitHub runs a `run:` step that names no `shell:` as `bash -e {0}`, which has no `pipefail`,
so a pipeline's exit code is its LAST command's. `uv run pytest … | tee inspect.txt` therefore
exits with tee's 0 however many tests failed. That one pipe let two failing inspect tests sit on
main, under a green check, from 13 Nov to 2 Dec 2026. `shell: bash` is the safe spelling GitHub
offers: it runs `bash --noprofile --norc -eo pipefail {0}`.

INVARIANT: in every workflow, a `run:` step whose script pipes a test run (`pytest` left of a
`|`) or pipes anything into `tee` either runs under a shell with `pipefail` (`shell: bash`, or a
custom shell naming `pipefail`, set on the step, as the job's default or as the workflow's) or
sets it (`set -o pipefail`, `set -euo pipefail`, …) on an earlier line of the script.

AIDEV-NOTE: the reader works on shell text, not a parsed shell. It drops quoted strings (so the
`|` in `grep -qE "a|b"` is no pipe) and comment lines, and joins backslash-continued lines. A
step it cannot read the way bash would is a reason to simplify the step, not the reader.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

_REPO: Path = Path(__file__).resolve().parents[4]
_WORKFLOWS: Path = _REPO / ".github" / "workflows"

#: `set -o pipefail`, `set -eo pipefail`, `set -euo pipefail`: a `set` whose last short option
#: is `o`, followed by `pipefail`, at the start of an unindented line.
#: WHY unindented: a `run:` block's top level starts at column 0, so an indented `set` sits
#: inside an `if`, a loop or a function, which may never run (review of #2221).
_SETS_PIPEFAIL: re.Pattern[str] = re.compile(r"^set\s+-[a-zA-Z]*o\s+pipefail\b")
#: `set +o pipefail` (or `+eo`, …) anywhere: it turns pipefail off again from that line on.
#: WHY any indent: a line that may turn the guard off is read as turning it off.
_UNSETS_PIPEFAIL: re.Pattern[str] = re.compile(r"^\s*set\s+\+[a-zA-Z]*o\s+pipefail\b")
#: A single- or double-quoted string, whose `|` and `#` are text, not shell syntax.
_QUOTED: re.Pattern[str] = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
#: A pipe `|` (and `|&`), never the `||` of "or else" nor the `>|` of a forced redirect.
_PIPE: re.Pattern[str] = re.compile(r"(?<![|>])\|(?!\|)")
_TEST_RUN: re.Pattern[str] = re.compile(r"\bpytest\b")
_TEE: re.Pattern[str] = re.compile(r"^&?\s*tee\b")
_INSPECT_LANE: str = (
    "screamingface-engine-tests.yml: test / Run the inspect suites with the inspect extra"
)
#: The one `shell:` value GitHub runs with `-eo pipefail`.
_PIPEFAIL_SHELL: str = "bash"


def _logical_lines(script: str) -> list[str]:
    """The script's commands as bash reads them: continuations joined, quotes and comments out."""

    joined: str = re.sub(r"\\\n", " ", script)
    lines: list[str] = []
    for line in joined.splitlines():
        unquoted: str = _QUOTED.sub("''", line)
        # WHY only a `#` after a space or at the start: `${#x}` and `$#` are not comments.
        lines.append(re.sub(r"(^|\s)#.*$", "", unquoted))
    return lines


def _hides_a_failure(line: str) -> bool:
    """True when the line pipes a test run, or pipes anything into tee."""

    parts: list[str] = _PIPE.split(line)
    if len(parts) < 2:
        return False
    pipes_a_test_run: bool = any(_TEST_RUN.search(part) for part in parts[:-1])
    pipes_into_tee: bool = any(_TEE.match(part.strip()) for part in parts[1:])
    return pipes_a_test_run or pipes_into_tee


def unguarded_pipes(script: str, shell: str | None) -> list[str]:
    """The script's lines whose pipe would turn a failed command into an exit code of 0.

    Stages, in execution order:
        1. A shell that sets pipefail itself guards every line: nothing to report.
        2. Walk the logical lines top to bottom; an unindented `set -o pipefail` line guards
           every line after it (not before: bash applies it from that point on), and a
           `set +o pipefail` line, at any indent, ends the guard.
        3. Report each unguarded line that pipes a test run or pipes into tee.

    Worked example: ``"uv run pytest -q | tee out.txt"`` under no shell → that line is
    reported; with ``"set -o pipefail"`` on the line above, or under ``shell: bash``, → [].
    """

    # Stage 1 — the shell's own flags.
    if shell is not None and (shell == _PIPEFAIL_SHELL or "pipefail" in shell):
        return []
    guarded: bool = False
    reported: list[str] = []
    for line in _logical_lines(script):
        # Stage 2 — pipefail holds from its top-level `set` line on, until a `set +o`.
        if _SETS_PIPEFAIL.search(line):
            guarded = True
        elif _UNSETS_PIPEFAIL.search(line):
            guarded = False
        # Stage 3 — a pipe that can hide a failure, with nothing guarding it.
        elif not guarded and _hides_a_failure(line):
            reported.append(" ".join(line.split()))
    return reported


def _run_steps() -> list[tuple[str, str, str | None]]:
    """Every `run:` step of every workflow: (where, script, the shell it runs under)."""

    steps: list[tuple[str, str, str | None]] = []
    for workflow in sorted(_WORKFLOWS.glob("*.yml")):
        document: dict[Any, Any] = yaml.safe_load(workflow.read_text(encoding="utf-8"))
        workflow_shell: str | None = (document.get("defaults") or {}).get("run", {}).get("shell")
        for job_id, job in (document.get("jobs") or {}).items():
            job_shell: str | None = (job.get("defaults") or {}).get("run", {}).get("shell")
            for index, step in enumerate(job.get("steps") or []):
                if "run" not in step:
                    continue
                where: str = f"{workflow.name}: {job_id} / {step.get('name', f'step {index}')}"
                shell: str | None = step.get("shell") or job_shell or workflow_shell
                steps.append((where, str(step["run"]), shell))
    return steps


def _require_workflows() -> None:
    """Skip when the workflows folder is absent outside CI; fail when it is absent in CI.

    WHY fail in CI (review of #2221): a guard that skips green when it cannot find what it
    guards is the same shape as the bug it pins. GitHub sets ``GITHUB_ACTIONS=true`` on every run.
    """

    if _WORKFLOWS.is_dir():
        return
    if os.environ.get("GITHUB_ACTIONS") == "true":
        # WHY no path in the text: printing `_WORKFLOWS` counts as reading the folder for the CI
        # path-filter guard (`test_engine_ci_path_filters.py`); the existence check does not.
        pytest.fail("workflows folder not found; the pipefail guard cannot run")
    pytest.skip("engine checked out apart from the monorepo; the workflows are absent")


def test_no_workflow_step_pipes_a_test_run_without_pipefail() -> None:
    """INVARIANT: a failing test fails its CI step, piped or not."""

    _require_workflows()
    unguarded: dict[str, list[str]] = {
        where: lines
        for where, script, shell in _run_steps()
        if (lines := unguarded_pipes(script, shell))
    }

    assert unguarded == {}, (
        "these steps pipe a test run (or pipe into tee) under `bash -e` with no pipefail, so "
        "the step passes when the command before the pipe fails; add `set -o pipefail` as the "
        f"script's first line or `shell: bash`: {unguarded}"
    )


def test_the_scan_sees_the_piped_test_runs() -> None:
    """The scan is not blind: it reads the Engine's two piped pytest steps as piped test runs.

    WHY: a reader that found no pipe anywhere would pass the test above on every workflow.
    """

    _require_workflows()
    piped: list[str] = [
        where
        for where, script, _shell in _run_steps()
        if any(_hides_a_failure(line) for line in _logical_lines(script))
    ]

    assert _INSPECT_LANE in piped
    assert len(piped) >= 2
    # Over 100 run steps today; a much lower count means the workflow reader went blind.
    assert len(_run_steps()) >= 100


@pytest.mark.parametrize(
    ("script", "shell", "reported"),
    [
        pytest.param(
            "uv run pytest -q | tee out.txt",
            None,
            ["uv run pytest -q | tee out.txt"],
            id="pytest-into-tee-under-the-default-shell",
        ),
        pytest.param(
            "set -o pipefail\nuv run pytest -q | tee out.txt", None, [], id="pipefail-first"
        ),
        pytest.param(
            "set -euo pipefail\nuv run pytest -q | tee out.txt", None, [], id="combined-flags"
        ),
        pytest.param(
            "uv run pytest -q | tee out.txt\nset -o pipefail",
            None,
            ["uv run pytest -q | tee out.txt"],
            id="pipefail-after-the-pipe-is-too-late",
        ),
        pytest.param(
            "uv run pytest -q \\\n  tests/a.py \\\n  | tee result.txt",
            None,
            ["uv run pytest -q tests/a.py | tee result.txt"],
            id="continued-lines-are-one-command",
        ),
        pytest.param(
            "uv run pytest -q | tail -5",
            None,
            ["uv run pytest -q | tail -5"],
            id="pytest-into-anything",
        ),
        pytest.param("echo built | tee log.txt", None, ["echo built | tee log.txt"], id="any-tee"),
        pytest.param("uv run pytest -q | tee out.txt", "bash", [], id="shell-bash-sets-pipefail"),
        pytest.param(
            "uv run pytest -q | tee out.txt",
            "bash -e {0}",
            ["uv run pytest -q | tee out.txt"],
            id="a-custom-shell-without-pipefail",
        ),
        pytest.param(
            'if grep -qE "could not import|no tests ran" out.txt; then exit 1; fi',
            None,
            [],
            id="a-quoted-bar-is-no-pipe",
        ),
        pytest.param('echo "$rendered" | grep -q kind', None, [], id="a-pipe-into-a-check"),
        pytest.param("uv run pytest -q || true", None, [], id="or-else-is-no-pipe"),
        pytest.param("# uv run pytest -q | tee out.txt", None, [], id="a-comment"),
        pytest.param(
            "if false; then\n  set -o pipefail\nfi\nuv run pytest -q | tee out.txt",
            None,
            ["uv run pytest -q | tee out.txt"],
            id="pipefail-inside-a-branch-that-may-never-run",
        ),
        pytest.param(
            "set -o pipefail\nset +o pipefail\nuv run pytest -q | tee out.txt",
            None,
            ["uv run pytest -q | tee out.txt"],
            id="pipefail-turned-off-again",
        ),
    ],
)
def test_the_reader_reports_exactly_the_unguarded_pipes(
    script: str, shell: str | None, reported: list[str]
) -> None:
    assert unguarded_pipes(script, shell) == reported


def test_a_missing_workflows_folder_fails_in_ci_and_skips_elsewhere(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(f"{__name__}._WORKFLOWS", tmp_path / "absent")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    with pytest.raises(pytest.fail.Exception, match="workflows folder not found"):
        _require_workflows()
    monkeypatch.delenv("GITHUB_ACTIONS")
    with pytest.raises(pytest.skip.Exception):
        _require_workflows()
