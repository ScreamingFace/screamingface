# OME-2001 — Revision-note UI plan

1. Append integration tests using existing browser harness; add structural initial-page tests with real SQLite revision records. Observe failures first.
2. Render a plain-text paragraph for the loaded revision, updating when either the revision list or the board arrives. Clear on board replacement; retain initial HTML on a failed metadata request.
3. Read stored notes before get_leaderboard's final privacy check, match its returned revision, and render through existing escaping helpers. No counted-list request or schema change.
4. Run targeted tests, full scoreboard gates and CodeGraph traces. Inspect local desktop/mobile light/dark and no-JavaScript previews.
5. Record results; leave Engine description cleanup explicitly outstanding under OME-2001. Prepare the user-owned PR only after local visual verification.
