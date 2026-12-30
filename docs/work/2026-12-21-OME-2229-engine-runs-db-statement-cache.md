---
ticket: OME-2229
stack: screamingface-engine
status: in_progress
started: 2026-12-21
finished:
---

# OME-2229-engine-runs-db-statement-cache -- Isolate Tortoise EXECUTOR_CACHE across runs/db.py context lifecycles

## Intent

Tortoise ORM 1.1.8 stores each model's compiled `INSERT`, `DELETE`, and `UPDATE` SQL in one
process-global dict, `tortoise.backends.base.executor.EXECUTOR_CACHE`, keyed by
`(connection_name, schema, db_table)`. Because every Run registry context opened by
`apps/screamingface-engine/src/screamingface_engine/runs/db.py` names its connection `runs`
whichever backend URL it targets, opening a PostgreSQL context after SQLite in the same process
reuses SQLite `?` placeholders, and opening SQLite after PostgreSQL reuses `$n` placeholders and
`RETURNING`. This change makes `runs/db.py` evict only its own `CONNECTION`-scoped cache entries
across `open_context`, `migrate`, and `init_db` so sequential SQLite and PostgreSQL contexts in
one process remain isolated without disturbing other Tortoise connections.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/runs/db.py`: add
  `_forget_compiled_statements()` removing `EXECUTOR_CACHE` keys where `key[0] == CONNECTION` and
  invoke it before initialization in `open_context`, `migrate`, and `init_db`.
- `apps/screamingface-engine/tests/unit/test_run_db_statement_cache.py`: add offline SQLite tests
  and `needs_postgres` PostgreSQL 16 cross-dialect round-trip tests covering `Run` create,
  `save(update_fields=...)`, `get`, and `delete` with `DeprecationWarning` escalated to an error
  for reused `$1` named parameters on SQLite.
- Zero existing test edits, zero migrations, zero `config.py`, `contracts.md`, or `packages/`
  edits.
- `docs/tasks/2026-12-21-OME-2229-engine-runs-db-statement-cache.md` and
  `docs/work/2026-12-21-OME-2229-engine-runs-db-statement-cache.md`.

## Test plan

- Full unskipped Engine gate matrices on Python `3.12.9` and `3.13.11` (`run_gates.py
  screamingface-engine --base origin/main` with `URL4_CLOUD_TEST_PG` and
  `URL4_CLOUD_TEST_NATS_URL` unset).
- Focused live PostgreSQL 16 suite `tests/unit/test_run_db_statement_cache.py` on both Python
  `3.12.9` and `3.13.11` (`URL4_CLOUD_TEST_PG=1`).
- Repo mirror and diff gates (`check_mirror_status.py`, `run_gates.py repo --base origin/main`,
  `git diff --check`).

## Acceptance

- Sequential SQLite and PostgreSQL contexts opened through `runs/db.py` never collide on compiled
  `EXECUTOR_CACHE` statements; foreign connection entries remain intact.
- Dual-Python offline Engine gates, focused PostgreSQL 16 cross-dialect tests, and repo mirror gates
  exit `0` with zero modifications to existing tests.

## Outcome (fill at the end -- required before COMMIT)

- **Actual files:** 4 files total: `apps/screamingface-engine/src/screamingface_engine/runs/db.py`, `apps/screamingface-engine/tests/unit/test_run_db_statement_cache.py`, `docs/tasks/2026-12-21-OME-2229-engine-runs-db-statement-cache.md`, and `docs/work/2026-12-21-OME-2229-engine-runs-db-statement-cache.md` (zero existing tests modified; zero migrations, `config.py`, `contracts.md`, or `packages/` changes).
- **Tests:** Unskipped Engine gate matrices (`env -u URL4_CLOUD_TEST_PG -u URL4_CLOUD_TEST_NATS_URL ... run_gates.py screamingface-engine --base origin/main`) passed (`ALL GATES GREEN`, `rc=0`) on both Python `3.12.9` and `3.13.11` (append-only test check, `ruff check`, `ruff format --check`, isolated `pyright`, layering check, and `pytest -n auto --dist worksteal --cov=screamingface_engine --cov=url4.streaming --cov-fail-under=80 -q`). Focused live PostgreSQL 16 suite (`URL4_CLOUD_TEST_PG=1 env -u URL4_CLOUD_TEST_NATS_URL pytest -q tests/unit/test_run_db_statement_cache.py`) passed `7 passed` on Python `3.12.9` (`3.37s`) and `7 passed` on Python `3.13.11` (`7.23s`). Repository mirror and diff gates (`check_mirror_status.py`, `run_gates.py repo --base origin/main`, `git diff --check`) exit `0`.
- **Deviations:** The 5 offline tests and 2 `needs_postgres` tests were combined in a single module `apps/screamingface-engine/tests/unit/test_run_db_statement_cache.py` rather than split across separate offline and `_pg.py` files.
