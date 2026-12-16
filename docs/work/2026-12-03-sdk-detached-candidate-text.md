---
ticket: OME-2129
stack: screamingface
status: done   # planned | in_progress | done | blocked
started: 2026-12-03
finished: 2026-12-07
---

# sdk-detached-candidate-text — the Client SDK text for a detached Run's Candidate deadline

## Intent

The Engine change of `OME-2085` lets a Candidate of a detached Run run until the Run's deadline
(up to 7 days), not for 16 hours at most. The SDK's README, docstrings, notebook `21_runs` and
CHANGELOG must say this, name the new failure code `worker_lost`, and name the limit of files in the gateway (16 h 20 min). This is PR 3 of `docs/plan/2026-12-03-detached-candidate-deadline.md` (the
plan and its spec are on the Engine branch `OME-2085-detached-candidate-deadline`).

## Planned changes

- `packages/screamingface/README.md`: the paragraph on a detached Run's deadline.
- `packages/screamingface/src/screamingface/client.py`: the `detach` docstring of `evaluate`, sync
  and async.
- `packages/screamingface/scripts/build_notebooks.py` and the rebuilt `examples/21_runs.ipynb`.
- `packages/screamingface/CHANGELOG.md`: one entry under `## Unreleased`.
- `packages/screamingface/tests/test_run_record_outcome.py`: one new test at the end.
- No error mapping: the SDK passes the Engine's code through (`_engine/run_record.py`).

## Test plan

- One new test at the end of `tests/test_run_record_outcome.py`: a Candidate `failed` with the
  code `worker_lost` raises with that code. It pins that the code reaches the owner unchanged.
  It passes from the start, because the SDK already passes codes through; it is a contract pin,
  not a failing test. (A new row in the old parametrized test would change an old test.)
- The notebook check (`scripts/check_notebooks.py`) passes with the rebuilt notebook.

## Acceptance

- The text is true for an Engine with `OME-2085` and says what an older Engine does.
- The SDK gates are green.
- This PR is opened only after the Engine's PR 2 is deployed, on the owner's word.

## Decisions log

- 2026-12-03: no error mapping is added (plan decision P5).

## Evidence

- The SDK passes a Candidate's `error_code` through: `_engine/run_record.py` `_failure`.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned: `README.md`, `src/screamingface/client.py` (two docstrings),
  `scripts/build_notebooks.py`, `examples/21_runs.ipynb` (rebuilt; no other notebook changed),
  `CHANGELOG.md`, `tests/test_run_record_outcome.py` (one new test at the end).
- **Commits:** one commit on the branch `sdk-detached-candidate-text` (see `git log`); not pushed.
- **Gates:** `uv run .claude/scripts/run_gates.py screamingface` green on 2026-12-03: append-only
  check, ruff check, ruff format, pyright, pytest with coverage, the two node tests, the notebook
  check, `uv build`, the distribution check.
- **Deviations:** the test is a new function, not a new row of the old parametrized test, so no
  old test changes. Status stays `in_progress`: the PR waits for the Engine's PR 2 and for the
  owner's word, and the issue is filed at PR-open.
- **Code review round (2026-12-03; owner: "yeah, do it"):**
  - "17 hours" was false. The gateway keeps the files for 58 800 s, which is 16 h 20 min
    (`apps/aigateway/src/aigateway/config.py`, `blob_scope_ttl_seconds`). The README, the
    CHANGELOG and this ledger say 16 h 20 min now.
  - The `worker_lost` text was too narrow. It now names both limits (16 h after the queue time,
    or the Run's deadline), says that the code is for every kind of run, and says that an older
    Engine reports `queue_expired` for this case.
  - The README names the start limit: a Candidate must start within 16 h of its queue time.
  - The docstrings and the notebook say what an older Engine does.
  - The new test covers the real path: the Engine stores a `worker_lost` Candidate with a bare
    `error_code` and no record (traced in `worker/supervisor.py` `_publish_terminal` and
    `runs/store.py` `settle`), which is the branch the test runs. No test was added.

## Close (2026-12-14)

- **PR:** #2306, merged 2026-12-07 as `55d0f64b6` (`Refs: OME-2129`). The PR opened after the
  Engine's deploy path opened (OpenMined/infrastructure#2692), on the owner's word.
- **Gates at push:** `run_gates.py screamingface` green after the rebase on main (one CHANGELOG
  conflict, both entries kept). The first push attempts failed on a load-sensitive timing test
  while another session ran gates on the same machine; it passed alone, and the next push was green.
- **Deploy:** the Engine with `OME-2085` (#2283) runs on dev (`main-19f8e9f`), staging and prod
  (`main-4169f44`) on 2026-12-14, so the text is true for the hosted Engine.
- **Linear:** `OME-2129` Done, with the close comment.
