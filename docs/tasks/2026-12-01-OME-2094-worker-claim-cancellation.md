---
id: OME-2094
linear_url: https://linear.app/openmined/issue/OME-2094/worker-claim-loop-cancellation-can-stall-taskgroup-exit
status: In Progress
type: bug
priority: high
labels: [bug, screamingface-engine, agentic, autonomous]
created: 2026-12-01
closed:
---

# Worker claim-loop cancellation can stall TaskGroup exit

A cancel that reaches the worker's claim loop while it cleans up its slot-wait drain waiter is
swallowed. The loop keeps pulling, so the surrounding `TaskGroup` never exits. The fix joins the
waiter without losing the caller's cancellation and still surfaces an unexpected waiter error.

Ledger: `docs/work/2026-12-01-worker-claim-cancellation.md`.
Branch: `OME-2094-worker-claim-cancellation`.
Linear branch suggestion: `dmitrystebukov/ome-2094-worker-claim-loop-cancellation-can`.
