---
id: OME-2219
linear_url: https://linear.app/openmined/issue/OME-2219/remove-the-per-run-io-budget-of-a-deployed-engine-run
status: In Review
type: task
priority: high
labels: [screamingface-engine, agentic, autonomous]
parent: OME-2189
created: 2026-12-21
closed:
---

# Remove the per-run I/O budget of a deployed Engine run

On a deployed Engine, the worker gave each run a budget of open model calls: 4 divided by the
number of runs on the pod, thus 1 to 4. The value 4 was the gateway limit for each provider in
August 2026 (`OME-908`). The gateway limit for OpenRouter is now 50, and the owner decided on
2026-12-17 to remove the Engine budget. The fair share and the scaling of the gateway are a later
task.

After this change the App writes no `URL4_CLOUD_IO_CONCURRENCY`, the worker gives a child no I/O
budget, the run spec has no `io_concurrency` field, and a deployed run passes no `concurrency` to
url4. url4 then applies its default: at most 32 open calls for one run. The settings
`runner_io_concurrency` and `worker_io_capacity` and the chart value `runnerIoConcurrency` are
removed. The benchmark Case rule `concurrency=1` (`OME-931`), the local fair-share gate and the
memory limits for each run do not change.

The issue is a sub-issue of `OME-2189` on the owner's decision of 2026-12-17.

Spec: `docs/spec/2026-12-17-remove-per-run-io-budget.md`.
Plan: `docs/plan/2026-12-17-remove-per-run-io-budget.md`.
Ledger: `docs/work/2026-12-17-remove-per-run-io-budget.md`.
Branch: `OME-2219-remove-per-run-io-budget`.
PR: https://github.com/ScreamingFace/screamingface/pull/2448
