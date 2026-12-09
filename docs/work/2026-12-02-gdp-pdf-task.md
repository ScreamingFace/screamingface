---
ticket: OME-1875
stack: screamingface-engine
status: done
started: 2026-12-02
finished: 2026-12-07
---

# gdp-pdf-task — Surge's GDP.pdf inspect task as a local Task (OME-1875, PR 3 of 6)

## Intent

GDP.pdf (OME-1875) grades a reply against each of a task's expert criteria, one judge call per
criterion, and a task passes only when every criterion passes. Surge AI publishes the protocol
as an inspect task ([surge-ai/gdp-pdf](https://github.com/surge-ai/gdp-pdf) at `7a72a514`). This
unit brings it into the Engine as a local Task, `local_tasks/gdp_pdf/`: Surge's scorer and
prompt copied byte for byte (owner decision 5, 2 Dec: the repo has no LICENSE file, copied
pending Surge's answer), Surge's Sample builder copied function by function, and a loader that
reads the Hugging Face duplicate `sleepyheeler/GDP.pdf` at a pinned revision with the corrected
prompt for task `efb22c1d`. The criteria move from Surge's metadata into each Case's target
(owner decision 7), so the Candidate never receives them. No row is added (PR 5), no PDF is
shrunk (PR 2).

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/gdp_pdf/__init__.py` — new.
- `.../local_tasks/gdp_pdf/gdp_pdf.py` — new: pins, loader, the prompt fix, the criteria-in-target
  step, the scorer wrapper, the `@task`.
- `.../local_tasks/gdp_pdf/vendor/__init__.py`, `vendor/scorer.py`, `vendor/dataset.py` — new:
  Surge's scorer (whole file below our header) and the Sample-builder excerpt of `dataset.py`.
- `apps/screamingface-engine/pyproject.toml` — fence the new `vendor/` from ruff, pyright and
  coverage, as every other vendored grader is.
- `apps/screamingface-engine/tests/unit/inspect/test_local_task_gdp_pdf.py` — new.

## Test plan

- The vendored scorer's code after its docstring hashes to Surge's; each copied `dataset.py`
  piece hashes to Surge's; each header links the source at `7a72a514`.
- The Candidate's message is Surge's: one user message, the question, then the PDF, named by
  its Hugging Face file name; no system message.
- All criteria met → `all_pass` 1.0; one unmet → 0.0; a criterion whose judge reply never
  parses is asked 5 times, then left out: `all_pass` NaN, `mean_criteria` over the scored ones.
- `efb22c1d`'s placeholder is replaced by the real prompt (cloudybean's bytes); any other
  prompt under that id is refused.
- INVARIANT: through Task-replay capture, no criterion's text is in a sealed Case input, and
  every criterion is in its target, which the scorer reads.
- The loader refuses a dataset of the wrong size and a row whose criteria are not r1..rN.

## Acceptance

- Each new test red on `OME-1875-pr1-importer-pdf-parts`, green on this branch.
- No pre-existing test edited.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned. 1,073 added lines: 232 of them Surge's code copied verbatim
  (`scorer.py` after its docstring, 185; the `dataset.py` excerpt, 47), 280 in `gdp_pdf.py`
  (about half docstrings, plus the 13-line restored prompt), 431 in the test file.
- **Commits:** `feat(screamingface-engine): port Surge's GDP.pdf task as a local Task (OME-1875)`.
- **Gates (relevant files only, per the owner's rule):** 58 passed across
  `test_local_task_gdp_pdf.py` (new, 20), `test_pdf_cases.py`, `test_scorer_source_pins.py`,
  `test_engine_ci_path_filters.py`; ruff check, ruff format and pyright (extra-less as CI, and
  with the inspect extra) clean on the touched files. New tests on the base `e91627b1f`: the
  file fails to collect (`local_tasks.gdp_pdf` does not exist), so all 20 are red. Hand
  mutation sweep (no mutmut in this repo): 10 mutants, 10 killed.
- **Deviations from Surge's code** (each a WHY at its line in `gdp_pdf.py`): D1 the criteria
  ride the target, not the metadata (decision 7), renumbered r1..rN, which the loader proves
  equal to Surge's ids; D2 the pinned duplicate `sleepyheeler/GDP.pdf@22254fb4`, with
  `efb22c1d`'s prompt restored only in place of the exact placeholder; D3 PDFs download into
  the importer's cache; D4 the judge is resolved at the first grading, not at Task build
  (Surge's build-time `get_model("google/…")` raises in an install without google-genai); D5
  no `google_inline_pdf` patch and no task arguments but `judge_model`.
- **Found for PR 4:** the gateway judge provider refuses `response_schema` (not in
  `_TRANSPORT_CONFIG_FIELDS`), which Surge's scorer sends on every judge call; and the scorer
  adapter turns a NaN `all_pass` into `invalid_score_value`, failing the Case, where decision 6
  wants the reply left out of the headline. Both need a decision in PR 4.

## Review fixes (7 Dec 2026, owner's notes on the review of head `c8b6c1601`)

### Planned changes

- `.../local_tasks/gdp_pdf/gdp_pdf.py`: when one judge call raises, `gdp_pdf_rubric` cancels the
  Case's other criterion calls and waits for them to stop, then re-raises, so the Case still
  fails as `scorer_error` (owner decision, 7 Dec: a raised call stays a loud failure, it is not
  left out as an unscored criterion).
- `.../local_tasks/gdp_pdf/README.md`: new, as every other local Task package has.
- `vendor/scorer.py` and `vendor/dataset.py` docstrings: the licence line reads `Licence: TBD`
  (owner decision, 7 Dec: keep the copy).
- `tests/unit/inspect/test_local_task_gdp_pdf.py`: new tests only, none edited.

### Test plan

- One criterion's judge call raises while two others are in flight: the scorer raises the
  judge's error, no criterion call is still running, and none of the others completes.
- Two Cases graded at once in one event loop: the failing Case cancels only its own calls, the
  other Case is scored.
- INVARIANT: after `criteria_in_target`, the Sample's metadata holds no `rubrics` key.
- `vendor/dataset.py` holds its docstring, imports and the 5 pinned pieces, nothing else.

### Outcome

- **Actual files:** as planned. `gdp_pdf.py` +63 −4 (339 lines), the test file +174 (605 lines,
  5 new tests, none edited), `README.md` new (64 lines), the two vendored docstrings reworded
  (the code below them is byte-identical; both hash pins still pass).
- **Commits:** `fix(screamingface-engine): cancel a GDP.pdf Case's other judge calls when one raises (OME-1875)`.
- **Gates (relevant files only):** 63 passed across `test_local_task_gdp_pdf.py` (25),
  `test_pdf_cases.py`, `test_scorer_source_pins.py` and `test_engine_ci_path_filters.py`; ruff
  check, ruff format and pyright (extra-less, as CI) clean on the two touched Python files.
  Before the fix, on head `c8b6c1601`: the two cancellation tests fail (4 judge calls come back
  where 2 should); the third needs the fix to mean anything; the two pin tests pass there,
  since they pin behaviour that already held, and are proven by mutants m6 to m8 below.
- **Hand mutants (no mutmut in this repo): 8 of 8 killed.** m1 never cancel; m2 ignore which
  Case; m3 do not wait for the cancelled calls; m4 cancel every marked task; m5 mark never
  set; m6 `rubrics` left in the metadata; m7 an extra statement and m8 an extra import in
  `vendor/dataset.py`.
- **How the leftover calls are found:** a `ContextVar` set once per grading call. asyncio copies
  the context into each task Surge's `gather` starts, so each criterion call carries its own
  Case's mark. A task is cancelled only if it carries that mark and runs Surge's
  `_score_criterion`.
- **Correction to the first Outcome above:** pyright with the `inspect` extra is not clean. It
  reports 2 errors that were already in the first commit (`gdp_pdf.py`, `return await
  surge(...)`, and the test's `_grade`: inspect types a scorer's result as `Score | None`). CI
  type-checks without the extra, so neither shows there. Left as they are.
- **Not done here:** the review's CI finding (this head's inspect lane cannot fail, because the
  stack is behind `main`'s `pipefail` fix). The merge of `main` belongs at the bottom of the
  stack, PR 1's branch; merging it here would put `main`'s commits into this PR's diff.
- **Not traced:** whether a cancelled judge call is still booked by the gateway, and how
  often a judge call raises through the gateway compared with inspect's own provider.
