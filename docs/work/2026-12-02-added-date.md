---
ticket: OME-2084
stack: scoreboard
status: done
started: 2026-12-02
finished: 2026-12-02
---

# Date-only leaderboard Added column

## Intent

Reduce wrapping in the Added column, retaining the full timestamp on hover as explicitly requested by Filip on 2026-12-02.

## Planned changes

- Add a date-only option to the shared portal formatter; keep its default date/time behavior.
- Use date-only formatting and no-wrap styling for community and external rows. Keep full timestamps in titles.
- Leave timestamp sort values and submission-detail rendering unchanged.

## Test plan

Run existing scoreboard gates. Inspect the actual portal with mixed community/external data, same-day timestamps and missing dates at desktop/mobile in light/dark. Check local time-zone boundaries, Added sort order and submission detail. Use CodeGraph caller traces and actual source to review scope. No new permanent tests for this reversible display-only change.

## Acceptance

Added dates stay on one line; hover reveals the full timestamp. Sorting uses full timestamp precision, detail pages retain times, invalid/missing dates remain dashes.

## Outcome

Implemented date-only Added cells for community submissions and imported results, with no-wrap styling. Community tooltips retain the existing local date/time format; imported rows retain their full ISO timestamp tooltip and Updated link. The shared formatter still defaults to date/time, and sorting still compares original timestamps.

Verification:

- Full scoreboard gate runner passed against origin/main: lint, formatting, type checks, Python tests with the coverage threshold, and the portal suites.
- Focused existing external-results, reproduce-button, and spec-meta-lines suites: 32 passed. One existing external date assertion changed under the exact OME-2084 test-change manifest; no tests added.
- Local Playwright preview passed at 1440px and 390px in light/dark themes. Visually inspected all four screenshots. Dates remain single-line, the table scrolls within its container on mobile, and the page has no horizontal overflow.
- Browser checks passed for community/imported titles, missing/invalid dates, ascending/descending Added sorting including two submissions on the same day, and unchanged submission-detail date/time.
- Local date boundaries verified in America/Los_Angeles and Pacific/Kiritimati.
- CodeGraph traced the formatter, table rendering, sorting and detail-history paths. Dynamic ScorePortal aliases were checked with direct caller searches and the actual diff; only the two Added renderers opt into date-only formatting. No review findings.

The preview used illustrative mixed data served locally. Screenshots and temporary browser checks stay outside version control. The first browser run stopped on an exact accessible-name locator after sorting changed the header label; the corrected structural locator passed without a production-code change.

Implementation complete; ticket remains open for PR review and merge.
