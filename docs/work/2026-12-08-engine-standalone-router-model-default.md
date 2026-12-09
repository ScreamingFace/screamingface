---
ticket: OME-2151
stack: screamingface-engine
status: done
started: 2026-12-08
finished: 2026-12-08
---

# Standalone Router Model defaults

## Intent

Allow a standalone Router with Model synthesis, `quorum="all"`, and an authored default to complete a selected subset without opening the default branch. The selector still owns the choice to use the default.

## Planned changes

- Update `router_floor.py` and `router_join.py` to accept the selected panel and require the default slot to stay empty.
- Cover direct and inline execution in `test_router_subset_runtime.py` and `test_router_subset_default_runtime.py`.
- Record the exact test transition and link the work to its issue.

## Test plan

- Check selected success, selected member failure, ordinary default and no-selection paths against the existing records.
- Preserve the selected numeric-quorum refusal when a default is present and retain existing numeric-quorum behavior without a default.
- Reject a missing or populated default slot before publishing a Router record.
- Run the Engine checks on Python 3.12.

## Acceptance

- A selected panel never runs the authored default, including when a member fails.
- The default and no-selection paths keep their existing behavior and recorded results.

## Outcome

- **Actual files:** two Engine guards, two Engine test files, the test transition record, and the task and work records.
- **Commit:** `feat(engine): support authored defaults for standalone Router Model subsets`.
- **Checks:** 14,838 Engine tests passed, 724 skipped, 96.68% coverage on Python 3.12. The complete branch checks passed, including the protected test transition, lint, formatting, type checking, layering, and task status consistency.
- **Regression:** four numeric-quorum cases fail without the additional guard and pass with it. Existing fixtures remain byte-identical.
- **Deviations:** none.
