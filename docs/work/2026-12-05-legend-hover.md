---
ticket: OME-2122
stack: scoreboard
status: done
started: 2026-12-05
finished: 2026-12-05
---

# Preserve Pareto legend hover across redraws

## Intent

Keep the hovered composition highlighted until the pointer leaves, including when a chart redraw occurs. User authorized the fix after reproducing both cases.

## Planned changes

- `apps/scoreboard/portal/pareto-chart-interaction.js`: store preview state on the persistent chart container beside pinned state.
- `apps/scoreboard/tests/portal/pareto-chart-interaction.test.js`: append redraw regression cases.
- Companion spec, plan and task mirror.

## Test plan

First show new tests fail on the original code. Cover repeated redraws with no pin and with Single model pinned, pointer leave, later redraws, click toggling and listener counts. Run scoreboard gates and real browser checks at desktop/mobile sizes in both themes.

## Acceptance

Hover wins over a pin through redraw; leaving restores the pin or no highlight. Listeners remain single-bound and touch behavior stays unchanged.

## Outcome

- **Actual files:** planned files plus `.claude/test-change-approvals/OME-2122.json`; the gate has no JavaScript parser, so the manifest pins this additive change. Every prior test byte is preserved.
- **Commits:** `fix(scoreboard): preserve legend hover across chart redraws`.
- **Gates:** `uv run .claude/scripts/run_gates.py scoreboard --base a513de1e0`: ALL GATES GREEN (lint, format, types, Python tests with coverage floor, all configured portal tests). Focused interaction suite: 30 passed; both new cases failed before the fix.
- **Browser:** actual mouse hover, three redraws and pointer leave passed in all eight combinations of 1440/390 widths, light/dark, no pin/model pin. Inspected desktop light/mobile dark screenshots. Test browser closed. Local synthetic preview: http://127.0.0.1:9284/benchmarks/run-preview/.
- **Review:** CodeGraph on an exact copy of modified portal sources confirms `attach → bindLegend → sync`; manually verified the dynamic `benchmark.js → SFParetoChart.render → interaction.attach` path. Container identity persists through redraw; mouse handlers and redraw now read identical state. Existing touch, pin, tooltip and listener-count tests remain green. No API, schema, CSS or layout change.
- **Wisdom:** the container already owns pinned state, so one additional transient attribute avoids a new state registry or rebinding listeners. No public contract or security boundary changes.
- **Deviations:** none in product scope; the required JavaScript blob manifest is process-only.
