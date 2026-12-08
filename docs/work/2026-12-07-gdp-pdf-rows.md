---
ticket: OME-1875
stack: screamingface-engine
status: done
started: 2026-12-07
finished: 2026-12-08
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

## Outcome

- **Actual files:** as planned, plus: `importer.py` (a dict Score's declared columns become the
  row's Named Scores, review 2297-N1), `judge_provider.py` (one comment), `Dockerfile.benchmark`
  (the bundle stage runs on the build machine's CPU), `tests/unit/test_benchmark_deployment.py`
  (one new test), and the fixture line in `test_local_task_gdp_pdf.py`. No docs table lists
  Benchmark rows, so the Fidelity Record is the only table added.
- **Commits:** `c5067e872`, `eb7fdbe36`, `adcfc9bfb`, `c89cc4886`, `9dba6ba18` (rows),
  `bf321173a` (review round), `41ee61b92` (PR 5 merged in), then the Fidelity Record commit.
- **Gates:** 1,882 passed across the 27 test files that read the touched modules; 654 SDK
  notebook tests; 28 Fidelity Record tests; ruff, ruff format and pyright clean on the touched
  files. Each new test was seen failing first. Mutants: the stale-entry check (2) and the
  declared-columns reader (2, one killed only after a declared-order test was added) all killed.
- **Measured:** seal on linux/amd64 (emulated on an arm64 Mac): Case Digest `9389a7ca…`; one
  bundle replay 1,183 s, under the 1,800 s replay timeout; bundle 452 MB. All 100 Cases through
  the real Cases route plus url4's `parse_collection` under a 2,560 MiB container limit: peak
  1,168 MiB; largest Case 19,621,930 bytes (limit 28,000,000); most pages in one PDF 200.
- **Deviations:** the owner declared three more README deviations (D8-D10, 8 Dec); the licence
  is `LicenseRef-GDP-pdf-non-commercial`; the row's first id is `05ff01c2906bc8f0`; a local
  `prepare` on an Apple Silicon Mac cannot rebuild GDP.pdf (documented on the card and in the
  notebook). The arm64 image build is checked only by the release workflow, not by PR CI.
- **Owner-verify:** the three paid runs the Fidelity Record recommends; listing the row in a
  later PR once it is tested on main; CI on the pushed head.
