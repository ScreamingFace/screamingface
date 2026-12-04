---
ticket: OME-2074
stack: scoreboard
status: in_progress
started: 2026-12-02
finished:
---

# Readable leaderboard pages

## Intent

Make the catalogue and benchmark results readable in the initial HTML without JavaScript, and remove avoidable client-side loading waits. No data caching. Work independently of OME-2084 / PR #2232.

## Planned changes

Trace `board_pages.py`, `portal.py`, public catalogue/leaderboard routes and the portal renderers. Add server rendering and reuse the initial public data for client enhancement, with focused HTML/privacy/integration tests. Exact design follows source inspection.

## Test plan

Verify meaningful content with JavaScript disabled, escaping of untrusted data, public/private and revision boundaries, existing interactive behavior, request counts and timing under controlled latency. Run scoreboard gates, CodeGraph review and desktop/mobile previews in both themes.

## Acceptance

Public benchmark names and results are readable in initial HTML. JavaScript preserves search/filter/sort/navigation behavior without repeating the initial data load. Private data does not leak, errors remain usable, and no caching is introduced.

## Outcome

Implemented initial catalogue HTML and public ranked tables using the existing catalogue and
leaderboard services. HTML and one-use initial JSON share the public serialized response;
private responses are discarded. JavaScript preserves search, saved score filters, paging,
revision switching and charts without fetching the same initial result again.

Changed: portal registration and board handler; new `home_pages.py`, `board_content.py`,
`page_data.py`; shared fetch and page initialization; 18 new Python cases and three Node cases;
CI/local-gate registration. No existing tests, schema, dependencies or migrations changed.

Validation: full `run_gates.py scoreboard --base c7e4b017f` green (lint, formatting,
types, Python coverage, all named Node suites, append-only tests). Two CodeGraph-assisted
review passes and desktop/mobile light/dark inspection completed. Browser smoke verified
search, Show more, session preference after refresh, archived rows, and a real network read
when switching revisions. No duplicate initial summary or ranked-row request.

Controlled estimates: benchmark result visibility 1,459 → 965 ms with simulated 150 ms
latency; homepage roughly unchanged (954 → 957 ms). Details and limitations in
`docs/spec/2026-12-02-readable-pages-validation.md`. No cache added.

Deviations: retained the existing board metadata catalogue query. The server sends a plain
UTC timestamp before the browser localizes it; independent of PR #2232. Review caught and
fixed sub-cent formatting and partial-grade context before commit. Initial scaffolding test
expectations were corrected for the existing generic private heading; prior tests untouched.

Commit: `feat(scoreboard): render readable initial leaderboard pages`.
Implementation complete; draft PR and remote CI/review remain. Keep issue and mirror in progress
until the change is reviewed and merged.

## Independent-review fixes (2026-12-02)

User authorized fixing the two revision regressions and the initial-data URL mismatch,
then repeating fresh independent reviews until verifiable issues within this scope are resolved.

Plan: add failing regression cases before code changes. Reconcile the embedded table's
revision with the separately fetched revision list; pin the initial frontier to the table's
revision, and refetch only when Latest changed. Preserve readable HTML for empty/unknown
revision query values. Match JavaScript's encoding for embedded API keys. Run full gates,
local desktop/mobile light/dark checks, and a fresh independent review before updating #2235.

Review-fix outcome: all original findings resolved, plus the two verified follow-up
findings (unversioned frontier scope and author full names without websites). Browser
checks also verified the registered-board overlong-query path after adding explicit
API-bound validation before ORM access. Seven new real-script revision tests and six new
HTTP cases cover the fixes. No prior tests changed.

Two fresh independent reviewers ran after the original report; the final reviewer found
no remaining verifiable in-scope issues. Final full scoreboard gates passed, and the
actual-browser revision-bump/recovery checks passed with desktop/mobile light/dark
inspection. Changes stay within OME-2074; the PR remains draft and the issue In Progress.
Follow-up commit: `fix(scoreboard): reconcile initial page revisions and recover invalid links`.

## Additional independent review

Fresh review reproduced a catalogue-isolation regression: registered dot-segment IDs
(`.` and `..`) make card URL generation abort both homepage routes with 404. Keep
registration and API contracts unchanged; omit unaddressable cards from initial HTML
before paging. Add HTTP regressions for scored and unscored dot IDs, run gates and
preview checks, then request another fresh independent review.

Outcome: all four new HTTP cases failed with 404 before the fix and pass afterwards.
Dot-segment cards are excluded before paging; summary/bootstrap data remains unchanged.
Full scoreboard gates passed. A fresh reviewer checked the complete diff using CodeGraph
and current source, ran 28 Python and 10 Node tests, and found no further verifiable
in-scope regressions. Parent browser checks passed with and without JavaScript at desktop
and mobile sizes; light/dark screenshots inspected. PR remains draft, issue In Progress.

## Nonfinite-score review follow-up

Another fresh review confirmed that a corrupted infinite imported score produces a
200 JSON response (score null, ineligible) but a 500 HTML page. Root reproduced the
same new failure with a community row. Match actual public JSON serialization,
including its nonfinite-to-null normalization, and retain the existing browser
ordering/display for null community scores. Add failing HTTP cases for both row
types and signs, run gates and browser checks, then repeat independent review.

Outcome: the four nonfinite-score regressions failed before the fix and now pass.
The renderer consumes actual public wire JSON and safely orders null community scores
using the existing browser comparator semantics. Full scoreboard gates passed. A fresh
independent review found no further verifiable in-scope issues after 63 Python tests,
all 318 portal JavaScript tests and CodeGraph/source checks. Parent browser checks
passed at desktop/mobile sizes with and without scripts; both themes inspected.
PR remains draft and OME-2074 remains In Progress.

## Legacy author metadata review

Fresh review confirmed historical author metadata can contain a numeric website:
the current API serves it, but initial HTML crashes in urlsplit. Match the existing
browser author renderer at this boundary: non-string websites remain plain text,
credential-bearing author URLs are not linked, and non-string full names fall back
to the published author name. Add HTTP cases before code changes, preserve stored
metadata/API payloads, then run gates/previews and another independent review.

Outcome: all seven new author cases failed before the fix and pass afterwards.
Full scoreboard gates passed. A fresh independent full-diff review found no further
verifiable in-scope regressions, with 70 Python and 24 Node checks plus CodeGraph/source
traces. Parent browser checks verified mixed legacy names/websites before and after
JavaScript, desktop/mobile and both themes; screenshots inspected. API data is unchanged.
PR remains draft and OME-2074 remains In Progress.
