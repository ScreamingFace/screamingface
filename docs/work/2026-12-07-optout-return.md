---
ticket: OME-2147, OME-2148
stack: repo
status: in_progress
started: 2026-12-07
finished:
---

# optout-return — the opt-out switch on leaderboard and docs goes back to the team's opt-out page

## Intent

OpenMined's team opts out of Plausible from one page, tools.openmined.org/exclude/ (started from the reporting homepage), which walks every measured site in one click: each site sets its own per-browser flag and sends the browser back. screamingface.ai already does this (`&return=1`). The leaderboard and the docs site only have the plain switch, so a teammate has to open each by hand. This adds `&return=1` to both.

## Planned changes

- `apps/scoreboard/portal/analytics.js`: `&return=1` on the production host goes back to the fixed `https://tools.openmined.org/exclude/?done=<host>&v=<0|1>&ok=<0|1>`; it wins over `&hop=1`; dev and preview hosts never return; blocked storage reports `ok=0` (and no longer hops).
- `apps/scoreboard/tests/portal/analytics-return.test.js` (new, named in CI and `.claude/sdlc.local.md`): tests for the above. The existing `analytics.test.js` is untouched (tests are append-only).
- `public-docs/index.html`: the same branch in the inline snippet, production host only.

## Test plan

- return only from production, only for `1`/`0`, only when `return=1`; return wins over hop
- the return address is fixed (a `next=` in the URL is ignored)
- blocked storage returns `ok=0` and doesn't hop
- existing selfExclusion / hop tests unchanged in meaning

## Acceptance

- From tools.openmined.org/exclude/, the walk passes through leaderboard.screamingface.ai and docs.screamingface.ai and comes back confirmed, once Irina promotes the leaderboard and the docs deploy.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, plus this ledger
- **Commits:** see the PR
- **Gates:** `node --test tests/portal/*.test.js` in apps/scoreboard: 401/401 pass; the docs snippet parses
- **Deviations:** the return check is its own `wantsReturn()` so `selfExclusion()` keeps its shape and the existing tests stay unchanged

## Review follow-up (2026-12-08)

Filip took over PR #2316 to close the docs test gap before merging. Add a Node test that
executes the actual opt-out script from `public-docs/index.html`, covering opt-in/out,
production host restrictions, invalid parameters, the fixed return address, and storage
failures. Run it in the public-docs CI job with no new dependency. Existing tests and
production behavior stay unchanged. Verify the tests reject the pre-PR docs script, then
run them against the PR head alongside docs lint/build and the portal suite.

- **Files:** `public-docs/tests/analytics-return.test.mjs`, the public-docs CI workflow,
  and this ledger. No production code, prior tests, or dependencies changed.
- **Validation:** 11 docs tests pass; 6 fail against the pre-PR docs script. All 401 portal
  tests pass. Docs oxlint, ESLint, type-check/build, and unskipped `repo` and `scoreboard`
  gates pass. The docs test is named explicitly in CI so a missing file cannot pass silently.
- **Review:** the tests execute the real inline code, assert storage writes and exact return
  addresses, and cover denied storage access as well as denied storage methods. The existing
  CodeGraph caller review still applies because production code is unchanged.
- **Remaining acceptance:** after docs deploy and the leaderboard is promoted, the tools-side
  host list must enable return mode and the complete browser journey must be checked.
- **CI follow-up:** CodeQL identified case-sensitive HTML tag extraction in the new test
  harness. Match script tags case-insensitively, as HTML does; the inline program is still
  selected from the repository file and executed only in the isolated test context.
- **HTML extraction regression:** accept closing-tag whitespace and attributes as well as
  uppercase tags, with a permanent harness test for those forms. The final docs suite has
  12 passing tests; production code remains unchanged.
