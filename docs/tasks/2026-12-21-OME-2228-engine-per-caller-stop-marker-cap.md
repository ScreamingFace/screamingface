---
id: OME-2228
linear_url: https://linear.app/openmined/issue/OME-2228/add-0006-migration-and-durable-per-caller-stop-marker-cap
status: In Progress
type: task
priority: high
labels: [screamingface-engine, agentic, autonomous]
parent: OME-1306
created: 2026-12-21
closed:
---

# Add 0006 migration and durable per-caller stop-marker cap

Add additive PostgreSQL migration `0006_marker_callers.py` and durable per-caller
unused-topic stop-marker accounting across Engine replicas and restarts while keeping the
frozen `0005` schema, digests, and forward-only rollback compatibility unchanged
(`URL4_CLOUD_ADVERTISED_CAPABILITIES` remains dormant `[]`):

- Create `public.c14_marker_callers (decision_id BIGINT PRIMARY KEY REFERENCES
  c14_g4_candidate_v2.admission_decisions (decision_id) ON DELETE CASCADE, caller TEXT NOT NULL)`
  with index `c14_marker_callers_caller (caller)` and `SET LOCAL lock_timeout = '3000ms'` on
  PostgreSQL only (`SQLite` records `0006` and creates nothing), so existing marker sweeps
  (`delete_spent_markers`) cascade attribution removal automatically even on pre-`0006` Engines.
- Attribute newly inserted unused-topic stop markers atomically to the verified caller inside the
  same statement and advisory lock (`MARKER_LOCK`), enforce `256` live unused-topic markers per
  verified caller (`CALLER_MARKERS = 256`, including shared `""` for unauthenticated requests)
  alongside the `4,096` global cap, compute `Retry-After` as the maximum release wait among
  refusing scopes, and keep admitted and already-marked stops uncharged with zero queue stop or
  purge on refusal (`runs/prepared_terminal_rows.py`, `runs/prepared_terminals.py`,
  `runs/prepared_stops.py`, `runs/prepared_marker_budget.py`).
- Add unit and PostgreSQL 16 integration coverage across migration locking and rollback,
  per-caller/global boundaries, multi-pool concurrency/restart isolation, sweep cascade, and
  HTTP/WebSocket entries, and apply owner-approved transitions in
  `apps/screamingface-engine/tests/unit/test_run_migration_prepared_inputs.py` and
  `apps/screamingface-engine/tests/unit/test_prepared_stop_budget.py` under
  `.claude/test-change-approvals/OME-2228.json`.

Spec: `docs/spec/2026-11-16-router-recipe-extension/contracts.md` (`OME-1306 spec C14`).
Plan: `docs/plan/2026-11-16-router-recipe-extension.md` section 10.
Ledger: `docs/work/2026-12-21-OME-2228-engine-per-caller-stop-marker-cap.md`.
Branch: `OME-2228-engine-per-caller-stop-marker-cap`.
