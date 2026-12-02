---
id: OME-2082
linear_url: https://linear.app/openmined/issue/OME-2082/run-the-screamingface-sdk-stack-from-the-pre-push-hook
status: In Review
type: task
priority: high
labels: []
parent: OME-1318
created: 2026-11-30
closed:
---

# Run the ScreamingFace SDK stack from the pre-push hook

Add the missing `packages/screamingface` selector to the pre-push hook so a committed SDK change
runs the existing `screamingface` quality stack against its remote-main branch point before push.
Keep unrelated-stack selection, merge-base handling, append-only enforcement and gate failures
unchanged.

A fresh SDK environment installs the notebook extra for Pyright, matching the GitHub SDK lane.
The change does not add gate receipts, skip flags, CI workflows, dependencies or lockfile changes,
and does not broaden the hook to analytics or report-intake.

Ledger: `docs/work/2026-11-30-sdk-pre-push-gate.md`.
Branch: `OME-2082-sdk-pre-push-gate`.
