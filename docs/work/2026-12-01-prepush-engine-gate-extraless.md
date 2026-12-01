---
ticket: unfiled   # slug-named ledger; set to OME-N when the issue is filed at PR-open
stack: repo
status: done
started: 2026-12-01
finished: 2026-12-01
---

# prepush-engine-gate-extraless — keep the Engine's pre-push gates extra-less when the SDK gate runs first

## Intent

A branch that touches both the SDK (`packages/screamingface`) and the Engine
(`apps/screamingface-engine`) could not pass `.githooks/pre-push`, even from a clean Engine venv.
The hook runs the `screamingface` stack before the `screamingface-engine` stack. The SDK's pytest
gate installs the Engine's `inspect` extra into `apps/screamingface-engine/.venv`. The Engine's
pyright gate then reads that venv and reports 17 errors in untouched `tests/unit/inspect/*`. CI
runs the Engine with no extras, so it is green there. The push is blocked by the order the gates
run in, not by the change.

## Planned changes

- `.claude/sdlc.local.md`: the Engine stack's pyright and pytest gates run as
  `uv run --isolated --frozen …`, in a throwaway env built from `uv.lock` (dev group and the url4
  path dependency, no extras) that never reads or changes `.venv`.
- The root cause in the SDK's e2e harness: see Deviations.

## Test plan

- Probe commit touching one SDK file and one Engine file (a comment each), Engine venv reset
  extra-less with `uv sync --dev --frozen`, then run `.githooks/pre-push` directly. Before the
  fix: Engine `uv run pyright` fails with 17 errors. After: both stacks green. Probe reverted.
- `check_loop_parity.py`, `tests/test_pre_push.py`, `tests/test_run_gates.py` (card readers).

## Acceptance

- The hook passes on a branch touching both stacks, starting from an extra-less Engine venv.
- The Engine gates' result does not depend on what extras `.venv` holds.

## Outcome (fill at the end — required before COMMIT)

- **Root cause:** `packages/screamingface/tests/e2e/test_local_provider_full_stack.py:40`,
  `test_local_provider_discovery_reaches_a_real_fusion_benchmark`, has no e2e gate (no `e2e`
  marker, no `require_e2e_stack()`), so it runs in every plain SDK pytest run, CI included (it
  needs no Docker). It calls `prepare_medxpert_assets` (`tests/e2e/harness/local_provider_stack.py:206`,
  `uv sync` in the Engine dir) and then `replay_stack` → `EngineProcess.start`
  (`tests/e2e/harness/stack.py:58`, `sync_project(engine_dir, extras=("inspect",))`). Found with a
  logging `uv` shim on PATH during one `uv run pytest -n auto --dist worksteal -q`: the only
  Engine-dir `uv sync` calls were `sync --quiet` then `sync --quiet --extra inspect`, both from a
  pytest worker (plus one `apps/aigateway` `sync --quiet` from the same test's backend); no other
  harness sync ran. Engine venv: 0 inspect packages before, 4 after
  (`inspect_ai`, `inspect_evals` + dist-infos).
- **Actual files:** `.claude/sdlc.local.md` (Engine pyright + pytest gates), this ledger.
- **Before / after (`.githooks/pre-push` on the probe commit, Engine venv extra-less at start):**
  - Before: `screamingface` ALL GATES GREEN; `screamingface-engine` ✗ `uv run pyright` —
    17 errors; hook exit 1; Engine venv ends with 4 inspect packages.
  - After: both stacks ALL GATES GREEN; hook exit 0 in 152.6 s; Engine venv still ends with the
    4 inspect packages, and neither gate reads them.
  - The same polluted venv under the old pytest gate: 9 failed, 17,911 passed (inspect tests
    collected, the two import-cost tests among the failures), 273 s. Under
    `uv run --isolated --frozen pytest …`: 13,863 passed, 0 failed, coverage 96.63 %, 66 s.
- **Added push time:** `uv run --isolated --frozen python -c pass` 0.58–0.61 s vs 0.02–0.03 s
  plain (uv cache warm), so ~0.6 s per isolated gate, ~1.2 s per Engine push. pyright itself:
  18.1 s isolated vs 18.2 s in `.venv`.
- **Gates:** `check_loop_parity.py` OK; `test_pre_push.py` 23 passed; `test_run_gates.py` OK
  (via `uv run`, per its PEP 723 header).
- **Deviations:** the root cause is NOT fixed here. The brief's fix ("make the e2e gate skip
  first") does not apply: the culprit test has no gate, runs on purpose in the plain lane and in
  CI, and gating it would skip a test that runs today, which the append-only test guard forbids
  without owner sign-off. Options for the owner: (a) gate the test with `require_e2e_stack()`
  (a test change, needs an approval file); (b) have the harness sync into its own env
  (`UV_PROJECT_ENVIRONMENT` in `_local_proc.sync_project`/`venv_bin`) so no test run ever writes
  the dev's `.venv` (harness-only, no test body changes, also stops the same harness exact-syncing
  `apps/aigateway/.venv`). Until then the SDK pytest gate still rewrites the Engine venv; the
  card change makes that harmless for the hook.
- **Owner-verify:** file the ticket and backfill `ticket:`.
