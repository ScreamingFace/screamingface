---
ticket: OME-1493
stack: scoreboard
status: in_progress
started: 2026-12-24
finished:
---

# Catalogue case counts and score indicators

**Current decision:** the approved follow-up below supersedes the original historical
saturation design and its initial validation. The final draft uses current scores.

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

## Approved follow-up — score indicator (24 December)

User approved replacing historical saturation with Near ceiling (>=0.9), Below 90%,
and explicit Not assessed; retain case counts and explain the rule in a tooltip.
Production audit found 24/50 Open verdicts already have best reproducible >=0.9.

Plan: replace draft summary saturation with score_status; select current registration
revision instead of saturation in the existing query; derive status from the eligible
community candidate, never historical references or imported scores. Engine-owned
registered revision + positive case count establish scope and the Engine CandidateResult
maximum-1 contract; absent scope or a score above 1 is not assessed. Negative penalty
scores remain below 90%. No schema migration. Update obsolete draft tests as required
by the approved replacement; retain privacy, eligibility, query count, invalid-count
and safe-rendering coverage. Test threshold, stale references, old revisions, partial
runs, absent/unsupported scores, imports, refresh and SSR/enhanced parity. Run gates,
CodeGraph review and real-data desktop/mobile light/dark checks.

### Follow-up outcome

- Replaced summary saturation with score_status and derived it from the readable
  current complete community candidate. No extra DB statements or schema changes.
- Always render Near ceiling / Below 90% / Not assessed with a rule tooltip; retain
  conditional case counts. Historical references remain separate.
- New contract tests failed first (missing score_status and old badge rendering).
  Focused SQLite: 69 passed, 46 PostgreSQL-only skips. SQLite+PostgreSQL: 113 passed,
  2 expected skips. Full scoreboard gates green against PR base a3cde3cb.
- CodeGraph traced catalog_rows -> summaries_from_rows -> homepage/summary and the
  unchanged current revision/count ranking filters; final diff reviewed against tests.
- Public snapshot: 102 cards, 63 Near ceiling, 33 Below 90%, 6 Not assessed (unscored).
  AGIEval SAT-English (no passage) now Near ceiling; EnigmaEval Below 90%.
  Desktop 1440x1000 and mobile 390x844, light/dark, paging, filter persistence,
  production destinations and no-JS all checked. No horizontal overflow/page errors.
- Local-only snapshot adapter uses the same score_status helper; production was not
  modified. Fresh screenshots are ignored under output/playwright/ome1493-score-*.png.
- Wisdom: simple three-state indicator, not scientific saturation; scope/scale guards
  avoid interpreting arbitrary legacy scores as percentages. No ranking or privacy changes.
- Test changes: owner-approved product replacement supersedes draft tests. The existing
  exact summary-field assertion is byte-pinned; its other assertions remain intact.
  Draft remains unmerged; independent review and CI are subsequent steps.

Repository gates also passed. AIR-Bench 2024 explicitly shows Not assessed in the
real-data preview when Has scores is unchecked.
