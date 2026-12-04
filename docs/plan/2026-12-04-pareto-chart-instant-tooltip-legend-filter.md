# Plan: Pareto chart instant tooltip and legend highlight

Spec: `docs/spec/2026-12-04-pareto-chart-instant-tooltip-legend-filter.md`.

1. `portal/pareto-chart-interaction.js` (new, exported as `SFParetoChartInteraction` in the
   browser and through `module.exports` under Node):
   - `kindSlug(entry)` returns `model`, `fusion` or `unknown`.
   - `tooltipRows(point, formatCost, formatScore)` returns `{ name, rows: [[label, value]] }`.
   - `tooltipPosition(marker, host, size)` returns `{ left, top }` inside the host.
   - `nextPinned(current, clicked)` and `effectiveKind(pinned, preview)`.
   - `attach({ section, container, svg, model, formatCost, formatScore })` wires the tooltip to
     the new SVG and the legend buttons (once) to the container. It returns `false` and does
     nothing when the figure or the event API is missing.
2. `portal/pareto-chart.js`: `renderMarker` sets `data-kind` and `data-index` on the point
   group; `render` calls `attach` when the interaction module is present.
3. `portal/benchmark.html`: legend buttons with `data-pareto-kind`; script tag before
   `pareto-chart.js`.
4. `portal/portal.css`: `.pareto-chart-tooltip`, `.pareto-chart-key--filter`, dimmed points.
5. Tests in `tests/portal/pareto-chart-interaction.test.js`, written first.

Verify: the new test file, plus the prior chart tests that load the changed files
(`pareto-chart.test.js`, `pareto-chart-review.test.js`, `pareto-chart-launch-copy.test.js`,
`candidate-kind.test.js`, `benchmark-chart-isolation.test.js`, `pareto-origin.test.js`,
`benchmark-revision-switch.test.js`) and `tests/unit/test_portal_launch_copy.py`. Then a
browser check of the real page in light and dark themes.
