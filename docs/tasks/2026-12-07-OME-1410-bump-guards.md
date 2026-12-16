---
id: OME-1410
linear_url: https://linear.app/openmined/issue/OME-1410/an-inspect-version-bump-can-change-every-published-exam-without-any
status: done
type: task
priority: medium
labels: [screamingface-engine, agentic, design-session]
parent: OME-1299
created: 2026-09-29
closed: 2026-12-08
---

Two offline guards for an inspect-ai / inspect-evals bump: upstream's comparability version per Benchmark, and a hash of each upstream scorer package. A bump now names the Benchmarks that may have changed instead of turning every fingerprint red at once.

Ledger: ../work/2026-12-07-ome-1410-bump-guards.md

Merged [PR #2317](https://github.com/ScreamingFace/screamingface/pull/2317) as `e067cfe55` on 2026-12-08. Closed on reduced scope: the bump report and lifting the Dependabot hold moved to OME-2154.
