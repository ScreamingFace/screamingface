---
id: OME-1442
linear_url: https://linear.app/openmined/issue/OME-1442
status: In Progress
type: task
priority: medium
labels: [scoreboard, agentic, autonomous]
created: 2026-09-30
closed:
---

# Store a complete cost from an SDK too old to report cache savings as partial

The owner-approved version floor is `screamingface` SDK `0.1.2`, using PEP 440 ordering.
Older, empty or invalid SDK versions claiming a complete cost are stored as partial; preserve
all three submitted amounts in private claim columns. Other clients and existing rows are unchanged.
Provide an operator restore command for verified, explicitly named claims. Keep claims out of
ScoreSchema and purge-authorizing private exports.

Replay decision (2026-12-24): a same-owner complete resubmission from an unaffected client fills
the unpublished cost and clears the claim. Published amounts remain immutable by replay. Regrades
inherit the source cost and its claim together.

- 2026-09-30: filed at the PR-open of OME-1441 (#1187).
- 2026-10-07: owner detached this standalone task from OME-1251; no parent remains in Linear.
- 2026-12-24: implementation in progress, assigned to Filip. Replaced the stale hit-count proposal
  in this mirror with Linear's agreed version floor.

Spec: docs/spec/2026-12-24-OME-1442-old-sdk-cost-floor.md

Plan: docs/plan/2026-12-24-OME-1442-old-sdk-cost-floor.md

Ledger: docs/work/2026-12-24-OME-1442-old-sdk-cost-floor.md
