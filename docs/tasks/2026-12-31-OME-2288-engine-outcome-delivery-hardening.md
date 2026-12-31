---
id: OME-2288
linear_url: https://linear.app/openmined/issue/OME-2288/harden-engine-candidate-outcome-delivery-writer-recovery-and-stall
status: Done
type: task
priority: high
labels: [screamingface-engine, bug]
parent: OME-2286
created: 2026-12-31
closed: 2026-12-31
---

# Harden Engine candidate outcome delivery, writer recovery, and stall detection

Put a limit on each attempt to publish, pull and settle a Candidate outcome, and make a stall
visible to an operator. There is no deadline from publish to settle: retries, redeliveries and a
prepared settlement may take longer.

- **Publishing (worker):** a 4.5 s budget for one publish, a reply inbox that leaks nothing, a
  deleted stream made again with the same checks as at startup, at most 4 retries at once, and a
  count of the outcomes that were refused for good.
- **Pulling (App):** the writer's consumer is probed every 5 s; a pull that has gone dead is bound
  again while the writer holds no outcome; a stall is logged and shown on `/metrics` as
  `screamingface_engine_outcome_writer_*`.
- **Writing (App):** one write at a time beside a reading pull. A failed outcome is parked by
  topic, so it does not hold back the others. `settle` and each queue call of a prepared
  settlement end in bounded time. Two counters tell when a Candidate was settled from its terminal
  frame alone, with no cost and no record.

Boundaries:

- This does not establish the cause of the incident in `OME-2286`, and it does not account for the
  credits charged during it. Both stay with `OME-2286`.
- Limiting the chart to one App replica is a separate change, once the values of each environment
  are confirmed.
- No database migration, and no change to the SDK or the wire format.

Spec: `docs/spec/2026-10-27-e5-p1-first-class-run.md`, R4 (amendment of 2026-12-31).
Ledger: `docs/work/2026-12-31-engine-outcome-delivery-hardening.md`.
PR: https://github.com/ScreamingFace/screamingface/pull/2587
