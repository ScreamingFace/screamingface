# Implement owner editing and withdrawal

1. Add nullable withdrawal and variant-note fields. Extend the existing transactional credit editor and retain its audit trail.
2. Require mesh-verified ownership for the management page and withdrawal. Apply visibility to ranking inputs, history, catalog, homepage and direct score access. Preserve frozen-copy retention.
3. Link each history row to a protected owner page. Populate credit from a private owner-only read. Show a separate withdrawal confirmation.
4. Test ownership, private rows, immutable evidence, rankings after withdrawal, replay handling, and keyboard and mobile interactions with local fixtures.
