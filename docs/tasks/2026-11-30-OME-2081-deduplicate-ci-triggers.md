---
id: OME-2081
linear_url: https://linear.app/openmined/issue/OME-2081/avoid-duplicate-sdk-and-replay-ci-runs-for-one-pull-request-head
status: In Review
type: task
priority: medium
labels: []
parent:
created: 2026-11-30
closed:
---

# Avoid duplicate SDK and replay CI runs for one pull request head

Run each same-repository pull request test lane once per head instead of once for `push` and again
for `pull_request`. Eleven workflows restrict branch pushes to `main`; pull requests, including
forks, keep their existing coverage. Six workflows gain PR-scoped cancellation, while five existing
per-ref concurrency groups remain unchanged.

A fail-closed repository guard pins the event sets, ordered paths and concurrency policies and rejects
unregistered or duplicate workflow files. Hosted rollout evidence remains separate from the static
configuration and offline controls.

Ledger: `docs/work/2026-11-30-deduplicate-ci-triggers.md`.
Branch: `OME-2081-deduplicate-ci-triggers-v2`.
