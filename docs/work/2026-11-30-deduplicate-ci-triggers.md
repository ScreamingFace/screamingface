---
ticket: OME-2081
stack: repo
status: done
started: 2026-11-30
finished: 2026-11-30
---

# deduplicate-ci-triggers - run test lanes once per pull request head

## Intent

Stop the eleven shared push/pull-request test lanes from running twice for one same-repository pull
request head. Keep main push coverage, fork pull requests, dispatch, schedule, permissions, jobs and
path order unchanged; add per-PR cancellation only where no concurrency group exists today.

## Planned changes

- Eleven `.github/workflows/*.yml` files: restrict `push` to `main` only.
- Six of those workflows: add the reviewed workflow-namespaced PR-number/run-ID concurrency group.
- `.claude/scripts/tests/test_workflow_triggers.py`: add the reviewed fail-closed full-filename guard.
- `.claude/sdlc.local.md`: run the guard in the local repo stack.
- `docs/work/2026-11-30-deduplicate-ci-triggers.md`: record TDD and verification evidence.

## Test plan

- RED: preserve the prior exact current-main proof: the reviewed guard produced 28 failures on the
  original workflows, covering the eleven missing main filters and six missing groups.
- GREEN on the exact workflow delta: run the corrected guard on Python 3.12 and 3.13.
- Require all 24 reviewed workflow mutations to fail and the duplicate-extension controls to pass.
- Run YAML parsing, existing fork guard, Engine workflow tests and the full repo gate.
- Reproduce offline all-eleven completeness and non-vacuous cancellation controls without claiming
  hosted rollout evidence.
- Verify exact file budgets, five preserved groups, current-main scope and an immutable candidate seal.

## Acceptance

- Exactly eleven `branches: [main]` additions, six new PR-number/run-ID groups and five unchanged
  per-ref groups; no workflow line removed.
- Guard inventories both `.yml` and `.yaml`, rejects duplicate stems by full filename and fails closed
  on unsupported event shapes.
- Fork/main/dispatch/schedule event sets, permissions, jobs and ordered path filters remain unchanged.
- Original controls fail for the intended reasons; candidate controls and all project gates pass.
- Candidate remains unstaged/uncommitted with no unrelated workflow, hook, dependency or publication
  change.

## Outcome (fill at the end - required before COMMIT)

- **Actual files:** the eleven reviewed workflows, one new trigger guard, the one-line repo-card
  gate, this ledger and the required OME-2081 task mirror. Each workflow adds only its main filter and, for the reviewed six, its
  namespaced per-PR concurrency block.
- **Commit:** this reviewed change is published as one focused commit.
- **Gates:** RED `10 tests / 28 failures` on original workflows; GREEN `10/10` on Python 3.12
  and 3.13; mutation battery `24/24` rejected on both; rollout controls `5/5` on both; all 33
  workflows parse as YAML; fork guard `1/1`; Engine workflow tests `99/99`; Ruff 0.14.0 lint
  and format green; Pyright 1.1.409 `0 errors`; repo gate `ALL GATES GREEN`, including
  append-only and the new trigger guard.
- **Deviations:** current main advanced during implementation, so the exact candidate and every
  gate were replayed from fresh base `d50a1e0cf`. The reviewed 257-line guard also required
  mechanical Ruff wrapping; its formatted 288-line bytes passed all dual tests and mutations.
  Publication adds only the required task mirror. No hosted rollout was executed or claimed.
