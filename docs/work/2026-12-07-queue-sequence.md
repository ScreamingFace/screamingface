---
ticket: OME-2058
stack: screamingface-engine
status: done
started: 2026-12-07
finished: 2026-12-07
---

# queue-sequence — keep the queue sequence of each accepted run

## Intent

PR 1 of the lost-run plan (OME-2058, spec D1). The broker already returns the stream sequence of
a publish acknowledgement; keep it per accepted run so a later sweep can ask the broker about
that exact message. No behaviour change.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/runner_queue.py`: `RunQueue.publish` returns the ack `seq`.
- `apps/screamingface-engine/src/screamingface_engine/adapters/queue_runner.py`: `_Scheduled.queue_seq`, `accepted_sequences()`.
- Tests: `tests/unit/test_run_queue_publish_sequence.py`, `tests/unit/test_queue_runner_accepted_sequences.py` (new); one test appended to `tests/integration/test_run_queue_publish_settles_nats.py`.

## Test plan

- publish returns the ack sequence; a timed-out publish still raises `PublishOutcomeUnknown`.
- the runner keeps the sequence beside the accept time; `accepted_sequences()` lists known sequences only; pruned with `_scheduled_at`; a run with unknown outcome has none.
- real NATS: a duplicate publish of one topic returns the first message's sequence.

## Acceptance

- all Engine gates green; real-broker test green; one existing test fake edited with owner approval.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** `runner_queue.py`, `adapters/queue_runner.py`, two new unit test files, one appended real-broker test, plus one approved line in `tests/unit/test_queue_drain_estimate_unclaimed.py` and its manifest `.claude/test-change-approvals/OME-2058.json`.
- **Commits:** see the PR.
- **Gates:** ruff check, ruff format, pyright, layering: pass. pytest: 14712 passed, 718 skipped, coverage 96.67%. Real broker (`nats:2.10-alpine`): 2 passed.
- **Deviations:** (1) The runner's queue protocol returns `int | None`, because about 20 existing test fakes return None and tests are append-only; `RunQueue.publish` itself returns `int`. (2) One existing fake returned a bare `object()` as the acknowledgement; it now returns an object with `seq` (owner approval 2026-12-07).
