---
ticket: OME-2168   # under epic OME-2163
stack: python
status: done
started: 2026-12-17
finished: 2026-12-21
---

# live-table-full-cost-and-latency — full cost in the live evaluation table

## Intent

The live table of `sf.evaluate` shows only actual spend. Add a Full cost column (actual spend plus
the provider-priced cache saving) through a helper the Report reuses in OME-2169.

## Planned changes

- `packages/screamingface/src/screamingface/_ui/candidate_figures.py` (new): `full_cost_usd`
- `packages/screamingface/src/screamingface/_ui/evaluation_state.py`: live sum of span `cache_saved_cost_usd`; replaced by the result's on reconcile
- `packages/screamingface/src/screamingface/_ui/evaluation_view.py`: Full cost column, column widths
- `packages/screamingface/tests/test_candidate_figures.py` (new), `packages/screamingface/tests/test_live_full_cost.py` (new)
- prior tests changed with owner approval, recorded in `.claude/test-change-approvals/OME-2168.json`
- `docs/tasks/OME-2168-*.md` and `docs/tasks/OME-2224-*.md` (new mirrors); `docs/tasks/OME-2164-openai-provider-logo.md` closed

## Test plan

- `full_cost_usd`: spend + saving; `None` saving adds 0; `None` spend gives `None`.
- Fixture from the 2026-12-16 draco-3pass run: pareto_cross full cost $7.49 ($6.57158154347 + $0.91803469618).
- Live: span savings add up before the result; the result's value replaces them; sibling runs never feed a row.
- Seven headers in order; new widths; Cost and Full cost right-aligned; header receipt unchanged (actual spend).

## Acceptance

- The notebook run (`LABEL="after-2168"`, draco-3pass, `limit=3`) shows the Full cost column, light and dark.
- `run_gates.py screamingface` green.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned.
- **Commits:** `feat(screamingface): show full cost in the live evaluation table`
- **Gates:** `run_gates.py screamingface` green (append-only check with the OME-2168 approval, ruff, format, pyright, pytest at the 95% coverage floor, node tests, notebooks, build, distribution).
- **Visual check:** 2026-12-17 notebook run (`after-2168`): Full cost $4.76 / $7.21 / $7.35 against Cost $1.85 / $0.00 / $3.15; deepseek-v4-pro and gpt-5.5 match their uncached spend in `before.json`.
- **Deviations:** average latency per case dropped (OME-2224: Fanout member and synthesis records come back empty from the Engine).
