# OME-2074 — Implementation plan

1. Add structural integration tests for initial catalogue/board data, privacy, revisions and escaping, plus a shared-fetch test for initial data consumption. Establish RED.
2. Add pure HTML/data rendering helpers, a homepage handler and public board content using the existing leaderboard route. Preserve metadata discovery and visibility rules.
3. Embed serialized initial responses; consume them through ScorePortal.fetchJson with exact path matching and network fallback. Keep first HTML content visible during enhancement.
4. Run targeted tests, full scoreboard gates and CodeGraph review. Exercise no-JavaScript and enhanced local previews with representative fixtures, both themes and viewport sizes, and controlled-latency before/after measurements.
5. Record evidence, commit and open an independent draft PR for OME-2074. Do not merge or publish ready without review.

## Review-fix iteration

1. Add HTTP and real-script regression tests for initial-revision drift, blank/long query
   values and punctuation in embedded keys; demonstrate failures on the reviewed head.
2. Implement normalization/encoding and revision reconciliation without caching or a normal
   duplicate data fetch. Exercise request order, failed list reads and explicit revisions.
3. Run gates, inspect local previews, request a fresh independent review without author
   context; repeat for substantiated in-scope findings, then commit/push the green change.

## Catalogue-isolation follow-up

Reproduce dot-segment IDs against both homepage routes, covering scored cards and
unscored continuation cards. Filter these unaddressable IDs before HTML paging while
preserving initial API data. Run gates and desktop/mobile previews in both themes;
repeat a fresh independent review before pushing.

## Nonfinite-score follow-up

Add HTTP regressions for positive/negative infinite stored baseline and community
scores. Use public wire JSON serialization for rendering/bootstrap, and match the
existing browser sort behavior for null scores. Verify readable valid rows and
exact bootstrap/API equality, run gates/previews, then repeat independent review.

## Legacy author follow-up

Reproduce non-string websites, credential-bearing URLs and non-string full names in
HTTP tests. Harden author rendering to match browser behavior without mutating API
data or altering imported source-link policy. Run gates, inspect previews, and repeat
a fresh independent review before updating the draft PR.
