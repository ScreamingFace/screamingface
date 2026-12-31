---
ticket: OME-2288
stack: screamingface-engine
status: done
started: 2026-12-31
finished: 2026-12-31
---

# engine-outcome-delivery-hardening -- limits on each step of Candidate outcome delivery

## Intent

A Candidate's outcome carries its exact cost and its record. A worker publishes it to a stream, and
one writer in the App settles it. When it does not arrive in time, the Candidate is settled from its
terminal frame alone, with no cost and no record, and the Client then reports `run_result_lost` for
a Run the Engine calls `complete`. Reading that path for `OME-2286` found several faults that could
lose or hold back outcomes without a sign: a pull that returned nothing for good, a failed write
that held back every later one, publishes and writes without a time limit, and awaited replies that
were never forgotten. This unit limits each attempt and makes a stall visible. It sets no deadline
from publish to settle.

It does not establish which fault, if any of these, caused the incident in `OME-2286`.

## Planned changes

All paths are under `apps/screamingface-engine/` unless they start at the repository root.

- **Publishing:** `adapters/nats_pub_ack.py` (new), `adapters/candidate_outcomes_jetstream.py`,
  `adapters/memory.py`, `worker/outcome_retry.py`, `worker/metrics.py`, `worker/loop.py`.
- **Pulling:** `candidate_outcomes.py`, and new `outcome_flow.py`, `outcome_delivery.py` and
  `adapters/outcome_pull.py`.
- **Writing:** `runs/consumer.py`, `runs/store.py`, `runs/store_core.py`, `runs/registry.py`,
  `runs/prepared_inputs.py`, `runs/prepared_outcomes.py`, `runs/driver.py`, `runs/wiring.py`,
  `app.py`, and new `runs/parked_outcomes.py`, `runs/bounded_transaction.py`,
  `runs/frame_fallback.py`, `runs/writer_alarm.py`, `runs/writer_metrics.py`.
- **CI:** `.github/workflows/screamingface-engine-tests.yml` runs
  `tests/unit/test_outcome_writer_broker.py` in both real-broker steps.
- **Tests:** 15 new test modules and one shared double (`tests/unit/stub_nats.py`). Four existing
  modules change: `test_outcome_retries.py`, `test_supervisor_outcome_retry.py` and
  `test_worker_prepared_wiring.py` gain tests, and a helper of `test_run_wiring.py` takes the new
  argument. The changed helper signatures in the last two are pinned by
  `.claude/test-change-approvals/OME-2288.json`.
- **Docs:** R4 of `docs/spec/2026-10-27-e5-p1-first-class-run.md`, the `OME-2288` mirror in
  `docs/tasks/`, and this ledger.
- No database migration, and no change to the SDK, the wire format or the chart.

## Test plan

- **Publishing:** a refused publish leaves no awaited reply; one budget covers the connect, the send
  and the acknowledgement; a deleted stream is made again with startup's checks; a permanent refusal
  is not retried; a drain tries every waiting outcome.
- **Pulling:** a dead pull is bound again; a quiet stream, a paused writer and a writer that holds an
  outcome are not; the alarm fires within its limits and ends only on a commit or an empty stream.
- **Writing:** a failed topic holds back no other; one topic keeps its order; nothing is acked before
  its commit; a write that hangs ends and gives its connection back; one slow extension causes no
  second delivery of the others.
- The cases that depend on the broker's own behaviour run against a real NATS server.

## Acceptance

- One publish, one ordinary `settle` and each queue call of a prepared settlement have a limit of
  their own, and no outcome is acked before its commit. A prepared settlement as a whole, and the
  way from publish to settle, have none.
- A dead pull recovers without a restart, and a stall is reported after the windows R4 names.
- No assertion that exists at `176fc5cee` is weakened or removed.
- The repository, mirror, chart and Engine gates pass, and CI is green.

## Outcome (fill at the end -- required before COMMIT)

- **Actual files:** as planned, plus `runs/store_driver.py`, `runs/store_expiry.py`, and
  `tests/unit/test_run_transaction_context.py` for the remaining 8 `in_transaction(CONNECTION)`
  migrations onto `bounded_transaction()`.
- **Commits:** squash-merged into `main` as `4af7f87c6ebc29b9e449860c8a86ba8063fb18ca` (PR #2587,
  `2026-12-31T19:34:52Z`) from `fix/outcome-delivery-hardening` over `176fc5cee`:
  - `93b0137bf` retry run outcomes in bounded time without leaking replies
  - `cc2b274a1` bind a dead outcome pull again and report a stalled writer
  - `57717ac24` refuse in recovery what an outcome publish refuses elsewhere
  - `75e85d838` write outcomes one at a time beside a reading pull
  - `92fb6af93` keep the outcome writer's alarm true and its replies bounded
  - `1b049763e` date the outcome writer's stall alarm from the rise itself
  - `566d6014d` keep one slow extension from expiring the outcomes beside it
  - `24d1e3388` record the approved test helper signatures
  - `6cacadb62` record outcome delivery limits and drop the replica pin
  - `36d64ea66` keep a lost connection from staying a Run task's current one
- **Gates:**
  - At `36d64ea66` (final PR #2587 head): pre-push Engine gate (Python 3.12), `run_gates.py repo`,
    `check_mirror_status.py`, `tests/unit/test_run_transaction_context.py` (35 passed), and
    containerized PostgreSQL 16 Run/prepared suites (1,963 passed, 23 skipped for no NATS) passed.
  - All 17 CI checks on PR #2587 (`36d64ea66`) passed (0 failed, 2 skipped Preview jobs), including
    Engine tests (Python 3.12/3.13, real NATS, Helm render), E2E Replay, CodeQL, Mirror status, and
    Preview engine image.
  - Reused from `6cacadb62` (no chart/schema changes since): `helm lint` and
    `verify_chart_wiring.py` (193/193).
  - Reused from `566d6014d` (no broker/alarm/extension changes since): both real-broker CI lists
    against NATS 2.10 (149 and 135 passed, none skipped).
- **Deviations:**
  - This ledger, the task mirror and the R4 amendment were written after the code, not before it.
  - `75e85d838` also limited the chart to one App replica, with a test. Both are taken out again: a
    limit in the schema would fail the upgrade of any environment that sets more, so it is a
    separate change once those values are confirmed. This does not make more than one App replica
    supported: the order of one topic's outcomes is kept within one App process only.
  - Outcomes of different topics may be written in another order than they were published in.
  - The stall alarm may come early in the two cases R4 names. That affects the log line and the
    `stalled` gauge, never a write, an ack or a pull.
  - Not verified: behaviour on a deployed environment.
