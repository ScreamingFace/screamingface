---
ticket: OME-2235
stack: screamingface-engine
status: in_progress
started: 2026-12-23
finished:
---

# engine-prepared-terminal-root-source -- App-written prepared terminals carry the run's root source

## Intent

A prepared root `GET` (Unit 6, `C14`) never gets a terminal frame from its worker: the App
commits the winning kind and appends the run's one terminal through
`QueueJobRunner.append_prepared_terminal`. That frame was built with the transport source
`/trace/<topic>`. Since OME-1607 a client ends a run only on a `Terminated` from the run's root
node, `/trace/<topic>/node/root` (`subjects.RUN_ROOT_NODE`): the child's `started` frame binds
that source, and later frames from any other source never end the run. The port already says
the appended frame is the run's own (root) frame, and the worker's own terminals for a started
delivery already use the root source. A reader that binds the root (the Studio run reader)
therefore waited forever on a prepared run that had already ended. This change builds the
App-written prepared terminal under the root source. Every App writer of a prepared terminal
(the outcome writer, a client stop and the orphan reaper, the queue failure writer, the lost
settlement sweep, and the repair sweep) appends through that one method, so one change covers
all of them. The event type, subject, time, sequence handling, and data stay as they are, and
no other frame changes source.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/adapters/queue_runner.py`:
  `append_prepared_terminal` builds its `TerminatedEvent` with
  `source_for(topic, RUN_ROOT_NODE)` (plus import and `WHY` docstring note).
- Three existing tests that pin the old transport source on an App-written prepared terminal
  change their expected source and `RUN_ROOT_NODE` import only (approved via
  `.claude/test-change-approvals/OME-2235.json`):
  `tests/unit/test_prepared_stops.py`, `tests/unit/test_prepared_get_sweep_stream.py`,
  `tests/unit/test_prepared_get_full_chain.py`.
- Two new unit test modules:
  `apps/screamingface-engine/tests/unit/test_prepared_terminal_root_source.py` (offline) and
  `apps/screamingface-engine/tests/unit/test_prepared_terminal_root_source_chain.py`
  (PostgreSQL 16 and NATS JetStream).
- `docs/tasks/2026-12-23-OME-2235-engine-prepared-terminal-root-source.md` and this ledger.
- Zero database schema changes or migrations; `URL4_CLOUD_ADVERTISED_CAPABILITIES` stays `[]`.

## Test plan

- `.claude/scripts/tests`, `check_mirror_status.py`, `check_loop_parity.py`, and
  `.claude/scripts/check_layering.py`.
- Dual-Python (`3.13.11` and `3.12.9`) focused offline unit tests covering root source on all
  six App writer paths, ordinary transport source controls, the three updated tests, and all
  `test_layering_*.py` modules.
- Full `repo` and `screamingface-engine` gates via `.claude/scripts/run_gates.py`
  (`UV_PYTHON=3.12.9`), verifying `.claude/test-change-approvals/OME-2235.json` passes the
  exact-blob test approval check.
- Live PostgreSQL 16 and NATS JetStream broker verification on
  `test_prepared_terminal_root_source_chain.py` (single root `started` matching terminal source
  and repair sweep root source) plus Linux CI on GitHub Actions.

## Acceptance

- Every App-written prepared terminal carries `source_for(topic, RUN_ROOT_NODE)`; nothing else
  about the frame changes.
- Ordinary frames (the cancel-before-claim tombstone, the worker's never-started terminal,
  notices, heartbeats, max-deliveries frames) keep the transport source.
- Only the three owner-approved existing tests change, matching exact blob hashes in
  `.claude/test-change-approvals/OME-2235.json`.
- Full gates, live broker verification, and Linux CI pass before merge.

## Outcome (fill at the end -- required before COMMIT)

- **Actual files:** 9 files total (`adapters/queue_runner.py`, 3 owner-approved modified Engine
  unit tests, 2 new Engine unit test modules, `.claude/test-change-approvals/OME-2235.json`,
  `docs/tasks/2026-12-23-OME-2235-engine-prepared-terminal-root-source.md`, and this ledger).
  Zero migrations or DDL changes.
- **Commits:** On branch `OME-2235-engine-prepared-terminal-root-source` over base
  `b39018a7928fcb139e11f32697212a8ee5a81bc9`.
- **Gates:** Verified offline via `.claude/scripts/run_gates.py` (`repo` and
  `screamingface-engine`, `UV_PYTHON=3.12.9`), `.claude/scripts/tests`,
  `check_mirror_status.py`, `check_loop_parity.py`, `.claude/scripts/check_layering.py`, and
  dual-Python (`3.13.11` / `3.12.9`) focused unit tests.
- **Deviations:** `test_prepared_terminal_root_source_chain.py` needs a live broker and
  PostgreSQL; the CI NATS job runs a fixed file list, so it skips in CI like the other
  real-broker prepared modules. Adding it to the workflow file list is outside this change.
  Pre-existing `adapters/max_deliveries.py` `publish_queue_failure` for ordinary runs still
  uses the transport source and is tracked separately.
