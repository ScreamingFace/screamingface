---
ticket: OME-1728
stack: scoreboard
status: in_progress
started: 2026-12-14
finished:
---

# Owner submission management

Implement authenticated owner editing and confirmed withdrawal. Filip selected withdrawal with internal retention on 14 December. See the [spec](../spec/2026-12-14-owner-submission-management.md) and [implementation plan](../plan/2026-12-14-owner-submission-management.md).

## E30 alignment (2026-12-31)

The E30 design uses both `withdrawn_at` and `variant_note`. Keep the retained-record withdrawal implementation, with the DELETE route disabled by default pending confirmation of self-service. Leave notes independent of this setting. Remove the proposed credit and paper shortcut and its preview tests. E30 determines who can edit model credit. The existing per-score credit API remains available.

## Review fixes (2026-12-24)

Three self-reviews of PR #2381 (repo lanes; privacy and authorization; concurrency, migration and rebase) found the gaps in plan steps 5–12. Filip decided on 2026-12-24: withdraw the whole re-grade family; release the public recipe identity at withdrawal; a retry key counts only for the caller's own score; a variant note on any run (E30 needs it on solo runs); HubSpot skips withdrawn scores. He approved the implementation and the changed test assertions on 2026-12-24.

- Rebased onto `origin/main` (`f7fc45cd4`). Three conflicts, all additive: `portal/portal.css` (kept both), `board_content.py` `_community_cells` (variant note, then `model_details(row)`), SDK `leaderboards.py` (main's `spec_id` in the re-grade body, the PR's comment). Old head kept as local tag `pre-rebase-ome1728`. Scoreboard and SDK gates green after the rebase.
- Step 5, `029e3707b`: `scores/withdrawal.py` `withdraw_run` locks the named row and the original, then withdraws the original and every re-grade of it in one statement. The PR's own `test_withdrawal_blocks_regrade_without_naming_the_withdrawn_score[source_revision]` now expects 404 `unknown_score`, because the source is withdrawn with its re-grade.
- Step 6: new column `scores.released_content_hash` in 0030. A withdrawal moves `content_hash` into it. `_check_historical_withdrawals` refuses the owner's retry by either released hash; `_has_legacy_digest` reads the released hash for a withdrawn row. Deviation from the plan: the planned re-key to the owner-scoped hash was replaced, because the stored providers are derived from the routes and the hash uses the sent ones (`test_the_owners_retry_is_gone_when_stored_providers_differ_from_the_wire` failed with 201 before the fix). `test_leaderboard_routes.py` lists the new column as internal.
- Step 7: `_caller_key` drops a retry key that leads to anyone else's score, or to the caller's own score on another board; the request is then matched by content and the key stays bound. `_resolve_owned` honours a public key only for the caller's own score (or the content match itself) and reclaims only in the caller's private slot. `_reserve_replay_key` switches only to the caller's own winner. `_bind_new_key` binds with `ignore_conflicts`: a foreign winner keeps the key, the caller's own winner replays. Prior tests changed: the two approved assertions in `test_submission_retry_key_winner.py`; `test_store.py` reclaim race (loser is now the same submitter) and cross-board replay (now stored as Bob's own); `_caller_key` listed in the visibility exit guard.
- Step 8: PATCH no longer refuses a note on a non-fusion run. A replay never writes the note (`_replayed_provenance`), so `variant_note` left `_REPLAY_FIELDS` and the replay's identity gate and its `verified_owner` parameter went with it; PATCH still requires verified sign-in. Prior tests changed: `test_note_requires_declared_fusion_and_verified_management` (solo note is 200), `test_unverified_replay_cannot_clear_a_verified_fusion_note` and `test_unverified_replay_rechecks_note_after_waiting_for_its_row` (the replay is 200 and keeps the note). Also `test_racing_insert_on_another_board_wins_before_replay_mutates_content` for step 7, found on PostgreSQL. PostgreSQL run: 19 failures in `test_unreadable_saving.py` exist on main (SQLite `?` placeholders in raw SQL), unrelated.
- Step 9: `hubspot_sync` skips a withdrawn score at queue time (reason `withdrawn`), re-checks withdrawal before each write next to the private-board check (`_skip_due`), leaves withdrawn scores out of `_submissions` (count and last-active date), and out of the `waiting` count.
- Step 10: migration 0030 uses `AddNullableField`, whose reverse keeps the column on SQLite and whose forward skips an existing column. The reverse raises `MigrationRefused` for a withdrawn score (always) and for a variant note unless `SCOREBOARD_0030_DROP_VARIANT_NOTES=1`; with the override on SQLite it clears the notes. `check_rollback_safety` reads the same override and its note message now names the real risk. DEPLOYMENT.md drops the note-clearing writer capability. `test_migration_0030_reverse.py` runs the migration in process, on SQLite and PostgreSQL; against the old migration three of its tests failed (child rows lost, note not refused, no override). Prior test changed: `test_withdrawal_schema_downgrade.py` expects the columns kept on SQLite and no longer reads stderr text.
- Step 11: `check_rollback_safety.stored_conditions()` returns the counts (`StoredConditions`), and the PR's preflight tests compare those counts and compare the verdict to `format_verdict` of them, instead of searching the verdict text. `test_regrade_route.py` compares the whole refusal `detail`. The portal `edit-snippet` and `spec-meta-lines` tests compare whole snippets. Not changed: the portal's email check in `editSnippet` (`leaderboard-logic.js:516`, a regex the privacy review flagged) and main's own substring checks in `test_check_rollback_safety.py`.
- Test-change approvals recorded in `.claude/test-change-approvals/OME-1728.json` (Filip, 2026-12-25). `run_gates.py scoreboard --base origin/main`: all gates green, append-only check included.
- Self-review round 1 (2026-12-26), fixed:
  - **SDK-shaped submission after a withdrawal returned 500.** A withdrawn row has `content_hash` NULL, so legacy matching tried to recompute a binary-era digest from a NULL `correct_questions`. `_has_legacy_digest` now returns False for a hashed row without a correct count.
  - **A re-grade dropped the variant note.** The re-grade now copies it, like credit and paper.
  - **A retry racing a withdrawal after a board flip republished the run on PostgreSQL.** The locked lookup now also matches `released_content_hash`, which PostgreSQL re-checks after the lock wait.
  - **Possible deadlock between two withdrawals in one family.** `withdraw_run` now locks the original first, then the named score.
  - **Stale text.** README, DEPLOYMENT.md and the OpenAPI text still described the note-clearing replay 403 and the old withdrawal reservations. Also moved the misplaced `withdrawn_at`/`variant_note` field comment.
  - **Left as is:** splitting `store.py`, and the portal regexes (decided earlier).
- Self-review round 2 (2026-12-26), fixed:
  - **Another submitter's identical result racing the owner's withdrawal got 410 (reproduced on PostgreSQL).** `_replayed_row_survives` now treats a row someone else withdrew as gone, so the caller stores its own score. Only the owner's retry answers 410.
  - **The SDK mapped the new submit 410 to `scoreboard_contract_error`.** It now maps it to `score_withdrawn` (permanent).
  - **The 0030 reverse and the preflight ignored a cleared note kept in the edit history.** Both now count `score_metadata_events` note columns.
  - **Left for E30 U5, as planned:** SDK decoding of `variant_note` and SDK withdraw or note methods.
  - **Left as decided earlier:** the portal regexes.
- Self-review round 3 (2026-12-26):
  - **A captured result reposted by another submitter after a withdrawal returns 422 `frozen_copy_claimed`.** Filip chose to keep it: the copy stays with the withdrawn run as evidence. The spec and README now say so, and `test_withdrawal_identity_edges.py` pins it.
  - **Not changed (nonblocking):**
    - The edit snippet can name the unranked original when it ties on `submitted_at` with its re-grade. The tie and the "latest row" choice come from main.
    - A later re-grade copies the root's note, not a note set on an earlier re-grade. This matches how credit behaves since OME-1909.
    - Two checks in the `regrade` IntegrityError path cannot fire.
- Self-review round 4 (2026-12-26):
  - **CI never ran the new PostgreSQL race tests or the PostgreSQL reverse of 0030.** The reviewer showed that reverting the round-2 fix left CI green. Fixed: the PostgreSQL job now runs `test_withdrawal_identity_edges.py`, `test_withdrawal_released_identity.py`, `test_retry_key_ownership.py`, `test_migration_0030_reverse.py` and `test_owner_rollback_preflight.py`.
  - **`DELETE /v1/scores/{id}` documented only 204 and 422.** It now documents 401, 403, 404 and 503 too.
  - **The owner's own new run with the same result is refused with 410.** This was decided on 2026-12-24; the spec and README now say it in words.
  - **Not changed:** the note length limit applies before trimming, matching the documented `maxLength`.
- Self-review round 5 (2026-12-26): clean, no important findings.
  - **Nit fixed:** with the notes override set, the preflight said no notes were found. It now names the notes it will drop (`StoredConditions.notes_dropped`).
  - **Not changed (from main):** a HubSpot card already sent keeps a withdrawn score's counts until the person has a new due row. Scores on a board that later turns private behave the same way.
- Self-review round 6 (2026-12-26): clean, no important findings.
  - **Nits fixed:**
    - The preflight counts runs with a note once, not once per edit-history row.
    - The dropped-notes line also appears when something else refuses the rollback.
  - **Not changed:** staff delete or purge racing a withdrawal in one re-grade family can deadlock. PostgreSQL aborts one side (a retryable 503, or a staff error with nothing deleted), and no data is lost.
- Self-review round 7 (2026-12-26): one important finding. The clean-round count went back to 0.
  - **A withdrawal racing a staff delete of the run's original answered 204 and withdrew nothing (reproduced on PostgreSQL).** `withdraw_run` now takes the original from the named row after locking it.
  - **The Pareto-input and history-input withdrawn filters had no test.** `test_withdrawal_board_inputs.py` now pins both, as well as the count; removing either filter fails it.
  - **Two tests matched a regex against the purge refusal.** They now compare the whole message.
  - **Not changed:** the owner's changed replay racing their own withdrawal gets a retryable 409, and the retry gets 410. Nothing is published.
- Self-review round 8 (2026-12-26): clean, no important findings. Nits fixed:
  - **API text:** the DELETE text now says the whole run is withdrawn. The shared 403 text names the `disabled`-mode sign-in refusal. The PATCH text covers `variant_note`, and its 403 carries the private cache headers.
  - **Runbook:** DEPLOYMENT.md says that deleting a run's original detaches its re-grades.
  - **Test:** the HubSpot waiting count's withdrawn filter is now pinned (`test_hubspot_sync_withdrawn.py`).
- Self-review round 9 (2026-12-26): one important finding. The clean-round count went back to 0.
  - **A duplicate retry racing the owner's withdrawal could republish the run on PostgreSQL.** This happened when the retry's lookup ran before the first submission committed. `_check_historical_withdrawals` now locks the owner's rows under both the current and the other board's hash. The test is in `test_withdrawal_identity_edges.py`, which CI's PostgreSQL job already runs.
- Self-review round 10 (2026-12-26): clean, no important findings.
  - **Not changed:** a re-grade copies credit and note from the route's unlocked read of the source, so a PATCH committing in between leaves the re-grade with the older values. Authors and paper have had the same window since OME-1909.
- Self-review round 11 (2026-12-26): clean, no important findings.
  - **Fixed:** migration 0030 now creates the `released_content_hash` index (`idx_scores_released_content_hash`). Tortoise's `AddField` ignores `db_index=True`, so a migrated database had no index for the lookup that runs on every verified insert. `test_migration_0030_reverse.py` pins it on both databases.
  - **Fixed:** a comment in `_check_legacy_withdrawals` described the wrong SQLite index.
  - **Not changed:** the DELETE route's 422 uses FastAPI's default schema in OpenAPI.
- Self-review round 12 (2026-12-26): clean. Rounds 10, 11 and 12 were three clean rounds in a row, which ends the review loop.
  - **Test gaps closed (tests only):**
    - Two PostgreSQL probes in `test_withdrawal_family_races.py` cover the locks that keep a concurrent re-grade from republishing a withdrawn run. Removing either lock fails its probe.
    - `test_variant_note_any_run.py` checks that spec history returns the note.
  - **Still untested:** the note on the server-rendered board and in the two portal renderers.

### Integration with cost claims

The owner migration is now `0031_owner_submission_management` and follows
`0030_score_cost_claims`. That is the rollback target for owner management alone.
The note override is now `SCOREBOARD_0031_DROP_VARIANT_NOTES`. Regrading reads
the active source and its raw cost claim under the score lock. Restoring a cost
claim also excludes withdrawn runs. SQLite and PostgreSQL rollback and regrade
checks passed, including retention of child records.

### Review follow-up for PR #2381

Cover the owner's replay when a confirmed withdrawal releases the hash between
the first lookup and the locked read. Verify a genuine identity change still
returns 409. Exercise withdrawal of a SQLite score with an unreadable stored
cost and check that the withdrawal retains the released identity.

The new cases in `test_withdrawal_identity_edges.py` reproduced 409 for both
unchanged and corrected authors, and a decimal conversion error on withdrawal.
The locked replay query in `store.py` now matches the released hash only for a
withdrawn row with the same ID, board and owner. Both retries return 410.
An active result with a different hash still returns 409. This resolves the
race left open in round 7. The reads in `withdrawal.py` now select only the
IDs needed to lock and withdraw the run. The SQLite withdrawal returns 204
and retains the released hash.

Focused SQLite run passed 293 tests with 13 skipped. Ruff, formatting and
Pyright passed on the changed Python files. The rendered PostgreSQL queries
retain `FOR UPDATE` on both withdrawal reads that take locks and on replay.

### Retry keys and withdrawal after insert conflicts

Check the SQLite legacy row through its retry key, including another
participant's use of the same key. Exercise a withdrawal just before another
participant reserves a fresh key, and one between a failed insert and the
second lookup. Verify that only successful replays retain a reservation and
the owner's retry still gets 410 with or without a frozen copy.

Five new cases in `test_withdrawal_identity_edges.py` reproduced both decimal
conversion errors, the duplicate 201 for the second submitter, and 503 or 422
after the insert conflict. In `store.py` the key checks now read the target's
identity and withdrawal status before loading an active score. The public
key lookup excludes withdrawn rows in SQL. A replay locks and checks its
candidate before reserving a key. An unresolved conflict checks the verified
owner's released identities again before refusing a frozen copy or raising
the storage error.

All five cases now pass. The focused SQLite suite passed 357 tests with 14
skipped. The PostgreSQL retry and withdrawal suite passed 38 tests with 4
skipped. Ruff, formatting and Pyright passed on the changed Python files.

### Concurrent private keys, competing withdrawals and legacy JSON

Exercise submissions by one owner on two private boards racing for a key.
Check the retry response when a competing submitter withdraws immediately
after the insert conflict. Check damaged legacy provider and metadata JSON
on withdrawn and active SQLite rows.

The private key race reproduced a duplicate 201, the competing withdrawal
gave 503 and malformed JSON raised `FieldError`. In `store.py` a private key
can be reclaimed from another submitter only. The unresolved conflict check
returns 409 when another submitter released the same hash on this board
during the request, after checking the owner's withdrawal and copy claims.
The legacy comparison refuses a possible retry with 410 if its required
JSON cannot be read, after matching the owner, withdrawal and other fields.

The new cases in `test_retry_key_ownership.py` and
`test_withdrawal_identity_edges.py` also check successful retry after 409,
retention of the copy refusal, unaffected active rows and unrelated insert
errors after an earlier withdrawal.

Focused reruns passed 365 tests on SQLite with 14 skipped and 42 tests on
PostgreSQL with 8 skipped. Ruff, formatting and Pyright passed on the changed
Python files.

### Regrade conflict recovery, replay notes and withdrawal refusals

Reproduce a withdrawal after a regrade loses an insert conflict, a note
edited between replay lookup and update, and another submitter trying to
withdraw a legacy SQLite score with an unreadable cost. Check the credited
owner's withdrawal, the note returned with the new paper link, and the
public 403 and private 404 refusals.

The new tests reproduced a 503 on regrade, a missing note on replay, and
two cost conversion exceptions. Regrade now checks the credited owner's
withdrawals both before commit and after an unresolved insert conflict.
Active duplicate responses and unrelated storage errors keep their previous
handling. The replay response takes the note from the locked row without
adding it to the writable fields. The DELETE refusal checks only the score's
board and submitter. Other routes still load their full score.

The added cases in `test_withdrawal_family_races.py`,
`test_variant_note_any_run.py` and `test_withdrawal_retries.py` passed,
including a check that a regrader's own withdrawal cannot mask an unrelated
insert error. Focused runs passed 435 tests on SQLite with 14 skipped and
52 on PostgreSQL with 2 skipped. Ruff, formatting and Pyright passed on the
six changed Python files.

### Source note changes and competing results during regrading

Check setting or clearing the source note between the route lookup and the
locked regrade insert. Check that a different submitter withdrawing a
conflicting result during regrading returns a retryable, uncoded 409 and
the next request succeeds.

Both note cases initially returned the stale source value, and the competing
withdrawal returned 503. Regrades now copy the note from the locked source
alongside its cost claim. Later note edits remain local to the edited row.
Regrades and submissions share the competing withdrawal check. A competing
withdrawal during a regrade returns a string detail with 409, which the SDK
classifies as retryable. The next POST returned 201. The credited owner's
withdrawal still gets the permanent coded refusal and an unrelated insert
failure still returns 503.

Focused runs passed 438 tests on SQLite with 14 skipped and 72 on PostgreSQL
with 9 skipped. Ruff, formatting and Pyright passed on the changed Python files.

### Consistent credit and note on regrade

Extend the source edit race to cover the author list, paper link, both
metadata objects and note in a single PATCH. Check setting and clearing the
optional fields, and ensure later source edits do not affect the regrade.

Both cases returned the old paper link with the new note before the fix.
The insert now copies all five editable fields from the same locked source
as the cost claim. Both cases passed, including the comparison of stored
metadata and the check that later edits remain independent. Focused runs
passed 438 tests on SQLite and 72 on PostgreSQL. The final family race
suite passed 5 on SQLite with 3 skipped and all 8 on PostgreSQL. Ruff,
formatting and Pyright passed.

### Replaced submissions, edit history and HubSpot counts

Four regression cases failed before the fixes. Staff deletion and owner
withdrawal could each let a replay edit a replacement score without binding
the retry key. The service now returns a retryable 409 before that edit.
The next request binds the key and updates the replacement. If no replacement
exists, a different submitter can still publish the result immediately.

Unverified edit history now omits past variant notes and keeps credit edits.
Verified owners still see the notes. The HubSpot waiting count excludes
withdrawn scores already in the queue. The README distinguishes a retry key
still bound to a withdrawn score (410) from a public content match with
another submitter's active score (200).

The focused SQLite run passed 309 tests with 9 skipped. Three additional
local checks covered the two README outcomes together and staff deletion
with and without a replacement under the default configuration. Ruff,
formatting and Pyright passed on the six changed Python files.

### Retry after a PostgreSQL deadlock during withdrawal

A request test reproduced an uncaught asyncpg `DeadlockDetectedError` on
withdrawal. The route now returns the existing private, non-cacheable 503
response for this exception. The test checks the response body and headers,
then confirms that the score stays active until a successful retry.

The focused SQLite run passed 33 tests and skipped 9 PostgreSQL lock tests.
Ruff, formatting and Pyright passed on both changed Python files.
