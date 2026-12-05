# OME-2048 — Implementation plan

1. Append parameterized HTTP regressions and confirm the reported 404 before fixing code.
2. Add a query-based alias for the existing history handler; preserve its legacy path.
3. Point spec.js at the alias. Update existing page fixture URLs, append exact-name
   browser-harness tests and record the scoped test-change approval.
4. Run full scoreboard gates, including the existing route/privacy/OpenAPI and imported
   history tests. Trace portal calls, route registration and store filtering with CodeGraph.
5. Check the real page locally on desktop/mobile and in both themes. Update the ledger,
   commit and open a draft PR for OME-2048.
