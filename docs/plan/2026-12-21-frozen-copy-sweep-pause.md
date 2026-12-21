# Plan — frozen copy sweep pause

**Spec:** `docs/spec/2026-12-21-frozen-copy-sweep-pause.md` · **Stack:** aigateway
**Status:** approved by the owner on 2026-12-21 (design and the test changes)

## Steps

1. `apps/aigateway/src/aigateway/config.py`: add `frozen_copy_sweep_enabled` (default False,
   alias `AIGW_FROZEN_COPY_SWEEP_ENABLED`); update the Q22 comment.
2. `apps/aigateway/src/aigateway/main.py`: arm the trigger only when the setting is true; else log
   the WARNING line. At shutdown, stop a trigger only when this lifespan started it.
3. `apps/aigateway/tests/unit/test_frozen_copy_sweep_lifespan.py` (owner-approved change of
   existing tests): `_app` turns the switch on by default; the "no setting" test becomes "off by
   default and the only switch"; two new tests (default arms nothing and logs; off does not start
   or stop a trigger on `app.state`).
4. `apps/aigateway/DEPLOYMENT.md`: replace "No switch" with the pause; add the settings row.
5. `docs/spec/2026-11-16-frozen-copy-retention/00-overview.md`: banner that points to the pause.
6. Gates: `uv run .claude/scripts/run_gates.py aigateway --base <merge-base>` on Python 3.13.

## Not in scope

- The chart (`test_chart_render_frozen_copy_sweep.py` stays as is: the ConfigMap has no switch).
- The operator command.
