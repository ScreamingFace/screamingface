---
ticket: OME-2206
stack: screamingface
status: in_progress
started: 2026-12-19
finished:
---

# OME-2206-sdk-router-stored-recipe-reader — SDK C15 stored-Recipe reader seam and shared carrier encoder

## Intent

Add the offline Client SDK C15 stored-Recipe reader seam and shared private original-carrier
encoder in `packages/screamingface` ahead of public writer exposure (`docs/spec/2026-11-16-router-recipe-extension/`
C3, C9, C15; `docs/plan/2026-11-16-router-recipe-extension.md` section 10). Existing callers
stay unwired, bare URL4 decode and replay keep failing closed on prepared references, no public API
is added, and `accounting.py` and `router_reference.py` remain unchanged.

## Planned changes

- `packages/screamingface/src/screamingface/_evaluation/router_carrier.py`: shared private
  original-carrier encoder (`carrier_text`, `reference_envelope`, `reference_carrier`) escaping
  literal `$` (`\u0024`) and DEL (`\x7f` -> `\u007f`) without mutating canonical C3 definition
  `D`, rejecting lone surrogates, and enforcing the `65,536` UTF-8 byte cap.
- `packages/screamingface/src/screamingface/_evaluation/router_compile.py`: reuse `carrier_text`
  from `_evaluation/router_carrier.py`.
- `packages/screamingface/src/screamingface/_evaluation/router_stored.py`: C15 stored-definition
  verification and carrier substitution (`stored_envelope`, `with_reference_carriers`).
- `packages/screamingface/src/screamingface/url4.py`: private `router_definitions=()` parameter
  across `_decode_candidate`, `_router_rules`, and `_recompiles` under C15 rules 4 and 6.
- `packages/screamingface/src/screamingface/_evaluation/router_topology.py`: thread
  `router_definitions=()` through `checked_router`.
- `packages/screamingface/src/screamingface/_evaluation/url4.py`: thread `router_definitions=()`
  through `_replayed_url4` while preserving the stored reference URL4.
- `packages/screamingface/tests/test_router_carrier_encoder.py`: carrier encoding, C9 escape,
  surrogate refusal, and `65,536` UTF-8 byte boundary coverage.
- `packages/screamingface/tests/test_router_stored_recipe_reader.py`: C15 rule 4 and rule 6
  decode/topology/replay tests, mismatch/substitution/reordering refusals, and bare URL4 refusal
  preservation.
- `docs/work/2026-12-19-sdk-router-stored-recipe-reader.md`: unit work ledger.
- `docs/tasks/2026-12-19-OME-2206-sdk-router-stored-recipe-reader.md`: Linear task mirror.

## Test plan

- Carrier encoder boundaries: literal `$`, DEL `\x7f`, lone surrogates, exact `65,536` vs
  `65,537` UTF-8 byte envelope limits, and non-mutation of canonical `D`.
- Stored-Recipe decode and replay boundaries: single root ADMIT binding, raw canonical C3 SHA-256
  digest verification, exact 6+3 closed JSON carrier equality (rejecting key reordering and
  same-`R` inline substitution), bounded rebuilt inline carrier `R`, preserved stored reference
  URL4 on replay, and closed bare-URL4 behavior.
- Full Client SDK suite (`ruff check`, `ruff format --check`, `pyright --extra notebook`, pytest
  with `>= 95%` coverage, JS tests, notebook check, wheel build, and distribution check).

## Acceptance

- All existing and new Client SDK unit checks pass offline with `>= 95%` coverage and `0` pyright
  errors, leaving public SDK surfaces and existing callers unchanged.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** The 8 Client SDK source and test files listed above plus this ledger and
  `docs/tasks/2026-12-19-OME-2206-sdk-router-stored-recipe-reader.md`.
- **Commits:** Single commit on branch `OME-2206-sdk-router-stored-recipe-reader` over base
  `fcd76c5edf883ae6f5853aef0acbf393a2650237`.
- **Gates:** All offline Client SDK stack gates (`UV_OFFLINE=1 UV_PYTHON=3.12.9`) passed on
  Python 3.12.9: ruff check, ruff format check, pyright `--extra notebook` (`0` errors, `0`
  warnings), full SDK pytest (`11887 passed, 56 skipped`, coverage `97.20%`), two new Router test
  files (`123 passed`), JS checks, notebook check, `uv build`, and `check_distribution.py`;
  mirror status check and `git diff --check` green.
- **Deviations:** None.
