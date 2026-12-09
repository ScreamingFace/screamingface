---
id: OME-2085
linear_url: https://linear.app/openmined/issue/OME-2085/give-a-detached-runs-candidates-the-runs-deadline-instead-of-the-fixed
status: Done
type: task
priority: high
labels: [screamingface-engine, design-session, agentic]
parent: OME-1837
created: 2026-11-30
closed: 2026-12-07
---

# Give a detached Run's Candidates the Run's deadline instead of the fixed 16 h job deadline

A detached Run accepts a deadline of up to 7 days, but the driver starts each of its Candidates
with the fixed 16 h job deadline (`runs/driver.py:416`). A Candidate that needs more than 16 h ends
`timed_out`, and nothing tells its owner why the Run's deadline did not apply.

Wanted: a Candidate of a detached Run ends at the Run's deadline. Attached Runs, the sync route and
chat keep 16 h.

The E5 P2 spec kept 16 h per Candidate on purpose, as the bound on spend until the spend cap
(`OME-695`). This issue reopens that decision, so it is a `design-session`. The owner answered the
spec's §9 on 2026-11-30: accept the spend for now; a Candidate that loses its worker after 16 h
ends `failed` with the new code `worker_lost`; a deploy keeps an old runner pod for up to a week
while a run is on it; no new settings.

Spec: `docs/spec/2026-11-30-detached-candidate-deadline.md` (approved by the owner on 2026-12-03).
Plan: `docs/plan/2026-12-03-detached-candidate-deadline.md`.
Ledger: `docs/work/2026-11-30-detached-candidate-deadline.md`.
Branch: `OME-2085-detached-candidate-deadline`.
