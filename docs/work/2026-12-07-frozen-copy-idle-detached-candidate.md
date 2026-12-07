---
ticket: OME-2141
stack: aigateway
status: done
started: 2026-12-07
finished: 2026-12-07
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

- **Actual files:** as planned, plus `apps/aigateway/tests/unit/test_frozen_copy_sweep_cli.py` (helper pins
  `frozen_copy_open_idle_seconds=86_400`; owner-approved second answer) and notes in
  `docs/spec/2026-11-16-frozen-copy-retention/{erd.md,test-plan.md}`.
- **Commits:** `cf304db86` docs (spec, plan, ledger, mirror); `6288e56da` feat (default 691 200 s, chart,
  new test, three approved assertions); `8083fde6f` docs (DEPLOYMENT.md, retention spec); `e7002a014`
  fix (review fixes and the CLI test helper).
- **Gates:** `run_gates.py aigateway --base origin/main` on `e7002a014`: append-only (3 approved
  transitions), ruff, ruff format, pyright, no-enterprise all green; pytest 9111 passed, 130 skipped,
  1 failed: `tests/unit/auth/test_login.py::test_unknown_user_timing_close_to_wrong_password`, a timing
  ratio under machine load, not related; it passed 3 of 3 runs alone. Coverage 94.50 %.
- **Deviations:** (1) the first gate run named 4 old tests in `test_frozen_copy_sweep_cli.py` that depend on
  the default; the owner approved one helper line, not in the plan. (2) Design review (offline,
  ACCEPT-WITH-FIXES): fixed the old spec text, the chart comment source (OME-2085), and the test margin
  (300 s → 1 h, as the Engine's `_DEADLINE_RECORD_SLACK`); kept the overlap of the new default test with
  the old one, because the spec asks for it. (3) The tiered-build workflow stopped after wave 1 (its RED
  check ran after the fix); the gates and the review ran by hand.
