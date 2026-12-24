---
id: OME-2210
linear_url: https://linear.app/openmined/issue/OME-2210/add-engine-prepared-router-input-schema-repository-and-dormant-put
status: In Progress
type: task
priority: high
labels: [screamingface-engine, autonomous, agentic]
parent: OME-1306
created: 2026-12-20
closed:
---

# Add Engine prepared Router input schema, repository, and dormant PUT route

Implement PostgreSQL prepared Router input schema, authority store, and dormant ingestion route in
`apps/screamingface-engine`:

- Add Tortoise `RunPython` migration `0005_prepared_input_authority.py` running qualified
  PostgreSQL `c14_g4_candidate_v2` DDL and PL/pgSQL writer functions via `execute_script`
  (`lock_timeout = '3000ms'`), recording a clean SQLite no-op and preserving `0001`–`0004`
  (`MigrationAutodetector == []`).
- Implement `runs/` `put_definition` / `put_question` authority store scoped by `owner_key` with
  24-hour retention, `RouterPolicy`-only definition enforcement, per-transaction 30-second bounds
  with bounded rollback/release pool recovery, atomic aggregate quota checks across the 16 frozen
  shard rows, and expired-bucket re-upload transitions, mounted on `_RunsLifecycle.start()` and
  failing closed on SQLite without touching worker, runner, or factory import boundaries.
- Mount dormant `PUT /v1/router-inputs/{kind}/sha256/{hex}` (`400 invalid_request` even when
  `run_registry is None`, lowercase 64-hex `422 invalid_request`, singleton `Content-Type` `415`,
  declared length cap `413`, `200` create/repeat with whole-second UTC `%Y-%m-%dT%H:%M:%SZ`,
  code-less `429`/`503` with `Retry-After`, `ROUTER_CODES` / `ENGINE_ERROR_CODES` unchanged,
  `router-input-ref-v1` remaining unadvertised).
- Align `docs/spec/2026-11-16-router-recipe-extension/contracts.md` `expires_at` format to
  exact whole-second UTC `YYYY-MM-DDTHH:MM:SSZ`.
- Update `apps/screamingface-engine/tests/unit/run_registry_support.py` (`_fresh_postgres()`
  schema drop) under the owner-approved `.claude/test-change-approvals/OME-2210.json` manifest.

Spec: `docs/spec/2026-11-16-router-recipe-extension/` (`C14`).
Plan: `docs/plan/2026-11-16-router-recipe-extension.md` section 10.
Ledger: `docs/work/2026-12-20-engine-prepared-router-inputs-storage.md`.
Branch: `OME-2210-engine-prepared-router-inputs-storage`.
