---
id: OME-2223
linear_url: https://linear.app/openmined/issue/OME-2223/pause-the-frozen-copy-sweep-with-a-switch-that-is-off-by-default
status: In Progress
type: feature
priority: high
labels: [aigateway, agentic, autonomous]
parent: OME-2222
created: 2026-12-21
closed:
---

# Pause the frozen copy sweep with a switch that is off by default

Add `AIGW_FROZEN_COPY_SWEEP_ENABLED` (default false) to the AI Gateway. The gateway arms the
frozen copy sweep only when it is true; otherwise it writes one WARNING line. The operator command
still works. No chart change: turn the sweep on again through the chart `extraEnv`. This pauses
owner decision Q22 ("no switch") for a time, because the infra owner is away.

Parent: OME-2222 "Frozen copy retention operations [EPIC]" (Triage, no epic-classification label
by the owner's choice; Irina and Kevin tagged for scope review).

- Spec: `docs/spec/2026-12-21-frozen-copy-sweep-pause.md`
- Plan: `docs/plan/2026-12-21-frozen-copy-sweep-pause.md`
- Ledger: `docs/work/2026-12-21-frozen-copy-sweep-pause.md`
