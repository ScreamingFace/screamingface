---
id: OME-2147
linear_url: https://linear.app/openmined/issue/OME-2147
status: In Review
type: task
priority: none
labels: [scoreboard, analytics, autonomous, agentic]
parent: OME-1305
created: 2026-12-07
closed:
---

# Leaderboard opt-out switch returns to the team's opt-out page (&return=1)

With `?plausible_ignore=1|0&return=1`, the leaderboard now goes back to tools.openmined.org/exclude/ after setting the opt-out, so the team's one-click opt-out walk continues. It's handled once, in `apps/scoreboard/portal/analytics.js`.

Linear is the status authority. Work ledger: `docs/work/2026-12-07-optout-return.md`. One PR covers OME-2147 (the leaderboard) and OME-2148 (the docs).
