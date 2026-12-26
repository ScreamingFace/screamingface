---
status: approved
ticket: OME-2168
parent: OME-2163
---

# Spec: full cost in the live evaluation table (OME-2168)

## Problem

The live table of `sf.evaluate` (`_ui/evaluation_view.py`) has the columns
`Candidate | Status | Cases | Score | Cost | Cache hit`. Cost is actual spend only. Nothing shows
what the run would have cost without the cache.

## Behaviour

### Full cost

1. A new column, **Full cost**, sits between Cost and Cache hit. Columns become
   `Candidate | Status | Cases | Score | Cost | Full cost | Cache hit`.
2. Full cost = `cost_usd + cache_saved_cost_usd`, computed by `full_cost_usd` in
   `_ui/candidate_figures.py`. OME-2169 reuses this helper.
   - A `None` saving adds 0, so a Candidate with no priced cache hit shows Full cost = Cost.
   - A `None` spend gives `None`, shown as "Not reported".
   - `cache_saved_cost_archive_usd` is not used.
3. While a Candidate runs, the saving is the sum of `cache_saved_cost_usd` over its spans
   received so far (each span carries a span total, so the sum is the run's figure). When its
   result arrives, the result's `cache_saved_cost_usd` replaces that sum, as the result's spend
   already replaces the live spend.
4. Cost, the Status cell and the header receipt are unchanged.

### Layout

5. Column widths: Candidate 18%, Status 24%, Cases 9%, Score 13%, Cost 11%, Full cost 12%,
   Cache hit 13%. The table keeps `min-width: 820px`. Full cost is right-aligned like Cost.

## Prior tests changed

- `test_candidate_table_uses_the_approved_columns_and_truthful_values` and
  `test_numeric_candidate_columns_are_right_aligned`: seven headers, new widths, Full cost
  right-aligned.
- The exact blobs are recorded in `.claude/test-change-approvals/OME-2168.json`.

## Out of scope

- Average latency per case: dropped. Fanout member and synthesis records come back empty from
  the Engine (OME-2224).
- The Report (OME-2169, OME-2170); ETA (OME-2166); the header receipt.
