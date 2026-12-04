---
ticket: OME-2001
stack: scoreboard
status: done   # planned | in_progress | done | blocked
started: 2026-12-04
finished: 2026-12-04
---

# scoreboard-revision-notes — the leaderboard stores each revision's note and serves it

## Intent

PR 2 of 3 for OME-2001. PR 1 (#2218) made the Engine serve `revision_notes`, one short line per
revision id saying what changed. The scoreboard ignores the key today. This unit stores each note
on that revision's own record in the board's revision table (`benchmark_revisions`, the board's
append-only list of every revision it has served) and returns it from the revisions API. Two
rules come from the review of PR 1: a deploy that sends no note keeps the stored one, so a
revision and its note stay on the page even if the Engine later drops them; and the seed job
flags a Benchmark whose current revision has older revisions on the board but no note. The page
(PR 3) is out of scope.

## Planned changes

- `apps/scoreboard/src/scoreboard/scores/migrations/0028_benchmark_revision_note.py`: one
  nullable `note` column, no backfill (stack rule S1).
- `apps/scoreboard/src/scoreboard/scores/models/benchmark_revision.py`: the `note` field.
- `apps/scoreboard/src/scoreboard/scores/revisions.py`: `usable_revision_note`, writing notes
  onto existing rows, the unnoted-current check, `note` on `RevisionSummary`.
- `apps/scoreboard/src/scoreboard/seed.py`: read `revision_notes` from the catalogue, refuse it
  from deployment configuration, write the notes after registration, report the flag.
- Tests: `tests/unit/test_revision_notes_seed.py`, `tests/unit/test_migration_0028_benchmark_revision_note.py`.
- `docs/tasks/2026-11-23-OME-2001-revision-notes.md`: mirror line for PR 2.

## Test plan

- Catalogue reader: notes carried keyed by id; an Engine with no key seeds as before; an unusable
  note (blank, two lines, over the bound, not text, a bad key) costs that note only.
- Seed: the current and a previous row get their notes; an id the board has no row for is never
  created; a deploy without notes keeps them; changed text replaces; `first_seen_at` never moves.
- Configuration: a configured entry carrying notes is refused.
- Flag: reported for a Benchmark with an older revision and no note on its current one; not for a
  noted one, a Benchmark with one revision, or a configured row without a revision.
- API: the revisions list returns each revision's note, null when none.
- Migration: every existing row keeps a NULL note.

## Acceptance

- Every note the Engine serves for a revision the board has lands on that revision's row and is
  served by the revisions API.
- A deploy never erases a stored note, and a missing current note is named in the deploy log.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned.
- **Commits:** `fb350b4dd` feat(scoreboard): store each revision's note and serve it with the
  revision list; this ledger close-out.
- **Gates:** relevant tests only, per the owner's rule: 151 passed in 12 files (the 2 new ones plus
  the seed, catalogue, revisions route, revision store, revision review, backfill guard, 0024
  migration and model files); ruff and pyright clean on the touched files. On `main` the new seed
  tests fail at collection and both migration tests fail. 8 of 8 hand-made mutants of the new code
  caught (no mutation tool is set up in the scoreboard).
- **Deviations:** (1) the `tortoise-dev` companion skill (mandatory in the card) is not installed
  on this machine; the migration follows the repo's own pattern (#2007's 0026, the 0015 to 0017
  precedent). (2) The deploy-time flag is a WARNING line in the seed log, never a failed deploy:
  a missing line of prose must not stop a scoreboard release (my call, stated in the PR).

### Revision-note review follow-up

The seed job now commits each benchmark and its revision notes in one transaction. If a
write fails, the previous revision and its notes remain visible until a successful retry.
Only public boards warn about missing notes. The SDK's local registry startup now copies
current and historical notes into the same seed data that the hosted scoreboard receives.

The three regression tests failed on `ea277b446` and passed with the fixes. The focused
suites passed on SQLite (121 tests), PostgreSQL (26 tests), and the SDK (86 tests). Both
MedXpert notes matched the Engine catalogue through the local revisions API.
