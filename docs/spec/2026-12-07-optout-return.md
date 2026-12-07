# Opt-out switch returns to the team's opt-out page (OME-2147, OME-2148)

## Why
OpenMined's team opts out of Plausible from one page, tools.openmined.org/exclude/, which walks every measured site in one click. Each site sets its own per-browser flag and sends the browser back with the result. screamingface.ai already does this. The leaderboard and the docs site only have the plain `?plausible_ignore=1|0` switch (#1366), so a teammate has to open each by hand, and the team's status page can't confirm them.

## What
- With `?plausible_ignore=1|0&return=1`, on the production host only (leaderboard.screamingface.ai, docs.screamingface.ai), the page applies the flag as today, then goes to the fixed address `https://tools.openmined.org/exclude/?done=<host>&v=<0|1>&ok=<0|1>`.
- `ok=0` when the browser blocks storage. A blocked write no longer hops to docs.
- `return` wins over the existing `hop`.
- Dev and preview hosts never return.
- The address is fixed in code. Nothing in the URL (such as `next=`) can change where it goes.

## Not changed
- Visitors: nothing happens without `plausible_ignore`.
- What Plausible records, the events, and the labels.
- The existing `selfExclusion()` shape and its tests.

## Risks
- Open redirect: none, because the address is constant.
- A wrong host list could let previews join the walk. Covered by a test.
- Live only after Irina's next scoreboard promotion. Docs deploys on merge.

## Approval
Bennett approved this spec and plan on 2026-12-07, after the code was written. The code came first by mistake, and the spec and plan are recorded here to restore the order.
