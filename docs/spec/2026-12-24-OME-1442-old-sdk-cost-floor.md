# OME-1442 — old SDK cost floor

Only a `complete` cost submitted by client `screamingface` below PEP 440 version `0.1.2` is affected. Empty or invalid versions count as below the floor. Other named clients and an absent client block retain current behavior.

Store an affected submission with `run_cost_status=partial`, with all three public money fields null. Preserve its spend, provider savings and archive savings in separate nullable, unpublished columns. The API contract is unchanged. The score continues to rank, but has no cost and cannot enter the cost frontier. Existing rows are not reclassified or backfilled.

Replay decision: within the existing same-owner replay transaction, a complete cost from an unaffected client may replace a demoted, unpublished claim, clearing all claim columns. An old-client replay cannot replace the original claim. Existing published costs and ordinary partial/unavailable rows retain their current fill-only behavior. Spend and both savings always move as one snapshot.

An operator command accepts a benchmark and exact score IDs, shows the proposed restoration by default, and writes only with explicit confirmation and an expected count. Every row must belong to that benchmark, have a valid retained claim, remain partial, and have no public amount or savings. Validate all rows under row locks and restore atomically; refuse the entire selection if any row fails. Clear the claim on restoration and date the enrichment so historical frontier calculations do not backdate the newly published cost.

The claim is excluded from ScoreSchema and every public/private export projection. No response field, new UI, automatic backfill, or production data write is included.

Regrading preserves the source execution's public cost and private claim together; it must not
substitute the regrader's claim or lose the source's unpublished amounts.
