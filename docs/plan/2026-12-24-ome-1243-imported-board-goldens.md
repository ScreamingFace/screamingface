# OME-1243 — Plan for PR 1: prepare the two imported score locks

Spec: `docs/spec/2026-12-20-ome-1243-imported-board-goldens.md` (approved 2026-12-24).
Ledger: `docs/work/2026-12-20-OME-1243-imported-board-goldens.md`.

PR 1 spends nothing and commits no fixtures. All paths are under `packages/screamingface/`
unless they start with `.github/`.

## Decision: no new stack

The spec left open how the lane starts an Engine that serves an `inspect-*` id. A check on
2026-12-24 showed that the Engine `harness/stack.py` already starts (the `inspect` extra)
serves both Benchmarks. The lane and the bless tool are used as they are.

## Steps (test first)

1. New `tests/e2e/test_imported_board_contracts.py` (default lane, no docker):
   - both ids are in `BOARDS`;
   - both ids map to their own bundle in `test_boards._ASSET_BUNDLE` and in
     `fixtures/slice_snapshot._ASSET_BUNDLE`, and the two maps agree for every id in `BOARDS`;
   - with empty fixture folders the lane skips with "has no recorded fixtures yet" and names
     both missing files;
   - `fixtures/candidates/ministral-3b.model.json` rebuilds `sf.Model` through `fresh_candidate`;
   - the CI workflow prepares each bundle only when its golden is committed, and both goldens
     are in the asset cache key.
2. `tests/e2e/test_boards.py`: add the two ids to `BOARDS` and `_ASSET_BUNDLE`.
3. `tests/e2e/fixtures/slice_snapshot.py`: add the two ids to `_ASSET_BUNDLE`.
4. New `tests/e2e/fixtures/candidates/ministral-3b.model.json`.
5. `.github/workflows/screamingface-e2e-replay.yml`: one gated prepare step, two paths added
   to the cache key.
6. New `tests/e2e/IMPORTED-BENCHMARKS.md`: the owner's recording commands and the bless
   commands. A new file, because the append-only check has no approval path for a changed
   `.md` under `tests/`.

## Test-change note

Steps 2 and 3 add entries to existing files under `tests/`. They add no assertion and change
none: two parametrized cases join the lane and skip. If the append-only check refuses them, the
owner's approval file is `.claude/test-change-approvals/OME-1243.json`.

## Checks

- `uv run .claude/scripts/run_gates.py screamingface`.
- `SCREAMINGFACE_TEST_E2E=1 uv run pytest tests/e2e/test_boards.py -k inspect -rs`: two skips
  with the reason above.
- CI: the replay lane stays green on the four recorded goldens.

## After PR 1

The owner records (README, step ③). PR 2 blesses and commits the fixtures.
