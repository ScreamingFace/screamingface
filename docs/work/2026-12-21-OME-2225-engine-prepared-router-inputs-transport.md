---
ticket: OME-2225
stack: screamingface-engine
status: in_progress
started: 2026-12-21
finished:
---

# OME-2225-engine-prepared-router-inputs-transport -- Engine prepared Router input NATS delivery, stop controls, and cleanup

## Intent

Land the NATS core prepared-input request/reply delivery path, three-stage `t_read` cutoff
enforcement, HTTP/WebSocket admission and stop controls, unread-stop settlement, and cycle-bounded
cleanup sweeps inside `apps/screamingface-engine` (`docs/spec/2026-11-16-router-recipe-extension/contracts.md`,
`docs/plan/2026-11-16-router-recipe-extension.md` section 10) with zero schema changes and
`router-input-ref-v1` remaining unadvertised. Durable cross-replica/restart per-caller marker
accounting (`256/caller`) stays deferred to a separate additive migration (`0006`) prior to
activation.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/` (80 files: 39 new modules, 41 updated):
  - App-held HMAC grant key (`Settings.prepared_input_grant_key` from
    `URL4_CLOUD_PREPARED_INPUT_GRANT_KEY`, failing closed when unset and omitted from worker env
    and chart secrets) and core NATS request/reply delivery with raw-byte wire headers and
    responder/client budget enforcement (`adapters/prepared_input_nats.py`,
    `runner/prepared_input_client.py`, `prepared_input_wire.py`, `world/router_prepared_input.py`,
    `world/router_prepared_run.py`, `runs/prepared_read_service.py`, `runs/prepared_authority.py`).
  - Admission/ordinary-stop serialization, `LISTEN`-aware `>= 20%` Runs DB pool reserve, atomic
    global 4,096 unused-marker ceiling with computed `Retry-After`, per-App 2 concurrent
    unused-marker cap per caller, signed `exp` / `exp + 3600` retention with no-`exp`
    fail-unconfirmed, uncharged admitted/live stops, zero queue stop/purge on refusal, and
    unread-stop settlement on confirmed stop (`runs/prepared_stops.py`, `runs/prepared_wiring.py`,
    `runs/prepared_signals.py`, `adapters/queue_runner.py`, `rest/stopping.py`, `ws/bridge.py`).
  - Cycle-bounded keyset sweep fairness and expiry/orphan cleanup (`runs/prepared_get_sweep.py`,
    `runs/prepared_terminals.py`, `runs/store_expiry.py`) with zero DDL/migration edits, zero
    `auth/jwt.py` changes, zero `contracts.md` changes, and zero `packages/` changes.
- `apps/screamingface-engine/tests/` (94 files: 93 new unit/integration tests and helpers, plus
  `tests/unit/test_catalog_wiring.py` updated under `.claude/test-change-approvals/OME-2225.json`).
- `docs/work/2026-12-21-OME-2225-engine-prepared-router-inputs-transport.md` and
  `docs/tasks/2026-12-21-OME-2225-engine-prepared-router-inputs-transport.md`.

## Test plan

- Full unskipped Engine gate matrices on Python `3.12.9` and `3.13.11`
  (`uv run .claude/scripts/run_gates.py screamingface-engine --base origin/main`).
- Live PostgreSQL 16 lane (`URL4_CLOUD_TEST_PG=1 -m needs_postgres`) on Python `3.12.9`.
- Repo gates (`check_mirror_status.py`, `run_gates.py repo --base origin/main`, `git diff --check`).

## Acceptance

- All Python `3.12.9` and `3.13.11` Engine gates (including unskipped append-only test check with
  `OME-2225.json`), live PG16 suites, and repo mirror gates exit `0`, with `0` DDL edits,
  `0` `packages/url4` / SDK / `contracts.md` changes, and `router-input-ref-v1` remaining
  unadvertised.

## Outcome (fill at the end -- required before COMMIT)

- **Actual files:** 177 files total: 80 Engine source modules (39 new, 41 updated), 94 Engine test/support files (93 new files, plus `tests/unit/test_catalog_wiring.py` updated under `.claude/test-change-approvals/OME-2225.json`), `.claude/test-change-approvals/OME-2225.json`, `docs/tasks/2026-12-21-OME-2225-engine-prepared-router-inputs-transport.md`, and `docs/work/2026-12-21-OME-2225-engine-prepared-router-inputs-transport.md` (`0` migrations/DDL, `0` `auth/jwt.py`, `0` `contracts.md`, and `0` `packages/` changes; `router-input-ref-v1` remains unadvertised).
- **Tests:** `UV_PYTHON=3.12.9 uv run .claude/scripts/run_gates.py screamingface-engine --base origin/main` and `UV_PYTHON=3.13.11 UV_PROJECT_ENVIRONMENT=<env313> uv run --python 3.12.9 .claude/scripts/run_gates.py screamingface-engine --base origin/main` both exited `0` (`ALL GATES GREEN`: `approved OME-2225 test transition: tests/unit/test_catalog_wiring.py`, `append-only test check`, `ruff check`, `ruff format --check`, `uv run --isolated --frozen pyright`, `check_layering.py`, and unskipped `pytest -n auto --dist worksteal --cov=screamingface_engine --cov=url4.streaming --cov-fail-under=80 -q`); live PostgreSQL 16 lane (`URL4_CLOUD_TEST_PG=1 uv run --isolated --frozen --python 3.12.9 pytest -m needs_postgres -n auto --dist worksteal -q`) passed `753 passed, 260 skipped` (`260` broker/other gated tests without live NATS URL); `python3 .claude/scripts/check_mirror_status.py`, `uv run .claude/scripts/run_gates.py repo --base origin/main`, and `git diff --check origin/main` all exit `0` after this update.
- **Deviations:** `None`
