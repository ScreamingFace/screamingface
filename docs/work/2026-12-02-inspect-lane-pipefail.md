---
ticket: OME-2103
stack: screamingface-engine
status: done
started: 2026-12-02
finished: 2026-12-02
---

# inspect-lane-pipefail — fail the inspect lane when its tests fail, and fix the two failures it hid

## Intent

The Engine CI's inspect lane runs `uv run --extra inspect pytest … | tee inspect.txt`. GitHub runs
a `run:` step as `bash -e {0}` without `pipefail`, so the step's exit code is `tee`'s (always 0):
pytest can fail any number of tests and the lane stays green. That hole let two EnigmaEval
failures onto main on 13 Nov. This unit turns `pipefail` on in every workflow step that pipes a
test run, fixes the EnigmaEval row so the lane is green, and adds a test that refuses a piped
test run without `pipefail`.

## Planned changes

- `.github/workflows/screamingface-engine-tests.yml`: `set -o pipefail` first in the inspect lane
  step and in the real-NATS "skipped" step (`… | tee result.txt`, same hole).
- `apps/screamingface-engine/src/screamingface_engine_inspect/answer_formats/_exact.py`: an
  answer format for the EnigmaEval scorer (the first `<answer>` box, case/spaces/punctuation
  ignored, a comma answer compared as a set), proved by quoted replies.
- `apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py`: drop the trailing
  "No mid-run check surface." from the EnigmaEval page (EnigmaEval offers no Draft Feedback;
  only IFEval does, OME-1513).
- `apps/screamingface-engine/tests/unit/test_workflow_test_pipes_pipefail.py`: new.

## Test plan

- RED on base: the new workflow test names both piped steps; the two EnigmaEval tests fail.
- GREEN on the branch: the new test, `test_answer_formats_every_row.py`,
  `test_draft_feedback_on_page.py`, `test_answer_formats.py` (the new format's quoted replies
  grade through the real EnigmaEval scorer), unchanged `test_benchmark_fingerprints.py` and
  `test_published_revisions.py`, the Engine CI path-filter guards, then the whole inspect lane
  once exactly as CI runs it.

## Acceptance

- A failing pytest fails each piped workflow step; a test pins it.
- The whole inspect lane is green with no Case, Case Digest, fingerprint or published revision
  change.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, plus `apps/screamingface-engine/CHANGELOG.md` (one Unreleased
  line) and this ledger and `docs/tasks/2026-12-02-OME-2103-inspect-lane-pipefail.md`.
- **Commits:** `b89c27177` fix(screamingface-engine): give EnigmaEval's page its answer format
  and drop the mid-run check sentence (OME-2103); `c954f3640` fix(screamingface-engine): fail
  the inspect lane when its tests fail (OME-2103); then this docs commit.
- **Gates:** relevant files only, not `run_gates.py` (owner rule): 702 passed across the new
  workflow test, `test_answer_formats_every_row.py`, `test_draft_feedback_on_page.py`,
  `test_answer_formats.py`, `test_benchmark_fingerprints.py`, `test_published_revisions.py` and
  the five Engine CI guards (`test_engine_ci_path_filters.py`, `test_engine_ci_path_scan.py`,
  `test_engine_ci_import_scan.py`, `test_engine_ci_heavy_jobs.py`,
  `test_inspect_suite_location.py`). The new workflow test is red on upstream/main (both steps
  named), green here (15 passed); the 2 EnigmaEval tests red on upstream/main, green here. ruff,
  ruff format and pyright clean on the 3 touched Python files. The whole inspect lane once, as
  CI runs it: 1 failed, 3,900 passed (macOS, Python 3.12).
- **Deviations:** the ticket says the row lacks an `answer_rule`; the failing test asks for an
  answer format (OME-1906), which is what was added. `answer_rule` is the combine operators'
  copy of a grader, set only for GSM8K and AIME, and EnigmaEval gets none. The one whole-lane
  failure, `test_case_result_memory.py::test_memory_per_case_stays_bounded_in_both_phases`
  (Case-phase slope 3.94 KiB per Case against a 3.5 bound), fails the same way on upstream/main
  on this Mac (3.93) and passed in CI's logs; left alone as unrelated. Owner to verify: CI green
  on the PR, the first run that enforces the inspect lane.
- **Added after review (owner, 2026-12-03):** the guard fails, not skips, when the workflows
  folder is missing in CI (`GITHUB_ACTIONS=true`); a `set -o pipefail` counts only at the
  script's top level (unindented), and `set +o pipefail` ends the guard; two new reader cases
  for those, red on the old reader. The answer-format module's row count is 19 (`len(EXACT)`),
  and EnigmaEval's page sentence says only the letters a-z and digits count. 18 passed in the
  guard test; 283 passed in the two answer-format test files (inspect extra).
