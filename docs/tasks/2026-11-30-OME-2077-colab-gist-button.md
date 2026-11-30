---
id: OME-2077
linear_url: https://linear.app/openmined/issue/OME-2077/add-an-open-in-colab-button-next-to-copy-on-every-leaderboard-row
status: Backlog
type: task
priority: medium
labels: [scoreboard, agentic, autonomous, blocked]
parent: OME-1915
created: 2026-11-30
closed:
---

# Add an "Open in Colab" button next to Copy on every leaderboard row

Frontend half of the "Open in Colab" button trask asked about in #scream-dev 2026-11-27
("Getting like 15 clicks down to 1?"). Blocked by OME-2076 (the gist-generation endpoint).

In `apps/scoreboard/portal/benchmark.js` `renderRunCell`, add a third stacked button next to
`Copy` (and, where present, `Reproduce`): `Open in Colab`, linking to
`colab.research.google.com/gist/<id>` from OME-2076's endpoint. Needs a loading state if
OME-2076 generates lazily. Accessible name follows `createCopyButton`'s
`ariaLabel`/`title` convention (`apps/scoreboard/portal/main.js:240`).

Why: PostHog production telemetry (all-time `evaluation_started`) shows Colab at only ~2% of
run volume (115 of 5,509 events) despite being the lowest-friction path in principle — the
actual path today is ~15-20 clicks. This collapses that to one click per row.
