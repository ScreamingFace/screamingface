---
id: OME-2086
linear_url: https://linear.app/openmined/issue/OME-2086/build-the-engine-router-run-definition-set-and-lease
status: In Progress
type: task
priority: urgent
labels: [screamingface-engine, agentic, autonomous, task]
parent: OME-1306
created: 2026-11-30
closed:
---

# Build the Engine Router run definition set and lease

One atomic Engine candidate freezes exact static Router declarations before run effects, validates
replay provenance against the live lease, writes classification capture outcomes, and seals the exact
manifest. The declaration lease is revoked before awaited Case-file cleanup, so late children cannot
start new Router or upload effects after the run ends.

This repository record is local qualification only. Engine delivery still requires the accepted
Gateway deployment receipt and combined independent review; capability rollout and production remain
on hold.

Ledger: `docs/work/2026-11-30-engine-router-definition-set.md`.
Branch: `OME-2086-e6b-atomic-engine`.
