---
ticket: OME-2058
stack: screamingface-engine
status: planned
started: 2026-12-02
finished:
---

# queue-lost-run-reconcile — find an accepted run the queue will never start

## Intent

On 2026-11-28 two production runs were accepted and never started (GitHub #2107). The Engine
cannot tell a run that waits for a slot from one the queue will never deliver. This unit adds a
check that finds such a run, logs and counts it, and gives it one outcome. Spec:
`docs/spec/2026-12-02-queue-lost-run-reconcile.md` (draft, awaiting owner approval).

## Planned changes

- Spec only so far. Code files are listed in the plan, after the spec is approved.

## Test plan

- See the spec, section 7. The broker assumptions in section 6 are tested first.

## Acceptance

- See the spec, section 8.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:**
- **Commits:**
- **Gates:**
- **Deviations:**
