---
ticket: OME-2209
stack: screamingface
status: in_progress
started: 2026-12-20
finished:
---

# OME-2209-sdk-prepared-router-inputs — SDK prepared Router input authoring, transport, and validation

## Intent

Implement the Client SDK prepared Router input authoring, transport, and validation layer in
`packages/screamingface` (`docs/spec/2026-11-16-router-recipe-extension/` `C1`-`C19`, `C12`,
`C13`, `C17`; `docs/plan/2026-11-16-router-recipe-extension.md` section 10). Live prepared-input
execution remains gated on the Engine advertising `router-input-ref-v1` alongside `router-v1`.

## Planned changes

- `packages/screamingface/src/screamingface/_surface/prepared.py`, `__init__.py`, `_surface/router.py`:
  immutable receipt-backed `PreparedRouterDefinition` and `PreparedRouterQuestion` types, inert
  `Router.with_prepared_definition(ref)`, and public exports.
- `packages/screamingface/src/screamingface/client.py`: `prepare_router_definition`,
  `prepare_router_question` (sync/async), and widened `route_answer` overload preserving
  `str -> RoutedAnswer`.
- `packages/screamingface/src/screamingface/_engine/router_inputs.py`, `_engine/router_prepare.py`,
  `_evaluation/router_prepare.py`: prepared-input validation, `PUT /v1/router-inputs/{kind}/sha256/{hex}`,
  whole-second UTC receipt validation, bounded `O1`-`O8` retry budget across Cloudflare Access
  re-authentication, and `C17` code-point enforcement.
- `packages/screamingface/src/screamingface/_engine/catalog.py`, `_evaluation/runner.py`,
  `_inference/calls.py`, `_evaluation/capability_requirements.py`, `_engine/inline_router.py`,
  `_engine/root_get.py`, `_evaluation/inline_router_checks.py`, `_evaluation/router_carrier.py`,
  `_evaluation/router_compile.py`, `_evaluation/router_reference.py`: fresh conditional `Vote`
  catalog validation (`304` `ETag` parity), `C12` `router-input-ref-v1` capability gating on
  evaluation/chat/standalone paths, and `C13` prepared `503`/`409` handling.
- `packages/screamingface/tests/_prepared_input_fixtures.py` and
  `packages/screamingface/tests/test_router_prepare_*.py` (`binding`, `bounds`, `chat`,
  `freshness`, `outcomes`, `reauth`, `receipt`, `registered`, `root_answers`, `standalone`,
  `transport`, `typing`, `wire`).
- `packages/screamingface/tests/public_surface_snapshot.json` and `packages/screamingface/CHANGELOG.md`
  plus the owner-approved test-change manifest for `OME-2209`.
- `docs/work/2026-12-20-sdk-prepared-router-inputs.md` and
  `docs/tasks/2026-12-20-OME-2209-sdk-prepared-router-inputs.md`.

## Test plan

- Offline transport doubles covering `PUT` wire order, `O1`-`O8` retries, re-auth attempt budgets,
  zero-request local size/surrogate/drift refusals, `Vote` `304`/drift revalidation, `C12`, `C13`,
  `C17`, and `PreparedRouter*` immutability and typing overloads.
- Full `packages/screamingface` gate suites (`run_gates.py screamingface --base bd13e7aef53faf64d1e4a232953776868b115ec8`) on
  Python `3.12.9` and `3.13.11` plus `check_mirror_status.py`.

## Acceptance

- All configured Client SDK gates exit `0` on Python `3.12.9` and `3.13.11` (`pyright` `0`
  errors, coverage `>= 95%`, approved `public_surface_snapshot.json` transition passing
  `append-only`), and `check_mirror_status.py` exits `0`.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** The 33 Client SDK source, test, snapshot, and changelog files plus `.claude/test-change-approvals/OME-2209.json`, `docs/work/2026-12-20-sdk-prepared-router-inputs.md`, and `docs/tasks/2026-12-20-OME-2209-sdk-prepared-router-inputs.md` (36 files total).
- **Commits:** Single commit on branch `OME-2209-sdk-prepared-router-inputs` over base `bd13e7aef53faf64d1e4a232953776868b115ec8`.
- **Gates:** All offline Client SDK stack gates (`UV_OFFLINE=1 UV_PYTHON=3.12.9` and `3.13.11` `uv run .claude/scripts/run_gates.py screamingface --base bd13e7aef53faf64d1e4a232953776868b115ec8`) exited `0` (`ALL GATES GREEN`): `append-only` approved `packages/screamingface/tests/public_surface_snapshot.json` via `OME-2209`, `ruff check`, `ruff format --check`, `pyright --extra notebook` (`0` errors, `0` warnings), full `pytest` (`12201 passed, 56 skipped`, coverage `97.24%` on both `3.12.9` and `3.13.11`), focused `tests/test_router_prepare_*.py` (`314 passed` on `3.12.9`), `tests/credit_refresh.test.mjs`, `tests/browser/analytics-colab.test.cjs`, `scripts/check_notebooks.py`, `uv build`, `scripts/check_distribution.py`, plus `uv lock --check`, `run_gates.py repo`, `check_mirror_status.py`, and `git diff --check`.
- **Deviations:** `None`
