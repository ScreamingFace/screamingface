---
ticket: OME-1243
stack: screamingface
status: planned   # planned | in_progress | done | blocked
started: 2026-12-20
finished:
---

# OME-1243 — Score locks for two imported Benchmarks, from one paid recording

## Intent

Give the imported Benchmarks their first score locks in CI: one free-text Benchmark
(`inspect-paws`) and one multiple-choice Benchmark (`inspect-commonsense_qa`), 50 Cases each,
recorded once by the owner and replayed for free afterwards. This unit is the spec stage and,
once approved, the preparation half (PR 1). The paid recording is the owner's; blessing is PR 2.

Spec: `docs/spec/2026-12-20-ome-1243-imported-board-goldens.md` (draft, not approved).

## Planned changes

- Spec stage only so far. Files for PR 1 are named in the plan, which is not written yet.

## Test plan

- To be written in the plan, after the spec is approved.

## Acceptance

- Spec approved by the owner in plain words; then a plan; then PR 1.

## Log

- 2026-12-20: owner asked to decide what to develop next; OME-1243 chosen (the only High
  ticket left in the Benchmark Support scope; its blocker OME-1237 is Done).
- 2026-12-20, owner decisions (quiz): the corrective-loop clause is dropped; the Candidate is
  one cheap model.
- 2026-12-20: spec drafted from a read of origin/main at `18b90a976`. Nothing was prepared,
  run or recorded.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:**
- **Commits:**
- **Gates:**
- **Deviations:**
