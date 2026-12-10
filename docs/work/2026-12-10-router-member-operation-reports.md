---
ticket: OME-2181
stack: screamingface-engine
status: in_progress
started: 2026-12-10
finished:
---

# Router member operation reports

## Intent

Include executed Router subset members in Engine benchmark results so readers can see each recorded member's output, finish reason, and accounting.

## Planned changes

- Update Router panel traversal in `apps/screamingface-engine/src/screamingface_engine/benchmarks/operation_outputs.py`.
- Add `apps/screamingface-engine/tests/unit/test_router_subset_member_operations.py`.
- Add the issue mirror.

## Test plan

- Verify recorded operations for selected members in Model and Vote subsets.
- Verify that unselected members remain absent and ordinary member iterations are unchanged.
- Run the complete local Engine gates.

## Acceptance

The report includes a separate operation for each selected member with a recorded call. The stored result schema stays unchanged.

## Outcome

- Updated the operation projection and added one regression file and one issue mirror.
- The new tests against the previous writer failed in the five selected-member cases, as expected. The ordinary member-iteration control passed.
- The offline lockfile check and all local Engine gates passed on Python 3.12.9: lint, formatting, typing, layering, append-only tests, and pytest with coverage. On the original base, 514 focused tests also passed on each of Python 3.12.9 and 3.13.3.
- Dedicated Inspect/PDF and real NATS jobs were outside the local test configuration.
