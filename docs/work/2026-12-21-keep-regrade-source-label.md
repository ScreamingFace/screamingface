---
ticket: OME-2098
stack: scoreboard, screamingface
status: in_progress
started: 2026-12-21
---

# Preserve published labels on regrade

Both SDK clients send the original score's leaderboard label with the replayed result. The Scoreboard returns HTTP 422 with `different_spec_id` for a mismatched label. A client with the fix works against the previous Scoreboard release. Upgrade regrade operators' clients before enabling the server guard so an old client cannot finish a replay only to have it refused.

On 21 December, the public MathVista histories showed 15 mislabeled regrades at revision `126be76d042c445b`. Each score's `regraded_from` points directly to its original `-with-explanation` row at `ca4cd0f692d18f0e`. Four other historical labels ending in the same suffix did not meet these repair criteria.

## One-time production repair

Use the [manifest](assets/ome-2098/mathvista.json) and [repair script](assets/ome-2098/repair_mathvista.py) in a Scoreboard environment with the target database set in `SCOREBOARD_DATABASE_URL`.

1. Run `python repair_mathvista.py mathvista.json` and retain the output with the operation record. This reads the matched rows, verifies the original content hashes and checks for collisions.
2. With database write access, run `python repair_mathvista.py mathvista.json --apply`. The script repeats those checks under locks and updates only the label and its dependent content hash in one transaction. Any failed check rolls back the batch.
3. Repeat the read-only run. All 15 labels and hashes should match the target. Verify that Latest and the corresponding public history pages show the new labels.

A local rehearsal covered dry run, rollback after a late mismatch, application and an already-applied retry. The production database dry run and write are pending access.
