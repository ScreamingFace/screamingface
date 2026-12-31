---
id: OME-2198
linear_url: https://linear.app/openmined/issue/OME-2198
status: In Progress
type: task
priority: P4
labels: [screamingface-engine, agentic, autonomous]
created: 2026-12-17
closed:
---

# Say a Candidate's result is lost, not expired, when the run-results store lost it

Item 4 of OME-1967 (its parent). While the Engine still has the record that names a result, a
missing or damaged object is a loss, since a Run's rows go a day before its objects (spec R13).
The result route answers `404 run_result_lost` with a hint to run that Candidate again, instead
of `result_not_found`.

Ledger: docs/work/2026-12-17-run-result-lost.md
