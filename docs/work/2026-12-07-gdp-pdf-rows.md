---
ticket: OME-1875
stack: screamingface-engine
status: in_progress
started: 2026-12-07
finished:
---

# gdp-pdf-rows — GDP.pdf becomes a runnable Benchmark: its 100 Cases sealed, its row declared

## Intent

The local Task (PR 3), the PDF shrink (PR 2), the judge's NaN rule (PR 4) and the mean over
Named Scores (PR 5) are in place, but no Benchmark row names them, so nobody can run GDP.pdf.
This unit adds the two rows and seals the full set:

- the Task seals the 8 PDFs over the per-PDF floor (15,000,000 bytes of file) shrunk, each named
  in a declared list, and records how in the Case's metadata (deviation D7, team decision
  24–25 Nov). Every other Case keeps the dataset's bytes;
- `prepare.py` gets the `TaskReplayCasesSpec` (pins, digests from the seal, licence);
- `benchmarks.py` gets the `BenchmarkSpec`: Surge's judge, 5 Attempts folded by inspect's
  `mean`, Named Scores `all_pass` (headline) and `mean_criteria`, a never-parsed judge reply
  left out of the average, coverage declared, and `unlisted=True`: runnable by id but off the
  listing and the leaderboard until a later PR lists it (owner, 7 Dec);
- the importer reads a per-column metrics declaration column by column, since GDP.pdf's scorer
  declares `{"all_pass": [mean()], "mean_criteria": [mean()]}` and was refused (owner chose
  this fix, 7 Dec);
- the GDP.pdf notebook, the Fidelity Record and the docs tables, folded in so the stack is
  6 PRs (owner, 7 Dec).

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/gdp_pdf/gdp_pdf.py`:
  the shrink wiring (`SHRUNK_TO_THE_PDF_FLOOR`, `sealable_pdf`, the metadata record).
- `apps/screamingface-engine/src/screamingface_engine_inspect/prepare.py`: the Cases row.
- `apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py`: the Benchmark row.
- `apps/screamingface-engine/src/screamingface_engine_inspect/answer_formats/_judged.py`: the
  scorer's answer format.
- The conformance tables a new row must appear in (owner approval manifest needed).
- `apps/screamingface-engine/tests/unit/inspect/test_pdf_shrink_gdp_pdf_cases.py`: new.
- `apps/screamingface-engine/src/screamingface_engine_inspect/scorer_metrics.py` and
  `apps/screamingface-engine/tests/unit/inspect/test_scorer_metrics_per_column.py`: the
  per-column reader and its 4 tests.
- `packages/screamingface/scripts/build_notebooks.py`,
  `packages/screamingface/examples/24_gdp_pdf.ipynb`: the notebook.
- `apps/screamingface-engine/docs/benchmarks-fidelity/gdp-pdf.md`: the Fidelity Record.
- `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/gdp_pdf/README.md`
  and the docs tables that list Benchmarks.

## Test plan

- A listed task is sealed shrunk, under its own file name, with the record in its metadata;
  unlisted Cases keep their bytes; an unlisted PDF over the floor, a listed one that fits and a
  renamed one each stop the build; the list holds 8 unique names; the Task module imports
  without pypdf (the Engine image lacks it).
- The row assembles; its conformance rows pass; the full seal on linux/amd64 twice gives the
  same Case Digest.

## Acceptance

- `python -m screamingface_engine.benchmarks.prepare --bundle gdp-pdf` verifies 100 Cases.
- The 8 shrunk Cases each fit 20,000,000 bytes of base64; the other 92 are the dataset's bytes.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:**
- **Commits:**
- **Gates:**
- **Deviations:**
