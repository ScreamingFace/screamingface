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
