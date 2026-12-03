# Implementation plan

1. Add SQLite/PostgreSQL API tests covering totals, exact-row rank, historical record,
   privacy recheck, corrupt values, identity masking, and no per-board query growth.
2. Extract reusable catalogue projections without changing /benchmarks/summary output.
   Implement a compact activity census, bounded metadata/cost reads and /v1/homepage.
3. Add portal tests for activity rendering and visible search; implement homepage.js,
   HTML sections and CSS. Reuse shared formatting and card construction.
4. Register new Node tests in the scoreboard gate card and CI. Record the owner-approved
   collapsed-to-visible search contract change in a test-change manifest if required.
5. Run required gates, trace affected callers with CodeGraph, inspect actual local
   application at desktop/phone widths in both themes. Record evidence in the ledger.
