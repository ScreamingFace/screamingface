---
ticket: OME-2210
stack: screamingface-engine
status: in_progress
started: 2026-12-20
finished:
---

# OME-2210-engine-prepared-router-inputs-storage — Engine prepared Router input schema, repository, and dormant PUT route

## Intent

Land PostgreSQL migration `0005`, the `runs/` prepared-input authority repository, the dormant
`PUT /v1/router-inputs/{kind}/sha256/{hex}` endpoint, and the `contracts.md` whole-second
UTC precision alignment (`docs/spec/2026-11-16-router-recipe-extension/contracts.md`,
`docs/plan/2026-11-16-router-recipe-extension.md` section 10) ahead of worker NATS transport
and `router-input-ref-v1` capability advertisement.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/runs/migrations/0005_prepared_input_authority.py`
  and `migrations/sql/{c14_g4_candidate_v2_schema.sql,c14_g4_candidate_v2_writers.sql}`:
  Tortoise `RunPython` dialect dispatch executing qualified PostgreSQL `c14_g4_candidate_v2` DDL
  and PL/pgSQL writer functions via `execute_script` under `SET LOCAL lock_timeout = '3000ms'`,
  while recording a clean SQLite no-op and leaving `0001`–`0004` untouched.
- `apps/screamingface-engine/src/screamingface_engine/runs/{prepared_inputs.py,prepared_input_rows.py,prepared_input_quota.py,store_core.py,wiring.py}`:
  `put_definition` / `put_question` authority repository scoped by `owner_key` with 24-hour
  retention, `RouterPolicy`-only `definition` validation, per-transaction 30-second bounds with
  5-second bounded rollback and pool recovery, atomic aggregate principal/global quota checks
  across the 16 frozen shard rows, and expired-bucket re-upload transitions, mounted on
  `_RunsLifecycle.start()` and failing closed on SQLite with zero database imports in worker,
  runner, or factory modules.
- `apps/screamingface-engine/src/screamingface_engine/rest/router_inputs.py` and `app.py`:
  dormant `PUT /v1/router-inputs/{kind}/sha256/{hex}` route enforcing `400 invalid_request` even
  when `run_registry is None`, lowercase 64-hex `422 invalid_request`, singleton `Content-Type`
  `415 invalid_request`, declared `Content-Length` cap `413`, `200` create/repeat with
  whole-second UTC `%Y-%m-%dT%H:%M:%SZ`, and code-less `429`/`503`.
- `docs/spec/2026-11-16-router-recipe-extension/contracts.md`: whole-second UTC `expires_at`
  precision alignment.
- `apps/screamingface-engine/tests/unit/` (`prepared_input_support.py`, `router_inputs_support.py`,
  `run_registry_support.py` schema drop under `.claude/test-change-approvals/OME-2210.json`,
  and `test_prepared_input_*` / `test_router_inputs_put*` / `test_run_migration_prepared_inputs.py`),
  `docs/work/2026-12-20-engine-prepared-router-inputs-storage.md`, and
  `docs/tasks/2026-12-20-OME-2210-engine-prepared-router-inputs-storage.md`.

## Test plan

- Full unskipped Engine gate matrices on Python `3.12.9` and `3.13.11`
  (`uv run .claude/scripts/run_gates.py screamingface-engine --base origin/main`).
- PostgreSQL 16 (`URL4_CLOUD_TEST_PG=1 -m needs_postgres`) migration, dormant route, store
  contention/quota/expiry, and transaction-bound suites on Python `3.12.9` and `3.13.11`.
- Repo gates (`run_gates.py repo`, `check_mirror_status.py`, `git diff --check`).

## Acceptance

- All Python `3.12.9` and `3.13.11` Engine gates (including unskipped append-only check with
  `OME-2210.json`), PG16 suites, and repo mirror gates exit `0`, with `c14_x4/` untouched and
  `router-input-ref-v1` remaining unadvertised.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** 24 files total: 10 Engine source/migration/SQL files (`app.py`, `rest/router_inputs.py`, `runs/wiring.py`, `runs/store_core.py`, `runs/prepared_inputs.py`, `runs/prepared_input_rows.py`, `runs/prepared_input_quota.py`, `runs/migrations/0005_prepared_input_authority.py`, `runs/migrations/sql/c14_g4_candidate_v2_schema.sql`, `runs/migrations/sql/c14_g4_candidate_v2_writers.sql`), 10 Engine test/support files (`prepared_input_support.py`, `router_inputs_support.py`, `run_registry_support.py`, `test_prepared_input_capacity.py`, `test_prepared_input_store.py`, `test_prepared_input_transaction_bound.py`, `test_prepared_input_wiring.py`, `test_router_inputs_put.py`, `test_router_inputs_put_postgres.py`, `test_run_migration_prepared_inputs.py`), `docs/spec/2026-11-16-router-recipe-extension/contracts.md`, `.claude/test-change-approvals/OME-2210.json`, `docs/work/2026-12-20-engine-prepared-router-inputs-storage.md`, and `docs/tasks/2026-12-20-OME-2210-engine-prepared-router-inputs-storage.md`.
- **Commits:** Single commit on branch `OME-2210-engine-prepared-router-inputs-storage` over base `18b90a976021fb35c6ac3183575d0e19d00e9f99`.
- **Gates:** Unskipped `uv run .claude/scripts/run_gates.py screamingface-engine --base origin/main` passed (`ALL GATES GREEN`) on both Python `3.12.9` and `3.13.11` (`✓ approved OME-2210 test transition: tests/unit/run_registry_support.py`, `ruff check`, `ruff format --check`, `uv run --isolated --frozen pyright`, `check_layering.py`, and `pytest -n auto --dist worksteal --cov=screamingface_engine --cov=url4.streaming --cov-fail-under=80 -q` with `16222 passed, 847 skipped`, coverage `96.46%` verified on `3.12.9`); PostgreSQL 16 lane (`URL4_CLOUD_TEST_PG=1 uv run --isolated --frozen pytest -m needs_postgres -v`) passed `423 passed, 238 skipped` on `3.12.9`; `uv run .claude/scripts/run_gates.py repo --base origin/main`, `python3 .claude/scripts/check_mirror_status.py`, and `git diff --check origin/main` all exited `0`.
- **Deviations:** `None`
