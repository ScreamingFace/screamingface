---
status: approved
ticket: OME-2171
spec: docs/spec/2026-12-23-leaderboard-widget-cleanup.md
---

# Plan: clean up the leaderboard notebook widget (OME-2171)

One PR, one SDK stack (`packages/screamingface`) plus one public-docs page, branch
`callis/ome-2171-clean-up-the-leaderboard-notebook-widget`. Paths are relative to
`packages/screamingface/` unless they start with `docs/`, `public-docs/` or `.claude/`.

1. **Decode, RED.** `tests/test_leaderboards.py`: `run_cost_usd` as a string, as `null`,
   absent, and refused values. They fail: `LeaderboardEntry` has no such field.
2. **Decode, GREEN.** `src/screamingface/leaderboard.py`: the field.
   `src/screamingface/_scoreboard/leaderboards.py`: `_decode_entry` reads it with `_cost`.
3. **Table, RED.** Same file: the six headers, no `kind`, the cost cell (`$0.42`, `$0.0042`,
   `—` for no cost and for a baseline), `fork` unchanged.
4. **Table, GREEN.** `src/screamingface/_ui/leaderboard_view.py`: `_DisplayRow.cost_usd`, the
   header, the row cell. `src/screamingface/_ui/leaderboard_style.py`: the grid and the narrow
   layout.
5. **Header strip, RED then GREEN.** `tests/test_benchmark_views_provenance.py`: no `notebook`
   on the leaderboard strip or the Benchmark card; `license` on both. Then `_ui/cards.py` drops
   `notebook` from `_PROVENANCE_ORDER` and `_declared_html` and renames the label.
6. **Prior tests.** Change only the assertions listed in the spec and add `run_cost_usd` to
   `tests/public_surface_snapshot.json`; record each file's base and approved blob in
   `.claude/test-change-approvals/OME-2171.json`.
7. **Docs.** `CHANGELOG.md` entry; `public-docs/src/pages/sf-client/api/LeaderboardsPage.vue`
   row.
8. **Gates.** `uv run .claude/scripts/run_gates.py screamingface` from the repo root, until
   green (at most 10 attempts).
9. **Visual check.** Demo notebook, `sf.leaderboards.get(...)` against a Scoreboard with entries
   that carry a cost, light and dark.
10. **Close-out.** Ledger outcome; `docs/tasks/OME-2171-leaderboard-widget-cleanup.md`.
11. **Commit, push, PR**, `Refs: OME-2171` in the body.
