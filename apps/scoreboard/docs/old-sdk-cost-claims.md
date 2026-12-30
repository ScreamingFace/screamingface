# Verify and restore an old SDK cost claim (OME-1442)

New submissions from `screamingface` versions below `0.1.2` cannot publish a complete cost.
Those SDKs could report cached spend without the savings needed to calculate reproduction cost.
The score still ranks; its cost is partial and absent from the Pareto frontier. Missing or invalid
SDK versions get the same treatment. Other clients and existing stored rows are unchanged.

The original spend, provider savings and archive savings are retained privately. They are never
included in public responses or the private export used to approve a purge. A complete same-owner
resubmission from an unaffected client fills this unpublished cost and clears the claim. It cannot
overwrite a cost already published. Ordinary partial/unavailable rows retain existing replay rules.

## Operator restoration

Use this only after verifying that the retained amounts account for the entire execution,
including cached calls. Restoring an incomplete claim would reproduce the original bug.
This command uses `SCOREBOARD_DATABASE_URL`, like `scoreboard.delete_scores`.
Deploy migration `0030_score_cost_claims` before running the new code or this command.

Preview the exact score IDs on one benchmark:

```sh
python -m scoreboard.restore_cost_claims --benchmark BENCHMARK_ID --id SCORE_UUID --expect 1
```

The JSON output lists the original spend and each saving separately. A zero is a reported zero;
null means the component was not reported. Check all three before confirming with the same IDs:

```sh
python -m scoreboard.restore_cost_claims --benchmark BENCHMARK_ID --id SCORE_UUID --expect 1 --yes
```

Repeat `--id` for multiple scores and set `--expect` to their distinct count. Every selected row
must still hold an unpublished demoted claim. Missing IDs, duplicates, wrong benchmark, invalid
amounts or already restored/corrected rows refuse the whole operation. Rows are locked, validated
and restored in one transaction. Restoration clears the private claim and records enrichment time;
public reproduction cost then sums the three restored amounts using the existing rules.

No existing rows are backfilled. This command does not create missing claims and cannot repair
costs submitted before the migration. Private exports intentionally omit claims; they are not a
backup of this operator-only data.
