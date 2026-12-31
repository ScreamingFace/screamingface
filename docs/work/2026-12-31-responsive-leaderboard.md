---
ticket: unfiled
stack: scoreboard
status: done
started: 2026-12-31
finished: 2026-12-31
---

# Readable leaderboard layouts at narrow widths

## Intent

The theme control overlaps links in the submission history header. Audit the shared navigation and public page layouts for collisions, clipping and page overflow.

## Planned changes

- Adjust apps/scoreboard/portal/portal.css for reproduced layout problems.
- Add apps/scoreboard/tests/browser/responsive-layout.js to measure header and content bounds.
- Record the contract, test procedure and browser verification in the matching spec and plan.

## Test plan

- Reproduce the FrontierScience (demo) case and measure visible control bounds across all portal pages.
- Check responsive widths, long names, both themes, scrolling, links and the theme toggle.
- Run the scoreboard and repository checks.

## Acceptance

- Header links and controls remain separate and reachable. Long text stays within its container. Wide tables scroll inside their own region.

## Outcome

- **Actual files:** portal.css, tests/browser/responsive-layout.js, this ledger and the corresponding spec and plan.
- **Commits:** fix(scoreboard): keep navigation and scores readable at narrow widths
- **Gates:** Both repo and scoreboard passed against 176fc5cee. The browser check failed on the original CSS, then passed all 66 template and width combinations on the fix.
- **Browser verification:** 336 Chromium layouts across eight scenarios, 21 widths from 320 to 1440 pixels and both themes. No header collisions or page overflow. Also checked all 102 catalogue cards at six widths, the benchmark picker, Run, Escape, theme switching and keyboard order.
- **Deviations:** None. The browser check runs manually.
