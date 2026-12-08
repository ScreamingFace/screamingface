---
id: OME-2133
linear_url: https://linear.app/openmined/issue/OME-2133
status: in_review
type: bug
priority: high
labels: [bug, screamingface-engine, agentic]
parent:
created: 2026-12-07
closed:
---

The runner autoscaler counted about half the running runs (GitHub #2287): the broker's count read 14 while 27 runs executed, so new runs waited up to 32 min. Fix: each runner reports its busy slots on a NATS subject, and `GET /runner-demand` counts the runs that the live runners report, never below the broker's count less the runs on draining runners. The cause of the broker's low count is not confirmed and stays with `OME-2058`.

Ledger: ../work/2026-12-07-runner-demand-live-slots.md
