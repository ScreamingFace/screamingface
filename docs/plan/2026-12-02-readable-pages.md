# OME-2074 — Implementation plan

1. Add structural integration tests for initial catalogue/board data, privacy, revisions and escaping, plus a shared-fetch test for initial data consumption. Establish RED.
2. Add pure HTML/data rendering helpers, a homepage handler and public board content using the existing leaderboard route. Preserve metadata discovery and visibility rules.
3. Embed serialized initial responses; consume them through ScorePortal.fetchJson with exact path matching and network fallback. Keep first HTML content visible during enhancement.
4. Run targeted tests, full scoreboard gates and CodeGraph review. Exercise no-JavaScript and enhanced local previews with representative fixtures, both themes and viewport sizes, and controlled-latency before/after measurements.
5. Record evidence, commit and open an independent draft PR for OME-2074. Do not merge or publish ready without review.
