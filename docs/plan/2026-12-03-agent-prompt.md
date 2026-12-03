# Coding-agent prompt implementation

The owner approved the compact responsive copy-popup mock on 3 December. Apply that
approved refinement to the existing draft, preserving its replay guards and exact recipe.

1. Update tests for the short install/docs prompt, exact preview, docs link, reordered actions,
   copy feedback and visible manual fallback. Retain all replay/raw-copy assertions.
2. Share the existing clipboard helper through optional label/result hooks so other callers
   retain their contract. Keep success feedback on the button and failures visible in the popup.
3. Implement 336px/12px compact layout, gold Python and neutral prompt actions, collapsible
   preview and Client docs on one line, and the raw-copy footer. Preserve keyboard/focus behavior.
4. Keep recipe text escaped in a Python literal; validate against a local SDK stub. No model
   inference or backend changes; report the missing model-list contract separately.
5. Run scoreboard gates and CodeGraph traces. Inspect actual assets with mixed captured,
   uncaptured and missing-recipe rows at desktop/390px/320px in light/dark, short viewports,
   keyboard navigation, clipboard rejection and non-Popover fallback.
6. Freeze the local correction for coordinator-led independent review. Rebase onto the corrected
   parent only when the coordinator supplies its frozen head; no external writes in this round.
