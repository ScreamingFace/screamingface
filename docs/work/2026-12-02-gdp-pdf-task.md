---
ticket: OME-1875
stack: screamingface-engine
status: done
started: 2026-12-02
finished: 2026-12-02
---

# gdp-pdf-task — Surge's GDP.pdf inspect task as a local Task (OME-1875, PR 3 of 5)

## Intent

GDP.pdf (OME-1875) grades a reply against each of a task's expert criteria, one judge call per
criterion, and a task passes only when every criterion passes. Surge AI publishes the protocol
as an inspect task ([surge-ai/gdp-pdf](https://github.com/surge-ai/gdp-pdf) at `7a72a514`). This
unit brings it into the Engine as a local Task, `local_tasks/gdp_pdf/`: Surge's scorer and
prompt copied byte for byte (owner decision 5, 2 Dec: the repo has no LICENSE file, copied
pending Surge's answer), Surge's Sample builder copied function by function, and a loader that
reads the Hugging Face duplicate `sleepyheeler/GDP.pdf` at a pinned revision with the corrected
prompt for task `efb22c1d`. The criteria move from Surge's metadata into each Case's target
(owner decision 7), so the Candidate never receives them. No row is added (PR 4), no PDF is
shrunk (PRs 2 and 4).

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

- **Actual files:** as planned. 1,050 added lines: 232 of them Surge's code copied verbatim
  (`scorer.py` after its docstring, 185; the `dataset.py` excerpt, 47), 280 in `gdp_pdf.py`
  (about half docstrings, plus the 13-line restored prompt), 426 in the test file.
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
