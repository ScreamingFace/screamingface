---
id: OME-2171
linear_url: https://linear.app/openmined/issue/OME-2171/clean-up-the-leaderboard-notebook-widget-drop-kind-actionrun-add-cost
status: Done
type: task
priority: high
labels: [client-sf, agentic, autonomous]
parent: OME-2163
created: 2026-12-09
closed: 2026-12-23
---

# Clean up the leaderboard notebook widget (drop kind, action→Run, add cost)

The leaderboard widget of `sf.leaderboards.get(...)` drops the `kind` column, renames the
`action` header to `Run` and shows a `cost` column: the Scoreboard's served `run_cost_usd`, now
`LeaderboardEntry.run_cost_usd`, with `—` for a baseline or an entry with no cost. The header
strip leaves out the `notebook` field; the Benchmark card keeps it. The provenance label `licence`
reads `license` on both.

Ledger: `docs/work/2026-12-23-leaderboard-widget-cleanup.md`.
Spec: `docs/spec/2026-12-23-leaderboard-widget-cleanup.md`. Plan: `docs/plan/2026-12-23-leaderboard-widget-cleanup.md`.
Branch: `callis/ome-2171-clean-up-the-leaderboard-notebook-widget`.
