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

## Review follow-up

Filip reported that the local preview did not visibly show the hover timestamp. Review confirmed the initial implementation relied entirely on the browser's native title tooltip; the prior browser check verified the title attribute, not visible tooltip rendering. Replace that with a page-rendered tooltip on the date itself, available on hover, keyboard focus and tap. Keep it outside the scrolling table to avoid clipping. Verify visibility, dismissal, viewport bounds, external-history interaction and both themes before updating the draft PR.

Follow-up outcome: native title reliance replaced with one shared page tooltip and focusable semantic time elements. The date's dotted underline signals the extra information. Tooltip text uses textContent, stays within viewport bounds, remains hoverable, and closes with Escape, blur, outside pointer input, scrolling or resize. Imported history links keep their independent behavior. Missing or invalid dates remain non-interactive dashes.

Follow-up verification: focused existing suites 32/32 passed; full scoreboard gates passed against merge base 8717711eb (origin/main advanced independently during this review). Browser checks passed at desktop/mobile in light/dark, including actual tooltip visibility and exact text, hoverability, keyboard focus/Tab/Escape, touch tap and outside dismissal, viewport bounds, imported history, timestamp sorting and unchanged detail times. Visually inspected all four tooltip screenshots. CodeGraph and direct source inspection traced the new helper and its two callers; no remaining review findings. The browser check settles its initial auto-scroll before hovering, because scrolling intentionally dismisses the tooltip.

## Consistent timezone labels

Filip noticed that only imported-row tooltips showed a timezone. Use the same viewer-local timestamp format with an explicit GMT offset for both row kinds; retain the Imported on prefix. Leave date-only cells, detail formatting and sort values unchanged. Verify multiple timezones (including a fractional offset and daylight-saving transitions), both row kinds and viewport sizes, then update the existing draft PR.

Timezone follow-up outcome: both Added tooltips now use one local-time formatter with a numeric GMT offset. Existing external-row assertions updated under the exact approval manifest. Focused existing suites: 21 passed; full scoreboard gates passed against merge base 8717711eb. Browser interaction checks and desktop/mobile light/dark visual inspection passed with the longer labels. Explicit checks passed for Europe/Zagreb, America/Los_Angeles, Asia/Kathmandu and UTC, including winter/summer offsets and missing/invalid values. The test browser renders UTC as GMT+0. CodeGraph confirms only Added tooltips use the new formatter; detail dates and sorting remain unchanged.

## Focus-triggered scrolling

Self-review reproduced a keyboard bug at 390px: Tab from the submission link to its date scrolls the table horizontally, then the global scroll listener hides the tooltip and removes its accessible description while the date remains focused. Filip requested the fix. Extract tooltip positioning and reposition an already-open focused tooltip on scroll; preserve dismissal for pointer-only tooltips and prevent Escape-dismissed tooltips from reopening on later scroll events. Verify the original Tab reproduction, updated position, blur/Escape and pointer scrolling, plus desktop/mobile in both themes.

Keyboard follow-up outcome: the scroll handler repositions an already-open tooltip when its date remains focused, retaining its accessible description. Pointer-only tooltips still dismiss on scroll. Positioning is shared with initial display. Escape clears the active target, so later scrolling cannot reopen a dismissed tooltip.

Verification: the original 390px Tab reproduction now passes (table scrollLeft 0 to 548, date focused, tooltip visible and aria-describedby retained), in both light/dark themes. Desktop at 1440px passed too. Browser assertions also verified repositioning after further scrolling, Escape persistence, pointer-scroll dismissal and blur. Visually inspected four screenshots. Full scoreboard gates and the mirror-status check passed; CodeGraph and diff inspection found no remaining issue in the changed scroll path. No test files changed in this follow-up.
