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
