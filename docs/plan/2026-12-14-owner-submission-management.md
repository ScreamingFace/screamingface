# Owner submission API

1. Extend the existing metadata PATCH and audit log with a fusion variant note.
2. Add confirmed owner withdrawal on the score resource. Filter withdrawn scores before ranking and aggregation, in history, and on direct lookups. Preserve execution evidence.
3. Document both API methods and offer a copyable Python edit template for the latest submission in the Run menu. Display the saved note beside the fusion name and in run history.
4. Verify ownership, private rows, immutable evidence, ranking fallback, and replay handling.

## Review fixes (2026-12-24)

Three self-reviews of PR #2381 found the gaps below; the spec records the decisions. One unit, test first, scoreboard gates green before commit.

5. Withdraw the whole re-grade family in one transaction: the score, its `regraded_from` source, and every re-grade of either, owner-matched, one timestamp. Test: a re-graded copy leaves the board and its public lookup returns 404.
6. Add the nullable, indexed `scores.released_content_hash` to migration 0030 (not yet applied anywhere). At withdrawal, move `content_hash` into it and clear `content_hash`, on every board. Before an insert, refuse the verified owner's retry when either hash matches one of their released hashes. Tests: another submitter's identical result returns 201 with their credit; the owner's retry returns 410 on both visibilities, across a board flip, and when the stored providers differ from the sent ones. (Changed 2026-12-24: recomputing the owner-scoped hash from the row is unreliable, because the row stores derived providers.)
7. A retry key counts only when its score has the caller's submitter and board; otherwise ignore the key, match by content, and leave the binding alone. Tests: in `test_submission_retry_key_winner.py` both the `public` and the `withdrawn` cases return the caller's own score with 200 (two changed assertions, recorded in `.claude/test-change-approvals/OME-1728.json`); the same key with a changed payload from the same submitter still returns the original score.
8. Variant note on any run: drop the declared-fusion gate in PATCH, and stop replays from clearing a note or requiring verified sign-in for it. Tests: a solo run keeps its note through a replay under `auth_mode=disabled`; PATCH sets and clears a solo run's note.
9. HubSpot sync: skip withdrawn scores in `_queue`, `_submissions` and `_waiting`, and re-check a queued score at sync time. Test: a score withdrawn after queueing is skipped and not counted.
10. Migration 0030 reverse: refuse while notes exist unless the override is set, as the preflight does; on SQLite keep the nullable columns instead of rebuilding `scores`. Test: downgrade on SQLite with an idempotency key, a metadata event and a reproduction keeps all three.
11. Replace text checks in tests with structured ones: preflight returns counts, `test_regrade_route.py` compares the parsed detail, the downgrade test checks the error type, portal snippet tests compare whole strings.
12. Rebase on `origin/main`: two trivial conflicts (`portal/portal.css`, `board_content.py` `_community_cells`).
