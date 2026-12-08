---
ticket: OME-1821
stack: screamingface-engine, screamingface
status: planned   # planned | in_progress | done | blocked
started: 2026-12-08
finished:
---

# ome-1821-dataset-case-ids — Translate a dataset's own question ids into Case ids

## Intent

A researcher who froze a split in dataset ids runs exactly those questions on our Benchmark
without our help. Case Preparation keeps each Case's dataset id with two parity hashes, the
Engine serves one lookup, and the SDK gets `sf.benchmarks.case_ids(...)`. The Case Digest,
published revisions and `limit=` / `cases=` runs do not change. Owner, 2026-12-08: "Unpark,
spec and plan, then build". This unit is the spec and plan step only.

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

- **Actual files:** spec, plan and this ledger (planning step).
- **Commits:** see branch `ome-1821-dataset-case-ids-spec`.
- **Gates:** docs only; no code gates run.
- **Deviations:** the hosted control plane has no benchmark assets, so the ticket's
  "read the sidecar at lookup time" was replaced by a committed table (spec D1, owner 2026-12-08).
