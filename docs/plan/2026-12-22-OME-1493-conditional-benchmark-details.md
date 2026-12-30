# OME-1493 implementation plan

Spec: docs/spec/2026-12-22-OME-1493-conditional-benchmark-details.md

1. Add structural portal tests for presence/absence, malformed inputs, links, zero
   scores, revision replacement, and citation/overview integration. Confirm RED.
2. Add benchmark-details.js: validate present fields, build definition-list rows,
   enrich or create one Sources fold, and render the optional warning. Export the
   existing source-link model rather than maintaining a second mapping.
3. Wire it after overview rendering and before citation rendering. Retain graceful
   cached-shell/asset fallback and the native server citation preview.
4. Add responsive token-based styling and register tests explicitly in CI/card.
5. Run full scoreboard gates and CodeGraph review. Inspect desktop/mobile in both
   themes with full/partial/empty local data and historical revisions; verify copy.
6. Update ledger/mirror with evidence and deliver a clickable preview for review.
