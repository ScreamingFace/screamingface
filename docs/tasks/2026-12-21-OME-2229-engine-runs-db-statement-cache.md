---
id: OME-2229
linear_url: https://linear.app/openmined/issue/OME-2229/isolate-tortoise-executor-cache-across-runsdbpy-context-lifecycles
status: In Progress
type: task
priority: high
labels: [screamingface-engine, agentic, autonomous]
parent: OME-1306
created: 2026-12-21
closed:
---

# Isolate Tortoise EXECUTOR_CACHE across runs/db.py context lifecycles

Isolate process-global Tortoise ORM 1.1.8 statement compilation in
`apps/screamingface-engine/src/screamingface_engine/runs/db.py` across sequential SQLite and
PostgreSQL context lifecycles while keeping other connections sharing the process untouched:

- Add `_forget_compiled_statements()` in
  `apps/screamingface-engine/src/screamingface_engine/runs/db.py` to remove only `CONNECTION`-keyed
  (`"runs"`) entries from `tortoise.backends.base.executor.EXECUTOR_CACHE` before
  `open_context`, `migrate`, and `init_db`, without clearing entries belonging to other connection
  names (such as `"default"`).
- Add combined offline and PostgreSQL 16 unit coverage in
  `apps/screamingface-engine/tests/unit/test_run_db_statement_cache.py` (5 offline tests for
  eviction across `migrate`, `open_context`, and `init_db`, foreign-connection preservation, and
  concurrent same-dialect safety; 2 `needs_postgres` tests for `SQLite -> PostgreSQL -> SQLite`
  and `PostgreSQL -> SQLite` round-trips with SQLite `$1` named-parameter `DeprecationWarning`
  escalated to an error).
- Leave all existing tests untouched, add zero schema migrations, and leave
  `URL4_CLOUD_ADVERTISED_CAPABILITIES` dormant at `[]`.

Ledger: `docs/work/2026-12-21-OME-2229-engine-runs-db-statement-cache.md`.
Branch: `OME-2229-engine-runs-db-statement-cache`.
