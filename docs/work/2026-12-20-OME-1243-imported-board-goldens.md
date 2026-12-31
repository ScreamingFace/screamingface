---
ticket: OME-1243
stack: screamingface
status: in_progress   # planned | in_progress | done | blocked
started: 2026-12-20
finished:
---

# OME-1243 — Score locks for two imported Benchmarks, from one paid recording

## Intent

Give the imported Benchmarks their first score locks in CI: one free-text Benchmark
(`inspect-paws`) and one multiple-choice Benchmark (`inspect-commonsense_qa`), 50 Cases each,
recorded once by the owner and replayed for free afterwards. This unit is the spec stage and,
once approved, the preparation half (PR 1). The paid recording is the owner's; blessing is PR 2.

Spec: `docs/spec/2026-12-20-ome-1243-imported-board-goldens.md` (approved 2026-12-24).

## Planned changes

- PR 1: see `docs/plan/2026-12-24-ome-1243-imported-board-goldens.md`, steps 1 to 6.

## Test plan

- New contract tests in `tests/e2e/test_imported_board_contracts.py` (10 cases, default lane); the e2e lane's two new cases skip with the named reason.

## Acceptance

- The e2e lane lists both Benchmarks as skipped for missing fixtures; all SDK gates green; the replay lane in CI stays green.

## Log

- 2026-12-20: owner asked to decide what to develop next; OME-1243 chosen (the only High
  ticket left in the Benchmark Support scope; its blocker OME-1237 is Done).
- 2026-12-20, owner decisions (quiz): the corrective-loop clause is dropped; the Candidate is
  one cheap model.
- 2026-12-20: spec drafted from a read of origin/main at `18b90a976`. Nothing was prepared,
  run or recorded.
- 2026-12-24: owner approved the spec and the build of PR 1 (quiz: "Approve, build PR 1").
- 2026-12-24: merged origin/main (`f7fc45cd4`). Prepared both bundles into a scratch folder and
  listed the Benchmarks of a local Engine synced with the `inspect` extra: both are served, so
  no harness change. Contract tests written first: 6 of 10 failed (ids not registered, CI step
  absent), then 10 passed after the change.

## Outcome (fill at the end — required before COMMIT)

PR 1 only; the unit stays in progress until PR 2.

- **Actual files:** new `packages/screamingface/tests/e2e/test_imported_board_contracts.py`,
  `tests/e2e/fixtures/candidates/ministral-3b.model.json`, `tests/e2e/IMPORTED-BENCHMARKS.md`;
  changed `tests/e2e/test_boards.py`, `tests/e2e/fixtures/slice_snapshot.py`,
  `.github/workflows/screamingface-e2e-replay.yml`; approval
  `.claude/test-change-approvals/OME-1243.json`; plan, spec, mirror.
- **Commits:** one, "test(screamingface): OME-1243 put two imported Benchmarks under the replay
  guard".
- **Gates:** `run_gates.py screamingface` all green on 2026-12-24 (append-only check with the
  owner's approval of the two test-file edits, ruff, format, pyright, pytest with coverage,
  both node tests, notebooks, build, distribution).
- **Deviations:** the owner commands are in a new `IMPORTED-BENCHMARKS.md`, not in
  `README.md`: the append-only check has no approval path for a changed `.md` under `tests/`.
  No new Engine stack: the `inspect` extra already serves both Benchmarks.
- **Not verified:** a Case run end to end (needs the paid recording); the model id on
  OpenRouter; the recording's cost; stelint (the repo has no stelint config).
