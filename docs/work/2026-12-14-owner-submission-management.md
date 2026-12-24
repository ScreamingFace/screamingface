---
ticket: OME-1728
stack: scoreboard
status: in_progress
started: 2026-12-14
finished:
---

# Owner submission management

Implement authenticated owner editing and confirmed withdrawal. Filip selected withdrawal with internal retention on 14 December. See the [spec](../spec/2026-12-14-owner-submission-management.md) and [implementation plan](../plan/2026-12-14-owner-submission-management.md).

## Review fixes (2026-12-24)

Three self-reviews of PR #2381 (repo lanes; privacy and authorization; concurrency, migration and rebase) found the gaps in plan steps 5–12. Filip decided on 2026-12-24: withdraw the whole re-grade family; release the public recipe identity at withdrawal; a retry key counts only for the caller's own score; a variant note on any run (E30 needs it on solo runs); HubSpot skips withdrawn scores. He approved the implementation and the changed test assertions on 2026-12-24.

- Rebased onto `origin/main` (`f7fc45cd4`). Three conflicts, all additive: `portal/portal.css` (kept both), `board_content.py` `_community_cells` (variant note, then `model_details(row)`), SDK `leaderboards.py` (main's `spec_id` in the re-grade body, the PR's comment). Old head kept as local tag `pre-rebase-ome1728`. Scoreboard and SDK gates green after the rebase.
- Step 5, `029e3707b`: `scores/withdrawal.py` `withdraw_run` locks the named row and the original, then withdraws the original and every re-grade of it in one statement. The PR's own `test_withdrawal_blocks_regrade_without_naming_the_withdrawn_score[source_revision]` now expects 404 `unknown_score`, because the source is withdrawn with its re-grade.
- Step 6: new column `scores.released_content_hash` in 0030. A withdrawal moves `content_hash` into it. `_check_historical_withdrawals` refuses the owner's retry by either released hash; `_has_legacy_digest` reads the released hash for a withdrawn row. Deviation from the plan: the planned re-key to the owner-scoped hash was replaced, because the stored providers are derived from the routes and the hash uses the sent ones (`test_the_owners_retry_is_gone_when_stored_providers_differ_from_the_wire` failed with 201 before the fix). `test_leaderboard_routes.py` lists the new column as internal.
- Step 7: `_caller_key` drops a retry key that leads to anyone else's score, or to the caller's own score on another board; the request is then matched by content and the key stays bound. `_resolve_owned` honours a public key only for the caller's own score (or the content match itself) and reclaims only in the caller's private slot. `_reserve_replay_key` switches only to the caller's own winner. `_bind_new_key` binds with `ignore_conflicts`: a foreign winner keeps the key, the caller's own winner replays. Prior tests changed: the two approved assertions in `test_submission_retry_key_winner.py`; `test_store.py` reclaim race (loser is now the same submitter) and cross-board replay (now stored as Bob's own); `_caller_key` listed in the visibility exit guard.
- Step 8: PATCH no longer refuses a note on a non-fusion run. A replay never writes the note (`_replayed_provenance`), so `variant_note` left `_REPLAY_FIELDS` and the replay's identity gate and its `verified_owner` parameter went with it; PATCH still requires verified sign-in. Prior tests changed: `test_note_requires_declared_fusion_and_verified_management` (solo note is 200), `test_unverified_replay_cannot_clear_a_verified_fusion_note` and `test_unverified_replay_rechecks_note_after_waiting_for_its_row` (the replay is 200 and keeps the note). Also `test_racing_insert_on_another_board_wins_before_replay_mutates_content` for step 7, found on PostgreSQL. PostgreSQL run: 19 failures in `test_unreadable_saving.py` exist on main (SQLite `?` placeholders in raw SQL), unrelated.
- Step 9: `hubspot_sync` skips a withdrawn score at queue time (reason `withdrawn`), re-checks withdrawal before each write next to the private-board check (`_skip_due`), leaves withdrawn scores out of `_submissions` (count and last-active date), and out of the `waiting` count.
