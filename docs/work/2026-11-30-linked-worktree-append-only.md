---
ticket: OME-2088
stack: repo
status: done   # planned | in_progress | done | blocked
started: 2026-11-30
finished: 2026-11-30
---

# linked-worktree-append-only — the pre-push append-only check holds in linked worktrees

## Intent

A push from a linked worktree (`git worktree add`, every `.claude/worktrees/*` checkout) passes
the append-only test check no matter what it changed. Git exports `GIT_DIR` into a hook run from
a linked worktree; `.githooks/pre-push` hands its environment to `run_gates.py`, whose
`git diff --relative --name-status -z <base>` runs with the stack root as its working directory.
With `GIT_DIR` set and no work tree, Git takes that directory as the top of the work tree, so
every tracked file reads as deleted under its full repository path
(`D apps/screamingface-engine/tests/...`), nothing matches the stack's `tests/**` glob, and the
check reports no offenders. A committed weakening of a prior test is then pushed. The same push
from the main checkout is blocked. This unit makes the runner start from the same Git
environment a shell gives it, so the check sees the real diff in every checkout.

## Planned changes

- `.githooks/pre-push`: run the runner in a subshell that unsets Git's repository-local
  variables (`git rev-parse --local-env-vars`: `GIT_DIR`, `GIT_WORK_TREE`,
  `GIT_CONFIG_PARAMETERS`, ...). The hook's own base and stack selection keep Git's environment.
- `.claude/scripts/tests/test_pre_push_worktrees.py` (new): real `git push`, real hook, real
  `uv`, real runner and approvals helper, in throwaway repositories.
- `.claude/scripts/tests/test_pre_push.py`: one appended import line so the existing
  `test_pre_push.py` gate also runs the new cases. The file is at the 450-line budget and the new
  cases need a different harness (real runner, real push), so they live in their own module.
- This ledger.

Revision after review: `unset $(git rev-parse --local-env-vars)` drops the lookup's exit status.
If the lookup fails or prints nothing, `unset` runs with no names, succeeds, and the runner
starts with the inherited `GIT_DIR`, so the hole reopens. The subshell now captures the list
with a checked status, refuses an empty list, and checks `unset`; the runner never starts when
any of the three fails. The base moves to the current `origin/main`; no upstream change touches
these four paths.

Not in scope: receipts, skip flags, CI workflows, the card, the runner itself.

## Test plan

RED first, against the unchanged hook:
- a linked-worktree push of a committed weakening of a prior test is blocked (today: pushed);
- no repository-local Git variable reaches a gate command for a linked-worktree push (`GIT_DIR`),
  a `--git-dir/--work-tree` push (`GIT_DIR`, `GIT_WORK_TREE`) or a `git -c ... push`
  (`GIT_CONFIG_PARAMETERS`); each push mode still blocks a weakened prior test.

Parity and selection, green before and after:
- the same weakening pushed from the main worktree is blocked;
- a linked-worktree push that only adds a test passes, runs the stack's gate once and compares
  against the branch point;
- a docs-only linked-worktree push runs no gate.

Fail closed (revision), RED first against the hook above: a linked-worktree push of the same
weakening, with one fault planted in the real hook's shell (the variable lookup exits non-zero,
the lookup prints nothing, or `GIT_DIR` is read-only so `unset` fails), under `/bin/sh`, `bash`
and `dash`, exits non-zero, leaves the remote unchanged and never starts the runner.

Prior tests stay unmodified (append-only); the shell parses under `sh`, `dash` and
`bash --posix`.

## Acceptance

- RED observed on the unchanged hook for the linked-worktree and environment cases.
- GREEN: weakened prior test blocked from main and linked worktrees; a new test allowed; stack,
  base and gate selection unchanged; no `GIT_DIR`, `GIT_WORK_TREE` or `GIT_CONFIG_PARAMETERS`
  reaches the gates.
- Repo gates green via `uv run .claude/scripts/run_gates.py repo --base origin/main`, including
  the append-only check on this change.

## Malformed variable-list correction

### Intent

Reject a successful Git lookup that yields no usable variable names or any malformed token before
the runner starts. Keep the same four paths, the subshell isolation, stack selection and all prior
fail-closed behavior.

### Planned changes and tests

- In `.githooks/pre-push`, disable pathname expansion, split the successful output into at least one
  operand, validate every operand as `[A-Za-z_][A-Za-z0-9_]*`, then unset each quoted name with checked
  status. Validate the whole list before clearing any name.
- Append whitespace-only, assignment-like, option-like and glob-like successful-output cases to the
  existing real-push fault matrix for `/bin/sh`, Bash and Dash. The runner must not start and the
  disposable remote must stay unchanged; ordinary Git output remains the positive control.
- Preserve prior tests; run the combined pre-push suite, shell syntax checks, mutations and
  repository gates on base `2daf01ced`. The change stays within the same four paths.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** the four planned paths plus the required OME-2088 task mirror
  (`docs/tasks/2026-11-30-OME-2088-linked-worktree-append-only.md`). `.githooks/pre-push` (in
  `run_stack` the runner runs in a subshell that captures `git rev-parse --local-env-vars` with
  a checked status, refuses an empty list, unsets it with a checked status, and only then starts
  the runner); `.claude/scripts/tests/test_pre_push.py` (one inserted import line; prior tests
  unchanged); `.claude/scripts/tests/test_pre_push_worktrees.py` (new, seven real-push cases);
  this ledger.
- **Commits:** `665cb27fe` (`fix(repo): preserve append-only checks in linked worktrees`) on
  `origin/main` at `2daf01ced`, opened as PR #2167. A follow-up commit on the same PR adds the
  task mirror and this final Outcome; it changes no hook or test bytes.
- **Gates:**
  - RED on the unchanged hook: a linked-worktree push of a weakened prior test was accepted
    (`✓ append-only test check`, `[new branch]`); `GIT_DIR` reached the gate from a linked
    worktree, `GIT_DIR` + `GIT_WORK_TREE` from `--git-dir/--work-tree`, and
    `GIT_CONFIG_PARAMETERS` from `git -c ... push`. Main-worktree, new-test and docs-only cases
    passed before and after.
  - RED for the revision, on the first version of this fix: with the lookup failing or empty,
    the weakening was pushed under `/bin/sh`, `bash` and `dash`; with `unset` failing it was
    pushed under `/bin/sh` and `bash` (`dash` exits by itself); with the lookup printing and
    then failing, the runner started. 11 of 15 shell/fault cases failed; the three no-fault
    controls reached the runner and were blocked.
  - GREEN: `test_pre_push_worktrees.py` 6 passed; `test_pre_push.py` 22 passed (16 prior + 6).
  - Mutations, each red: the first version of this fix, an unchecked lookup status, an
    allowed empty list, an unchecked `unset`, unsetting only `GIT_DIR`, pinning `GIT_DIR` +
    `GIT_WORK_TREE`, and ignoring the runner's exit status.
  - Real-push controls, same result before and after the revision: a weakening pushed from a
    linked-worktree subdirectory is blocked and an added test passes; a two-stack push gates
    both stacks and blocks on the weakened one; an added test passes from the main worktree.
    With a failed lookup, a two-stack push refuses both stacks and starts no runner.
  - `uv run .claude/scripts/run_gates.py repo --base origin/main`: all gates green, including
    the append-only test check on this change.
  - ruff 0.14.0 check and format, pyright 0 errors; the hook parses under `sh -n`, `dash -n`,
    `bash -n` and `bash --posix -n`; `git diff --check` clean.
- **Deviations:** none in the change itself. Publication adds the required task mirror, which
  the planned changes did not list. Known limit: a work tree with no `.git` of its own (the
  repository reached only through `--git-dir`) fails closed: the runner cannot find the
  repository and the push is blocked, before and after the revision. No checkout of this repo
  is laid out that way.
- **Malformed-list correction:** successful lookup output is split with pathname expansion
  disabled, must yield at least one token, and is fully validated as POSIX variable names before
  each quoted name is unset with checked status. Whitespace, assignment, option, glob and
  valid-then-malformed lists all refuse before the runner in `/bin/sh`, Bash and Dash.
- **Malformed-list RED:** the hook before this correction pushed the weakening for whitespace-only
  output in all three shells; assignment-like output remained shell-dependent. The malformed-output
  fixture also carries a real `GIT_*` pathname and a read-only valid name before a malformed token.
- **Malformed-list GREEN:** worktree real-push module 7/7; combined pre-push suite 23/23; normal
  linked-subdir, main, multi-stack, failed-lookup and no-`.git` controls retained their expected
  outcomes. Three concrete mutants (allow zero operands, remove full-list validation, re-enable
  glob expansion) went red and were restored.
- **Malformed-list gates:** `sh`, Bash, Bash POSIX and Dash syntax clean; isolated Ruff
  E4/E7/E9/F and format clean; Pyright zero diagnostics; repository gate, all eight checks, green
  on base `2daf01ced`.
