# queue-lost-run-reconcile — plan

Status: approved by the owner 2026-12-07 for PR 1 and PR 2; PR 3 not started.
Spec: `docs/spec/2026-12-02-queue-lost-run-reconcile.md` (decisions of 2026-12-07 in section 5).
Ticket: OME-2058 (GitHub #2107). Stack: `screamingface-engine`.
Already merged: #2251 (`d0242fa55`), the advisory handler reads the real payload.

Three PRs, in this order. Each is one worktree from `origin/main`, tests first, all Engine
gates green, and merges only with the owner's OK. PR 2 needs PR 1. PR 3 is independent.

All paths below are under `apps/screamingface-engine/`.

## PR 1 — keep the queue sequence of each accepted run (spec D1)

No behaviour change. It only keeps a number the broker already returns.

Tests first:

- `tests/unit/test_run_queue_publish_sequence.py` (new): `RunQueue.publish` returns the
  publish acknowledgement's stream sequence; a publish whose outcome is unknown still raises
  `PublishOutcomeUnknown`.
- `tests/unit/test_queue_runner_accepted_sequences.py` (new): `QueueJobRunner` keeps the
  sequence beside the accept time, `accepted_sequences()` returns it per topic, and it is
  pruned together with `_scheduled_at`. A run whose publish outcome was unknown has no
  sequence and is absent from the mapping.
- `tests/integration/test_run_queue_publish_settles_nats.py` (append): a duplicate publish of
  the same topic returns the first message's sequence.

Code:

- `src/screamingface_engine/runner_queue.py`: `publish` returns `int` (the `seq` of the ack).
- `src/screamingface_engine/adapters/queue_runner.py`: `_Scheduled` gains `queue_seq: int | None`;
  new `accepted_sequences() -> dict[str, int]`.

## PR 2 — the sweep that finds and fails a lost run (spec D2, D4, D5, Q1–Q3)

Tests first:

- `tests/unit/test_lost_runs_policy.py` (new), no broker, one test per row:

  | Broker reads | Verdict |
  |---|---|
  | message not found | lost, `message_gone` |
  | found, sequence above the consumer's delivered sequence | waiting |
  | found, at or below delivered, `num_ack_pending > 0` | waiting |
  | found, at or below delivered, `num_ack_pending = 0` | lost, `consumer_forgot` |
  | any read raises | unknown; nothing published |
  | bucket has no consumer yet | waiting |

  Also: a run under the grace is not read at all; a run with any frame is skipped; a lost run
  is decided once; a run with no kept sequence (accepted before PR 1 deployed, or publish
  outcome unknown) is skipped; a run that already ended gets no second terminal frame.
- `tests/unit/test_lost_runs_wiring.py` (new): the sweep is installed only when the job runner
  is a queue runner that reads buckets and the grace is above 0; it uses
  `unclaimed_run_warn_s` and `tick_for_grace`; it runs with no client attached.
- `tests/unit/test_queue_metrics.py` (append): `screamingface_engine_queue_lost_runs_total`
  with a `reason` label.
- `tests/integration/test_lost_runs_nats.py` (new, real NATS, added to the CI conformance
  list and its skip check):
  - publish, ack without running, sweep reports `message_gone` and the run reads failed;
  - exhaust the deliveries, sweep reports `consumer_forgot`;
  - a NAK'd message that waits for redelivery is reported waiting;
  - a saturated bucket with a healthy queue yields no lost run (the 2026-09-28 decision).

Code:

- `src/screamingface_engine/lost_runs.py` (new, control plane, beside `unclaimed.py`): the
  verdict function and `LostRunSweeper`. It imports no adapter; it reaches the queue through
  a small protocol. Add it to `.claude/scripts/check_layering.py`.
- `src/screamingface_engine/runner_queue.py`: `BucketReading` gains `delivered_stream_seq`
  (a shared type: the autoscaler ignores the new field); new `RunQueue.message_exists(seq)`,
  where not-found is `False` and a transport failure raises `QueueReadError`.
- `src/screamingface_engine/adapters/queue_runner.py`: pass-through for `message_exists`, and
  a method that publishes `Terminated(failed, queue_lost)` through the same terminal-check
  path `MaxDeliveriesAdvisor._publish_failure` uses (the first real outcome stands).
- `src/screamingface_engine/app.py`: `_install_lost_run_sweeper`, same shape as
  `_install_unclaimed_run_warner`.
- Metrics collector: the counter.
- Log, once per lost run: topic, wait in seconds, reason. No queue internals in client text.

One simplification against spec D2: the sweep does not look up the D3 record. The advisory
handler already fails an exhausted run by itself, and `consumer_forgot` catches the same
state from the consumer when the advisory was missed. So the sweep reports two reasons,
`message_gone` and `consumer_forgot`.

Limits written into the module docstring: single replica; runs accepted before an App
restart are not checked (Q3).

## PR 3 — a durable record of "the queue gave up" (spec D3)

Tests first:

- `tests/unit/test_max_deliveries_durable.py` (new): the advisor declares a stream on the
  advisory subject and reads it through a durable consumer; a handled advisory is acked; one
  that fails with a read error is not acked and comes back.
- `tests/integration/test_max_deliveries_advisory_nats.py` (append): an advisory published
  while the advisor is not connected is handled after it connects.

Code:

- `src/screamingface_engine/adapters/max_deliveries.py`: `_serve` declares stream
  `<queue stream>-giveups` (file storage, 24 h `max_age`, replicas as the queue) on the
  advisory subject and consumes it with a durable pull consumer instead of the core
  subscription. `_handle` is unchanged.
- `src/screamingface_engine/subjects.py`: the stream and consumer names.

To confirm before PR 3 is written: that the production NATS account lets the App create a
stream on `$JS.EVENT.ADVISORY.>`. It worked on `nats:2.10-alpine` with no accounts
configured. This needs someone with access to production to check; no production access is
used by this plan.

## Not in this plan

- The autoscaler counting 2 running runs while 8 slots were busy.
- Closing the loss points themselves (subscription re-bind, NAK of surplus fetches).
- Any change to `ack_wait`, `max_deliver` or replicas.

## Close-out

Per PR: ledger outcome, `docs/tasks` mirror, board event. OME-2058 closes after PR 3, or
earlier if the owner decides the autoscaler finding moves to its own ticket.
