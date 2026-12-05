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


Alignment polish: give all three history summary boxes 20px padding, a 12px gap
between label and value, and a shared 48px value row. Vertically center metric text
and Run within that row. Center every label and value/control within its card, with equal mobile card heights and the
responsive mobile stack. Verify geometry and appearance at desktop/mobile sizes
in both themes, including menu opening and Escape/focus behavior.


## Owner-approved scrolling dependency

PR #2279 (`OME-2128-run-menu-scroll`) landed on main as
`5a8e40eea0dc869d4a95efeba016ce9a102e4c6e`. PR #2280 now integrates that main
commit for fresh review against the landed dependency. History uses the
shared scrolling behavior: keep the Run menu open and reposition it while any part
of its trigger remains visible; close without taking focus when it becomes fully
hidden, including behind the sticky navigation. Preserve centered summary cards and
left/start-aligned previews. Reuse shared run-menu.js, without a page-specific handler.
Verify history and ranked menus in native/fallback modes, desktop/mobile, both themes;
preserve both branches' regression suites and add standalone history scrolling coverage.
