---
ticket: OME-2058
stack: screamingface-engine
status: in_progress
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

- **Actual files:**
- **Commits:**
- **Gates:**
- **Deviations:**
