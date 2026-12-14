---
ticket: OME-2176
stack: scoreboard
status: done
started: 2026-12-14
finished: 2026-12-14
---

# OME-2176 — Keep partial benchmark runs out of Latest submissions

## Intent

Only select recent fusion submissions that meet their benchmark revision's known
case count. Capture completeness and pricing completeness describe different facts
and must not hide a finished evaluation.

## Planned changes

- Add regression coverage for underfilled runs, backfill to four results, revision
  scope, missing case counts, incomplete capture/pricing and existing totals/privacy.
- Add the applicable case count to the existing narrow activity projection and
  filter before the four-result selection, without per-board reads or a migration.
- Update the prior test that explicitly expected a one-case partial run in Latest
  submissions; record the contract change authorized by the user's OME-2176 request.
- Spec, plan, task mirror, test-change manifest and local preview evidence.

## Test plan

Reproduce with a one-case fusion on a ten-case benchmark. Run SQLite and PostgreSQL
regressions when available, full scoreboard gates, CodeGraph-assisted self-review,
and a local desktop/mobile light/dark preview with mixed complete/partial fixtures.

## Acceptance

- Known underfilled runs cannot occupy a Latest submissions slot.
- Older complete runs fill available slots in existing chronological order.
- Historical revisions use their own recorded size, not today's size.
- Unknown sizes retain existing behavior; no claim of verified completeness.
- Cost/capture status and failed grades do not substitute for case coverage.
- Totals, ranks, record semantics, privacy and API response shape remain unchanged.

## Outcome

Implemented against `72e4c53d6`. Commit: `fix(scoreboard): omit partial runs from latest submissions`.
The production change is confined to `homepage_data.py`: join the revision's case
count into the existing history projection, then filter before selecting four
readable fusions. No storage or response schema changes. Added the regression
module to the explicit PostgreSQL CI job.

Validation:

- RED on the old implementation: 8 failures, 16 passes, 24 PostgreSQL skips in the
  new module. Failures demonstrated partial runs occupying slots and the count
  boundary/revision/initial-HTML mismatch.
- Focused new and existing homepage tests: 110 passed across SQLite and PostgreSQL.
- Required scoreboard gates: all green (Ruff check/format, Pyright, full pytest
  with the unchanged coverage floor, and every portal Node test command).
- Full named PostgreSQL CI regression command: 538 passed, 2 skipped. Local
  PostgreSQL 14.19; CI uses PostgreSQL 17. The new module is explicitly included.
- Mirror-status check and `git diff --check`: passed.
- CodeGraph traced both changed functions through the shared homepage assembler
  to API and initial HTML. Checked the diff and tests for revision boundaries,
  constant query count, unique revision joins, privacy, totals and record history.
  Self-review found no further issue; this was not an independent-agent review.
- Production-rendered local before/after fixture at port 9295: a newer 20/541-case
  run disappears and the fourth full run fills its slot; totals remain five.
  Inspected desktop 1440x950 and mobile 390x844 in light/dark themes. The existing
  mobile table scrolls horizontally; the document has no horizontal overflow.
  Preview and screenshots are temporary local artifacts, not committed fixtures.

Validation setup corrections: the first attempt ran the entire SQLite-oriented
suite with PostgreSQL configured and used a SQL_ASCII temporary database. Its
failures came from SQLite-only corruption SQL and database encoding. Re-ran the
normal full gate without that override and the workflow's named PostgreSQL subset
against a UTF8 database; both passed. No tests or gates were weakened.

Wisdom review: one small query projection and selection predicate suffice. Tests
assert returned identities, boundaries and preserved totals. The one changed old
test explicitly encoded the bug; its exact-blob manifest records the user's
authorized contract transition. No new dependencies, exception swallowing, type
escapes, secrets or public fields. Privacy revalidation stays in place.

Limits: no reporter submission ID was supplied, so the reproduction is controlled.
Unknown sizes retain prior behavior, and historically inferred case counts retain
their existing uncertainty. This fix does not establish new completeness evidence.
Ticket remains open for PR review and deployment.
