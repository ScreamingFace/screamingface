---
ticket: OME-2001
stack: scoreboard
status: done
started: 2026-12-08
finished: 2026-12-08
---
# Revision-note UI

## Intent
Complete OME-2001's scoreboard display: explain the revision actually shown, in initial HTML and browser navigation. User approved starting the UI after the code inspection. Existing OME-2001 covers PR 3; no duplicate ticket or reassignment.

## Planned changes
- Spec and plan for the bounded scoreboard slice.
- benchmark.html, portal.css, benchmark.js: plain-text note beneath revision controls, synchronized to loaded board scope.
- board_pages.py and board_content.py: include the matching stored note in initial public HTML without weakening the final privacy check.
- Append behavior tests for revision loading/switching and initial HTML.

## Test plan
Test missing/hostile notes, current/historical revisions, switching and delayed responses, list failures, initial HTML, private boards. Existing tests remain intact. Full scoreboard gates, CodeGraph path review, local desktop/mobile and light/dark preview.

## Acceptance
The note belongs to the displayed revision; no old note persists during a switch or failed load. No note means no empty UI. Plain text stays inert. Public initial HTML includes the note without JavaScript; private notes do not leak. No schema/API/ranking changes. Engine description cleanup remains separate OME-2001 work.

## Outcome
Implemented the approved scoreboard-only display and initial HTML path. Added 13 browser-logic cases in a separate Node suite and four structural page cases. Existing tests remain intact; the Node append-only gate does not parse modifications to existing files, so new cases live in revision-note.test.js with explicit gate and CI wiring.

- Full scoreboard gate runner passed: append-only check, Ruff, formatting, Pyright, Python suite/coverage floor and all portal Node suites. PostgreSQL-specific tests remain a CI check.
- Local Chromium preview at 1440x1000 and 390x844, light/dark: note wraps without page overflow; Previous hides the absent note; Latest restores it. No-JavaScript current/historical checks passed. Sample submissions are explicitly labelled, with the Engine's MMLU-Pro note.
- CodeGraph traced setRevisionNote through clearBoard/load/showRevisionNote, and leaderboard_page through _populated_board. Manual review confirmed stale callbacks are generation-guarded, text is escaped/textContent-only, and no new await follows the final privacy check. This was a coordinator review, not an independent review loop.
- Wisdom: one small existing-column query before the public-board read avoids recomputing counts for every revision. Existing API/schema/ranking remain unchanged. No new dependencies.
- Preview: http://localhost:9291/benchmarks/inspect-mmlu_pro/. Browser screenshots under /tmp/ome2001-ui-preview; not committed. Browser review session closed after verification.
- Commit: feat(scoreboard): show revision change notes on leaderboard pages.
- Deviations: Engine description cleanup intentionally remains a separate OME-2001 slice. This draft must not close the overall ticket.

## Independent review loop — 8 December

Ownership verified: PR #2330 author and connected GitHub identity are FilipBolt. Starting head a3d51df0d425a354772074e8c0fc838b945f4f7b; clean task worktree. Pinned comparison base (PR merge base): e067cfe55caf42585106febeea5fc18d98e00118. Remote main at review start: 2c94be4e647c3f741985959dce38ab6b9e4a9a98.

Scope remains the approved scoreboard-only spec: correct note for loaded revision, plain text, initial public HTML, no stale note during switching/failure, no privacy regression. Engine description cleanup remains outside this PR. User authorized review/fix loop and updates to this draft; no ready/merge/Linear/comment actions. Stop after two consecutive clean fresh reviews; human checkpoint before a fourth correction round or scope expansion.

Initial evidence: local full scoreboard gates passed; exact-head remote scoreboard Python 3.12/3.13 and PostgreSQL regressions passed. Broader Engine and CodeQL checks still pending. No inline review threads.


Round 1: fresh independent reviewer found no remaining verified actionable findings within scope at a3d51df0d against the pinned base. CodeGraph and source confirmed loaded-revision matching, stale-response guards, escaping and privacy ordering. 43 Node tests and 72 targeted Python tests passed. No browser check in this pass.

Round 2: a second fresh independent reviewer found no remaining verified actionable findings within scope on the same implementation. All 423 portal tests and 35 targeted page/revision Python tests passed. Chromium at 1280x900 and 390x844, light/dark: current and absent notes, historical switching, no-JavaScript initial pages, and a delayed HTTP 500 all behaved as specified. No horizontal overflow. Owned browser session closed.

Outcome: two consecutive clean independent passes; zero correction rounds; no code/test changes, unresolved verified defects or new scope decisions. Browser evidence is Chromium with local sample data; privacy/races were checked through source and tests, not concurrent production writes. Scoreboard CI (both Python versions and PostgreSQL) and CodeQL passed on a3d51df0d; broader Engine jobs remained running when the record was written. PR stays draft. This follow-up changes only the review record.
