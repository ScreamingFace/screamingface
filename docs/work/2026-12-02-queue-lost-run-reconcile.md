---
ticket: OME-2058
stack: screamingface-engine
status: done (PR 2 open; PR 3 not started)
started: 2026-12-02
finished:
---

# queue-lost-run-reconcile — find an accepted run the queue will never start

## Intent

On 2026-11-28 two production runs were accepted and never started (GitHub #2107). The Engine
cannot tell a run that waits for a slot from one the queue will never deliver. This unit adds a
check that finds such a run, logs and counts it, and gives it one outcome. Spec:
`docs/spec/2026-12-02-queue-lost-run-reconcile.md` (decisions of 2026-12-07 in section 5).

## Planned changes

PR 1 (merged, #2298): `RunQueue.publish` returns the stream sequence;
`QueueJobRunner.accepted_sequences()`.

PR 2 (this branch, `OME-2058-lost-run-sweep`), all under `apps/screamingface-engine/`:

- `src/screamingface_engine/lost_runs.py` (new, control plane): the pure verdict function and
  `LostRunSweeper` (cadence `tick_for_grace(unclaimed_run_warn_s)`, no client needed).
- `src/screamingface_engine/runner_queue.py`: `BucketReading.delivered_stream_seq` (default 0,
  `compare=False`); `RunQueue.message_subject(seq)` (None when not found) and
  `RunQueue.bucket_reading(subject)` (one bucket consumer, None when unbound).
- `src/screamingface_engine/adapters/queue_runner.py`: pass-throughs, the ownership probe on
  `url4.runown.<topic>`, and `fail_lost_run(topic)` publishing `Terminated(failed, queue_lost)`
  through a helper shared with `MaxDeliveriesAdvisor._publish_failure`.
- `src/screamingface_engine/adapters/max_deliveries.py`: `_publish_failure` delegates to the
  shared helper; behaviour and log text unchanged.
- `src/screamingface_engine/app.py`: `_install_lost_run_sweeper`; the counter registration.
- `src/screamingface_engine/metrics.py`: `screamingface_engine_queue_lost_runs_total{reason}`.
- `.claude/scripts/check_layering.py`: `lost_runs` is control plane.
- `.github/workflows/screamingface-engine-tests.yml`: the new integration file in both lists.

## Test plan

- `tests/unit/test_lost_runs_policy.py` (new): one test per verdict-table row, plus grace,
  frame skip, decided once, no sequence, no client, the race re-checks.
- `tests/unit/test_lost_runs_wiring.py` (new): install conditions, grace and tick.
- `tests/unit/test_queue_metrics.py` (append): the counter with its `reason` label.
- `tests/integration/test_lost_runs_nats.py` (new, real NATS): message_gone, consumer_forgot,
  NAK'd waits, saturated bucket waits.

## Acceptance

- See the spec, section 8. No waiting run is failed.

## Outcome (fill at the end — required before COMMIT)

- **Actual files (PR 2):** as planned, plus `tests/unit/test_lost_runs_queue_reads.py` (the
  `RunQueue` and `QueueJobRunner` reads, no broker) and an ownership-probe case in
  `tests/integration/test_lost_runs_nats.py`.
- **Commits:** `6306ee98b` (spec, plan, ledger), `f1f2f441a` (the sweep), and this outcome.
- **Gates:** ruff check, ruff format --check, pyright (0 errors), check_layering (OK), pytest
  14778 passed / 723 skipped, coverage 96.68%. Real broker (nats:2.10-alpine): the 5
  `test_lost_runs_nats.py` tests, `test_max_deliveries_advisory_nats.py` and
  `test_run_queue_publish_settles_nats.py` all PASSED, none skipped; the autoscaler's
  `test_runner_demand_nats.py` and `test_queue_unclaimed_depth_nats.py` still pass.
- **Deviations:**
  - `RunQueue.message_subject(seq) -> str | None` instead of `message_exists(seq) -> bool`: the
    verdict must compare the sequence with the consumer of the bucket the message is on, and
    the App does not keep a run's bucket. One consumer read per run (`bucket_reading`), not one
    per bucket shared with the demand sampler.
  - An ownership probe (`url4.runown.<topic>`, no side effects) before the failure. Without it a
    run can be failed while it starts: a worker whose start outlasts `ack_wait` (launch is
    bounded at about 80 s, `ack_wait` is 60 s) has its redelivered copy acked away as a
    duplicate by another pod, so the message is gone while the run has no frame yet.
  - `fail_lost_run` lets ANY frame stand (a StartedEvent too), stricter than the advisor's
    terminal-frame rule. The publish itself is shared (`publish_named_failure`); the advisor's
    behaviour is unchanged and its tests untouched.
  - `BucketReading.delivered_stream_seq` is `compare=False`: the autoscaler's broker tests
    compare whole readings, and the delivered sequence is a position, not demand.
  - The integration file was written after the unit-tested code (unit tests were RED first).
- **Review fixes (PR #2302, 2026-12-07):**
  - BLOCKER fixed: "the run has a frame" is read on the raw subject
    (`JetStreamPublisher.has_any_frame`, `QueueJobRunner.has_any_frame`); `last_frame` is
    unchanged. The failure is written with `publish_first` (`Nats-Expected-Last-Subject-
    Sequence: 0`, the `_append_once` mechanism), so the broker refuses it over any frame. The
    reviewer's repro went from `lost_total {'message_gone': 1}` and a second terminal frame to
    `lost_total` all 0 and one frame.
  - The ownership probe is unknown when the App's control client is down before or after the
    request (`ControlClient.is_disconnected`); a stalled worker loop is a documented limit.
  - One consumer read per bucket per sweep (memoised in `sweep()`).
  - One run's unexpected error is logged with its topic and does not stop the sweep.
  - A worker-side test binds the App's `b""` probe to the real `_handle_ownership`.
  - Deviation: the sweep and `QueueJobRunner` prefer `has_any_frame` / `publish_first` when the
    source or publisher has them and fall back to `last_frame` / the plain append otherwise,
    because this PR's existing test fakes (append-only) do not implement them. The real
    `QueueJobRunner` and `JetStreamPublisher` always have both. `_install_lost_run_sweeper`
    logs nothing when not installed, like its neighbours.
- **Review fixes, round 2 (PR #2302, 2026-12-09):**
  - Case 2 fixed: a probe whose control connection dropped in flight is unknown even when it is
    back at the timeout (`ControlClient.interruptions`, nats-py `disconnected_cb`); real-NATS test
    `test_lost_runs_probe_blip_nats.py` reads `message_gone: 1` without the fix, 0 with it.
  - Case 3 fixed: a CLOSED control client is not "disconnected", so the probe redials.
  - The raw tail read raises `QueueReadError` on any JetStream error but not-found (500/503).
  - Docstring: a busy bucket defers `consumer_forgot`. Spec: reasons are `message_gone` and
    `consumer_forgot` only.
  - Case 1 fixed (owner decision 2026-12-09): after the probe the verdict is re-read fresh and
    the failure is written only for the same reason; the one approved edit is that test's call
    list. Real-NATS `test_lost_runs_recreated_consumer_nats.py` reads `consumer_forgot: 1`
    without the fix, 0 with it (nats 2.10 and 2.12). The round-trip window left is documented.
  - Checked: a JetStream 5xx on the raw tail read now takes each worker caller's existing
    `QueueReadError` path, as a transport timeout did; no worker fix needed.
- **Review fixes, round 3 (PR #2302, 2026-12-09):**
  - "No responders" across a control-connection interruption is unknown, like a timeout: after
    a reconnect it can arrive before a worker has re-subscribed. Two unit tests (unknown across
    an interruption, still "not held" on a steady connection).
  - The real-broker CI job now runs `test_lost_runs_probe_blip_nats.py` and
    `test_lost_runs_recreated_consumer_nats.py`, in both the run step and the skip check.
  - Gates: ruff, pyright 0 errors, layering OK, unit 14669 passed / 551 skipped. The broker
    tests were not rerun locally this round; CI runs them.
- **Residual risk:** a worker that cannot answer the ownership probe (an old build, or one cut
  off from the broker) while it starts a run whose copy was acked away reads as holding
  nothing. Documented in the `lost_runs.py` docstring.
