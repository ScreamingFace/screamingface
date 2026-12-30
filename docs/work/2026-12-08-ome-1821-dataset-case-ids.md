---
ticket: OME-1821
stack: screamingface-engine, screamingface
status: in_progress   # planned | in_progress | done | blocked
started: 2026-12-08
finished:
---

# ome-1821-dataset-case-ids — Translate a dataset's own question ids into Case ids

## Intent

A researcher who froze a split in dataset ids runs exactly those questions on our Benchmark
without our help. Case Preparation keeps each Case's dataset id with two parity hashes, the
Engine serves one lookup, and the SDK gets `sf.benchmarks.case_ids(...)`. The Case Digest,
published revisions and `limit=` / `cases=` runs do not change. Owner, 2026-12-08: "Unpark,
spec and plan, then build". Owner, 2026-12-08: "Approve, build PR 1" (the Engine part only;
PR 2, the SDK, is not approved to build yet).

## Planned changes

- `docs/spec/2026-12-08-ome-1821-dataset-case-ids.md` (verified facts, differences from the
  ticket, owner decisions D1-D3 of 2026-12-08).
- `docs/plan/2026-12-08-ome-1821-dataset-case-ids.md` (PR 1 Engine, PR 2 SDK, exact files).
- Code: none in this step. Files per PR are listed in the plan.

## Test plan

- Listed per PR in the plan: new test files only, RED first. Engine: 3 in `tests/unit/`,
  3 in `tests/unit/inspect/`. SDK: 1 in `tests/unit/`, 2 in `tests/`.

## Acceptance

- Owner decisions recorded (2026-12-08: D1-D3). Owner approves the plan in plain words.
- PR 1: the route maps SeqQA ids on the hosted Engine; fingerprint and board-revision tests
  unchanged and green.
- PR 2: `sf.benchmarks.case_ids` returns the mapping; the conformance test binds the hash
  definition to the Engine's.

## Outcome (fill at the end — required before COMMIT)

Planning step (earlier commits): spec, plan and this ledger.

PR 1 — Engine (built 2026-12-08, local commit; not pushed, no PR yet):

- **Actual files (src):** new `screamingface_engine/benchmarks/case_ids.py`,
  `screamingface_engine_inspect/case_id_files.py`, `screamingface_engine_inspect/case_ids/__init__.py`,
  `screamingface_engine_inspect/case_ids/lab_bench_seqqa.json`; changed `benchmarks/definition.py`,
  `benchmarks/prepare.py` (strict CLI), `rest/benchmarks.py`, `screamingface_engine_inspect/{capture,
  prepare,task_replay,single_shot,benchmarks}.py`.
- **Owner tool and docs:** `scripts/map_dataset_ids.py`, `justfile` recipe `map-dataset-ids`,
  `docs/adding-an-imported-benchmark.md` ("Dataset ids"), `CHANGELOG.md`.
- **Tests (new files only):** `tests/unit/test_case_ids_record.py`,
  `test_benchmark_case_ids_route.py`, `test_map_dataset_ids_script.py`,
  `test_case_ids_strict_build.py`; `tests/unit/inspect/test_case_ids_capture.py`,
  `test_case_ids_prepare.py`, `test_committed_case_ids.py`. No existing test or fake edited.
- **Committed table:** from a real replay of the pinned public dataset (futurehouse/lab-bench
  SeqQA @ `5c77cec6…`): `uv run --extra benchmarks python -m screamingface_engine.benchmarks.prepare
  --root <tmp> --bundle inspect-lab_bench_seqqa`, then `scripts/map_dataset_ids.py --bundle
  <tmp>/inspect-lab_bench_seqqa --commit lab_bench_seqqa`. 600 rows, `id_kind` dataset, Case
  Digest `b11b60d2…9c0d` = the pinned seal, 169,364 bytes, 3,610 lines. All 600 rows checked
  against the raw Hub rows: id set equal; each raw question is in its Case input; prompt hash
  equals the sha256 of the `cases.json` input; question plus choices match exactly that Case and
  no other (600/600). Choices are ideal + distractors + inspect_evals' "Insufficient
  information to answer the question." option. The 2026-11-04 hand map was not available.
- **Seal unchanged:** `board.json`, `cases.json`, `cases.offsets` and all 600 `targets/` files
  of the new-code bundle are byte-identical to a bundle prepared before the change (`diff -r`).
  Fingerprint, published-revision and board-revision tests ran unchanged and green.
- **Stale guard proved:** one committed row's id changed locally → the strict prepare exits 1
  naming `inspect-lab_bench_seqqa … at case 17 (dataset_id)`, and the pinned route test fails;
  the committed `case_digest` changed → `test_each_committed_table_is_sealed_for_its_row
  [lab_bench_seqqa]` fails by name. Reverted; the file equals a fresh rebuild (`cmp`).
- **Gates:** `uv run .claude/scripts/run_gates.py screamingface-engine` all green (append-only
  check, ruff check, ruff format --check, pyright 0 errors, check_layering OK, pytest with
  coverage 96.68% ≥ 80%); inspect lane `uv run --extra inspect pytest -q -rs tests/unit/inspect
  --ignore-glob='tests/unit/inspect/test_pdf_shrink*.py'`: 4043 passed.
- **Deviations:**
  - `_refuse_used_bundle` is not extended: `_write_cases` calls it again after this replay's own
    `case_ids.json` is written, so it would refuse every fresh bundle. A separate check refuses an
    `out` with a leftover `case_ids.json` before the replay (same test outcome).
  - One extra test file, `test_case_ids_strict_build.py`, for the strict CLI change (the plan
    listed no test for it).
  - Core also holds `requested_dataset_ids` (the body check), `CASE_IDS_MISMATCH_KEY` and
    `ID_KINDS`; `CaseIdSource` uses read-only properties. `replay_result` was factored out of
    `replay_with_provenance` to test the result shape check.
  - The table is written only when the caller names the Benchmark (`benchmark_key`); assembly
    always does.
  - The offline guard checks digest, count and kind; it cannot see a row edit that keeps the
    digest (only the build comparison can, plus the one pinned SeqQA row).
  - `case_ids/__init__.py` holds a docstring, not nothing.
- **Review fix (2026-12-08, local commit):** `_table_difference` zipped the rows with
  `strict=True` before checking the header, so a committed table with another `case_count` or
  `id_kind` raised ValueError and aborted the image build instead of reporting a mismatch (D1).
  Rows are now compared only when the header matches. New `tests/unit/inspect/
  test_case_ids_header_mismatch.py` (fewer Cases; positional vs dataset): red before, green
  after. Committed table unchanged. Gates green again (pytest 14897 passed, coverage 96.69%;
  inspect lane 4045 passed).
- **Not done here (by scope):** push, PR, Linear, PR 2 (SDK). `serve --local` was not run; the
  route was checked in process over the full built-in registry (SeqQA 200, Case 17; medxpert
  409; gsm8k 409 no table).
- **Review fixes 2 (2026-12-08, local commit):** (A) the 422 for unknown or excluded dataset ids
  named every id in full; it now names at most 10, each cut to 64 characters, then
  "and N more" (`_named` in `benchmarks/case_ids.py`; tests `test_case_ids_bounded_detail.py`).
  (B) confirmed: a Sample with id `""` stays `""`, is kind `dataset`, and `CaseIdRow` refuses
  it, so the unfenced write in `_write_and_compare_case_ids` aborted the image build. The write
  is now fenced (`_try_write_case_ids`): no `case_ids.json`, one WARNING naming the Benchmark
  and the reason, Cases still served, no mismatch key (strict fails only against a committed
  table, D1). Case Digest path untouched (test `test_case_ids_unformable_table.py`).
- **Owner decision 2026-12-08 ("fail the strict build"):** when a Benchmark HAS a committed table
  and its ids can no longer form a valid table, `_write_and_compare_case_ids` now reports it
  through the same `case_ids_mismatch` key ("...the committed dataset-id table exists, but this
  build's Sample ids can no longer form a table"), so strict builds fail by name and other
  builds log it and still serve. With no committed table: warning only, as before. Test:
  `test_case_ids_unformable_committed.py`. Plan status line updated: PR 1 approved and built.
- **PR #2327 review fixes (2026-12-09, local commits):**
  - Missing replay `sample_ids`/`id_kind` against a committed table is now a `case_ids_mismatch`
    (strict fails by name); no committed table stays silent. Test
    `test_case_ids_missing_replay_ids.py` (red before, green after).
  - `map_dataset_ids.py --commit` refuses a positional or repeated table, matching
    `test_committed_case_ids.py`. Test appended to `test_map_dataset_ids_script.py`.
  - The lookup route reads the body through `capped_body` (1 MiB, arithmetic in
    `rest/benchmarks.py`) before JSON parsing; over the cap is a 413 Problem. Test
    `test_case_ids_body_cap.py`.
  - Not done: finding 2 (stale table still served in non-strict builds), awaiting owner decision.
- **PR #2327 finding 2 (owner 2026-12-09, "Fail all builds + refuse in lookup", spec D4):**
  - An id-table mismatch now fails every build (`_failed_build` in `benchmarks/prepare.py`);
    unconfirmed Cases stay strict-only. Test `test_case_ids_bundle_confirmation.py`.
  - An Engine holding the bundle answers 409 when its `case_ids.json` differs (parsed) from the
    committed table (`BundleCaseIdSource`/`HeldCaseIds` in core, `CommittedCaseIds.held_case_ids`
    in the plugin, root from `URL4_BENCHMARK_ASSETS`); no root keeps the old answer.
  - Non-strict same-digest id swap regression: build exits 1, lookup 409, Cases still serve.
    Test `tests/unit/inspect/test_case_ids_nonstrict_swap.py` (red before, green after).
  - The mismatch hint no longer tells a replay with no ids to recommit (worded per cause).
  - Not done: `map_dataset_ids.py --commit` case_count check (needs a new row lookup seam).
  - Gap closed in review 2, see below: dev/release pushed the control-plane image before the
    benchmark build.
- **PR #2327 review 2 (owner 2026-12-09, "Gate it in the workflows", spec D5):**
  - Dev and release workflows: the control-plane build pushes only a GHCR staging tag
    (`build-<sha>` / `build-<version>`), the benchmark image is built from it, and a `promote`
    job that needs the benchmark build adds the deployable tags with `imagetools create`
    (same digest). The release job needs `promote`.
  - Test `tests/unit/test_engine_image_rollout_gate.py` (8 cases, red before, green after);
    `verify_chart_wiring.py` 165/165.
  - Not verified: the changed workflows run only on main and on a release tag, so neither ran
    before merge. That the deployment automation ignores `build-*` tags on GHCR is assumed
    (it lives outside this repo); the staging tag never goes to ACR.
- 2026-12-16: main merged into the branch (43feaadae). Three additive conflicts, both sides kept: the
  changelog entry, and main's `overview` field (OME-2159) next to `case_ids` in
  `benchmarks.py` and `single_shot.py`. No test file was hand-edited: all 61 changed test files
  are verbatim from main or from the branch. Local gates on the merge commit: append-only check,
  ruff check, ruff format, pyright, layering, pytest with coverage, all green.
  - Not verified locally: the benchmark image build (SeqQA 600 Cases, no id-table mismatch);
    that is the PR's CI image job.
- 2026-12-17, PR #2327 review 3 (one finding): the benchmark build and the promotion each read
  the staging tag again, so an overlapping run for the same version could get an unchecked image
  promoted. Fix: the `image` job publishes its build digest as a job output; the benchmark base
  is `…:build-<v>@<digest>` and the promotion source is `…@<digest>`, in the dev and the release
  workflow. A re-run of a failed job reads the same output.
  - Tests: 8 new cases appended to `tests/unit/test_engine_image_rollout_gate.py` (red before,
    green after; no prior test changed). The reviewer's mutation (promotion source `:other`) now
    fails one case in each workflow.
  - Checked locally with Docker: a reference with a wrong tag and a digest resolves by the
    digest, in `FROM ${BASE}` and in `buildx imagetools inspect`.
  - Not verified: the changed workflows run only on main and on a release tag. Not done: the
    manual dispatch still does not pin its checkout to the input tag (named in the review, not
    asked for).
