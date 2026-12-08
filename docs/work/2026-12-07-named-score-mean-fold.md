---
ticket: OME-1875
stack: screamingface-engine
status: done
started: 2026-12-07
finished: 2026-12-07
---

# named-score-mean-fold — a row may fold its Attempts by inspect's `mean`, Named Scores included

## Intent

GDP.pdf asks each Case 5 times (OME-1875: "ask each Case 5 times and score the mean"). Its
Score carries two Named Scores, `all_pass` (0 or 1, the headline) and `mean_criteria` (the share
of criteria passed). The only mean fold today is inspect's `pass_at(1)`, and it refuses Named
Scores (`attempt_fold._first_partial_check` raises). Surge's task declares no epochs, so
`inspect eval --epochs 5` on it reduces with inspect's default `mean`, key by key: over replies
with `all_pass` 0, 1, 0, 1, 0 and `mean_criteria` 0.9, 1.0, 0.8, 1.0, 0.9 that is 0.4 and 0.92.
`pass_at(1)` would make `mean_criteria` 0.4 too, a copy of the headline (owner chose `mean`,
7 Dec).

So a row may now name `epoch_reducer="mean"`: the fold averages each Attempt's own score over
the tries, and each Named Score key by key, as inspect's `mean_score` does.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/benchmarks/shared_grading/attempt_fold.py`:
  a third fold, `mean` (the older `mean` fold, inspect's `pass_at(1)`, is renamed `pass_at_1`,
  owner 8 Dec); Named Scores averaged per key; the headline column equals the score.
- `apps/screamingface-engine/src/screamingface_engine_inspect/scorer_metrics.py`: `mean` joins
  the reducers a row may name, built from inspect's own `mean_score`.
- `apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py`: the row check
  admits `mean` as it admits `pass_at_1`; the row's fold maps from it.
- `docs/spec/2026-11-09-attempts-mean-fold.md`: one decision row for the new fold.
- Unchanged on purpose: the importer still refuses a Task that declares `mean` itself.

## Test plan

- `tests/unit/test_attempt_fold_mean_score.py`: the GDP.pdf worked example; an empty answer counts 0 in
  every column; a None value is skipped per key; `pass_at_1` and any-of-N still refuse Named
  Scores; a partial headline averages instead of counting full marks.
- `tests/unit/inspect/test_attempts_mean_score_fold.py`: `mean` needs attempts above 1; it
  maps to the new fold; inspect's own `mean_score` over the same Scores gives the same numbers.
- Each new test seen failing on the base branch.

## Acceptance

- A row naming `mean` with 5 Attempts publishes inspect's `mean` reduction, per Named Score.
- No existing row's Case score or Case Digest moves.

## Outcome

- Files as planned, plus `docs/tasks/2026-12-02-OME-1875-gdp-pdf-benchmark.md` (one line) and
  decision D18 in the spec. Commit `e55f907d5` (code, tests, ledger) and a docs commit.
- Tests: 13 new (8 in `tests/unit/test_attempt_fold_mean_score.py`, 5 in
  `tests/unit/inspect/test_attempts_mean_score_fold.py`). On PR 4's tip, with the new name
  replaced by its string, 11 fail; the 2 that pass pin unchanged behaviour (the other folds still
  refuse Named Scores; a grade without them carries no `scores` key). 404 passed across the 11
  files that read the fold or the row's reducer, the revision and fingerprint pins included.
- ruff check and format clean; pyright clean on the touched source (it cannot resolve `pytest`
  or `url4` in this environment, as for every existing test file).
- Hand mutants on the new lines: 12, 11 killed. The survivor computes the headline column from
  its own values instead of the Case score; equivalent in every reachable state, because the
  marking room already makes each Attempt's headline column equal its score and a null headline
  fails the Attempt before the fold.
- No pre-existing test edited. No row names `mean` yet, so no published number moves.

## Deviations

- Two reducer tables instead of one: `mean` joins a new `row_reducers`, not the importer's
  `attempts_reducers`, so the importer's admission and its pinned table stay as they were.
- `mean` beside a whole-run metric stays refused: the tally's agreement check is proven for
  `pass_at_1` only, and no row needs it.
