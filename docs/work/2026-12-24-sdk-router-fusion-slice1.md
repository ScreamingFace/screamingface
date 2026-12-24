---
ticket: OME-2240
stack: screamingface
status: done
started: 2026-12-24
finished: 2026-12-24
---

# Router as root Fusion member and C17 evaluation preflight

## Intent

Accept an `sf.Router` (`select="one"`, required, no prepared definition) as a
direct member of a root `sf.Fusion` / `sf.Fanout >> sf.Synthesize` in the Client
SDK, and verify scoring classifiers against `GET /v1/classifiers` immediately
before evaluation Run registration. Engine capability discovery stays dormant
(`URL4_CLOUD_ADVERTISED_CAPABILITIES=[]`). This is the first SDK slice under the
[Router plan](../plan/2026-11-16-router-recipe-extension.md),
[C15](../spec/2026-11-16-router-recipe-extension/contracts.md),
[C13/C17](../spec/2026-11-16-router-recipe-extension/contracts-entry.md), and
[C18/C19](../spec/2026-11-16-router-recipe-extension/contracts-placement.md).

## Planned changes

Under `packages/screamingface/` and `docs/spec/2026-11-16-router-recipe-extension/`:

- Compile each direct Router member with its own block, selector and keywords
  calls, and read its joined answer into its panel slot through
  `/ensemble/router/v1/member`.
- Decode and validate member position, admit envelope, calls, panel slot and
  member read in both readers, recompiling the enclosing Fusion to identical
  bytes (C15).
- Require `router-v1` and `router-placement-v1` (plus `classify-frozen-copy-v1`
  when capturing or replaying a frozen copy) before Run registration.
- Update accounting to omit candidates proven unopened by a Router member while
  preserving declared rows when stored Fusion Router definitions cannot prove
  them.
- Keep chat, code rendering and all other placements refused with messages that
  name the position.
- Refuse non-scalar `Model` role metadata (array or object) as invalid metadata
  and stored Fusion non-integer/`"all"` quorum with `ValueError` while keeping
  `TypeError` on `sf.Fanout`.
- Add `_evaluation/classifier_preflight.py` and wire `GET /v1/classifiers`
  immediately before `register_run` in `runner.py`, `_evaluation/url4.py` and
  `client.py` for root and Fusion-member scoring `sf.Router` evaluations (Recipe
  and raw URL4, sync and async, capture on/off), skipping replay, regrade and
  non-scoring plans.
- Update `contracts.md` and `contracts-placement.md` for C15 direct-member rules
  and C18 writer-as-Recipe wording.
- Update four existing Router test files (`test_router_surface.py`,
  `test_router_gate_branch.py`, `test_router_chat_placement.py`,
  `test_router_recipe_metadata.py`) under
  `.claude/test-change-approvals/OME-2240.json`, keeping both JSON snapshots
  unchanged.

## Test plan

Verify compile, decode, canonical recompile parity, refusal ordering, capability
gating, accounting, and `GET /v1/classifiers` preflight across sync/async,
Recipe/raw URL4, and capture modes. Check exact `limits: null` semantics:
`["text"]` rows are retained by the catalogue reader and refused with
`routing_profile_mismatch`, while `["choice"]` and `["text", "choice"]` rows are
omitted and refused with `routing_profile_not_found`. Exercise offline SDK-to-Engine
integration with blocked sockets and run the full SDK CI gate set.

## Acceptance

- Direct root Fusion Router members compile, execute against the Engine, decode
  with canonical byte parity, and drop only proven unopened candidate rows.
- Scoring classifier evaluations check `GET /v1/classifiers` once, fresh, before
  registration for both root and Fusion-member placements and leave earlier
  refusals unchanged.
- Dormant default Engine (`[]`) refuses Router-member Fusion before classifier
  listing and registration.
- No Engine, URL4, dependency, lockfile, or activation changes.

## Outcome

- **Actual files:** 46 files in the two feature commits (`+4738/-196`), plus
  `.claude/test-change-approvals/OME-2240.json` and this work ledger. No changes
  under `apps/`, `packages/url4/`, `pyproject.toml`, or `uv.lock`.
- **Null-limits contract note:** Commit prose on the second commit grouped
  `limits: null` under `routing_profile_not_found`. Runtime code, contracts and
  tests follow C17: `["text"]` with `limits: null` refuses as
  `routing_profile_mismatch`; `["choice"]` and `["text", "choice"]` with
  `limits: null` are omitted and refuse as `routing_profile_not_found`.
- **Checks:**
  - Offline SDK-to-Engine integration (sockets blocked, mock transports):
    - Dormant default `create_app()` (`[]`) refused Router-member `sf.Fusion`
      with `EngineCapabilityError` before `/v1/classifiers` and registration.
    - Partial `["router-v1"]` Engine refused Router-member `sf.Fusion` on
      missing `router-placement-v1`, while root `sf.Router` reached
      `GET /v1/classifiers` and the spy registration port.
    - Enabled `["router-v1", "router-placement-v1", "classify-frozen-copy-v1"]`
      with Engine `read_classifier_rows`: 48 refusals (0 registrations) and
      8 spy admissions across root/member, Recipe/raw URL4, and capture off/on,
      covering missing, duplicate, unusable, `limits: null`, and UTF-8 label
      byte boundary cases.
    - Separate in-process `build_world` executions of SDK-compiled Router-member
      Fusion URL4 on `MEDXPERT`: both `alpha` and `beta` selections scored `1.0`
      (`coverage=1.0`), called the unselected route `0` times, delivered
      `member_1: SIBLING_OUT\nmember_2: ROUTER_OUT_<winner>` to the outer
      synthesizer in author order, emitted only selected operations, passed
      `_decode_candidate` canonical recompile, kept `rebuild_decoded` refused,
      and built one checked `candidate_router_plan`.
  - Offline SDK gates (Python 3.12.9, `DO_NOT_TRACK=1`): `uv lock --check`
    (237 packages), `ruff check`, `ruff format --check` (1,072 files),
    `pyright --extra notebook` (0 errors, 0 warnings, 0 informations),
    `node --test tests/credit_refresh.test.mjs` (1 pass),
    `node --test tests/browser/analytics-colab.test.cjs` (12 pass),
    `scripts/check_notebooks.py`, `uv build --offline` (sdist and wheel),
    `scripts/check_distribution.py`, and full pytest with `--cov=screamingface
    --cov-fail-under=95`: 97.32% coverage (31,679 statements, 848 missed),
    14,043 passed and 56 skipped in an export without `.git`, plus
    `tests/e2e/workbench/test_image_fixtures.py` 8 passed after initializing
    `.git` in that disposable export (all 5 manifest SHA-256 digests matched;
    combined 14,048 passed, 56 skipped, 0 failed).
  - Read-only repository checks: `check_mirror_status.py` (exit 0) and
    `test_run_gates.py` (49/49 OK).
- **Unverified / deferred:** Hosted CI (Python 3.12 and 3.13 on Linux), live
  real-model qualification, and capability activation remain deferred.
- **Deviations:** None.
