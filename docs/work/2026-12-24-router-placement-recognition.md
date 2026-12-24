---
ticket: OME-2239
stack: screamingface-engine
status: done
started: 2026-12-24
finished: 2026-12-24
---

# Router placement capability recognition

## Intent

Recognize `router-placement-v1` only alongside `router-v1` in explicit Engine
configuration. Keep discovery empty by default. This is the configuration
step of the [Router plan](../plan/2026-11-16-router-recipe-extension.md),
sections 11 and 16, under [C12 and C14](../spec/2026-11-16-router-recipe-extension/contracts.md)
and [C18 and C19](../spec/2026-11-16-router-recipe-extension/contracts-placement.md).

## Planned changes

Under `apps/screamingface-engine/`:

- Extend the recognized set and dependency map in `src/screamingface_engine/config.py`.
- Update five obsolete refusal scenarios in `tests/unit/test_rest_capabilities.py`
  and `tests/unit/test_router_capabilities_config.py`.
- Add `tests/unit/test_router_placement_capability_config.py`.

## Test plan

Exercise the environment and direct settings across capability combinations
and orderings. Check local and App discovery, invalid inputs, no network,
token or scheduling side effects, and the hosted prepared-input guard.

## Acceptance

Placement requires only the Router base. Replay and prepared inputs remain
independent of placement. SyftHub has no dependency. E4c remains unknown,
the Run-end margin stays one hour, and no deployment setting changes.

## Outcome

- **Actual files:** As planned. The capability is recognized only when
  explicitly configured with the Router base. The default remains empty.
- **Commits:** None yet.
- **Gates:** The new tests initially produced 36 failures and 36 passes.
  Focused checks then passed 224 tests with 4 skips. Engine lint, format,
  type and layering checks passed on both interpreters. Python 3.12.9:
  17,804 passed, 1,316 skipped. Python 3.13.3: 17,805 passed, 1,315
  skipped. Both reported 95.28% coverage. On this branch,
  `run_gates.py screamingface-engine --base 54c9f97cb` passed all checks
  including append-only via `.claude/test-change-approvals/OME-2239.json`.
  Repository checks passed.
- **Deviations:** None.
