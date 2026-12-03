---
id: OME-2058
linear_url: https://linear.app/openmined/issue/OME-2058
status: in_progress
type: bug
priority: high
labels: [bug, screamingface-engine, agentic]
parent:
created: 2026-11-29
closed:
---

Accepted runs that the queue never starts (GitHub #2107). First fix: the App's max-deliveries handler now reads the queue message the advisory names, so a run the queue gave up on is failed by name instead of staying `scheduled`. The wider lost-run check is a separate draft spec.

Ledger: ../work/2026-12-03-advisory-real-payload.md
