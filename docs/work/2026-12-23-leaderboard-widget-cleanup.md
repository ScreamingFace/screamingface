---
ticket: OME-2171
stack: screamingface
status: done
started: 2026-12-23
finished: 2026-12-23
---

# leaderboard-widget-cleanup — clean up the leaderboard notebook widget

## Intent

The leaderboard widget of `sf.leaderboards.get(...)` drops the `kind` column, renames the
`action` header to `Run` and gains a `cost` column read from the Scoreboard's `run_cost_usd`.
Its header loses the `notebook` field, and the provenance label `licence` becomes `license`.
Spec: `docs/spec/2026-12-23-leaderboard-widget-cleanup.md`. Plan:
`docs/plan/2026-12-23-leaderboard-widget-cleanup.md`.

## Planned changes

- `packages/screamingface/src/screamingface/leaderboard.py`: `LeaderboardEntry.run_cost_usd`
- `packages/screamingface/src/screamingface/_scoreboard/leaderboards.py`: `_decode_entry` reads
  `run_cost_usd`
- `packages/screamingface/src/screamingface/_ui/leaderboard_view.py`: columns, cost cell, no
  `notebook` in the header strip
- `packages/screamingface/src/screamingface/_ui/leaderboard_style.py`: column grid
- `packages/screamingface/src/screamingface/_ui/cards.py`: `licence` label → `license`
- `packages/screamingface/tests/test_leaderboard_widget_cleanup.py` (new)
- `packages/screamingface/tests/test_leaderboards.py`: line 512 only
- `packages/screamingface/tests/test_benchmark_views_provenance.py`: line 117 only
- `.claude/test-change-approvals/OME-2171.json`
- `packages/screamingface/CHANGELOG.md`
- `public-docs/src/pages/sf-client/api/LeaderboardsPage.vue`
- `docs/tasks/OME-2171-leaderboard-widget-cleanup.md`

## Test plan

- Decode: `run_cost_usd` as a decimal string gives a `Decimal`; `null` and an absent key give
  `None`; a negative, non-numeric or non-string value is refused as an invalid Scoreboard
  response.
- Columns: headers are `#`, `entry`, `score ↓`, `questions`, `cost`, `Run`; no `kind` header or
  cell.
- Cost cell: `$0.42`, `$0.0042` under $0.01, `—` for a candidate without a cost and for a
  baseline row.
- Fork: the `fork` button still copies the same Python.
- Header strip: no `notebook` field on the leaderboard; the Benchmark card still shows it.
- Label: `license:` on the leaderboard strip and `license` on the Benchmark card; no `licence`.

## Acceptance

- The widget in the demo notebook shows the six columns above, the cost from the Scoreboard and
  a header without `notebook`, in light and dark.
- `uv run .claude/scripts/run_gates.py screamingface` is green.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:**
  - `packages/screamingface/src/screamingface/leaderboard.py`: `LeaderboardEntry.run_cost_usd`,
    checked with `_cost`
  - `packages/screamingface/src/screamingface/_scoreboard/leaderboards.py`: `_decode_cost`
  - `packages/screamingface/src/screamingface/_ui/leaderboard_view.py`: columns, cost cell,
    strip reads `LEADERBOARD_PROVENANCE_ORDER`
  - `packages/screamingface/src/screamingface/_ui/leaderboard_style.py`: grid, narrow layout
  - `packages/screamingface/src/screamingface/_ui/cards.py`: `provenance_items(..., order)`,
    `LEADERBOARD_PROVENANCE_ORDER`, `license` label
  - `packages/screamingface/tests/test_leaderboards.py`: 6 new tests; line 512
  - `packages/screamingface/tests/test_benchmark_views_provenance.py`: 2 new tests; line 117
  - `packages/screamingface/tests/public_surface_snapshot.json`: `run_cost_usd`
  - `.claude/test-change-approvals/OME-2171.json`
  - `packages/screamingface/CHANGELOG.md`
  - `public-docs/src/pages/sf-client/api/LeaderboardsPage.vue`
  - `docs/tasks/OME-2171-leaderboard-widget-cleanup.md`
- **Commits:** `feat(screamingface): add a cost column to the leaderboard widget`
- **Gates:** `run_gates.py screamingface`: ALL GATES GREEN (append-only with approvals, ruff,
  format, pyright, pytest at the 95% coverage floor, node tests, notebooks, `uv build`,
  distribution check).
- **Visual check:** demo notebook against the local Scoreboard seeded with four draco-3pass
  entries: columns `# | entry | score ↓ | questions | cost | Run`; costs $7.35, $7.21, $4.76 and
  `—`; `license:` and no `notebook` on the strip, in light and dark. The Benchmark card shows
  `license` and `notebook: 06_draco`.
- **Deviations:**
  - The new tests went into `test_leaderboards.py` and `test_benchmark_views_provenance.py`,
    not a new file.
  - The leaderboard strip leaves out `notebook` through its own label list
    (`LEADERBOARD_PROVENANCE_ORDER`); `provenance_items` takes the list as an argument.
  - `public_surface_snapshot.json` is listed in the approval file.
