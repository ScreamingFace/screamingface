#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# ///
"""Tests for .githooks/pre-push across checkouts: the append-only test check holds in each one.

Git hands a hook more than stdin. From a linked worktree (`git worktree add`) it exports
GIT_DIR; `git -c ... push` exports GIT_CONFIG_PARAMETERS; `git --git-dir --work-tree push`
exports both directory variables. The runner's append-only check runs
`git diff --relative <base>` from the stack root, and with an inherited GIT_DIR and no work tree
Git takes that directory as the top of the work tree: every tracked file reads as deleted under
its full path, nothing matches `tests/**`, and the check passes.

Worked example (OME-2088): a branch commits `assert 1 == 1` -> `assert True` in a prior test.
Pushed from the main checkout, the check blocks it. Pushed from a linked worktree, the remote
accepted it.

Unlike test_pre_push.py, nothing is stubbed. Each test builds a throwaway bare remote and a
clone whose base commit carries this checkout's runner, approvals helper and a one-stack card,
links the REAL hook into the clone's hooks directory, and pushes with real `git push` and real
`uv`, so Git itself builds the environment the hook and the gates see.

Usage: python3 .claude/scripts/tests/test_pre_push_worktrees.py (test_pre_push.py runs it too)
"""

import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile

__all__ = [
    "test_a_linked_worktree_push_blocks_a_weakened_prior_test",
    "test_a_main_worktree_push_blocks_a_weakened_prior_test",
    "test_a_linked_worktree_new_test_is_gated_once_at_the_branch_point",
    "test_a_linked_worktree_docs_only_push_runs_no_gate",
    "test_each_push_mode_blocks_weakening_and_leaks_no_repository_variable",
    "test_a_failed_variable_lookup_or_unset_refuses_the_push_before_the_runner",
    "test_a_malformed_variable_list_refuses_the_push_before_the_runner",
]

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
_HOOK = _REPO_ROOT / ".githooks" / "pre-push"
_SCRIPTS = _REPO_ROOT / ".claude" / "scripts"

_CARD = """---
stacks:
  - name: url4
    root: packages/url4
    test_globs: ["tests/**"]
    gates:
      - sh gate.sh
---
"""
# The gate logs that it ran and the NAMES (never the values) of the Git variables it inherited.
_GATE = """echo ran >> "$GATE_LOG"
env | sed -n 's/^\\(GIT_[A-Z_]*\\)=.*/\\1/p' >> "$GATE_ENV"
"""
# Records the Git variable names the hook itself receives, then refuses, so nothing moves.
_RECORDER = """#!/bin/sh
cat > /dev/null
env | sed -n 's/^\\(GIT_[A-Z_]*\\)=.*/\\1/p' > "$HOOK_ENV"
exit 1
"""
_PRIOR_TEST = "packages/url4/tests/test_a.py"
_WEAKENED = "def test_a():\n    assert True  # weakened\n"
# INVARIANT: none of these, as Git sets them for the hook, may reach a gate command.
_REPOSITORY_VARIABLES = frozenset({"GIT_DIR", "GIT_WORK_TREE", "GIT_CONFIG_PARAMETERS"})
# Plants one fault in the hook's shell, then sources the REAL hook (see the fail-closed test).
_FAULTY_HOOK = """#!{shell}
{fault}
. {hook}
"""
# A shell function shadows git for the variable lookup only; every other git call is real.
_LOOKUP = """git() {{
  if [ "$1" = rev-parse ] && [ "$2" = --local-env-vars ]; then {action}; fi
  command git "$@"
}}"""
_FAULTS: dict[str, str] = {
    "no fault (control)": "",
    "lookup fails": _LOOKUP.format(action="return 128"),
    "lookup prints nothing": _LOOKUP.format(action="return 0"),
    "lookup prints, then fails": _LOOKUP.format(action='command git "$@"; return 1'),
    "unset fails": "readonly GIT_DIR",
}
_MALFORMED: dict[str, str] = {
    "no fault (control)": "",
    "lookup prints whitespace": _LOOKUP.format(action=r"printf ' \t\n'; return 0"),
    "lookup prints assignment": _LOOKUP.format(
        action=r"printf '%s\n' 'GIT_DIR=/tmp'; return 0"
    ),
    "lookup prints option": _LOOKUP.format(action=r"printf '%s\n' '-x'; return 0"),
    "lookup prints glob": _LOOKUP.format(action=r"printf '%s\n' 'GIT_*'; return 0"),
    "lookup prints valid then malformed": _LOOKUP.format(
        action=r"readonly GIT_DIR; printf '%s\n' GIT_DIR 'BAD=1'; return 0"
    ),
}
# WHY: shells differ on a failed `unset`: dash exits, bash (macOS /bin/sh too) carries on.
_SHELLS: list[str] = [
    s for s in ("/bin/sh", shutil.which("bash"), shutil.which("dash")) if s
]


def _env(**extra: str) -> dict[str, str]:
    """os.environ without inherited GIT_* variables, with a fixed identity and no user config.

    WHY: a run from inside another hook must not point these throwaway repositories at the real
    one, and a user's global hooksPath or signing config must not change what runs.
    """

    env: dict[str, str] = {
        k: v for k, v in os.environ.items() if not k.startswith("GIT_")
    }
    env.update(
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.com",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.com",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
    )
    env.update(extra)
    return env


def _git(cwd: pathlib.Path, *args: str) -> str:
    """Run git in `cwd` with the clean environment and return its stdout."""

    result: subprocess.CompletedProcess[str] = subprocess.run(
        ["git", *args], cwd=cwd, env=_env(), check=True, capture_output=True, text=True
    )
    return result.stdout


def _commit(checkout: pathlib.Path, rel_path: str, text: str) -> None:
    """Write one file in `checkout` and commit it."""

    path: pathlib.Path = checkout / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    _git(checkout, "add", rel_path)
    _git(checkout, "commit", "-q", "-m", f"change {rel_path}")


class _Clone:
    """A bare remote and a clone whose main has the runner, a one-stack card and one prior test."""

    def __init__(self) -> None:
        """Build both repositories, push main without a hook, then link the real hook."""

        self.root: pathlib.Path = pathlib.Path(
            tempfile.mkdtemp(prefix="pre-push-worktree-test-")
        )
        self.remote: pathlib.Path = self.root / "remote.git"
        self.main: pathlib.Path = self.root / "main"
        _git(self.root, "init", "-q", "--bare", "-b", "main", str(self.remote))
        _git(self.root, "init", "-q", "-b", "main", str(self.main))
        files: dict[str, str] = {
            ".claude/sdlc.local.md": _CARD,
            "packages/url4/gate.sh": _GATE,
            _PRIOR_TEST: "def test_a():\n    assert 1 == 1\n",
        }
        for name in ("run_gates.py", "approved_test_changes.py"):
            files[f".claude/scripts/{name}"] = (_SCRIPTS / name).read_text()
        for rel_path, text in files.items():
            _commit(self.main, rel_path, text)
        _git(self.main, "remote", "add", "origin", str(self.remote))
        _git(self.main, "push", "-q", "-u", "origin", "main")
        self.gate_log: pathlib.Path = self.root / "gates.log"
        self.gate_env: pathlib.Path = self.root / "gate-env.log"
        self.hook_env: pathlib.Path = self.root / "hook-env.log"
        recorder: pathlib.Path = self.root / "recorder-pre-push"
        recorder.write_text(_RECORDER)
        recorder.chmod(0o755)
        self.recorder: pathlib.Path = recorder
        self.link_hook(_HOOK)

    def link_hook(self, target: pathlib.Path) -> None:
        """Make `target` the clone's pre-push hook; linked worktrees share this directory."""

        link: pathlib.Path = self.main / ".git" / "hooks" / "pre-push"
        link.unlink(missing_ok=True)
        link.symlink_to(target)

    def worktree(self, branch: str) -> pathlib.Path:
        """Add a linked worktree on a new branch cut from main."""

        path: pathlib.Path = self.root / branch
        _git(self.main, "worktree", "add", "-q", "-b", branch, str(path), "main")
        return path

    def push(
        self, checkout: pathlib.Path, branch: str, *options: str
    ) -> tuple[int, str]:
        """`git <options> push origin <branch>` from `checkout`; return (exit code, output)."""

        for log in (self.gate_log, self.gate_env, self.hook_env):
            log.unlink(missing_ok=True)
        env: dict[str, str] = _env(
            GATE_LOG=str(self.gate_log),
            GATE_ENV=str(self.gate_env),
            HOOK_ENV=str(self.hook_env),
        )
        result: subprocess.CompletedProcess[str] = subprocess.run(
            ["git", *options, "push", "origin", branch],
            cwd=checkout,
            env=env,
            capture_output=True,
            text=True,
        )
        return result.returncode, result.stdout + result.stderr

    def hook_variables(
        self, checkout: pathlib.Path, branch: str, *options: str
    ) -> set[str]:
        """The Git variable names Git hands the hook for this push, via the recorder."""

        self.link_hook(self.recorder)
        try:
            self.push(checkout, branch, *options)
            return set(self.hook_env.read_text().split())
        finally:
            self.link_hook(_HOOK)

    def gate_runs(self) -> int:
        """How many times a gate command ran during the last push."""

        return len(self.gate_log.read_text().split()) if self.gate_log.exists() else 0

    def gate_variables(self) -> set[str]:
        """The Git variable names a gate command inherited during the last push."""

        return (
            set(self.gate_env.read_text().split()) if self.gate_env.exists() else set()
        )

    def remote_has(self, branch: str) -> bool:
        """Whether the remote accepted `branch`."""

        result: subprocess.CompletedProcess[str] = subprocess.run(
            ["git", "rev-parse", "--verify", "-q", f"refs/heads/{branch}"],
            cwd=self.remote,
            env=_env(),
            capture_output=True,
            text=True,
        )
        return result.returncode == 0

    def cleanup(self) -> None:
        """Delete both repositories and the logs."""

        shutil.rmtree(self.root, ignore_errors=True)


def test_a_linked_worktree_push_blocks_a_weakened_prior_test() -> None:
    """The bug: from a linked worktree the hook let a committed weakening of a prior test through."""

    box: _Clone = _Clone()
    try:
        checkout: pathlib.Path = box.worktree("weaken-linked")
        _commit(checkout, _PRIOR_TEST, _WEAKENED)
        code, output = box.push(checkout, "weaken-linked")
        assert code != 0, output
        assert "✗ append-only test check" in output, output
        assert not box.remote_has("weaken-linked"), output
    finally:
        box.cleanup()


def test_a_main_worktree_push_blocks_a_weakened_prior_test() -> None:
    """The same weakening pushed from the main checkout is blocked, before and after the fix."""

    box: _Clone = _Clone()
    try:
        _git(box.main, "checkout", "-q", "-b", "weaken-main")
        _commit(box.main, _PRIOR_TEST, _WEAKENED)
        code, output = box.push(box.main, "weaken-main")
        assert code != 0, output
        assert "✗ append-only test check" in output, output
        assert not box.remote_has("weaken-main"), output
    finally:
        box.cleanup()


def test_a_linked_worktree_new_test_is_gated_once_at_the_branch_point() -> None:
    """Adding a test stays allowed; the stack is gated once, against the branch point."""

    box: _Clone = _Clone()
    try:
        checkout: pathlib.Path = box.worktree("add-test")
        cut: str = _git(checkout, "rev-parse", "main").strip()
        _commit(checkout, "packages/url4/tests/test_b.py", "def test_b():\n    pass\n")
        code, output = box.push(checkout, "add-test")
        assert code == 0, output
        assert f"✓ append-only test check (vs {cut})" in output, output
        assert box.gate_runs() == 1, output
        assert box.remote_has("add-test"), output
    finally:
        box.cleanup()


def test_a_linked_worktree_docs_only_push_runs_no_gate() -> None:
    """Stack selection is the hook's own and unchanged: a docs-only push gates nothing."""

    box: _Clone = _Clone()
    try:
        checkout: pathlib.Path = box.worktree("docs-only")
        _commit(checkout, "docs/note.md", "docs\n")
        code, output = box.push(checkout, "docs-only")
        assert code == 0, output
        assert box.gate_runs() == 0, output
        assert box.remote_has("docs-only"), output
    finally:
        box.cleanup()


def test_each_push_mode_blocks_weakening_and_leaks_no_repository_variable() -> None:
    """Per way Git hands the hook a repository variable: blocked weakening, clean gate env.

    The recorder first proves Git really exports the variable for that mode, so the clean
    gate environment afterwards is not a vacuous pass. Every mode runs before the verdict, so
    one failure report names each mode that leaks or lets the weakening through.
    """

    box: _Clone = _Clone()
    try:
        linked: pathlib.Path = box.worktree("linked")
        dirs: tuple[str, ...] = (
            "--git-dir",
            str(box.main / ".git"),
            "--work-tree",
            str(box.main),
        )
        quotepath: tuple[str, ...] = ("-c", "core.quotepath=off")
        modes: list[tuple[str, pathlib.Path, tuple[str, ...], set[str]]] = [
            ("linked", linked, (), {"GIT_DIR"}),
            ("dirs", box.main, dirs, {"GIT_DIR", "GIT_WORK_TREE"}),
            ("config", box.main, quotepath, {"GIT_CONFIG_PARAMETERS"}),
        ]
        problems: list[tuple[str, str, object]] = []
        for mode, checkout, options, exported in modes:
            if checkout == box.main:
                _git(box.main, "checkout", "-q", "-b", mode, "main")
            weak: str = f"{mode}-weak"
            _git(checkout, "branch", weak)
            _commit(
                checkout, "packages/url4/tests/test_new.py", "def test_new(): ...\n"
            )
            seen: set[str] = box.hook_variables(checkout, mode, *options)
            if not exported <= seen:
                problems.append((mode, "not exported to the hook", sorted(seen)))
            code, output = box.push(checkout, mode, *options)
            if code != 0 or box.gate_runs() != 1:
                problems.append((mode, "new test not gated once and pushed", output))
            leaked: set[str] = box.gate_variables() & _REPOSITORY_VARIABLES
            if leaked:
                problems.append((mode, "reached the gate", sorted(leaked)))
            _git(checkout, "checkout", "-q", weak)
            _commit(checkout, _PRIOR_TEST, _WEAKENED)
            code, output = box.push(checkout, weak, *options)
            if code == 0 or box.remote_has(weak):
                problems.append((mode, "weakened prior test pushed", output))
        assert problems == [], problems
    finally:
        box.cleanup()


def _assert_faults_refuse(faults: dict[str, str], *, glob_match: bool = False) -> None:
    """Every planted lookup/list/unset fault refuses before the real runner starts.

    WHY: with an empty list `unset` clears nothing and succeeds, so the runner would inherit
    GIT_DIR and pass the weakening. A wrapper plants one fault and sources the real hook, so
    the push, the hook text and every other git call stay real. The no-fault control proves
    the wrapper reaches the runner, so a broken wrapper cannot pass as a refusal.
    """

    box: _Clone = _Clone()
    try:
        checkout: pathlib.Path = box.worktree("faulty")
        _commit(checkout, _PRIOR_TEST, _WEAKENED)
        if glob_match:
            (checkout / "GIT_MATCH").write_text("")
        wrapper: pathlib.Path = box.root / "faulty-pre-push"
        box.link_hook(wrapper)
        cases = [(s, f, plant) for s in _SHELLS for f, plant in faults.items()]
        problems: list[tuple[str, str, str]] = []
        for n, (shell, fault, plant) in enumerate(cases):
            branch: str = f"faulty-{n}"
            _git(checkout, "branch", branch)
            hook: str = shlex.quote(str(_HOOK))
            wrapper.write_text(_FAULTY_HOOK.format(shell=shell, fault=plant, hook=hook))
            wrapper.chmod(0o755)
            code, output = box.push(checkout, branch)
            if code == 0 or box.remote_has(branch):
                problems.append((shell, fault, f"weakened prior test pushed: {output}"))
            elif not plant and "✗ append-only test check" not in output:
                problems.append((shell, fault, f"control missed the runner: {output}"))
            elif plant and (box.gate_runs() or "append-only test check" in output):
                problems.append((shell, fault, f"runner started: {output}"))
            elif (
                fault == "lookup prints valid then malformed"
                and "invalid repository" not in output
            ):
                problems.append(
                    (shell, fault, f"unset ran before full validation: {output}")
                )
        assert problems == [], problems
    finally:
        box.cleanup()


def test_a_failed_variable_lookup_or_unset_refuses_the_push_before_the_runner() -> None:
    _assert_faults_refuse(_FAULTS)


def test_a_malformed_variable_list_refuses_the_push_before_the_runner() -> None:
    _assert_faults_refuse(_MALFORMED, glob_match=True)


def main() -> int:
    """Run every test_ function in this file and report failures; exit non-zero on any."""

    tests = [globals()[name] for name in __all__]
    failures: int = 0
    for test in tests:
        try:
            test()
            print(f"PASS {test.__name__}")
        except AssertionError as error:
            failures += 1
            print(f"FAIL {test.__name__}: {error}")
    print(f"{len(tests) - failures} passed, {failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
