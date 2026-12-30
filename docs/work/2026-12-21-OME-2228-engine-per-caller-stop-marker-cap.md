---
ticket: OME-2228
stack: screamingface-engine
status: in_progress
started: 2026-12-21
finished:
---

# OME-2228-engine-per-caller-stop-marker-cap -- Add 0006 migration and durable per-caller stop-marker cap

## Intent

Make the per-caller bound on unused-topic stop markers (`256` live markers per verified caller,
including the shared `""` unauthenticated bucket) durable across Engine replicas and restarts
ahead of activating prepared Router inputs (`OME-1306 spec C14`,
`docs/spec/2026-11-16-router-recipe-extension/contracts.md`,
`docs/plan/2026-11-16-router-recipe-extension.md` section 10). Each newly created marker is
charged atomically to its caller inside the existing `MARKER_LOCK` transaction, refused stops
return the maximum release wait among refusing scopes, frozen `0005` SQL digests and catalog stay
byte-identical, and pre-`0006` Engines continue serving ordinary runs and cascading attribution
cleanup during marker sweeps.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/runs/migrations/0006_marker_callers.py`
  (new): PostgreSQL-only `public.c14_marker_callers (decision_id BIGINT PRIMARY KEY REFERENCES
  c14_g4_candidate_v2.admission_decisions (decision_id) ON DELETE CASCADE, caller TEXT NOT NULL)`
  with index `c14_marker_callers_caller (caller)` and `SET LOCAL lock_timeout = '3000ms'`;
  SQLite records the migration without creating tables.
- `apps/screamingface-engine/src/screamingface_engine/runs/prepared_terminal_rows.py`,
  `prepared_terminals.py`, `prepared_stops.py`, and `prepared_marker_budget.py`: atomic
  same-statement CTE marker attribution (`WITH m AS (...) INSERT INTO public.c14_marker_callers`),
  per-caller `marker_wait` sharing `_standing`, `CALLER_MARKERS = 256`, `MarkerBudget.caller_cap`,
  and max-of-refusing `MarkerRefused` wait under `MARKER_LOCK`.
- `apps/screamingface-engine/tests/unit/` (5 new suites: `test_run_migration_marker_callers.py`,
  `test_prepared_stop_caller_markers.py`, `test_prepared_stop_caller_durability.py`,
  `test_prepared_stop_caller_entries.py`, `test_prepared_stop_caller_charge.py`) plus two
  owner-approved prior-test transitions pinned in `.claude/test-change-approvals/OME-2228.json`
  (`test_run_migration_prepared_inputs.py` and `test_prepared_stop_budget.py`).
- `docs/tasks/2026-12-21-OME-2228-engine-per-caller-stop-marker-cap.md` and
  `docs/work/2026-12-21-OME-2228-engine-per-caller-stop-marker-cap.md`.

## Test plan

- Full unskipped Engine gate matrices on Python `3.12.9` and `3.13.11`
  (`run_gates.py screamingface-engine --base origin/main` with `URL4_CLOUD_TEST_PG` unset).
- Live PostgreSQL 16 lanes (`URL4_CLOUD_TEST_PG=1 pytest -m needs_postgres -n 3 --dist worksteal -q`)
  on both Python `3.12.9` and `3.13.11`.
- Repo gates (`check_mirror_status.py`, `run_gates.py repo --base origin/main`,
  `git diff --check origin/main`).

## Acceptance

- Both Python `3.12.9` and `3.13.11` Engine gates (with `.claude/test-change-approvals/OME-2228.json`
  bound), both live PostgreSQL 16 lanes, and repo mirror gates exit `0`, frozen `0005` SQL
  remains unchanged, and `URL4_CLOUD_ADVERTISED_CAPABILITIES` remains dormant `[]`.

## Outcome (fill at the end -- required before COMMIT)

- **Actual files:** 15 files total: 12 Engine files (`apps/screamingface-engine/src/screamingface_engine/runs/migrations/0006_marker_callers.py`, 4 updated `runs/` modules, 5 new test modules, and 2 owner-approved prior-test updates in `tests/unit/test_run_migration_prepared_inputs.py` and `tests/unit/test_prepared_stop_budget.py`), `.claude/test-change-approvals/OME-2228.json`, `docs/tasks/2026-12-21-OME-2228-engine-per-caller-stop-marker-cap.md`, and `docs/work/2026-12-21-OME-2228-engine-per-caller-stop-marker-cap.md` (`0` edits to frozen `0005` SQL digests, `contracts.md`, `config.py`, or `packages/`; `URL4_CLOUD_ADVERTISED_CAPABILITIES` remains dormant `[]`).
- **Tests:** `env -u URL4_CLOUD_TEST_PG -u URL4_CLOUD_TEST_NATS_URL UV_PYTHON=3.12.9 uv run .claude/scripts/run_gates.py screamingface-engine --base origin/main` and `env -u URL4_CLOUD_TEST_PG -u URL4_CLOUD_TEST_NATS_URL UV_PYTHON=3.13.11 UV_PROJECT_ENVIRONMENT=<env313> uv run --python 3.12.9 .claude/scripts/run_gates.py screamingface-engine --base origin/main` both exited `0` (`ALL GATES GREEN`: `approved OME-2228 test transition: tests/unit/test_prepared_stop_budget.py`, `approved OME-2228 test transition: tests/unit/test_run_migration_prepared_inputs.py`, `append-only test check`, `ruff check`, `ruff format --check`, `uv run --isolated --frozen pyright`, `check_layering.py`, and unskipped `pytest -n auto --dist worksteal --cov=screamingface_engine --cov=url4.streaming --cov-fail-under=80 -q`); live PostgreSQL 16 lanes (`URL4_CLOUD_TEST_PG=1 env -u URL4_CLOUD_TEST_NATS_URL uv run --isolated --frozen --python 3.12.9 pytest -m needs_postgres -n 3 --dist worksteal -q` and `--python 3.13.11`) each passed `769 passed, 260 skipped` (`260` broker/other gated tests without live NATS URL); `python3 .claude/scripts/check_mirror_status.py`, `uv run .claude/scripts/run_gates.py repo --base origin/main`, and `git diff --check origin/main` all exit `0` after this update.
- **Deviations:** `None`
