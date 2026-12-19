---
ticket: OME-2207
stack: screamingface-engine
status: in_progress
started: 2026-12-19
finished:
---

# OME-2207-engine-prepared-question-pair — Engine C3 prepared-question pair dispatch and lease parity

## Intent

Add the offline Engine C3 prepared-question pair dispatch, `bounded_code` upstream exclusion, and
prepared-lease parity in `apps/screamingface-engine` (`docs/spec/2026-11-16-router-recipe-extension/`
C2, C3, C4, C11, C14; `docs/plan/2026-11-16-router-recipe-extension.md` section 10). Prepared
input authorities in this change use in-process test doubles only; concrete PostgreSQL and mTLS
adapters remain separate follow-up landings.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/world/router_evidence.py`: exclude
  internal `router_input_unavailable` and `router_input_invalid` from upstream-row
  `bounded_code` folding while preserving existing error-code mapping and case folds.
- `apps/screamingface-engine/src/screamingface_engine/world/router_definition_set.py` and
  `apps/screamingface-engine/src/screamingface_engine/world/router_steps.py`: record
  `Declaration.prepared = True` only for verified prepared definitions, return sorted
  `prepared_rows()`, and align prepared-definition snapshot parity including failed attempts.
- `apps/screamingface-engine/src/screamingface_engine/world/router_spec_ref.py`: harden
  over-limit (`> 65,536` UTF-8 bytes) claim detection with bounded non-recursive root scanning for
  decodable `schema == "screamingface.router-spec-ref.v1"` claims while keeping oversized
  inline `router-spec.v1` envelopes on the standard manifest/ADMIT lifecycle.
- `apps/screamingface-engine/src/screamingface_engine/world/router_prepared_input.py`,
  `apps/screamingface-engine/src/screamingface_engine/world/router_prepared_run.py`,
  `apps/screamingface-engine/src/screamingface_engine/world/router_question.py`,
  `apps/screamingface-engine/src/screamingface_engine/world/router_answer.py`,
  `apps/screamingface-engine/src/screamingface_engine/world/router_admit.py`,
  `apps/screamingface-engine/src/screamingface_engine/world/gateway_endpoints.py`,
  `apps/screamingface-engine/src/screamingface_engine/runner/executor.py`, and
  `apps/screamingface-engine/src/screamingface_engine/runner/main.py`: standalone
  prepared-question pair handoff, isolated authority lifecycle, `16,384` vs `16,385` UTF-8 byte
  enforcement, capture/replay invariants, and executor freeze parity.
- Unit tests across 15 files (`apps/screamingface-engine/tests/unit/test_router_admit_input_seed.py`,
  `test_router_answer_prepared.py`, `test_router_input_authority.py`,
  `test_router_input_code_bound.py`, `test_router_prepared_claim_root.py`,
  `test_router_prepared_composition.py`, `test_router_prepared_executor.py`,
  `test_router_prepared_freeze.py`, `test_router_prepared_lifetime.py`,
  `test_router_prepared_parity.py`, `test_router_prepared_refusal_run.py`,
  `test_router_prepared_root.py`, `test_router_prepared_run.py`, `test_router_prepared_scan.py`,
  and `test_router_question.py`).
- `docs/work/2026-12-19-engine-prepared-question-pair.md`: unit work ledger.
- `docs/tasks/2026-12-19-OME-2207-engine-prepared-question-pair.md`: Linear task mirror.

## Test plan

- Prepared question `16,384` / `16,385` UTF-8 cap, capture/replay parity, phase isolation, and
  zero provider calls on refusal.
- Root-only decodable `router-spec-ref.v1` scan vs oversized inline `router-spec.v1` envelopes.
- Prepared definition snapshot parity on succeeded and failed attempts plus `bounded_code`
  exclusions.
- Full Engine suite (`ruff check`, `ruff format --check`, isolated frozen `pyright`, layering
  check, and Engine pytest with coverage).

## Acceptance

- All existing and new Engine checks pass offline on a clean rebased branch with `0` pyright
  errors, clean layering, and zero unintended capability activation.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** All 10 modified and 17 new Engine files listed above plus this ledger and
  `docs/tasks/2026-12-19-OME-2207-engine-prepared-question-pair.md`.
- **Commits:** Single commit on branch `OME-2207-engine-prepared-question-pair` over base
  `fcd76c5edf883ae6f5853aef0acbf393a2650237`.
- **Gates:** All offline Engine stack gates (`UV_OFFLINE=1 UV_PYTHON=3.12.9`) passed on Python
  3.12.9: ruff check, ruff format check, pyright (`0` errors, `0` warnings), layering check OK,
  full Engine pytest (`16140 passed, 789 skipped`, coverage `96.86%`), Router unit suite (`2441
  passed`); mirror status check and `git diff --check` green.
- **Deviations:** None.
