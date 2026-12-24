---
ticket: OME-2227
stack: screamingface-engine
status: in_progress
started: 2026-12-21
finished:
---

# OME-2227-engine-dormant-router-input-ref-capability -- Recognize dormant router-input-ref-v1 Engine capability

## Intent

Register `ROUTER_INPUT_REF_CAPABILITY_ID = "router-input-ref-v1"` as a recognized capability ID in
`apps/screamingface-engine/src/screamingface_engine/config.py` (`OME-1306 spec C12`,
`docs/plan/2026-11-16-router-recipe-extension.md` section 10), requiring `ROUTER_CAPABILITY_ID`
(`router-v1`), while keeping `URL4_CLOUD_ADVERTISED_CAPABILITIES` dormant at `[]` with zero
schema, `runs/`, `contracts.md`, or `packages/` changes.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/config.py`: define
  `ROUTER_INPUT_REF_CAPABILITY_ID = "router-input-ref-v1"`, add it to `RECOGNIZED_CAPABILITY_IDS`,
  add `{ROUTER_CAPABILITY_ID}` to `_CAPABILITY_DEPENDENCIES`, and update comments while keeping
  `advertised_capabilities` default `[]`.
- `apps/screamingface-engine/tests/unit/test_router_input_ref_capability_config.py`: new 18-case
  unit test suite covering constant parity with `PREPARED_INPUT_CAPABILITY_ID`, dormant `[]`
  default, env/code seam admission with `router-v1` (sorted `GET /v1/capabilities` payload),
  missing-`router-v1` refusal, and near-variant/duplicate guards.
- `apps/screamingface-engine/tests/unit/test_router_capabilities_config.py` and
  `apps/screamingface-engine/tests/unit/test_prepared_input_wiring.py`: updated under
  `.claude/test-change-approvals/OME-2227.json` while leaving `tests/unit/test_rest_capabilities.py`
  unchanged.
- `docs/tasks/2026-12-21-OME-2227-engine-dormant-router-input-ref-capability.md` and
  `docs/work/2026-12-21-OME-2227-engine-dormant-router-input-ref-capability.md`.

## Test plan

- Full unskipped Engine gate matrices on Python `3.12.9` and `3.13.11` (`run_gates.py
  screamingface-engine --base origin/main`, offline with PostgreSQL and NATS env vars unset).
- Repo gates (`check_mirror_status.py`, `run_gates.py repo --base origin/main`,
  `git diff --check origin/main`).

## Acceptance

- Both Python `3.12.9` and `3.13.11` Engine gates (including unskipped append-only test check with
  `OME-2227.json`) and repo mirror gates exit `0`, default `advertised_capabilities` remains `[]`,
  and `tests/unit/test_rest_capabilities.py`, `runs/`, `contracts.md`, and `packages/` stay
  untouched.

## Outcome (fill at the end -- required before COMMIT)

- **Actual files:** 7 files total: `apps/screamingface-engine/src/screamingface_engine/config.py`, `apps/screamingface-engine/tests/unit/test_router_input_ref_capability_config.py`, `apps/screamingface-engine/tests/unit/test_router_capabilities_config.py`, `apps/screamingface-engine/tests/unit/test_prepared_input_wiring.py`, `.claude/test-change-approvals/OME-2227.json`, `docs/tasks/2026-12-21-OME-2227-engine-dormant-router-input-ref-capability.md`, and `docs/work/2026-12-21-OME-2227-engine-dormant-router-input-ref-capability.md` (`0` migrations/DDL, `0` `runs/`, `0` `contracts.md`, and `0` `packages/` changes; `tests/unit/test_rest_capabilities.py` unchanged; `URL4_CLOUD_ADVERTISED_CAPABILITIES` default remains `[]`).
- **Tests:** `env -u URL4_CLOUD_TEST_PG -u URL4_CLOUD_TEST_NATS_URL UV_PYTHON=3.12.9 uv run .claude/scripts/run_gates.py screamingface-engine --base origin/main` and `env -u URL4_CLOUD_TEST_PG -u URL4_CLOUD_TEST_NATS_URL UV_PYTHON=3.13.11 UV_PROJECT_ENVIRONMENT=<env313> uv run --python 3.12.9 .claude/scripts/run_gates.py screamingface-engine --base origin/main` both exited `0` (`ALL GATES GREEN`: `approved OME-2227 test transition: tests/unit/test_prepared_input_wiring.py`, `approved OME-2227 test transition: tests/unit/test_router_capabilities_config.py`, `append-only test check`, `ruff check`, `ruff format --check`, `uv run --isolated --frozen pyright`, `check_layering.py`, and unskipped `pytest -n auto --dist worksteal --cov=screamingface_engine --cov=url4.streaming --cov-fail-under=80 -q`); `python3 .claude/scripts/check_mirror_status.py`, `uv run .claude/scripts/run_gates.py repo --base origin/main`, and `git diff --check origin/main` all exit `0` after this update.
- **Deviations:** `None`
