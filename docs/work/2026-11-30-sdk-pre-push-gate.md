---
ticket: OME-2082
stack: repo
status: done
started: 2026-11-30
finished: 2026-11-30
---

# sdk-pre-push-gate - gate SDK pushes locally

## Intent

Run the ScreamingFace SDK quality stack before any branch containing committed
`packages/screamingface` changes is pushed. Preserve the hook's remote-main, branch-point and
unrelated-stack selection behavior, and make a fresh SDK environment install the notebook extra
before type checking rather than failing on optional UI imports.

## Planned changes

- `.githooks/pre-push`: add the one reviewed SDK `run_stack` line.
- `.claude/sdlc.local.md`: require the notebook extra for the SDK pyright gate.
- `.claude/scripts/tests/test_pre_push.py`: append the reviewed helper and eight behavior tests;
  preserve every prior test and helper.
- `docs/work/2026-11-30-sdk-pre-push-gate.md`: record the TDD cycle and evidence.

## Test plan

- RED: add the SDK positives, unrelated/lookalike/combined/uncommitted boundaries, failing-gate
  propagation and card-parity guard; confirm exactly five intended failures on the unfixed hook.
- GREEN: add only the one SDK hook line and confirm all sixteen hook tests pass.
- Run the repo gate against the branch point, including append-only verification.
- From a fresh SDK environment, run the real hook for a committed SDK-shaped change and require
  append-only plus all nine SDK gates, including notebook-aware pyright, to pass.
- Run shell syntax, file budgets, exact-scope and candidate-seal checks.

## Acceptance

- SDK and PR #2151-shaped commits gate `screamingface` exactly once against the branch point.
- URL4-only, docs-only, lookalike, staged and untracked SDK paths do not spuriously select the SDK.
- SDK plus Engine gates both, and a failing SDK gate refuses the push.
- Existing tests are byte-preserved; new tests are append-only and all files remain within budget.
- No analytics, report-intake, CI workflow, gate-receipt, template, staging or publication change.

## Outcome (fill at the end - required before COMMIT)

- **Actual files:** the four planned paths plus the required OME-2082 task mirror. The hook adds one SDK stack line; the card adds
  the notebook extra to pyright; the prior eight hook tests remain unchanged and eight sibling
  tests plus their support data/helper were added.
- **Commit:** this reviewed change is published as one focused commit.
- **Gates:** RED `11 passed, 5 failed` for the five intended missing-SDK assertions; GREEN `16
  passed, 0 failed`; repo gate `ALL GATES GREEN` including append-only; Ruff 0.14.0 check/format
  green; Pyright 1.1.409 `0 errors`; shell syntax green. A disposable clone with no SDK `.venv`
  selected `screamingface` once against `5c46338c6` and passed append-only plus all nine real SDK
  gates, including `uv run --extra notebook pyright`.
- **Deviations:** no product-scope deviation. Publication adds the required task mirror. Analytics,
  report-intake, CI workflows, receipts and the local template remain untouched.
