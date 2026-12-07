---
id: OME-2130
linear_url: https://linear.app/openmined/issue/OME-2130/decide-the-run-file-lifetime-for-a-detached-candidate-that-runs-longer
status: Backlog
type: decision
priority: medium
labels: [aigateway, design-session, agentic]
parent: OME-1837
related: OME-2085
created: 2026-12-05
closed:
---

# Decide the run-file lifetime for a detached Candidate that runs longer than 16 h 20 min

After `OME-2085`, a Candidate of a detached Run can run up to 7 days. The files of a run keep a
lifetime of 58 800 s (16 h 20 min): `capability_lifetime_s` in the Engine and
`blob_scope_ttl_seconds` in the gateway. A Candidate that runs longer cannot read or write run
files after that time (spec `docs/spec/2026-11-30-detached-candidate-deadline.md`, C13).
`OME-2085` documents this as a known limit and does not change it.

Decision needed: keep 16 h 20 min; or give the file scope of a detached Candidate the Run's
deadline plus a margin (the Engine and the gateway change together); or renew the scope while the
run is live. The spend bound until the spend cap (`OME-695`) is part of the decision.

Also in scope: the gateway comment explains 58 800 s as "16 h + 1 h" (the value is 16 h + 20 min)
and says that the Engine ends every run 16 h after it starts.
