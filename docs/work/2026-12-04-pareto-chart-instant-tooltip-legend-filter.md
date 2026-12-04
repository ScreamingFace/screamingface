---
ticket: OME-2117
stack: scoreboard
status: done
started: 2026-12-04
finished: 2026-12-04
---

# pareto-chart-instant-tooltip-legend-filter — Show Pareto chart point details at once and let the legend pick out one composition type

## Intent

Team feedback (3 December 2026): on a leaderboard's Pareto chart a reader cannot tell single
models from fusions at a glance, and checking each point by hover takes 2-3 seconds per point.
The chart's hover text is the browser's own tooltip (an SVG `<title>`), whose delay the page
cannot change. This unit adds the portal's own tooltip, shown the moment the pointer reaches a
point, and makes the three composition entries of the chart's legend (single model, fusion,
unknown composition) into buttons that dim every other type. Spec:
`docs/spec/2026-12-04-pareto-chart-instant-tooltip-legend-filter.md`.

## Planned changes

- `apps/scoreboard/portal/pareto-chart-interaction.js` (new): tooltip rows, tooltip placement,
  legend highlight state, and the browser wiring.
- `apps/scoreboard/portal/pareto-chart.js`: each point group states its composition type and
  its index as attributes; `render` hands the drawn chart to the interaction module.
- `apps/scoreboard/portal/benchmark.html`: three legend entries become buttons; new script tag.
- `apps/scoreboard/portal/portal.css`: tooltip, legend buttons, dimmed points.
- `apps/scoreboard/tests/portal/pareto-chart-interaction.test.js` (new).

## Test plan

- Tooltip rows name type, score, cost and frontier status for a fusion, a single model, an
  unknown composition, a point with no cost, and the highest score.
- Tooltip placement stays inside the figure: flips left at the right edge, below at the top.
- Hovering a point shows the tooltip in the same event turn (no timer), and the native
  `<title>` is removed so the browser's delayed tooltip never appears beside it.
- Leaving the point hides the tooltip.
- Legend: hover previews one type, click pins it, a second click clears it, and the pressed
  state follows; the chart carries one highlight attribute that survives a redraw.
- A page without the interaction module still draws the chart with its native `<title>`.

## Acceptance

- Point details appear with no delay on hover, in light and dark themes.
- Hovering or clicking "fusion" in the legend dims every non-fusion point.
- All prior portal tests pass unmodified.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, plus the spec and plan under `docs/spec/` and `docs/plan/`.
- **Commits:** `3de16ec41` feat(scoreboard): show Pareto chart point details at once and let the
  legend pick out one composition type; then the docs close commit on the same branch.
- **Gates:** `node --test` on the new file and the 7 prior chart test files that load the
  changed scripts: 85 passed, 0 failed after review round 1 (80 before it). `pytest` on the 6 portal test files that read the
  portal's HTML, CSS and served assets: 136 passed. Browser check of the real page with a
  mocked API, light and dark themes: tooltip visible inside the pointer event's own turn,
  0 native `<title>` left, legend preview and pin both dim the other types. The full stack
  gate runs in CI.
- **Deviations:** (1) the spec first said keyboard focus previews a type; a touch tap also
  focuses the button, which left the preview on, so only a mouse pointer previews and the
  keyboard pins with Enter or Space. (2) The served script carries no `FEATURE:` or
  `INVARIANT` comment anchors, because `test_portal_static.py` forbids them in public assets.
  (3) The plan put the composition-type helper in the interaction file as `kindSlug`; it
  ships as `compositionKind` in `pareto-chart.js`, because the drawer is what tags each point.
  (4) Review round 1 (PR 2260): the new test file joined both portal test lists
  (`.github/workflows/scoreboard-tests.yml`, `.claude/sdlc.local.md`) with the owner's
  approval, since `test_portal_ci_wiring.py` requires it; the chart script now looks the
  interaction module up when it draws, so script-tag order cannot turn the feature off; and
  5 tests were added (cost n/a point, leave and cancel, redraw, markup-like name, script order).

## Owner-verify

- Merge the PR after CI is green and review.
- Look at the tooltip and the legend highlight once on `leaderboard.dev.screamingface.ai`
  after the dev image deploys.
