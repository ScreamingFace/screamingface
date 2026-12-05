# OME-2048 — Implementation plan

1. Append parameterized HTTP regressions and confirm the reported 404 before fixing code.
2. Add a query-based alias for the existing history handler; preserve its legacy path.
3. Point spec.js at the alias. Update existing page fixture URLs, append exact-name
   browser-harness tests and record the scoped test-change approval.
4. Run full scoreboard gates, including the existing route/privacy/OpenAPI and imported
   history tests. Trace portal calls, route registration and store filtering with CodeGraph.
5. Check the real page locally on desktop/mobile and in both themes. Update the ledger,
   commit and open a draft PR for OME-2048.


## Owner-approved history-page Run menu

Use the ranked list's shared Run control in a non-table container. Keep its three actions,
previews, clipboard feedback and raw-url4 copy. The history page continues to target the
newest run, not the best score. Offer replay only for public detail with capture_status
complete and a nonempty frozen_copy_id, matching ranked-list eligibility. Preserve the
quiet unavailable state on failed detail reads. Update the explanatory note and summary
label so they describe Run options for the latest run. Add tests before implementation;
verify page/menu behavior and both themes at desktop/mobile sizes before PR update.


Alignment polish: give the history Run region the same 8px gap below its label as the
neighboring metric values; remove its old bottom margin and inline baseline space.
Verify measured geometry and appearance on desktop/mobile in both themes.
