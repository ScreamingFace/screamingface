# OME-1442 implementation plan

1. Add failing storage/version-policy tests against current main.
2. Add nullable private money columns and migration 0030, and a shared initial/replay cost helper.
3. Implement a named-score restore command with dry run, count guard, locked validation and atomic updates.
4. Exercise routes, frontier, exports, replay and migration on SQLite/PostgreSQL.
5. Trace affected callers with CodeGraph, inspect the diff, run full scoreboard/repo gates and publish a draft PR.
