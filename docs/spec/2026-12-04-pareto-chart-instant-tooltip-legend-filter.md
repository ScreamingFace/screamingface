# Pareto chart: instant point details and a legend that picks out one composition type

Status: approved by the owner in session, 4 December 2026. Ticket: unfiled until PR-open.

## Problem

A leaderboard's Pareto chart plots every submission by run cost and score. The marker shape
says what the submission is: a circle is a single model, a square is a fusion, a triangle is an
unknown composition. At a 10 px marker in one grey the circle and the square are hard to tell
apart, so readers hover each point instead. The hover text is an SVG `<title>`, which the
browser shows only after the pointer rests for about 1-2 seconds, and no page code can shorten
that. Checking the 25 points of one chart costs about a minute.

## Now

1. **Instant tooltip.** When the pointer reaches a point, the portal's own tooltip appears in
   the same event turn, with no timer and no transition. It lists the submission name, then
   type, score, cost and Pareto status as labelled rows. It stays inside the chart figure and
   never takes pointer events.
2. **Legend highlight.** The legend entries "single model", "fusion" and "unknown composition"
   are buttons. Pointing at one with a mouse previews that type by dimming every other point. A
   click, or Enter or Space on the focused button, pins the type; a second one clears it. A preview wins over a pinned type while it lasts.
   The pinned type survives a chart redraw (revision switch).
3. **No double tooltip.** The drawn SVG keeps its `<title>` as the fallback for a page where
   the interaction script did not load. Once the instant tooltip is attached, the script
   removes the `<title>` elements.

## Later

- Counts across leaderboards on the homepage (OME-2116).
- The wider "distinguish fusions from solo models" work on other Pareto views (OME-1972).

## Out

- No new colour for composition type: colour keeps meaning frontier, dominated, cost n/a.
- No keyboard focus on individual points: the chart is `aria-hidden` and the table below it
  stays the accessible data source, so focusable points inside it would be announced as empty.
- No server or API change.

## Acceptance

- Hover to visible tooltip: 0 timers, 0 CSS transitions.
- 3 legend buttons, each with `aria-pressed`; at most 1 pinned at a time.
- 0 prior portal tests modified.
