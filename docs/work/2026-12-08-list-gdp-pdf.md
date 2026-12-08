---
ticket: OME-1875
stack: screamingface-engine
status: done
started: 2026-12-08
finished: 2026-12-08
---

# list-gdp-pdf — GDP.pdf appears on the catalogue and the leaderboard

## Intent

GDP.pdf shipped unlisted (owner, 7 Dec): installed and runnable by id, but left out of
`GET /v1/benchmarks`, so the SDK listing and the leaderboard did not show it until it was
tested on main. That test ran on 8 Dec, so this unit lists it.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py`: the `gdp-pdf`
  row drops `unlisted=True` and the comment explaining it.
- `apps/screamingface-engine/tests/unit/inspect/test_unlisted_rows.py`: the pinned Unlisted
  set drops `gdp-pdf`, leaving the three WMDP rows.
- `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/gdp_pdf/README.md`:
  the sentence saying the Benchmark is unlisted.
- `docs/tasks/2026-12-02-OME-1875-gdp-pdf-benchmark.md`: one line for this PR.

## Test plan

- `test_exactly_the_named_rows_are_unlisted`: fails on main once the literal drops `gdp-pdf`
  (the row still carries the mark), passes with the row change.
- `test_the_served_catalogue_hides_exactly_the_named_rows_and_still_serves_them_by_id`: with
  every registered Benchmark installed, the listing omits exactly the three WMDP ids, so
  `gdp-pdf` is in it.
- The fingerprint and published-revision pins stay green without an edit: listing a Benchmark
  is not part of its identity.

## Acceptance

- `GET /v1/benchmarks` includes `gdp-pdf`.
- `gdp-pdf` keeps revision `05ff01c2906bc8f0`.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned.
- **Commits:** see the PR.
- **Gates:** see the PR's Acceptance.
- **Deviations:** the Fidelity Record's audit log still reads `unlisted True`; it records
  what the row said when the audit ran, so it is left as written.
- **Owner-verify:** the test on main was a local-stack run of 10 of the 100 Cases with
  `gemini-3-flash-preview` (50 of 50 replies graded, no failure codes). No run on dev or
  prod was part of this unit.
