# OME-1903 implementation plan

1. Inspect model evidence and build a temporary preview using a production leaderboard snapshot, matching score identity rather than latest-by-name.
2. Approved 21 December: compact count disclosure beneath the name, following the current-style mock.
3. Add optional `declared_models` to RankedLeaderboardEntry using the already-read exact-row model map; preserve absence and private response contracts. No per-row network reads or database migration.
4. Render accessible model disclosure in both server HTML and JavaScript rows, with existing tokens and mobile horizontal table scrolling.
5. Add meaningful API, rendering, escaping, absence and disclosure tests. Check full targeted gates and local desktop/mobile themes before any PR update.
6. Review affected paths with CodeGraph; publish a draft PR only after the local behavior is concrete and validated.
