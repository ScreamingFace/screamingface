---
ticket: OME-2233
stack: screamingface
status: in_progress
started: 2026-12-23
finished:
---

# sdk-prepared-stream-stopped-cancelled -- A prepared Router call stopped on its events is `cancelled`

## Intent

A standalone `sf.Router` call that reads a prepared input (a bound definition or a prepared
question) can learn its outcome from the capability's events instead of the root answer: after a
`202`, an Engine `503 start_unconfirmed`, or an answer lost after the send. Previously, every
terminal other than `succeeded` read there became `ExecutionError(code="execution_failed")`,
including a `stopped` terminal. On a call that reads a prepared input, the Engine appends the
topic's terminal frame only for its durable terminal decision (`C14`; `runs/prepared_stops.py`
appends the committed kind), so a `stopped` frame reports a committed stop: the same outcome the
pending `GET` reports as `409` with `code: cancelled`, which the SDK already raises as
`ExecutionError(code="cancelled", permanent=True)` with the may-have-billed wording. This change
gives the events path the same code for that one case, so callers observe one outcome for one
stop whichever way the answer arrives. Ordinary calls, and `failed` and `timed_out` terminals on
any call, keep `execution_failed`.

## Planned changes

- `packages/screamingface/src/screamingface/_engine/topic_events.py`: `recover(..., prepared=)`
  and `_terminal_failure(status, *, prepared)`; a prepared call's `stopped` terminal raises
  `ExecutionError(code="cancelled", permanent=True)` with fixed SDK text (may have run and been
  billed; asking again would run it again), no HTTP status, no frame code or message, and
  `retryable=False`. Every other non-`succeeded` terminal keeps `execution_failed`.
- `packages/screamingface/src/screamingface/_engine/inline_router.py`: pass the call's
  `by_reference` flag to both recoveries, plain (`_recovered`) and recorded (`_recorded`,
  including a terminal already held by the capture reader).
- `packages/screamingface/tests/test_router_prepared_stream_stopped.py`: new 12-test module
  covering prepared `202` and `503 start_unconfirmed`, capture/replay (reader-held and
  post-reader stops), unchanged `failed`/`timed_out`, and unchanged ordinary `stopped`.
- `docs/spec/2026-11-16-router-recipe-extension/contracts-entry.md`: amend the C13 failure table
  to name the prepared `stopped` case alongside the unconfirmed-stream row.
- `docs/tasks/2026-12-23-OME-2233-sdk-prepared-stream-stopped-cancelled.md` and this ledger.
- Zero changes to existing tests, `packages/screamingface/tests/public_surface_snapshot.json`,
  the Engine, or URL4.

## Test plan

- Focused dual-Python (`3.12.9` and `3.13.11`) `pytest` across
  `tests/test_router_prepared_stream_stopped.py`, `tests/test_router_answer_recovery.py`,
  `tests/test_router_prepare_standalone.py`, and `tests/test_router_prepare_root_answers.py`.
- Full `packages/screamingface` gate suite via `run_gates.py screamingface` (`UV_PYTHON=3.12.9`)
  covering append-only test check, `ruff check`, `ruff format --check`, `pyright --extra
  notebook`, full `pytest --cov=screamingface --cov-fail-under=95`, Node tests, notebook checks,
  `uv build`, and distribution check.
- Repository gates via `run_gates.py repo`, `check_mirror_status.py`, `check_loop_parity.py`, and
  `.claude/scripts/tests`.

## Acceptance

- A prepared call whose events end `stopped` raises `ExecutionError(code="cancelled",
  permanent=True)`, not retryable, with no HTTP status and no frame text, after exactly one root
  `GET`, across plain, capture, and replay calls.
- Ordinary calls and `failed`/`timed_out` terminals keep `execution_failed`.
- Existing tests and `tests/public_surface_snapshot.json` remain byte-unchanged
  (`test_router_answer_recovery.py` blob `bd28e582`, `public_surface_snapshot.json` blob
  `09f33f9a`).

## Outcome (fill at the end -- required before COMMIT)

- **Actual files:** 6 files total:
  `docs/spec/2026-11-16-router-recipe-extension/contracts-entry.md`,
  `packages/screamingface/src/screamingface/_engine/inline_router.py`,
  `packages/screamingface/src/screamingface/_engine/topic_events.py`,
  `packages/screamingface/tests/test_router_prepared_stream_stopped.py`,
  `docs/tasks/2026-12-23-OME-2233-sdk-prepared-stream-stopped-cancelled.md`, and this ledger.
- **Commits:** On branch `OME-2233-sdk-prepared-stream-stopped` over base `981fb331c9d43fd8ad969d5c47e639b5572bd3a0`.
- **Gates:**
  - `run_gates.py screamingface --base 981fb331c9d43fd8ad969d5c47e639b5572bd3a0` (`UV_OFFLINE=1 UV_PYTHON=3.12.9`): ALL GATES GREEN (10/10 gates passed).
  - Focused `pytest -q` (`test_router_prepared_stream_stopped.py`, `test_router_answer_recovery.py`, `test_router_prepare_standalone.py`, `test_router_prepare_root_answers.py`): `69 passed` on both Python `3.12.9` and `3.13.11`.
  - `.claude/scripts/tests`: `143 tests OK`.
  - `check_loop_parity.py`: OK.
  - `check_mirror_status.py` and `run_gates.py repo --base 981fb331c9d43fd8ad969d5c47e639b5572bd3a0`: verified prior to commit.
  - Protected blobs unchanged: `test_router_answer_recovery.py` (`bd28e582`), `public_surface_snapshot.json` (`09f33f9a`).
- **Deviations:** `recover(..., prepared=)` defaults to `False` because an existing test (`tests/test_router_answer_capture_reader.py:159`) calls `recover` directly without it; both production callers pass `by_reference`.
