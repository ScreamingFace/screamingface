---
ticket: OME-2159
stack: screamingface-engine, scoreboard, screamingface
status: done   # planned | in_progress | done | blocked
started: 2026-12-09
finished: 2026-12-09
---

# benchmark-overview — show a Benchmark's description as a summary and labelled sections

## Intent

A leaderboard page printed a Benchmark's whole description as one paragraph of up to about 2,500
characters, and readers skipped it. A Benchmark can now publish a Benchmark Overview (summary
sentence, caveat, facts, titled sections, answer format, canary); the scoreboard copies it and
the page draws it in place of the paragraph. Spec:
`docs/spec/2026-12-09-OME-2159-benchmark-overview-spec.md`.

## Planned changes

- Engine: `benchmarks/overview.py` (new), `benchmarks/definition.py`,
  `screamingface_engine_inspect/overviews.py` (new), `benchmarks.py`, `single_shot.py`.
- Scoreboard: `scores/schemas.py`, `scores/models/benchmark.py`, `scores/store.py`, `seed.py`,
  migration `0029_benchmark_overview.py`; portal `leaderboard-logic.js`, `benchmark.js`,
  `benchmark.html`, `portal.css`.
- Client SDK: `_runtime/bootstrap.py`.

## Test plan

- Engine: limits refused at construction; no key when unset; every number in an overview is in
  its description; fingerprint and revision equal with and without the overview; a hand-written
  answer format refused.
- Scoreboard: the block is copied, cleaned part by part, cleared on a reseed without it, never
  breaks the API; migration 0029 adds one nullable column.
- Portal: the model (facts, folds, links) and the drawing behind a fake DOM; a Benchmark without
  an overview looks as before.

## Acceptance

- A Benchmark without an overview serves no `overview` key and its page is unchanged.
- No description, published revision or fingerprint changes.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, plus `tests/portal/benchmark-overview.test.js` named in
  `.github/workflows/scoreboard-tests.yml` and the scoreboard card, the Engine and SDK
  changelogs, the `CONTEXT.md` glossary entry and the imported-Benchmark guide.
- **Commits:** one, on branch `OME-2159-benchmark-description-sections`.
- **Gates:** relevant tests only, run once. Engine: 675 passed in 7 files (2 new), ruff and
  pyright clean on the touched files. Scoreboard: 160 passed in 6 Python files, 13 new Node
  tests passed. SDK: 68 passed. Each new test file fails on `main`.
- **Deviations:** one PR across three landings, on the owner's call (the precedent, OME-2001,
  used three). Three tests in `test_benchmark_display_metadata.py` fail the same way on `main`
  when the inspect extra is installed (`inspect-wmdp_bio` is absent from the listing); not
  touched here. No mutation tool is set up in the repo, so no mutation run.
- **Owner-verify:** the page was checked in headless Chrome with the real renderer, the real
  CSS and the Engine's real block, not on a deployed scoreboard. A reader without scripts
  still gets the old paragraph.
