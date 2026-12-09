---
ticket: OME-2128
stack: scoreboard
status: done
started: 2026-12-05
finished: 2026-12-05
---

# Keep Run open through scrolling

## Intent

Implement the local scrolling proposal approved by the owner on 5 December. The prototype was tested in the real portal with synthetic data before approval.

## Planned changes

- `apps/scoreboard/portal/run-menu.js`: coalesce positioning, preserve open menus for visible triggers, dismiss fully clipped triggers.
- `apps/scoreboard/tests/portal/run-menu.test.js`: extend the harness, preserve existing contracts except the two superseded small-scroll dismissal assertions, append regression coverage.
- `.claude/test-change-approvals/OME-2128.json`: pin the owner-authorized behavior and associated test changes.
- Companion spec, plan, task mirror.

## Test plan

Fail-first scroll regressions; full scoreboard gates; CodeGraph source review; real mouse scrolling on desktop/mobile and light/dark; native and fallback; clipboard/previews/dismissal.

## Acceptance

Follow the button while it is visible; close when clipped out; keep internal scrolling and existing actions. No per-event repeated positioning or stale scheduled work after close. No explicit focus jump on scroll dismissal.

## Outcome

- **Actual files:** as planned; no CSS, API, dependency or storage changes.
- **Commits:** `fix(scoreboard): keep Run menu open while scrolling visible rows`.
- **Tests:** RED: 23 passed, 7 failed before production changes; GREEN: all 30 Run-menu tests passed. Covers native/fallback, latest-position coalescing, visible/partial/clipped/offscreen/disconnected triggers, sticky rail, internal scrolling, focus and cancellation on close/switch.
- **Gates:** `uv run .claude/scripts/run_gates.py scoreboard --base a513de1e0`: ALL GATES GREEN, including lint, format, types, Python tests with coverage floor and all configured portal tests.
- **Browser:** actual production asset verified by SHA-256 (`29e847f0c1114db5aac675ad31b91731c198aaf4f60efa36ddffe863b8b5b103`). Passed native/fallback at 1440/390px in both themes: wheel scroll both directions, menu following its trigger, internal prompt scrolling, Escape and offscreen dismissal. Additional 390×600 checks passed for horizontal table clipping, popup scrolling, row switching and outside click. Screenshots visually inspected in all four layout/theme combinations. Browser closed afterward; local synthetic preview remains at http://127.0.0.1:9285/demo.
- **Self-review:** exact-source CodeGraph trace confirms open/close manage scroll listeners; scrolled dispatches to visibility, position and close; benchmark renderBody/clearBoard close the popup. Source inspection confirms queued work cancels before switching and no explicit focus restoration occurs on scroll dismissal.
- **Wisdom:** reuses existing position/clamp and close lifecycle; no new animation or dependency. Only approved immediate-scroll dismissal contracts changed; other interactions remain tested.
- **Deviations:** issue filed before PR-open at the user's explicit request; the initial local-only demo was approved before production changes. No merge or deployment in this unit.

## PR review correction — sticky rail coverage

- **Finding and fix:** the portal header is a plain `.rail`, made sticky by `portal.css`; no script adds `.stuck`. Query the actual rail so a fully covered Run button dismisses its menu. An exposed edge still keeps the menu open. The correction changes only `run-menu.js`, its test harness/regressions, the exact test-approval blob and this ledger.
- **Fail first:** making the harness match the real rail classes exposed four failures (28 passed): existing full-coverage cases and the new partial-to-full coverage cases in native/fallback modes. With the selector correction, all 32 tests pass. New cases cover 44px desktop and 90.594px mobile rails, a one-pixel exposed edge, complete coverage, focus and listener cleanup.
- **Required gates:** `uv run .claude/scripts/run_gates.py scoreboard --base a513de1e0cbfc21d37ae20d94b8c1154d62e2520` returned ALL GATES GREEN, including exact-blob approval, lint, format, types, Python tests with coverage floor and all configured portal tests. The initial sandbox run could not access the uv cache; the permitted rerun completed successfully.
- **Browser:** verified the preview serves the corrected asset SHA-256 `8669c0922baa895bca281f45e65e52f6f9aa11e14520a0152bb300892fb7e855`. All eight combinations of 1440/390px, light/dark and native/fallback retain partial exposure and dismiss full rail coverage. Desktop trigger bottom 41.133px is hidden by the 44px rail; mobile bottom 87.805px is hidden by the 90.594px rail. Inspected screenshots in all four layout/theme combinations and verified real wheel dismissal on desktop/mobile. Browser closed afterward; preview remains at http://127.0.0.1:9285/demo.
- **Validation limits:** Playwright CLI installation was unavailable because npm DNS failed; the available Playwright browser connection completed the checks. The local preview blocks its external analytics script by CSP, unrelated to menu behavior. These checks cover Chromium with native and forced fallback menus.
- **Wisdom and handoff:** the smallest selector correction restores the approved visibility contract without changing placement, actions, CSS or dependencies. Edits are left uncommitted for fresh independent review; no PR, Linear or other external writes were made.
