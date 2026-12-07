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

## Accepted review corrections

1. Rebase locally onto OME-2074 / PR #2235, pinned at
   `1dd471bfd41130c2c3c09083b9d893af6745ef3a`. Preserve its server-rendered cards and
   no-script discovery while replacing the initial summary read with one homepage read.
2. Share baseline eligibility through a bulk score projection; offset community ranks
   only for strictly higher eligible imports, with current scope and privacy preserved.
3. Add SQLite/PostgreSQL rank, scope, tie, privacy and bulk-read tests. Test both initial
   homepage HTML routes and JavaScript reuse, retaining summary endpoint equivalence.
4. Run all scoreboard gates, trace affected paths with CodeGraph, freeze a local commit
   and hand back for desktop/mobile light/dark preview and independent review rounds.

5. Follow-up rank parity correction: preserve the existing board's retained non-finite
   community rows as zero sort keys, with stable community ties. Keep these rows out of
   readable recent activity. Compare positive/zero/negative homepage ranks directly with
   rendered board ranks on SQLite and PostgreSQL; preserve import and provider filtering.

6. Match the linked board's two 50-row boundaries: filter raw community candidates before
   decoding and reordering, then leave rank null when imported results displace a submission
   beyond the displayed window. Add SQLite/PostgreSQL boundary regressions against actual
   board API/HTML, including non-finite tails and unreadable candidates.
