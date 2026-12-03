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
