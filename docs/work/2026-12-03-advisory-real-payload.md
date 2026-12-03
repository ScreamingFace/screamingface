---
ticket: OME-2058
stack: screamingface-engine
status: done
started: 2026-12-03
finished: 2026-12-03
---

# advisory-real-payload — fail the run a real max-deliveries advisory names

## Intent

GitHub #2107: two production runs stayed `scheduled` for hours. One part of the cause is now
measured. When the queue gives up on a run, the App should publish `Terminated(failed)`. It
never does on a real broker: the max-deliveries advisory of NATS 2.10 carries `stream_seq`
and no message body, and `topic_of_advisory` reads `message.data`, so it returns None and the
handler does nothing, with no log line. This unit makes the handler read the queue message by
its sequence, and log what it did. Owner approval: 2026-12-03, "Fix it now". The wider
lost-run check stays in its own draft spec.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/adapters/max_deliveries.py` — read
  `stream_seq`, fetch the queue message, decode its topic; one log line per advisory.
- `apps/screamingface-engine/tests/unit/test_max_deliveries_real_advisory.py` (new).
- `apps/screamingface-engine/tests/integration/test_max_deliveries_advisory_nats.py` (new).

## Test plan

- Unit: an advisory in the real shape (no `message` key) fails the run it names; a message
  that is gone publishes nothing and logs the sequence; an unreadable body publishes nothing;
  a read error publishes nothing; an advisory with no sequence publishes nothing.
- Integration (real NATS): exhaust a message's deliveries, take the advisory the broker
  publishes, and the handler fails that run.
- Existing tests stay unchanged.

## Acceptance

- A real max-deliveries advisory leads to `Terminated(failed, max_deliveries)` on the run.
- Every advisory leaves one log line: failed, or why not.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, plus `.github/workflows/screamingface-engine-tests.yml` (the new real-broker test joins the conformance job and its skip check) and the docs/tasks mirror.
- **Commits:** see the PR.
- **Gates:** ruff check, ruff format, pyright, layering: pass. pytest: 14453 passed, 689 skipped, coverage 96.68%. The new integration test passed against a local `nats:2.10-alpine` (server 2.10.29).
- **Deviations:** `topic_of_advisory` stays as a first try for a payload that embeds the message, because existing tests pin it and tests are append-only. Not done here: a durable record of advisories missed while the App is disconnected (draft spec D3). The production NATS version was not checked.
