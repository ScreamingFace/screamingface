---
ticket: unfiled   # slug-named ledger; set to OME-N when the issue is filed at PR-open
stack: screamingface-engine
status: in_progress   # planned | in_progress | done | blocked
started: 2026-12-17
finished:
---

# remove-per-run-io-budget — a deployed run is no longer limited to 1–4 open model calls

## Intent

On a deployed Engine, the worker gives each run a budget of open model calls: 4 divided by the
number of runs on the pod, thus 1 to 4. The value 4 was the gateway limit per provider in August
2026. The gateway limit for OpenRouter is now 50, and the owner decided on 2026-12-17 to remove
the Engine budget and to scale the gateway in a later task. After this unit, a deployed run uses
the url4 default of 32 open calls. Spec: `docs/spec/2026-12-17-remove-per-run-io-budget.md` (draft).

## Planned changes

- See section 5 of the spec and the plan `docs/plan/2026-12-17-remove-per-run-io-budget.md` (draft, units U1 to U7).

## Test plan

- See section 6 of the spec.

## Acceptance

- See section 7 of the spec.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:**
- **Commits:**
- **Gates:**
- **Deviations:**
