---
status: approved
ticket: OME-2141
approved: 2026-12-07, by the owner (option "Raise the idle limit"; the three old test changes approved in the same session)
related: OME-2085, OME-1947, OME-2130
---

# Spec: the idle limit of an open frozen copy is 8 days (OME-2141)

## 1. Problem

The gateway's frozen copy sweep marks an `open` copy `abandoned` when it gets no new entry for
the idle time. The default idle time is 86 400 s (24 h). Production uses the default.

The Engine runner opens one copy when a Candidate starts and seals it when the Candidate ends.
After `OME-2085`, a Candidate of a detached Run runs until the Run's deadline: 48 h by default,
up to 7 days. A Candidate that writes no new entry for 24 h then loses its copy: later writes
are refused (`X-AIGW-Capture: refused`), the seal gets 410, the Engine counts a capture
shortfall, and the Candidate cannot be replayed or used for a Score.

## 2. Decision

The owner chose to raise the default idle time to **691 200 s (8 days)**.

- 8 days is longer than the longest Candidate (7 days plus the driver's backstop of about
  120 s). It is the same value as the Engine run queue's retention (`OME-2085`, 8 days).
- The rule does not change: the idle time starts at the newest entry of the copy, or at the
  creation of a copy with no entry. Only the number changes.
- This decision replaces answer Q5 ("24 hours") of the frozen copy retention spec
  (`docs/spec/2026-11-16-frozen-copy-retention/00-overview.md`) for the idle time.

## 3. Cost (accepted by the owner)

A copy of a run that died stays in the database up to 8 days before the sweep marks it, not
24 h. The number of such copies held at one time grows by about 8 times. This adds to the
database growth that `OME-1947` tracks.

## 4. Changes

| Where | Change |
|---|---|
| `apps/aigateway/src/aigateway/config.py` | `frozen_copy_open_idle_seconds` default 86 400 → 691 200; the comment says why |
| `apps/aigateway/charts/aigateway/values.yaml` | `config.frozenCopySweep.openIdleSeconds` 86400 → 691200; the comment says why |
| `apps/aigateway/DEPLOYMENT.md` | the settings table, the CAUTION line, the start log example, the rollback note |
| `docs/spec/2026-11-16-frozen-copy-retention/` | a note that Q5 is replaced by this spec, and the default in `prd/copy-sweep.md` §4.1 |

No change to the Engine, the SDK, the sweep code, the database or the infrastructure repo
(the infrastructure values do not set this key, so production takes the new default with the
next gateway pin).

## 5. Tests

- New: the settings default is 691 200; the chart default renders `"691200"`; the default is
  longer than 7 days + 300 s (the longest Candidate, `OME-2085`).
- Old tests that change (owner-approved, recorded in
  `.claude/test-change-approvals/OME-2141.json`), only the expected number 86400 → 691200:
  `apps/aigateway/tests/unit/test_frozen_copy_sweep_settings.py`
  (`test_the_sweep_settings_have_their_defaults`) and
  `apps/aigateway/tests/unit/test_chart_render_frozen_copy_sweep.py`
  (`test_the_chart_defaults_reach_the_settings`, `test_the_prod_values_keep_the_chart_defaults`).
- Tests that pass 86 400 directly to `IdleRule` do not change.

## 6. Out of scope

A heartbeat from the runner, a per-copy limit, and a check that ties the gateway setting to an
Engine setting. The owner did not choose them.
