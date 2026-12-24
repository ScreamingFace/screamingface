---
ticket: OME-1493
stack: scoreboard
status: in_progress
started: 2026-12-24
finished:
---

# Conditional catalogue details

## Intent

Finish OME-1493's catalogue slice: show the current benchmark case count and known
saturation on homepage cards without extra requests, empty fields or placeholders.
The user approved this scope on 24 December after board-page PR #2469 merged.

## Planned changes

- Extend the existing catalog projection and BenchmarkSummary with two optional fields.
- Render a compact facts row in both main.js cards and home_pages.py HTML; use portal tokens.
- Add API, server HTML and Node DOM regressions and register new gates explicitly.
- Update the issue mirror with this slice, preserving the earlier delivered work.

## Test plan

RED first: current registered count rather than submission/historical count; known,
unknown and absent saturation; malformed optional metadata; unchanged privacy,
ranking, filter, ordering and bounded query count; hydrated and no-JS cards agree.
Run all scoreboard gates, trace affected callers with CodeGraph, and inspect local
desktop/mobile previews in light and dark with representative public and sparse data.

## Acceptance

Only positive integer counts and known open/saturated verdicts appear. No empty row
when both are missing. No new query, per-board request, cache, migration or dependency.
Existing score/holder display and browsing behavior remain intact. Information is
available in initial HTML as well as after client rendering.

## Outcome

- **Actual files:** catalog.py adds two optional summary fields and selects the two
  existing columns; home_pages.py and main.js render equivalent conditional facts;
  portal.css uses neutral semantic tokens. New Python/Node tests and explicit CI/card
  registration. The sole existing-test edit is the approved exact-key extension,
  pinned in `.claude/test-change-approvals/OME-1493.json`.
- **Commits:** prepared as `feat(scoreboard): show catalogue case counts and saturation`.
- **RED/GREEN:** summary field and server-card tests failed before implementation;
  three of four new Node tests failed for missing facts. Corrected the new integration
  fixture's required first_seen_at and the new DOM test's existing legacy-link expectation.
  Focused Python suite: 89 passed, 69 PostgreSQL cases skipped without a database.
- **Gates:** full `run_gates.py scoreboard --base a3cde3cb07b5cd9357f28620f52fa0d57246329d`
  passed: approved test transition, ruff/format, pyright, full pytest/coverage and
  every registered Node command. Query-count tests still require exactly two summary
  statements at 1 and 86 boards. Separate local PostgreSQL/SQLite run of the new
  details and existing summary tests: 58 passed, two expected PostgreSQL skips
  (arbitrary-text score and invalid nullable JSON/numeric storage).
- **Self-review:** CodeGraph traced catalog_rows → summaries_from_rows → both API
  responses and initial HTML, plus benchmarkFacts → benchmarkCard. Manually checked
  catalog.js's dynamic call. No actionable defect found in the approved scope.
  This is a self-review, not an independent review loop.
- **Browser:** desktop 1440×1000 and mobile 390×844, light/dark, with a 24 December
  public snapshot and explicitly labelled sparse fixtures. Confirmed facts, search,
  nine-card paging, session filter persistence, no page errors/overflow, and zero
  additional API requests after bootstrapping. JavaScript disabled: all 102 public
  cards include their current case count. Screenshots remain local in output/playwright.
- **Size:** compact JSON for the 102 public summary rows grows from 145,204 to
  149,150 bytes (+3,946); 102 usable counts and 83 known verdicts. This measures the
  payload increase, not a latency benchmark.
- **Preview:** http://localhost:9302/ ; sparse fixture page:
  http://localhost:9302/preview-sparse.html . No production writes or evaluations.
- **Deviations:** none. No migration, dependency, cache, Engine change or extra query.
  Draft review/CI/merge remain pending; keep the issue open.

## Wisdom review

Two existing scalar columns are enough; no provenance document or per-board request
is fetched. Validation drops only unusable optional display values and never derives
a verdict from score. Both renderers use the same normalized fields and escaping.
The API addition is backward-compatible for consumers ignoring new fields; the
existing exact-field test was changed only after explicit user approval.
