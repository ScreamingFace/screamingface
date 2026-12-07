---
ticket: OME-2071
stack: scoreboard
status: in_progress
started: 2026-12-03
finished:
---

# Homepage activity

## Intent

Show recent public fusion submissions and site totals on the homepage. First resolve
the ticket's four design decisions with local HTML comparisons requested by the owner.

## Planned changes

- Local `.docs/ome-2071-mocks/` HTML comparisons using the portal's existing assets.
- Read API: scores/homepage*.py, routes/catalog.py and shared catalogue projection.
- UI: portal/homepage.js, homepage.css, index.html, catalog.js and card attribution in main.js.
- Tests: homepage API, portal renderer and owner-approved visible-search contract; scoreboard gate card and CI.

## Test plan

- Exercise both options for search, identity, author total and card content.
- Inspect desktop and phone layouts in light and dark themes; check keyboard search,
  score filtering, horizontal table scrolling and absence of external requests.

## Acceptance

- Eight selectable mock variants, clearly labelled as illustrative data.
- Each pair changes only the decision being compared; full-page previews available.
- Production behaviour remains untouched until the design decisions are settled.

## Outcome

- **Actual files:** read DTOs and service in scores/homepage*.py; shared catalogue projection;
  /v1/homepage route; homepage HTML/CSS/JS and holder rendering; API and browser tests;
  explicit local/CI test registrations; spec, plan, task mirror and test-change manifest.
- **Commit:** feat(scoreboard): show homepage activity and site totals (this implementation).
- **Gates:** run_gates.py scoreboard --base da6706ef3 — ALL GATES GREEN. Includes lint,
  formatting, Pyright, full pytest with >93% aggregate coverage, all registered Node suites,
  and the append-only check. Only the owner-approved search-disclosure contract changed.
- **PostgreSQL:** homepage + existing catalogue suites: 90 passed, 2 SQLite-only skips.
- **Browser:** actual local app, synthetic data, 1440px desktop and 390px phone, light/dark.
  Search, empty search, paging, filter persistence, table scrolling, currency, benchmark
  links and UTC timestamp tooltips checked. No unexpected API fan-out or browser errors.
- **Review:** CodeGraph traced homepage callers, final privacy checks, shared catalogue,
  identity serializer, reproduction-cost helper and card renderer. A second integration
  pass caught and fixed benchmark-link labels and cost formatting; regression tests added.
- **Performance:** local SQLite, 86 boards / 1,720 submissions, 10 measured requests:
  catalogue median 14.9 ms / 12,724 bytes; homepage 72.3 ms / 19,827 bytes. Synthetic,
  in-process measurements, not production predictions. No response caching added.
- **Wisdom:** reuses existing ranking/classification/cost/identity/snapshot rules; no schema,
  migration or dependency changes. Author totals require a compact census of retained public
  submissions; metadata and costs are read in newest-first batches of 64. Historical record
  tags derive from retained eligible submissions. These reads grow with submission volume.
- **Deviations:** benchmark links open the current board so an unregistered historical
  revision cannot create a dead link. Scores held by solo models credit their actual holder.
  Private-flip filtering can shorten the four-row snapshot until the next request.
- **Review status:** implementation complete; draft review and remote CI pending. No merge.

Screenshots and temporary measurement data remain local; preview screenshots attached to
Linear. Local implementation preview: http://127.0.0.1:9211/.

## Accepted review corrections — 3 December

Ownership and fix authorization were verified by the coordinator. Work stayed in this
PR's worktree; no external comments, pushes or PR-state writes were made. Stacked locally
on OME-2074 / PR #2235 at `1dd471bfd41130c2c3c09083b9d893af6745ef3a`; the readable-pages
branch was not edited. This dependency must be reflected in the eventual PR base.

| Confirmed finding | Correction and evidence | Status |
| --- | --- | --- |
| Homepage rank ignored eligible imported rows (fusion 0.60 reported #1 below an eligible 0.75 baseline). | Reuse the baseline store's current-scope eligibility in one bulk query for recent public boards; count strictly higher imports, preserving community-first ties. SQLite/PostgreSQL regressions cover higher imports, ties, unreviewed exclusions and revoked scope. New-best history and totals still use community submissions. | Fixed locally |
| The merged homepage embedded summary data but then fetched `/v1/homepage` again. | The HTML route reads one homepage snapshot, renders the existing initial cards/no-script continuation and embeds that same public response. Catalogue and activity consume it once. HTTP regressions cover both routes, summary equivalence and privacy; JavaScript regression observes zero additional requests. | Fixed locally |

- CodeGraph index was synced in this worktree's `apps/scoreboard`. Traces corroborate
  `home_pages.homepage → scores.homepage → ranked_scores → _baseline_to_schema` and
  the reused catalogue/visibility path. Final visibility remains the last database await.
- `run_gates.py scoreboard --base 1dd471bfd41130c2c3c09083b9d893af6745ef3a`: **ALL GATES
  GREEN**, including byte-exact approved test transitions, lint, formatting, Pyright,
  aggregate coverage and all seven Node commands. Full pytest: **2,467 passed, 180
  skipped, 3 smoke tests deselected, 40 warnings; 93.20% coverage** (80% required).
  The PostgreSQL-required skips are exercised by the separate CI lane below.
  `uv lock --check --offline` also passed.
- Exact PostgreSQL CI command from `scoreboard-tests.yml`, one process on disposable
  local PostgreSQL: **462 passed, 2 skipped, 2 deprecation warnings**. The two skips are
  intentionally SQLite-specific checks. Targeted homepage/readable-page checks:
  **73 passed**; baseline comparison checks: **48 passed** (separate processes).
- Registered Node commands: **10, 10, 8, 10, 4, 7, 278 passed**, respectively; zero
  failures/skips. The registration intentionally executes search-toggle cases twice.
- Validation limitations encountered and resolved: sandbox denied the initial local
  PostgreSQL connection; an escalated run succeeded. An extra ad hoc invocation mixing
  SQLite readable-page fixtures before PostgreSQL baseline fixtures produced **47
  failures / 74 passes** from the pre-existing ORM executor-cache dialect collision.
  Those readable-page fixtures are absent from the PostgreSQL CI lane; its exact
  same-process selection passes. No required check was waived or weakened.
- Initial proof script and detailed local logs are in `/tmp/leaderboard-ux-review/`.
  The coordinator validated the actual application at http://127.0.0.1:9235/ with
  synthetic mixed data at 1440px/390px in both themes: zero extra `/v1` requests,
  nine initial cards, search and 13-card continuation, no document overflow, and
  the 0.71 cascade correctly at rank 4 below 0.92/0.83 community and 0.75 imported
  results. Desktop-light and mobile-dark screenshots were visually inspected.
  Fresh independent review rounds remain the coordinator's next step.

## Accepted review correction, round 2 — retained non-finite ranks

- Independent review reproduced an existing board row containing positive infinity
  serialized as a null score. A later zero-score fusion is displayed second on the
  board but was ranked first by the homepage's finite-only candidate projection.
- Homepage rank now uses the board display's numeric sort key: retained non-finite
  values sort as zero, with the original community order retained for ties. Eligible
  imports still precede strictly lower scores. Recent readable activity and historical
  records continue to exclude non-finite values; malformed score/provider values remain
  omitted from homepage ranks. No board API, renderer or bootstrap behavior changed.
- Added six cases on each database backend covering positive and negative infinity next
  to zero, negative and positive finite scores, with an eligible import. Assertions compare
  homepage ranks to actual rendered board ranks and separately retain malformed-provider
  tolerance. The original reviewer reproduction now reports homepage #2 = board #2.
- Updated CodeGraph traces confirm `current_ranks → displayed_score → _candidate_score`;
  the current `board_content._rows` source confirms null-as-zero stable ordering.
- All scoreboard gates green against the same #2235 base. Full pytest: **2,473 passed,
  186 PostgreSQL-required skips, 3 smoke tests deselected, 40 warnings; 93.21% coverage**.
  Exact PostgreSQL CI invocation: **474 passed, 2 SQLite-only skips, 2 warnings**.
  Seven Node commands: **10, 10, 8, 10, 4, 7, 278 passed**, zero failures or skips.
- During test development, the first fixture attempted the board read after injecting
  malformed providers and encountered its existing validation error (six test failures).
  The final regression establishes actual board ranks before that unsupported board input,
  then verifies the homepage's existing tolerance. Required gates were rerun and passed;
  no board contract or required check was changed.
- Local logs: `/tmp/leaderboard-ux-review/round2-gates-final.log`,
  `round2-gate-details-final.log`, `round2-ci-postgres.log`, `round2-repro.log` and
  `round2-codegraph.log`. Source/tests frozen for the coordinator's fresh review rounds.

## Accepted review correction, round 3 — linked-board windows

- Independent review found a boundary mismatch with 49 positive model scores, a recent
  fusion at -0.5 and a trailing negative-infinity model. The linked board fetches only
  the first 50 community candidates before decoding: its fusion is #50. The homepage
  considered the trailing row as a zero during display sorting and incorrectly said #51.
- Homepage rank now applies the same first-50 community window before decoding and
  display ordering, then publishes a rank only within the merged first 50 displayed
  rows. Eligible imports may displace a submission beyond that window, leaving its
  rank null. An unreadable candidate consumes its original window slot; decoding does
  not refill the window. No detailed-board API/renderer or request fan-out changed.
- Eight cases on each database backend cover actual board API/HTML boundaries with
  finite, non-finite and malformed-provider tails, imported displacement, and no refill
  after decoding an unreadable candidate. Before the fix, the SQLite boundary selection
  produced **6 failures, 2 passes, 8 PostgreSQL skips**; all final cases pass.
- CodeGraph traces and source corroborate `_build_leaderboard_query`'s `limit(top_n)`,
  the browser's `top=50`, the server renderer's final 50-row merge, and the corrected
  homepage ordering. The existing public snapshot, final privacy check and bulk imported
  eligibility read remain unchanged.
- All scoreboard gates green against the same #2235 base. Full pytest: **2,481 passed,
  194 PostgreSQL-required skips, 3 smoke tests deselected, 40 warnings; 93.21% coverage**.
  Exact PostgreSQL CI invocation: **490 passed, 2 SQLite-only skips, 2 warnings**.
  Seven Node commands: **10, 10, 8, 10, 4, 7, 278 passed**, zero failures or skips.
- Local evidence: `/tmp/leaderboard-ux-review/round3-red.log`, `round3-sqlite.log`,
  `round3-gates.log`, `round3-gate-details.log`, `round3-ci-postgres.log` and
  `round3-codegraph.log`. This is the third fix round; a further actionable finding
  requires the coordinator's human checkpoint before another correction round.
