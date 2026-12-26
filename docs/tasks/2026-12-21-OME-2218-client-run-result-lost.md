---
id: OME-2218
linear_url: https://linear.app/openmined/issue/OME-2218
status: In Progress
type: task
priority: P4
labels: [client-sf, agentic, autonomous]
created: 2026-12-21
closed:
---

# Say a result is lost, not expired, when the Engine lost it

The Client half of item 4 of OME-1967 (its parent); the Engine half is OME-2198. A 404 Problem
from a Run's result route with code `run_result_lost` raises that code with the Engine's hint to
run the Candidate again, instead of `result_expired`. A bare 404 or 410 is still an expiry.

Ledger: docs/work/2026-12-17-run-result-lost.md
