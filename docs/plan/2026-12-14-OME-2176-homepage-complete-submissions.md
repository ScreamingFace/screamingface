# OME-2176 implementation plan

1. Add a failing API regression test that submits newer incomplete fusions and
   expects the four older complete fusions. Add revision/status boundary cases.
2. Join BenchmarkRevision in history_rows; project the applicable case count into
   HistoryRow. Keep every raw row for totals and historical record calculations.
3. Select eligible history before recent_fusions reads metadata and stops at four.
4. Update only the obsolete partial-row expectation in the existing homepage test,
   preserving its totals, holder, rank, cost and public-identity checks. Record the
   approved bug-contract transition in an exact-blob manifest.
5. Run focused tests, all scoreboard gates and CodeGraph-assisted review. Inspect
   local before/after mixed-data previews at desktop/mobile and in both themes.
6. Commit and open a draft PR referencing the existing OME-2176; report validation
   and any remaining limitations. No merge or production action.
