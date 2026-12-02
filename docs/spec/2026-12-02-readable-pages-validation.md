# Readable pages — validation

## Behavioral checks

The new Python tests exercise initial catalogue links, populated and empty tables,
private boards with and without caller identity, script-termination escaping, fresh
scores on a later request, privacy changes during the result read, archived revision
eligibility, unknown revision recovery, imported comparison context, public identity
masking, all-board discovery without scripts, sub-cent costs and partial grading.
New JavaScript tests check exact-path reuse once, subsequent network requests,
missing/malformed initial data, and an explicit alternate API.

All prior tests remain unchanged. No schema or migration change.

## Review

Two passes, using local colbymchenry/codegraph against the actual changed source:

1. Follow `register_portal` → board/home handlers → catalogue / `get_leaderboard` →
   public serializers and the final privacy check. Renderers perform no I/O after
   that check. Private responses use the API's `scoped_to_caller` flag; no separate
   authorization rule or guard-test exemption was introduced.
2. Follow the initial data into `fetchJson`, catalogue initialization and revision
   loading. CodeGraph does not resolve every `P.fetchJson` alias; `rg` and the actual
   JS call sites supplement that trace. Review caught tiny-cost rounding and omitted
   partial-grading notes in the initial table; both now have regression coverage.

## Browser checks

Real app, synthetic SQLite data: 14 public boards, 13 scored, a benchmark with three
community submissions and one approved imported reference, and an archived revision.
Desktop 1440 × 1000 and mobile 390 × 844; light and dark themes. The table retains its
horizontal scrolling region; the page has no horizontal overflow.

With scripts disabled: nine initial catalogue cards, all 14 boards reachable, search
controls hidden, and four visible ranked rows with costs, attribution, UTC timestamps
and an imported source link. Normal JavaScript restores the current interactive view.
Interactive smoke verified search, Show more, the saved score filter after refresh, archived
rows and a new network read when switching revisions. There were no duplicate initial
summary or ranked-row requests. Screenshots are local review artifacts, not checked into the repository.

## Controlled loading comparison

Actual base commit `c7e4b017f` versus this implementation, same fixtures, separate local
ports. Chromium, cold contexts, browser cache disabled, 150 ms simulated network
latency, 10 Mbit/s download, three runs per page/version. Median time from navigation
start until Playwright observed the first visible card/result row:

| Page | Before | After | Initial data API requests |
| --- | ---: | ---: | --- |
| Homepage | 954 ms | 957 ms | 1 → 0 |
| Benchmark | 1,459 ms | 965 ms | 1 → 0 |

Homepage timing was effectively unchanged in this small sample. The benchmark was
about 34% earlier. These are local estimates, not production measurements; the
locator's observation time is not a precise paint metric. Other board enhancement
requests (picker, revisions, frontier) remain.

Initial HTML sizes grew from 9,595 → 19,043 bytes (homepage) and 11,035 → 16,767 bytes
(benchmark). TTFB was roughly 152–153 ms throughout, dominated by simulated latency.
The server now performs the data read before sending HTML; production database
latency and larger real payloads can increase TTFB. No server or client data cache
was added. The board's existing metadata catalogue query is retained.

## Independent review loop and fixes

The initial separate reviewer reproduced a revision change between HTML generation and
script startup, validation JSON replacing recoverable revision pages, and a mismatch
between Python/JavaScript encoding of punctuation in initial-response keys.

The first fix round added reconciliation with the revision list, scoped initial frontier
reads, HTML query recovery, and matching URL encoding. A fresh reviewer then found that
unversioned initial rows could still read a newly registered frontier, and that author
full names without website metadata differed between initial HTML and JavaScript. Both
were reproduced, tested and fixed. Initial unversioned data now makes no frontier read;
a confirmed registration triggers a scoped refresh.

Real-browser verification caught the remaining overlong-query case on a registered
board: Tortoise validates filter lengths too. Page queries now reuse the JSON API's
revision validator before ORM access, returning HTML recovery for invalid input. A
registered-board regression covers this, alongside the unversioned case.

The final fresh reviewer found no remaining verifiable in-scope issues. Their checks
included CodeGraph traces, 46 focused Python tests, 10 initial-data/revision JavaScript
tests, and browser checks for reuse, switching, invalid links and no-script browsing.
The parent also ran the full scoreboard gates successfully and inspected desktop/mobile
light/dark previews. A real-browser simulated old HTML snapshot followed by current API
responses now selects rev-new and displays its 0.95 score; both empty and 65-character
revision links recover with HTTP 200 and the current score. No browser page errors.

The PR now adds 24 Python cases and 10 JavaScript cases across its new test files.
Previous tests remain unchanged. Review validation uses local fixtures/SQLite; remote
CI remains responsible for PostgreSQL regressions. No scope expansion or caching.

## Additional review loop

A fresh reviewer reproduced a new homepage 404 caused by public benchmark IDs `.` or
`..`, which registration accepts but board URLs reject. Initial HTML now omits those
unaddressable cards before paging, preserving all API/bootstrap data. Four added HTTP
cases cover both identifiers with and without scores on both homepage routes; all failed
before the fix and pass afterwards. The PR now adds 28 Python cases and 10 Node cases.

Full scoreboard gates passed again. The subsequent independent review found no further
verifiable in-scope regressions after checking the complete diff, CodeGraph traces against
actual source, and 28 Python plus 10 Node cases. Parent browser checks covered initial and
enhanced homepage cards at 1440px and 390px, with light/dark screenshots inspected.
Independent browser access was sandbox-blocked; PostgreSQL remains covered by remote CI.

## Nonfinite stored-score review

Reproduced a new board-page 500 from a stored infinite imported score: the existing
API returns 200 with a null score and marks that baseline ineligible, while the initial
HTML previously attempted to embed infinity. Community rows had the same failure.
The renderer now consumes actual public JSON serialization, preserving the API's null
normalization and the browser's existing null-score ordering/display. No API changes.

Four new cases cover positive/negative infinity in baseline/community rows; each failed
before the fix and passes afterwards, checking bootstrap/API equality and readable
results. The PR now adds 32 Python cases and 10 Node cases. Full scoreboard gates
passed. Another fresh independent review found no further verifiable in-scope issues
after 63 Python and all 318 portal JavaScript tests plus CodeGraph/source checks.

Parent browser checks verified four mixed community/imported rows with and without
JavaScript at 1440px and 390px. Light/dark screenshots inspected; no page errors.
This pass used SQLite fixtures, not production PostgreSQL concurrency testing.

## Legacy author metadata review

Independent review reproduced a new page 500 from a numeric author website accepted
by historical validation, while the API still served 200. Related initial-render
mismatches linked credential-bearing author URLs and displayed non-string full names.
The renderer now uses the browser's author fallbacks without changing API data or
imported source-link policy. Seven new HTTP cases failed before and pass after the fix;
the PR now adds 39 Python cases and 10 Node cases.

Full scoreboard gates passed. The next fresh reviewer found no further verifiable
in-scope regressions after full-diff/CodeGraph inspection and 70 Python plus 24 Node
tests. Parent browser checks verified mixed legacy metadata at 1440px/390px with and
without JavaScript, and inspected both themes. Independent screenshots were not repeated;
local HTTP validation uses SQLite and PostgreSQL remains covered by remote CI.
