---
id: OME-2141
linear_url: https://linear.app/openmined/issue/OME-2141/decide-how-an-open-frozen-copy-survives-a-detached-candidate-that
status: Done
type: decision
priority: medium
labels: [aigateway, design-session, agentic]
parent: OME-1837
related: [OME-2085, OME-1947, OME-2130]
created: 2026-12-07
closed: 2026-12-14
---

# Decide how an open frozen copy survives a detached Candidate that writes no entry for 24 h

## Problem

The gateway's frozen copy sweep marks an open (unsealed) copy `abandoned` when it gets no new entry for 24 h (`AIGW_FROZEN_COPY_OPEN_IDLE_SECONDS`, default 86 400 s; production uses the default). The setting's comment says: keep it above the Engine run deadline (16 h). Nothing checks this.

After `OME-2085` (ScreamingFace/screamingface#2283), a Candidate of a detached Run runs until the Run's deadline: 48 h by default, up to 7 days. The runner opens the copy when the Candidate starts and seals it when the Candidate ends. So a Candidate can now be open longer than the idle limit. It loses its copy when it writes no new entry for 24 h, for example during a long tool step or a long wait between model calls.

## What happens then

* The model calls are still served. Only the write to the copy is refused (`X-AIGW-Capture: refused`).
* The seal at the end gets 410. The Engine logs it, and counts the Candidate as a capture shortfall (a partial run). It does not fail the Candidate.
* The Candidate has no sealed copy. It cannot be replayed, and a Score that needs a sealed copy is refused.

The rule counts time since the last entry, not the copy's age. So a detached Candidate that writes steadily is safe. Only one with a 24 h gap is hit.

## To decide

1. Raise the idle limit above the longest Candidate (7 days + margin). Cost: abandoned copies stay in the database longer (`OME-1947`).
2. The runner touches its open copy on a timer (heartbeat), so the idle limit counts only dead runs.
3. The gateway uses a longer idle limit for a copy that a detached Candidate opened (needs a flag at open).
4. Accept and document it, as `OME-2085` did for the run-file lifetime (`OME-2130`).

Related: `OME-2085` (detached Candidate deadline), `OME-1947` (frozen copy retention), `OME-2130` (run-file lifetime).

Code: `apps/aigateway/src/aigateway/core/frozen_copy/sweep.py` (`IdleRule`), `apps/aigateway/src/aigateway/config.py` (`frozen_copy_open_idle_seconds`), `apps/screamingface-engine/src/screamingface_engine/runner/executor.py` (open and seal).
