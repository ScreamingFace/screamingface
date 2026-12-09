---
status: approved
ticket: OME-2141
spec: docs/spec/2026-12-07-frozen-copy-idle-detached-candidate.md
---

# Plan: the idle limit of an open frozen copy is 8 days (OME-2141)

One PR, one stack (`aigateway`), branch `OME-2141-frozen-copy-idle-8-days` from `origin/main`.
Paths are relative to the repository root.

## U1 · Setting default and chart value (test first)

1. RED. Add `apps/aigateway/tests/unit/test_frozen_copy_idle_detached_candidate.py` (new file):
   - `Settings(_env_file=None)` with `AIGW_FROZEN_COPY_OPEN_IDLE_SECONDS` unset (use
     `monkeypatch.delenv`) gives `frozen_copy_open_idle_seconds == 691_200`.
   - The default is greater than `7 * 86_400 + 300` (the longest Candidate of a detached Run,
     OME-2085). Use a named constant with a `WHY:` comment.
   - The chart's `values.yaml` (`config.frozenCopySweep.openIdleSeconds`) equals the settings
     default. Read the YAML with `yaml.safe_load`; find the chart path the same way as
     `apps/aigateway/tests/unit/test_chart_render_frozen_copy_sweep.py` does.
   Run it and see it fail.
2. Change the three old assertions, nothing else in those files (owner-approved):
   - `apps/aigateway/tests/unit/test_frozen_copy_sweep_settings.py`,
     `test_the_sweep_settings_have_their_defaults`: `(3600, 86400, 100000)` →
     `(3600, 691200, 100000)`.
   - `apps/aigateway/tests/unit/test_chart_render_frozen_copy_sweep.py`:
     `test_the_chart_defaults_reach_the_settings` (`"86400"` → `"691200"` and `86400` →
     `691200`) and `test_the_prod_values_keep_the_chart_defaults` (`"86400"` → `"691200"`).
3. GREEN.
   - `apps/aigateway/src/aigateway/config.py`: `frozen_copy_open_idle_seconds` default
     `86_400` → `691_200`. Rewrite the `AIDEV-NOTE` above it: keep the idle time above the
     longest Engine run, a detached Run's Candidate (up to 7 days, OME-2085); 8 days is the
     same as the Engine run queue retention; this replaces Q5 (24 h) of the retention spec
     (OME-2141).
   - `apps/aigateway/charts/aigateway/values.yaml:157`: `openIdleSeconds: 691200` with the
     comment `# 8 days: above the longest engine run, a detached Candidate (7 days, OME-2141)`.
4. Write `.claude/test-change-approvals/OME-2141.json` in the format of
   `.claude/test-change-approvals/OME-1870.json`: `issue` `OME-2141`, `branch`
   `OME-2141-frozen-copy-idle-8-days`, approver "owner — approved in session 2026-12-07",
   scope (the three assertions above), reason (the default changes to 8 days, spec §2), and
   for each of the two files `base_blob` = `git rev-parse origin/main:<path>` and
   `approved_blob` = `git hash-object <path>` after the edit.

## U2 · Docs

- `apps/aigateway/DEPLOYMENT.md`: the settings table row (default `691200`); the CAUTION line
  (keep the idle time above the longest engine run: a detached Run's Candidate, up to 7 days);
  the start log example (`open_idle_s=691200`); the rollback note ("No run sends a seal 8 days
  after its last entry").
- `docs/spec/2026-11-16-frozen-copy-retention/00-overview.md`: in the Q5 row's Note column add
  "Replaced 2026-12-07 by `OME-2141`: 8 days (`docs/spec/2026-12-07-frozen-copy-idle-detached-candidate.md`)".
  Do not change other rows.
- `docs/spec/2026-11-16-frozen-copy-retention/prd/copy-sweep.md` §4.1 table: default `691200`
  and a short note naming OME-2141.
- Do not edit `apps/aigateway/CHANGELOG.md` (release-please writes it).

## Verification

From the worktree root: `uv run .claude/scripts/run_gates.py aigateway --base origin/main`
(append-only check with the approval file, ruff, pyright, pytest with coverage). All green.

## Commits

Conventional, no `Co-Authored-By`: one for docs (spec, plan, ledger), one for U1, one for U2.
No push, no PR.
