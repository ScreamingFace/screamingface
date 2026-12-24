# Frozen copy sweep — temporary pause (switch, off by default)

**Issue:** OME-2223 (parent OME-2222) · **Status:** design approved by the owner on 2026-12-21
**Date:** 2026-12-21 · **Base:** `origin/main` at `25a5df4b7`
**Changes:** owner decision Q22 of `docs/spec/2026-11-16-frozen-copy-retention/00-overview.md`
("the sweep has no switch"), for a time.

## 1. Problem

A request asks to stop the frozen copy sweep for a time. Today the sweep is always armed in
each gateway pod (`apps/aigateway/src/aigateway/main.py`, Q22). The person who changes the
infra values is not available, so a config change in the infra repo is not possible now.

## 2. Decision

- D1. Add the setting `AIGW_FROZEN_COPY_SWEEP_ENABLED` (`Settings.frozen_copy_sweep_enabled`,
  bool). The default is **false**. The infra ConfigMap does not set it, so a deploy of the new
  image stops the sweep with no infra change.
- D2. When the setting is false, the lifespan does not build, start or stop a sweep trigger. It
  writes one WARNING line: `frozen copy sweep disabled (AIGW_FROZEN_COPY_SWEEP_ENABLED=false);
  open copies are not swept`.
- D3. When the setting is true, the behavior is the same as before (Q22 behavior).
- D4. The operator command (`python -m aigateway.frozen_copy_sweep`) does not read the setting.
  An operator can still run one pass by hand.
- D5. No chart change. The ConfigMap does not emit the variable. To turn the sweep on again
  without a code change, set `AIGW_FROZEN_COPY_SWEEP_ENABLED=true` through the chart key
  `extraEnv`. To end the pause in code, set the default back to true.

## 3. Effects

- `open` copies are not marked `abandoned`, and no entries are deleted, while the pause lasts.
  The gateway database grows again (see `frozen-copy-rollout-baseline` numbers in the OME-1947
  records).
- Seal, replay and claim do not change.

## 4. Acceptance

- A1. With no variable set, the gateway starts no sweep task and writes the WARNING line.
- A2. With `AIGW_FROZEN_COPY_SWEEP_ENABLED=true`, the sweep is armed as before.
- A3. With the switch off, a trigger put on `app.state` is not started and not stopped.
- A4. The chart output does not change.
