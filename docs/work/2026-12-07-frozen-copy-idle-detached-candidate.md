---
ticket: OME-2141
stack: aigateway
status: in_progress
started: 2026-12-07
finished:
---

# frozen-copy-idle-detached-candidate — the idle limit of an open frozen copy is 8 days

## Intent

A Candidate of a detached Run can run up to 7 days (OME-2085). The gateway marks an open frozen
copy `abandoned` after 24 h with no new entry, so such a Candidate can lose its capture. The
owner chose to raise the default idle time to 8 days (691 200 s).
Spec: `docs/spec/2026-12-07-frozen-copy-idle-detached-candidate.md`. Plan:
`docs/plan/2026-12-07-frozen-copy-idle-detached-candidate.md`.

## Planned changes

- `apps/aigateway/src/aigateway/config.py`, `apps/aigateway/charts/aigateway/values.yaml`
- `apps/aigateway/DEPLOYMENT.md`, `docs/spec/2026-11-16-frozen-copy-retention/{00-overview.md,prd/copy-sweep.md}`
- New test `apps/aigateway/tests/unit/test_frozen_copy_idle_detached_candidate.py`
- Three owner-approved assertion changes, recorded in `.claude/test-change-approvals/OME-2141.json`

## Test plan

- New: settings default 691 200; default > 7 days + 300 s; chart value equals the settings default.
- Old: the default assertions in `test_frozen_copy_sweep_settings.py` and
  `test_chart_render_frozen_copy_sweep.py` (two tests) expect 691200.

## Acceptance

- `uv run .claude/scripts/run_gates.py aigateway --base origin/main` is green.
- The chart renders `AIGW_FROZEN_COPY_OPEN_IDLE_SECONDS: "691200"` by default.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:**
- **Commits:**
- **Gates:**
- **Deviations:**
