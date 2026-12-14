---
id: OME-2129
linear_url: https://linear.app/openmined/issue/OME-2129/correct-the-client-sdk-text-about-the-deadline-of-a-detached-runs
status: Done
type: task
priority: medium
labels: [client-sf, autonomous, agentic]
parent: OME-1837
related: OME-2085 (was blocked by it until its deploy path opened, 2026-12-07)
created: 2026-12-05
closed: 2026-12-14
---

# Correct the Client SDK text about the deadline of a detached Run's Candidates

The Client SDK text says that each Candidate of a detached Run ends 16 h after it starts.
`OME-2085` changes the Engine: a Candidate of a detached Run runs until the Run's deadline (up to
7 days), and a Candidate that loses its worker after the 16 h start window ends `failed` with the
code `worker_lost`.

Wanted: the README, the CHANGELOG, the `client.py` docstrings and notebook 21 say this, and one
test row covers `worker_lost`. The SDK needs no code change, because it passes the Engine's code
through.

Blocked by `OME-2085`: the PR opens only after part 2 of `OME-2085` is deployed. Before that, the
text is not true for the hosted Engine.

Ledger: `docs/work/2026-12-03-sdk-detached-candidate-text.md`.
