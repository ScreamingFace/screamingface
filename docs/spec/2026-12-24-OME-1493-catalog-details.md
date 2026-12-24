# Case counts and current score indicators on benchmark cards

Approved by the user on 24 December after inspecting production data. This replaces
the earlier draft's historical saturation badges, whose reference scores were stale.

## Behavior

- Add case_count and score_status to /v1/benchmarks/summary, /v1/homepage and initial
  homepage HTML. Do not expose saturation in this draft summary contract.
- Positive safe-integer counts come from the current registered Benchmark. Missing
  or invalid counts remain hidden.
- Always render one neutral badge: Near ceiling for >=0.9; Below 90% for <0.9;
  Not assessed when no eligible score or compatible current scope is available.
- Assess only benchmarks with a nonempty registered revision and positive case count.
  These are Engine-owned seed fields; the Engine CandidateResult contract has maximum
  score 1 and leaderboard scores are higher-is-better. Legacy boards without those
  fields have no established scope/scale. Scores above 1 also remain Not assessed.
  Negative penalty scores (e.g. HealthBench) are below 90%.
- Use the existing readable, complete, current-revision community top candidate.
  Published references and optional imports never determine the badge. A registration
  change immediately changes eligibility; no caching.
- Tooltip states the >=90% rule, current revision and score maximum of 1. Not assessed
  explains that an eligible score and supported current scope/scale are required.
  This is a score indicator, not scientific benchmark saturation.
- Keep the compact wrapping facts row after description and before best score.
  Server HTML and enhanced cards agree; absent/unknown status means Not assessed.

## Boundaries

No changes to ranking, fusion ordering, search, Has scores, paging, attribution,
Engine data, full board APIs, reference scores or board-page metadata. No extra DB
queries, migration, dependency or cache. This is the catalogue slice of OME-1493.

## Validation

SQLite/PostgreSQL: exact threshold, stale references, old revisions, partial/unreadable
candidates, refresh, absent registration, incompatible scores, imported-only results,
privacy and constant query count. Structural HTML/DOM: all states, valid/invalid counts,
tooltip and old-response fallback. Public-data desktop/mobile light/dark and no-JS preview.
