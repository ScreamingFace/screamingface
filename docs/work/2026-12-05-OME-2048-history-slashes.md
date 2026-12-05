---
ticket: OME-2048
stack: scoreboard
status: done
started: 2026-12-05
finished: 2026-12-05
---

# Run history for recipe names containing slashes

## Intent

Make existing run-history links load the exact recipe name, including embedded slashes.

## Planned changes

- Add a query alias to the existing history handler in routes/leaderboard.py.
- Update portal/spec.js and its two fixture suites; append exact-name page coverage.
- Append route regressions in tests/unit/test_leaderboard_routes.py.
- Record the specification, plan and Linear mirror.

## Test plan

Reproduce the reported name returning 404 before changing the route. Exercise spaces,
parentheses, repeated/leading/trailing slashes, literal percent escapes, Unicode and a
name ending in /history. Check distinct-name isolation, existing links, missing boards
and recipes, and private-board owner/non-owner/anonymous access. Run scoreboard gates.

## Acceptance

Existing encoded links return only the named recipe's submissions. Existing public and
private history behavior, response schemas and adjacent routes remain intact.

## Outcome

- **Actual files:** routes/leaderboard.py adds a query-based alias for the existing handler;
  portal/spec.js uses it. Python route coverage is appended, two portal fixture suites
  are updated with a scoped exact-blob approval, and four page cases are appended.
- **Commits:** this unit's commit, `fix(scoreboard): resolve history for recipe names containing slashes`.
- **Gates:** all scoreboard gates green against a513de1e0cbfc21d37ae20d94b8c1154d62e2520:
  append-only guard, Ruff lint/format, Pyright, full pytest with the 80% coverage floor,
  all prescribed portal suites. Mirror-status gate green. Focused API suites: 109 passed;
  focused page suites: 13 passed. PostgreSQL-specific tests need CI's database.
- **Reproduction:** before the fix, the reported name and other slash cases returned 404;
  initial regressions had 10 failures and 4 passes. Spaces/parentheses alone already worked.
- **Review:** CodeGraph indexed an exact copy of scoreboard source/portal (124 files).
  Traced get_spec_history → list_for_spec → _served_submission_rows: benchmark, exact
  recipe and private owner filtering precede limits. Manually followed benchmark.js's
  link and spec.js's dynamic fetch (the JS graph did not resolve that alias). Checked
  route registration and imported-history overlap; no open findings in the final change.
- **Browser:** actual local app, synthetic data, 1440×1000 and 390×844, light/dark.
  The existing table link returned HTTP 200 and rendered three expected rows. Ordinary,
  literal %2F and external-results/... recipe names also rendered their own histories.
  Screenshots kept locally under output/playwright/ome2048-*.png, outside the PR.
  Automated browser closed; local preview remains at http://127.0.0.1:9286/benchmarks/ifeval/.
- **Deviations:** use a query alias rather than a greedy path capture, which would shadow
  imported-result history. Legacy path routes remain unchanged. No migration or new dependency.
- **Wisdom check:** seven routing lines and one caller change reuse the existing handler,
  avoiding duplicate privacy, serialization and pagination logic. Linear stays In Progress
  pending review/merge; this implementation unit is complete.
