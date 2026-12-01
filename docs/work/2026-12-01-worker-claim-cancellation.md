---
ticket: OME-2094
stack: screamingface-engine
status: in_progress
started: 2026-12-01
finished:
---

# worker-claim-cancellation — keep a worker cancel that lands in the slot-wait cleanup

## Intent

`Worker._await_free_slot` races the in-flight supervisors against the drain signal, then cancels
its temporary drain waiter and awaits it under `suppress(CancelledError)`. That suppression cannot
tell the waiter's own cancellation from a cancellation of the claim loop itself. When a cancel
arrives in that window, the claim loop swallows it, reaps the slot, wakes the pool and pulls again.
The surrounding `TaskGroup` then never exits: on a sibling failure it cancels the claim loop only
once, so the worker keeps pulling until it is killed. The fix joins the drain waiter without
swallowing the caller's cancellation and still re-raises an unexpected error from the waiter.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/worker/loop.py`: replace the three cleanup
  lines in `_await_free_slot` with a cancel, a `gather(..., return_exceptions=True)` join and a
  `result()` check of a non-cancelled waiter. Nothing else in the loop changes; `_serve_subject` is
  out of scope.
- `apps/screamingface-engine/tests/unit/test_worker_slot_cancellation.py` (new, at most 120 lines).
- `docs/tasks/2026-12-01-OME-2094-worker-claim-cancellation.md` (mirror) and this ledger.

## Test plan

Written first, run against the unchanged loop:

- A cancel scheduled right after the slot race returns lands in the waiter cleanup. The slot wait
  must end cancelled, with the drain waiter done, the finished supervisor still counted and no
  pool wake.
- A sibling failure in a `TaskGroup` with a full single-slot claim loop, scheduled into the same
  window, must end the group within a bounded wait with the sibling's error and no further pull.
- Controls that hold before and after: a supervisor win reaps the slot and wakes the pool once; a
  drain win leaves the running supervisor alone; a cancel while waiting propagates; an unexpected
  error from the drain waiter propagates unchanged.

Mutants to check: async suppression restored, the `result()` check dropped, the waiter not
cancelled.

## Acceptance

- The two forced-schedule tests fail or stall within their bound on the unchanged loop and pass
  with the fix, on Python 3.12 and 3.13.
- The controls pass on both versions, before and after.
- `run_gates.py screamingface-engine` is green on Python 3.12 and 3.13; `run_gates.py repo` is
  green.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** the four planned files, nothing else.
  - `apps/screamingface-engine/src/screamingface_engine/worker/loop.py`: +5/−2, only the cleanup in
    `_await_free_slot`. `_serve_subject` is unchanged.
  - `apps/screamingface-engine/tests/unit/test_worker_slot_cancellation.py`: new, 120 lines.
  - The mirror and this ledger.
- **Commits:** none yet. The change is an uncommitted candidate on branch
  `OME-2094-worker-claim-cancellation`, based on `c3e6e3de`.
- **Gates:** run on Python 3.12.9 and 3.13.11.
  - RED on the unchanged loop, with the final test file:
    - the late-cancel case fails because the cancel is swallowed and the pool is woken;
    - the TaskGroup test hits its 1 s bound with 86-89 pulls after the abort;
    - the four controls pass.
  - GREEN with the fix: 6 of 6.
  - Six mutants, each killed on both versions:
    - suppression restored;
    - `result()` dropped;
    - the waiter not cancelled;
    - the drain arm dropped from the race;
    - `gather` without `return_exceptions`;
    - `result()` called unconditionally.
  - Worker suites (`tests/unit/test_worker_*.py`, `tests/integration/test_worker_spine.py`): 130
    passed and 3 skipped, on both versions.
  - `run_gates.py screamingface-engine` is green on both versions.
    - 3.13.11: 13,802 passed, 577 skipped.
    - 3.12.9: 13,801 passed, 578 skipped.
    - Total coverage is 96.62% on both.
  - `run_gates.py repo` is green.
- **Deviations:**
  - The four controls and the late-cancel case share one parametrized test, to stay within 120
    lines.
  - Three mutants were added beyond the planned three.
  - No other changes.
