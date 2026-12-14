---
id: OME-2130
linear_url: https://linear.app/openmined/issue/OME-2130/decide-the-run-file-lifetime-for-a-detached-candidate-that-runs-longer
status: Done
type: decision
priority: medium
labels: [aigateway, design-session, agentic]
parent: OME-1837
related: OME-2085
created: 2026-12-05
closed: 2026-12-14
---

# Decide the run-file lifetime for a detached Candidate that runs longer than 16 h 20 min

**Decision (owner, 2026-12-14): the lifetime stays 58 800 s (16 h 20 min). The texts that call it a
limit are corrected. One issue covers the gateway and the Client SDK text.** Spec:
`docs/spec/2026-12-14-run-file-lifetime-detached-candidate.md`. Ledger:
`docs/work/2026-12-14-run-file-lifetime-texts.md`.

The first text of this issue said that a Candidate longer than 16 h 20 min cannot read or write
run files after that time, and that `capability_lifetime_s` in the Engine is a part of the file
lifetime. Both statements were wrong:

- At the expiry the gateway answers the next call with 503 `blob_unknown` before any spend. The
  Engine uploads the file again and repeats the call, and the upload starts a new lifetime. A
  7-day Candidate meets 10 expiries and does not fail because of them.
- The Engine's capability token is not sent on a file call. Only `blob_scope_ttl_seconds` in the
  gateway sets the file lifetime, and no spend limit is bound to it.

Work in this issue:

- The gateway comment of `blob_scope_ttl_seconds`: the sum is 16 h + 20 min, not 16 h + 1 h, and
  the Engine does not end every run after 16 h.
- Two gateway tests that pin the new lifetime after an expiry.
- The Client SDK README and CHANGELOG text ("Known limit").
- Correction notes in the `OME-2085` spec (A7, C13) and in the blob reference spec.

Not built: a lifetime of 8 days, a lifetime that the Engine sends for each run, and renewal of the
scope while the run is live.
