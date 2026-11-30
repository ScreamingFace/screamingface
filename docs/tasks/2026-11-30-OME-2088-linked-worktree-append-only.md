---
id: OME-2088
linear_url: https://linear.app/openmined/issue/OME-2088/make-the-append-only-pre-push-gate-work-in-linked-worktrees
status: Done
type: task
priority: urgent
labels: [bug, repo-dev-processes, agentic, autonomous, task]
parent: OME-1318
created: 2026-11-30
closed: 2026-11-30
---

# Make the append-only pre-push gate work in linked worktrees

A push from a linked worktree passed the append-only test check no matter what it changed. Git
exports `GIT_DIR` into the pre-push hook, the gate runner inherited it, and its `git diff` read
every tracked file as deleted, so no test path matched. The hook now starts the runner without
Git's repository-local variables, so the check sees the real diff from the main checkout and from
linked worktrees alike.

A failed, empty or malformed variable list, or a failed `unset`, refuses the push before the
runner starts. Base and stack selection keep Git's environment. The change does not add gate
receipts, skip flags, CI workflows, dependencies or lockfile changes, and does not change the
gate runner.

Ledger: `docs/work/2026-11-30-linked-worktree-append-only.md`.
Branch: `OME-2088-linked-worktree-append-only`.
