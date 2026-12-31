# Responsive layout verification

Ledger: docs/work/2026-12-31-responsive-leaderboard.md

1. Serve the portal with a public catalogue snapshot, a populated leaderboard, and representative submission and external history fixtures. Reproduce the report using FrontierScience (demo).
2. In Chromium after fonts load, measure link and button boxes for intersections and viewport escape. Compare document and viewport width. Inspect screenshots at affected widths, including on both sides of 620 pixels.
3. Correct the shared navigation layout in portal.css. Fix additional confirmed text overflow at its source.
4. Repeat on all six templates in both themes. Check focus, theme switching and sticky header behavior. Run scoreboard and repository gates.

## Repeat the layout check

From the repository root, serve the unmodified portal assets locally.

```sh
python3 -m http.server 8918 --bind 127.0.0.1 --directory apps/scoreboard/portal
```

In another terminal at the repository root, use the Playwright CLI with Chromium.

```sh
playwright-cli open http://127.0.0.1:8918/
playwright-cli run-code --filename=apps/scoreboard/tests/browser/responsive-layout.js
playwright-cli close
```

The check supplies local API fixtures in a separate tab and reports each failing page and width. A passing run produces no errors. Resize a populated board as well to inspect menus, long labels and both themes.
