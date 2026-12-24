# Owner submission API

1. Extend the existing metadata PATCH and audit log with a fusion variant note.
2. Add confirmed owner withdrawal on the score resource. Filter withdrawn scores before ranking and aggregation, in history, and on direct lookups. Preserve execution evidence.
3. Document both API methods and offer a copyable Python edit template for the latest submission in the Run menu. Display the saved note beside the fusion name and in run history.
4. Verify ownership, private rows, immutable evidence, ranking fallback, and replay handling.

## Review fixes (2026-12-24)

Three self-reviews of PR #2381 found the gaps below; the spec records the decisions. One unit, test first, scoreboard gates green before commit.

5. Withdraw the whole re-grade family in one transaction: the score, its `regraded_from` source, and every re-grade of either, owner-matched, one timestamp. Test: a re-graded copy leaves the board and its public lookup returns 404.
6. At withdrawal, move a public row's `content_hash` to the owner-scoped hash, or to NULL when the owner already holds it. Tests: another submitter's identical result returns 201 with their credit; the owner's retry still returns 410, in both the moved and the NULL case.
7. Answer 410 on a retry key only for the caller's own withdrawn score with the same content; otherwise treat the key as unknown. Test: the cross-board key case in `test_submission_retry_key_winner.py` no longer returns 410 for an active submission.
8. Variant note on any run: drop the declared-fusion gate in PATCH, and stop replays from clearing a note or requiring verified sign-in for it. Tests: a solo run keeps its note through a replay under `auth_mode=disabled`; PATCH sets and clears a solo run's note.
9. HubSpot sync: skip withdrawn scores in `_queue`, `_submissions` and `_waiting`, and re-check a queued score at sync time. Test: a score withdrawn after queueing is skipped and not counted.
10. Migration 0030 reverse: refuse while notes exist unless the override is set, as the preflight does; on SQLite keep the nullable columns instead of rebuilding `scores`. Test: downgrade on SQLite with an idempotency key, a metadata event and a reproduction keeps all three.
11. Replace text checks in tests with structured ones: preflight returns counts, `test_regrade_route.py` compares the parsed detail, the downgrade test checks the error type, portal snippet tests compare whole strings.
12. Rebase on `origin/main`: two trivial conflicts (`portal/portal.css`, `board_content.py` `_community_cells`).
