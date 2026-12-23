---
ticket: OME-2234
stack: screamingface-engine
status: in_progress
started: 2026-12-23
finished:
---

# engine-control-guard-prepared-counters -- worker stop of an exited child and prepared terminal counters

## Intent

A worker keeps a finished child in its registries until the child's terminal frame is published
and its queue message is acked. A stop request (`url4.runctl.<topic>`) landing in that window
previously called `terminate()` on a reaped process. `asyncio` raises `ProcessLookupError`
there, which escaped the control loop into the worker's shared `TaskGroup` and cancelled every
sibling run on the worker. The drain path already guarded the same call. This change gives both
paths one shared guard: an exited child receives `b"ok"` with no signal and no `_cancelled` mark
so the supervisor preserves the exit's own classification, while a live child is stopped as
before.

This change also adds two label-free Prometheus counters for prepared root `GET`s (`C14`), read
at scrape time:

- `screamingface_engine_prepared_proposal_unbound_total`: a terminal proposal naming an admission
  the topic's `GET` does not hold (no row, a marker, another admission, or a `GET` gone by its
  commit).
- `screamingface_engine_prepared_terminal_mismatch_total`: a prepared terminal append that finds
  a terminal of another kind already ending the stream (`timed_out` normalized to `failed`).

Neither counter changes the committed winner, HTTP answer, or append outcome. Zero database
schema changes or migrations.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/worker/loop.py`: extract
  `_terminate_child(proc)` (skip when `proc.returncode is not None`; suppress
  `ProcessLookupError`), shared by `_handle_control` and `_drain`; `_handle_control` replies
  `b"ok"` with no signal or `_cancelled` mark for an exited child.
- `apps/screamingface-engine/src/screamingface_engine/runs/prepared_outcomes.py`:
  `unbound_proposals`, incremented only after both store answers when a proposal with an
  `admission_id` finds no committed kind.
- `apps/screamingface-engine/src/screamingface_engine/runs/prepared_stops.py`: move `KINDS` from
  `prepared_outcomes.py`, add `terminal_mismatches` and `observe_terminal(appended, found)`.
- `apps/screamingface-engine/src/screamingface_engine/ports.py`:
  `IdentityAwareJobRunner.observe_prepared_terminals(observe)` with a no-op default.
- `apps/screamingface-engine/src/screamingface_engine/adapters/queue_runner.py`: store the
  observer and pass `on_terminal` to `append_next` only when observed.
- `apps/screamingface-engine/src/screamingface_engine/adapters/jetstream.py`: optional
  `on_terminal` callback on `append_next`, invoked with the `TerminatedEvent` from the existing
  tail read before returning `AppendOutcome.TERMINAL_PRESENT` (no second tail read, no new
  `AppendOutcome`).
- `apps/screamingface-engine/src/screamingface_engine/runs/prepared_wiring.py`: bind
  `stops.observe_terminal` and publish/withdraw `state.prepared_outcomes`.
- `apps/screamingface-engine/src/screamingface_engine/metrics.py` and `app.py`: register
  `_PreparedCollector` (absent while unwired, zero `prometheus_client` imports outside
  `metrics.py`).
- 6 new unit test modules under `apps/screamingface-engine/tests/unit/`,
  `docs/tasks/2026-12-23-OME-2234-engine-control-guard-prepared-counters.md`, and this ledger.
  Zero existing tests modified; `URL4_CLOUD_ADVERTISED_CAPABILITIES` remains `[]`.

## Test plan

- `.claude/scripts/tests`, `check_mirror_status.py`, `check_loop_parity.py`, and
  `apps/screamingface-engine/scripts/check_layering.py`.
- Dual-Python (`3.13.11` and `3.12.9`) focused offline unit tests covering exited-child stop
  survival, sibling survival, exit classification, unbound/mismatch counters, `on_terminal` tail
  read, collector registration, and all `test_layering_*.py` modules.
- Full `screamingface-engine` and `repo` gates via `.claude/scripts/run_gates.py`
  (`UV_PYTHON=3.12.9`).
- Live PostgreSQL 16 and NATS JetStream broker verification on the 3 new real-broker modules
  (`test_worker_control_exited_child_nats.py`, `test_jetstream_append_found_terminal.py`,
  `test_prepared_counters_pg_nats.py`) plus Linux CI on GitHub Actions.

## Acceptance

- Full `screamingface-engine` and `repo` gates pass with zero existing tests modified, zero
  migrations/DDL changes, and `URL4_CLOUD_ADVERTISED_CAPABILITIES` remaining `[]`.
- Real-broker worker stop and prepared counter tests pass locally and Linux CI
  (`EventStream conformance (real NATS)`, `test (3.12)`, `test (3.13)`) passes before merge.

## Outcome (fill at the end -- required before COMMIT)

- **Actual files:** 17 files total (9 modified Engine source files, 6 new Engine unit test
  modules, `docs/tasks/2026-12-23-OME-2234-engine-control-guard-prepared-counters.md`, and this
  ledger). Zero existing test, migration, or DDL changes.
- **Commits:** On branch `OME-2234-engine-control-guard-prepared-counters` over base
  `7e50feaee44a7d7119f28af345586cde736c1fd6`.
- **Gates:** Verified offline via `.claude/scripts/run_gates.py` (`screamingface-engine` and
  `repo`, `UV_PYTHON=3.12.9`), `.claude/scripts/tests`, `check_mirror_status.py`,
  `check_loop_parity.py`, `check_layering.py`, and dual-Python (`3.13.11` / `3.12.9`) focused
  unit tests.
- **Deviations:** `test_worker_control_exited_child_nats.py`,
  `test_jetstream_append_found_terminal.py`, and `test_prepared_counters_pg_nats.py` require a
  live broker (`URL4_CLOUD_TEST_NATS_URL` / `URL4_CLOUD_TEST_PG=1`); the CI NATS job runs a fixed
  file list, so those 3 real-broker modules skip in CI like `test_jetstream_append_outcome.py`.
  Adding them to the workflow file list is outside this change.
