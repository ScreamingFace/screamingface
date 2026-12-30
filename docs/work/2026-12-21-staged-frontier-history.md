---
ticket: OME-1409
stack: scoreboard
status: in_progress
started: 2026-12-21
---

# Historical Pareto membership

All three regression cases failed at e07a1469d before implementation. They cover a priced submission that later gains models, a migrated price whose status is repaired, and a submission that gets cost and models on different days. The same cases pass with the history table and revised replay. Migration 0030 needs to run before the updated Scoreboard serves requests. Prior enrichments cannot be reconstructed beyond their existing timestamp.

### Integration with cost claims

The history migration is now `0031_frontier_states` and follows
`0030_score_cost_claims`. A confirmed operator restoration saves the previous
unpriced state under the score lock. A preview makes no changes. The restoration
and history checks passed on SQLite and PostgreSQL.

### Review follow-up

Reproduce the lost trend after re-grading and after out-of-order replica
timestamps. Keep the existing schema, copy the history while holding the
source lock and preserve event order on replay and restoration. Exercise
malformed SQLite snapshot costs and model flags through the public trend.

Both reproductions failed before the fix. The replay now keeps its final
point when the second clock is one millisecond behind. The re-graded trend
keeps the intervening day with a price and no model classification. When
the re-grade first supplies routes, classification starts that day. A
PostgreSQL test reproduced a mixed history with the source lock disabled
and passed with the lock enabled. Invalid costs now remain unpriced and
unreadable model flags withhold the routes. Focused runs passed on SQLite
(110 tests) and PostgreSQL (16 tests), alongside Ruff and Pyright.

### Re-grades with missing model routes

Check that omitting optional routes on a re-grade preserves the original
classification date and stored providers without changing recipe identity.

The HTTP regression first returned an empty trend. The re-grade now
inherits omitted routes from the locked source and derives providers with
the same rule as a normal submission. The test verifies the original date,
the stored providers and the hash of the submitted recipe. The focused
suite passed on SQLite (111 tests) and PostgreSQL (44 tests).
