---
id: OME-2232
linear_url: https://linear.app/openmined/issue/OME-2232/add-additive-0007-topic-owners-table-and-cross-kind-root-get-isolation
status: In Progress
type: task
priority: high
labels: [screamingface-engine]
parent: OME-1306
created: 2026-12-22
closed:
---

# Add additive 0007 topic owners table and cross-kind root GET isolation

Add PostgreSQL-only migration `0007_topic_owners` (`public.c14_topic_owners`) and one-kind-per-topic
root `GET /?q=` isolation in `screamingface-engine`, gated behind the existing off-by-default
`prepared_input_fleet_enabled` (`URL4_CLOUD_PREPARED_INPUT_FLEET_ENABLED`, default `False`) fleet
switch:

- **Additive migration (`runs/migrations/0007_topic_owners.py`):** PostgreSQL-only, single
  transaction with `SET LOCAL lock_timeout = '3000ms'`, irreversible (SQLite records the migration
  and creates nothing). Adds `public.c14_topic_owners(topic PK, kind ordinary|prepared,
  retain_until NOT NULL)` and a partial index. Lost-record recovery accepts an existing relation
  only when `pg_class` reports `relkind = 'r'` and `relpersistence = 'p'` (permanent logged table)
  and columns, constraints, and indexes match exactly; an `UNLOGGED` table of the same shape is
  refused without recording `0007` or modifying existing rows. Migrations `0001`..`0006` and both
  C14 SQL files remain byte-identical.
- **Topic owner claim (`runs/topic_owners.py`, `runs/prepared_admission.py`, `rest/topic_owner.py`,
  `rest/routes.py`):** Both root `GET` kinds claim the topic via `INSERT ... ON CONFLICT DO
  NOTHING RETURNING` followed by `SELECT ... FOR UPDATE` under explicit `READ COMMITTED`. A prepared
  `GET` takes its topic decision first and then claims `prepared`; an `ordinary` owner refuses it
  as duplicate and rolls back the decision, holds, and charge. An ordinary `GET` claims in a short
  transaction (`3000ms` lock bound) after all existing checks and before the topic claim, queue
  read, audience hold, and schedule; a `prepared` owner returns the existing code-less `409`, an
  unreadable owner fails closed with `503` and `Retry-After`, and an expired reservation returns
  `401`.
- **Fail-closed startup guard (`runs/prepared_wiring.py`, `runs/wiring.py`, `config.py`):**
  `check_fleet_store` refuses hosted startup with `PreparedInputConfigError` when
  `prepared_input_fleet_enabled=True` and no PostgreSQL Runs settlement store is available (in
  `install_runs` when Runs are off and in `_RunsLifecycle.start` as a backstop). Local apps and
  switch-off hosted apps keep their existing behavior with no claim.
- **Contract and tests (`docs/spec/2026-11-16-router-recipe-extension/contracts.md`):** Documents
  the narrow cross-kind `409`, shared-mode `503`, and sticky ordinary owner in C14; adds 6 new
  unit/PostgreSQL test modules; updates line 114 of `tests/unit/test_run_migration_marker_callers.py`
  under `.claude/test-change-approvals/OME-2232.json`. `URL4_CLOUD_ADVERTISED_CAPABILITIES` remains
  dormant `[]`.

Ledger: `docs/work/2026-12-22-OME-2232-engine-c14-topic-owners.md`.
Branch: `OME-2232-engine-c14-topic-owners`.
