---
ticket: OME-2223
stack: aigateway
status: in_progress   # planned | in_progress | done | blocked
started: 2026-12-21
finished:
---

# frozen-copy-sweep-pause — temporarily turn off the frozen copy sweep

## Intent

A request asks to turn off, for a time, the frozen copy sweep that marks idle `open`
(unsealed) copies `abandoned` and deletes their entries. Today the sweep has no switch (owner
decision Q22). The infra owner is not available, so the change must work with no infra config
change: a new setting `AIGW_FROZEN_COPY_SWEEP_ENABLED` with the default **false**.

## Decisions (owner, 2026-12-21)

- Code switch, off by default; the operator command keeps working; no chart change.
- The owner approved the changes to the existing tests in
  `apps/aigateway/tests/unit/test_frozen_copy_sweep_lifespan.py`.
- Spec: `docs/spec/2026-12-21-frozen-copy-sweep-pause.md`. Plan:
  `docs/plan/2026-12-21-frozen-copy-sweep-pause.md`.

## Planned changes

- `apps/aigateway/src/aigateway/config.py`, `apps/aigateway/src/aigateway/main.py`
- `apps/aigateway/tests/unit/test_frozen_copy_sweep_lifespan.py`
- `apps/aigateway/DEPLOYMENT.md`, `docs/spec/2026-11-16-frozen-copy-retention/00-overview.md`

## Test plan

- Default settings: no trigger, no sweep task, the WARNING line, no "armed" line.
- Switch off with a trigger on `app.state`: not started, not stopped.
- Switch on: all earlier lifespan tests pass unchanged in their bodies.
- The chart tests pass unchanged.

## Acceptance

- Spec §4 A1–A4.

## Open

- Who can promote the image to prod while the infra owner is away (Kargo prod press).
- What ends the pause (date, ticket or C1).
- Filed 2026-12-21: OME-2223 under parent OME-2222 (no epic-classification label, owner choice). Test-change approval record: `.claude/test-change-approvals/OME-2223.json`.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, plus `docs/spec/2026-12-21-frozen-copy-sweep-pause.md` and
  `docs/plan/2026-12-21-frozen-copy-sweep-pause.md`. Chart and its tests not changed.
- **Commits:** one commit on `OME-2223-frozen-copy-sweep-pause`, "feat(aigateway): pause the frozen copy sweep behind a switch that is off by default".
- **Gates:** 2026-12-21, Python 3.13, `run_gates.py aigateway --base 25a5df4b7`: ALL GATES GREEN
  (approved OME-2223 test transition, append-only, ruff, format, pyright, no-enterprise, pytest
  with coverage).
- **Deviations:** the code was written before the spec and plan files (same session, design
  approved in chat first).
