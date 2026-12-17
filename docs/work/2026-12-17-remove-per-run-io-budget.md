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

State on 2026-12-17: units U1 to U5 and the test changes of U7 are built and committed. U6 (the
check on kind, with A4 as the merge condition) and the PR-open steps are open.

- **Actual files:** as planned (spec section 5, plan U1 to U5 and U7): 12 source files, 3 chart
  files, 40 test files, 5 texts. Also removed, not named in the plan: `RunSupervisor._spawning`
  and the `promoted` flag in `_run_child`, which existed only for the budget.
- **Commits:**
  - c61588bda — docs: spec, plan and ledger for the per-run I/O budget removal
  - e38fa81c1 — feat(engine): the App writes no I/O budget into the queue message
  - fab48d2bc — feat(engine): the worker gives a child no I/O budget
  - 33119dacf — feat(engine): the run spec has no I/O budget
  - 2f7f74332 — feat(engine): a deployed run uses the url4 default concurrency
  - 232ec3639 — chore(engine): remove runnerIoConcurrency from the chart and the texts
- **Gates:** on Python 3.13: ruff check and ruff format clean; pyright 0 errors; layering OK;
  pytest 15279 passed, 770 skipped, coverage 96.76%; the inspect lane 4281 passed;
  `verify_chart_wiring.py` 165/165; `helm lint` clean. The append-only step was skipped: the
  approval record is written at PR-open. With the local default Python 3.14, two tests that this
  unit does not touch fail on the base too
  (`test_nothing_holds_the_record_or_the_parsed_request_after_the_schedule`,
  `test_a_malformed_value_is_refused_by_name[nested too deep]`); CI runs 3.12 and 3.13.
- **Deviations:**
  - The commits of U2 and U3 are green only together: the launcher protocol changes in U2 and
    the pool that implements it changes in U3.
  - The warm path removes the retired key in the child, when it reads the RUN_SPEC, not in the
    worker. The spec (D3) now says so.
  - The design review (Opus, spec as rubric) found no blocker. Its three stale-text findings
    (`runner/main.py`, `local.py`, README operator notes) are fixed. Not done:
    `docs/plans/uniform-executor/implementation-notes.md:102,129` still names the budget; the
    plan does not list this file.
