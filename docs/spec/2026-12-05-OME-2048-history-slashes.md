# OME-2048 — Run-history names containing slashes

The portal encodes recipe names, but ASGI decodes URLs before matching routes: a slash
cannot match the existing single-segment recipe parameter. A greedy path parameter would
also overlap the existing external-results/{baseline_id}/history endpoint.

Add GET /v1/leaderboard/{benchmark_id}/history?spec_id=<encoded name>, implemented by the
existing handler, and point spec.js at it. Existing spec.html page links stay unchanged,
as does the legacy single-segment history API. No extra decoding, storage change or
migration is needed. The query accepts the exact name even if it resembles another route.

Acceptance: the reported OpenRouter name returns its stored history; spaces, parentheses,
Unicode, repeated slashes, literal percent escapes and reserved URL characters survive
exactly. Public missing recipes remain empty, missing boards remain 404, limits retain
their validation/clamping, and private rows remain visible only to their owner. Legacy
history and external-result history responses keep their contracts.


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
