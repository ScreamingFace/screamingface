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
