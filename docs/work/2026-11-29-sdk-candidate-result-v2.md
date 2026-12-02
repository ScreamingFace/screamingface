---
ticket: OME-2065
stack: screamingface
status: in_progress
started: 2026-11-29
finished:
---

# sdk-candidate-result-v2 — read Router-bearing stored results strictly

## Intent

Add the reader-first `screamingface.candidate-result.v2` SDK contract before any Engine writer. V2
results receive strict raw and Router semantic validation on inline and disk lanes, while Router-free
v1 bytes, indexes, receipts, reports and revisions remain unchanged.

## Planned changes

- Add `packages/screamingface/src/screamingface/_results/result_contract.py`.
- Modify `packages/screamingface/src/screamingface/_results/cases.py`.
- Modify `packages/screamingface/src/screamingface/_results/index_integrity.py`.
- Modify `packages/screamingface/src/screamingface/_evaluation/results.py`.
- Modify `packages/screamingface/src/screamingface/case_result.py`.
- Modify `packages/screamingface/src/screamingface/report.py`.
- Add `packages/screamingface/tests/test_candidate_result_v2.py`.
- Add `packages/screamingface/tests/test_candidate_result_v2_index.py`.
- Add `packages/screamingface/tests/test_router_saved_result_reader.py`.
- Add `packages/screamingface/scripts/bench_result_contract.py`.
- Keep `packages/screamingface/tests/public_surface_snapshot.json` unchanged until an exact old/new
  approval is granted.

## Test plan

- RED first for P1-P5 and S1-S4 on order-independent inline and disk v2 bodies.
- Pin v1 Router-key refusal without tightening other legacy v1 parsing.
- Pin receipt/index contract isolation, old-SDK poison repair, warm v2 zero raw pass, read-only
  fail-closed behavior and no v2 index mutation.
- Pin copy, download, mixed v1/v2 Candidates, immutable retained Router values and additive
  `report.v1` export while legacy report goldens remain byte-identical.
- Run the tracked F13 protocol on CPython 3.12 and 3.13 and the full SDK/repository gates.
- Prove the base wheel imports no Pydantic, Tortoise or LiteLLM on the reader path.

## Acceptance

- Reader-owned F1-F6, F8-F13, F15, F17 and F18 pass.
- V1 result/index/receipt/report bytes and existing Benchmark revisions remain unchanged.
- Exact v2 receipt is required for warm and read-only reuse; mismatches rebuild only when writable.
- Retained `router` and `router_definitions` values are immutable and exported only when present.
- No Engine, Studio, writer, capability, dependency, lock, workflow or prior-test file changes.
- The exact proposed public-surface snapshot old/new blob pair is reported before any snapshot edit.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** Added the v1/v2 raw contract profiler, F13 harness, three focused test modules,
  and the exact public-surface approval manifest. Updated disk indexing, receipt isolation, inline
  projection, retained Case Router records, retained Candidate Router definitions, report export,
  and the approved public-surface snapshot.
- **Commits:** none (uncommitted candidate)
- **Gates:** `run_gates.py screamingface` and `run_gates.py repo` pass. The compatibility pack passes
  498 tests on both CPython 3.12.9 and 3.13.11. F13 passes all four cells on both interpreters; the
  tightest ratio is 0.2381, peak allocation is below 317 KiB, and RSS growth is at most 512 KiB. A
  clean Python 3.12 wheel imports with Pydantic, Tortoise, LiteLLM and LiteLLM Enterprise absent.
- **Deviations:** The public snapshot was held until its exact Git blob transition was approved, then
  regenerated with only `CandidateResult.router_definitions`; the byte-exact approval manifest was
  added as directed. Repeated F13 attempts refused by the variance rule were discarded rather than
  combined. No writer, Engine, Studio, capability, dependency, lock or workflow change was made.
