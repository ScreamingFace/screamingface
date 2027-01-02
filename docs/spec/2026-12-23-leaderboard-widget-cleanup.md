---
status: approved
ticket: OME-2171
parent: OME-2163
---

# Spec: clean up the leaderboard notebook widget (OME-2171)

## Problem

`sf.leaderboards.get(...)` renders a table with the columns
`# | entry | kind | score ↓ | questions | action` (`_ui/leaderboard_view.py`). `kind`
(candidate or single) adds little, the `action` header does not name what the button does, and
there is no cost. The Scoreboard already serves `run_cost_usd` on each entry of
`/v1/leaderboard/{id}`, but `LeaderboardEntry` has no field for it. The header strip shows a
`notebook` field and labels the dataset license `licence`.

## Behaviour

### Data

1. `LeaderboardEntry` gains `run_cost_usd: Decimal | None = None`, the last field.
2. `_decode_entry` reads `run_cost_usd` with `_cost` from `_report_primitives.py`.
   - The Scoreboard serializes it as a decimal string with six places, or `null`.
   - `null` or an absent key (an older Scoreboard) gives `None`.
   - A negative, non-finite, non-numeric or non-string value is refused as an invalid
     Scoreboard response, like the other entry fields.
3. The figure is the Scoreboard's served cost: the reproduction cost under OME-1382 (spend plus
   cache savings for a `complete` run, otherwise the stored spend).

### Table

4. Columns become `# | entry | score ↓ | questions | cost | Run`.
   - `kind` is removed from the header, the rows and the grid. The internal `kind` value stays:
     `_row_chip` reads it for the `baseline` chip.
   - The `action` header reads `Run`. The cell is unchanged: `fork` copies editable Python,
     `source` links a baseline, `—` otherwise.
5. The cost cell uses `_money` from `report_view.py` (`$0.42`; four decimals for a non-zero
   value under $0.01). A candidate with no cost and every baseline row show `—`. It is
   monospace and muted, like `questions`.
6. Grid: `24px minmax(0,1fr) minmax(176px,1.1fr) 72px 80px 64px`. Under 680px the grid stays
   `24px minmax(0,1fr) minmax(112px,1fr) 64px`, and `questions` and `cost` are hidden, as
   `kind` and `questions` are today.

### Header strip

7. `notebook` is removed from `_PROVENANCE_ORDER` and `_declared_html` (`_ui/cards.py`), so
   neither the leaderboard strip nor the Benchmark card (`benchmark_card_html`) shows it.
   `BenchmarkProvenance.notebook` and its decoding stay.
8. The provenance label `licence` becomes `license` in `_PROVENANCE_ORDER` and
   `_declared_html` (`_ui/cards.py`). This applies to both the leaderboard strip and the
   Benchmark card.

### Docs

9. `CHANGELOG.md`, Unreleased → Added: the widget changes and "New members: `run_cost_usd` on
   `LeaderboardEntry`."
10. `public-docs` `sf-client/api/LeaderboardsPage.vue`: a `run_cost_usd` row in the
    `LeaderboardEntry` table.

## Prior tests changed

- `test_leaderboards.py:512`, `test_leaderboard_rich_display_uses_the_brand_board_with_only_real_fields`:
  `assert "cost" not in html.lower()` becomes a check that the `cost` header is present. It was
  written when entries had no cost field (`f757921c7`).
- `test_benchmark_views_provenance.py:117`, `test_an_absent_field_leaves_no_placeholder`: the
  label `licence` becomes `license`.
- `test_benchmark_views_provenance.py:106`, `test_the_card_shows_the_block`: the notebook
  assertion is removed.
- The exact blobs are recorded in `.claude/test-change-approvals/OME-2171.json`.
