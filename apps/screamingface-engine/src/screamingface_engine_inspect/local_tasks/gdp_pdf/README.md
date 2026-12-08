# GDP.pdf

[GDP.pdf](https://arxiv.org/html/2607.11192) (Surge AI, 2026;
[board](https://surgehq.ai/benchmarks/gdp-pdf)). 100 expert questions, each about one attached
PDF of about 46 pages on average. A judge checks the reply against each of the task's criteria
on its own, 1,275 criteria over the 100 tasks, and the reply passes only if every criterion
passes.

This is a **local Task** (OME-1875): Surge's inspect task,
[surge-ai/gdp-pdf](https://github.com/surge-ai/gdp-pdf/tree/7a72a514a6ab19c90babb00adc817e4ae86b9c1b)
at `7a72a514`, with its scorer and judge prompt copied whole (`vendor/scorer.py`) and its Sample
builder copied function by function (`vendor/dataset.py`). `gdp_pdf.py` holds only what had to
change. Its rows are `gdp-pdf` in `benchmarks.py` and `prepare.py`: 5 Attempts per Case,
averaged by inspect's `mean`, and **unlisted** (runnable by id, off the catalogue and the
leaderboard) until it is tested on main (owner, 7 Dec).

## Copied code and its licence

**Licence: TBD.** Surge's repository is public but has no LICENSE file, so no licence is granted
yet. The code is copied pending Surge's answer (owner decision 5 on OME-1875, 2 Dec 2026, kept on
7 Dec). This departs from `futurex_past/grading.py`, which re-implements a source that publishes
no licence. If Surge declines, the copy is replaced by a re-implementation, which changes this
package's source hash and so moves the Benchmark's fingerprint.

`tests/unit/inspect/test_local_task_gdp_pdf.py` pins the scorer's code and each copied piece of
the Sample builder to Surge's sha256, and checks that `vendor/dataset.py` holds nothing else.

## Dataset

The `test` split of [sleepyheeler/GDP.pdf](https://huggingface.co/datasets/sleepyheeler/GDP.pdf)
at `22254fb4`, a Hugging Face duplicate of Surge's own `surgeai/GDP.pdf`, which is private. The
loader refuses any row count but 100, and any row whose criteria are not numbered 1 to N with no
gap.

**Licence** ([dataset card](https://huggingface.co/datasets/sleepyheeler/GDP.pdf/blob/22254fb435bb1ebad7eb555dfd613274de61b9f6/README.md#licensing)):
the prompts and criteria are cc-by-4.0; the 100 PDFs are third-party, their rights not cleared,
included for non-commercial research and evaluation only. The rows declare the stricter term,
`LicenseRef-GDP-pdf-non-commercial` (owner, 8 Dec).

**Sealed on linux/amd64, so prepare it there.** One PDF, `cbbbf202`, is almost all JPEG 2000
pictures, which OpenJPEG decodes to slightly different pixels on arm64; its shrunk bytes, and so
the Case Digest, differ by CPU. The benchmark image builds every bundle on the build machine's
amd64 CPU and copies it into both images. A local `prepare` on an Apple Silicon Mac cannot
rebuild GDP.pdf; run it in a linux/amd64 container or use the image's bundle.

## The prompt

One user message, no system message: the question, then the PDF, named by its Hugging Face file
name. The Candidate has no tools.

## Scoring

Each criterion gets its own judge call. The judge sees the reply and that one criterion, never
the question or the PDF, and must answer `{"score": "0"|"1", "rationale": ...}`.

- A reply that does not parse is asked again, 5 tries in all. After that the criterion is
  **unscored**: left out of `mean_criteria`'s denominator, and the whole reply is left out of
  `all_pass` (its value is NaN).
- `all_pass` is 1.0 only if every criterion passes. It is the headline.
- `mean_criteria` is the share of the scored criteria that pass.
- A judge call that **raises** (a provider error, a timeout) fails the Case with that error. The
  Case is never scored on the criteria that did answer.

The default judge is Surge's, `google/gemini-3.5-flash`; the Benchmark row names the gateway's
judge.

## Deviations from Surge's harness

| | Surge | Here | Why |
|---|---|---|---|
| D1 | The criteria ride each Sample's metadata; there is no target | The criteria are the target, a list in Surge's order | The importer refuses a Case with no target, and the target is private Grading Material (owner decision 7) |
| D2 | Reads `surgeai/GDP.pdf` with no revision | Reads the pinned duplicate, with task `efb22c1d`'s prompt restored in place of a reviewer's placeholder | Surge's dataset is private; the duplicate snapshots a revision in which that one prompt is a placeholder |
| D3 | Downloads PDFs into `pdf_cache/` beside its repo | Downloads into the importer's own cache | It is the only place the importer reads a PDF from |
| D4 | Resolves the judge when the Task is built | Resolves it at the first Case graded | The importer builds the Task in a child with no provider SDK, where resolving raises |
| D5 | Patches inspect's Google provider; takes 7 task arguments | No patch; `judge_model` only | The Engine never calls a model through inspect's Google provider, and the importer pins the data |
| D6 | One judge call raises: the other calls of that Case keep running, their replies discarded | The other calls are cancelled before the error leaves the scorer | Up to 29 paid judge calls for a Case already failed. No score changes: the Case fails either way |
| D7 | Sends every PDF as the dataset has it | The 8 PDFs over the per-PDF floor (15,000,000 bytes of file) have their pictures re-encoded until they fit, named in `SHRUNK_TO_THE_PDF_FLOOR`; each of those Cases records how under `pdf_shrink` in its metadata | No provider route accepts a larger PDF, so those 8 Cases could not be sent at all (team decision, 24–25 Nov). The other 92 PDFs are the dataset's own bytes |
| D8 | An unscored criterion leaves only `mean_criteria`'s denominator; that try's other criteria still count | A try whose judge never parsed leaves the mean of both Named Scores | The adapter fails the whole try as `judge_reply_invalid`, so the fold drops it from every column; `all_pass` is the same number either way, `mean_criteria` can differ (owner, 8 Dec) |
| D9 | An empty reply is sent to the judge, one call per criterion | An empty reply scores 0 on every criterion, with no judge call | It is a failed Candidate call, filed before grading. `mean_criteria` can be lower than Surge's, never higher; `all_pass` is unaffected (owner, 8 Dec) |
| D10 | Each provider's own SDK receives the PDF (Gemini inline bytes, patched) | The PDF reaches every Candidate as a `file` part through our gateway | The Engine calls models only through the gateway; what a route does with the file part before the model sees it is unchecked |
