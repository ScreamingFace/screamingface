---
ticket: OME-2048
stack: scoreboard
status: done
started: 2026-12-05
finished: 2026-12-05
---

# Run history for recipe names containing slashes

## Intent

Make existing run-history links load the exact recipe name, including embedded slashes.

## Planned changes

- Add a query alias to the existing history handler in routes/leaderboard.py.
- Update portal/spec.js and its two fixture suites; append exact-name page coverage.
- Append route regressions in tests/unit/test_leaderboard_routes.py.
- Record the specification, plan and Linear mirror.

## Test plan

Reproduce the reported name returning 404 before changing the route. Exercise spaces,
parentheses, repeated/leading/trailing slashes, literal percent escapes, Unicode and a
name ending in /history. Check distinct-name isolation, existing links, missing boards
and recipes, and private-board owner/non-owner/anonymous access. Run scoreboard gates.

## Acceptance

Existing encoded links return only the named recipe's submissions. Existing public and
private history behavior, response schemas and adjacent routes remain intact.

## Outcome

- **Actual files:** routes/leaderboard.py adds a query-based alias for the existing handler;
  portal/spec.js uses it. Python route coverage is appended, two portal fixture suites
  are updated with a scoped exact-blob approval, and four page cases are appended.
- **Commits:** this unit's commit, `fix(scoreboard): resolve history for recipe names containing slashes`.
- **Gates:** all scoreboard gates green against a513de1e0cbfc21d37ae20d94b8c1154d62e2520:
  append-only guard, Ruff lint/format, Pyright, full pytest with the 80% coverage floor,
  all prescribed portal suites. Mirror-status gate green. Focused API suites: 109 passed;
  focused page suites: 13 passed. PostgreSQL-specific tests need CI's database.
- **Reproduction:** before the fix, the reported name and other slash cases returned 404;
  initial regressions had 10 failures and 4 passes. Spaces/parentheses alone already worked.
- **Review:** CodeGraph indexed an exact copy of scoreboard source/portal (124 files).
  Traced get_spec_history → list_for_spec → _served_submission_rows: benchmark, exact
  recipe and private owner filtering precede limits. Manually followed benchmark.js's
  link and spec.js's dynamic fetch (the JS graph did not resolve that alias). Checked
  route registration and imported-history overlap; no open findings in the final change.
- **Browser:** actual local app, synthetic data, 1440×1000 and 390×844, light/dark.
  The existing table link returned HTTP 200 and rendered three expected rows. Ordinary,
  literal %2F and external-results/... recipe names also rendered their own histories.
  Screenshots kept locally under output/playwright/ome2048-*.png, outside the PR.
  Automated browser closed; local preview remains at http://127.0.0.1:9286/benchmarks/ifeval/.
- **Deviations:** use a query alias rather than a greedy path capture, which would shadow
  imported-result history. Legacy path routes remain unchanged. No migration or new dependency.
- **Wisdom check:** seven routing lines and one caller change reuse the existing handler,
  avoiding duplicate privacy, serialization and pagination logic. Linear stays In Progress
  pending review/merge; this implementation unit is complete.


## Owner-requested continuation — consistent Run control

After reviewing the local preview, the owner requested the history-page Copy button match
Run on the ranked list. Reuse the shared menu, previews and feedback for the newest public
score. Map its fully captured frozen copy to replay availability with the same condition
as the ranked server projection. No API/schema change or new visual design is needed.

Planned files: portal/spec.html, spec.js, run-menu.js and the existing run-menu/page suites;
refresh their scoped test approval. Verify captured/partial/absent captures, latest vs best
recipe, previews, copy feedback and keyboard behavior. Recheck desktop/mobile, both themes,
then full gates and an independent review of the combined change.

The first independent review of 5ab2d2f72 was clean: CodeGraph/source traces, 109 API tests,
19 page tests; CI Python 3.12/3.13 and PostgreSQL passed on that exact head.


### Continuation outcome

- Shared createControl renders the same Run menu in a div; createCell keeps the ranked
  list's existing table structure. spec.html loads the shared assets; spec.js maps the
  latest public score's complete capture and frozen copy to replay availability.
- Updated the explanatory note and latest-run label; the existing copy-contract test
  and script fixtures follow this owner-requested behavior, with exact-blob approval.
- Six new menu/page cases failed before implementation; 43 focused portal tests now pass.
  Full scoreboard gates pass (Ruff, Pyright, Python coverage suite, all portal suites,
  append-only guard). A stale copy assertion failed the first full run and was updated
  to match the explicitly requested UI behavior; no production defect was hidden.
- Real-browser checks at 1440×1000 and 390×844, light/dark: menu stays within viewport;
  preview and copied payload match; Copied feedback works; Escape restores focus.
  Additional response-fixture checks covered complete capture, denied clipboard manual
  fallback, and native/fallback popovers. Original preview data remain synthetic.
- Fresh independent CodeGraph review of the entire combined change found no remaining
  verified actionable findings. Reviewer independently ran 43 portal, 93 route and
  16 imported-history tests. Reviewed implementation patch SHA256:
  1142925ae23bce63b47a5d90b0fb316b46fcfaefb0e6b580daee965c41f06967.
- No new dependencies, storage or public API changes beyond the original history alias.
  No scope decisions remain. Automated browser closed; loopback preview remains available.
- Continuation commit: `fix(scoreboard): share Run menu with submission history`.
  Remote CI will rerun on this continuation; the prior head's CI passed including PostgreSQL.


## Owner-requested alignment polish

The history Run region retained a 20px bottom margin from the old Copy button and had no
label-to-control gap. Align its top spacing with the neighboring metric values (8px),
remove the bottom margin, and use flex layout for the standalone control to avoid inline
baseline space. Scope: portal.css's history-only run region; shared popup and ranked-list
button styles stay intact. Verify label/control gaps and summary card geometry in the real
browser at desktop/mobile sizes, light/dark; run required gates before updating the PR.


### Alignment outcome

- History-only CSS now uses an 8px top margin, zero bottom margin and flex layout for
  the standalone menu. No shared button or popup style changed.
- Browser measurements: desktop value/control top edges now coincide; all three label
  gaps are 12.09px (including the label's line box), versus 4.09px for Run before the fix.
  The summary is 8px shorter. Mobile retains equal label gaps and the 44px button target.
- Verified 1440×1000 and 390×844, light/dark, with screenshots inspected; popup bounds and
  Escape/focus restoration pass. Automated browser closed. Full scoreboard gates green.
- Commit: `fix(scoreboard): align history Run button spacing`.


## Owner clarification — align the three summary boxes

Use a history-specific summary grid: uniform card padding, label/value gap and a common
48px value row. Center metric text and the Run control within that row. This addresses
cross-card visual alignment rather than only the Run region's margin. Preserve left
alignment and the mobile stack. Verify value centers and label positions in both themes.


### Clarified alignment outcome

- History-only stats class gives every card 20px padding, a 12px label/value gap and
  a 48px value row. Both number text and Run are centered within the value row.
- Browser measurements confirm identical label offsets, value offsets and card heights
  across the three boxes on desktop and mobile, in light/dark. Desktop value centers
  coincide exactly. Menu opening and Escape/focus checks pass; screenshots inspected.
- Full scoreboard gates green; no tests altered for this CSS/layout adjustment.
  Automated browser closed. Fresh-origin preview: http://localhost:9286/spec.html?benchmark=ifeval&spec=ordinary-spec&preview=summary-boxes
- Commit: `fix(scoreboard): align history summary value rows`.


## Owner-requested centered summary cards

Center every summary label and its value/control within the three equal cards, retaining
the shared value-row alignment. Scope: history-summary CSS only.
Check shared horizontal centers and popup behavior on desktop/mobile, both themes, then required gates.


### Centered-card outcome

All three labels and numbers/Run are centered within their equal summary cards. Actual
text/control centers measured within 1px of card centers at 1440px and 390px, light/dark;
vertical row alignment, popup opening and Escape/focus remain correct. Screenshots inspected,
automated browser closed, full scoreboard gates green. No new tests for this CSS-only polish.
Commit: `fix(scoreboard): center history summary cards`.


## Review correction — preserve Run preview alignment

The accepted P3 finding reproduces on the real history page: the native popup and
both expanded Python/prompt previews inherit `text-align: center` from the summary
card. Scope centering to summary labels and values in portal.css, preserving the
centered card geometry and existing shared menu behavior. Verify native and fallback
menus at desktop/mobile sizes in both themes, compare the ranked menu, and run the
scoreboard gates against a513de1e0cbfc21d37ae20d94b8c1154d62e2520. Existing tests
remain unchanged; use browser behavior and geometry checks for this CSS-only fix.

### Review correction outcome

- Limited `text-align: center` to summary labels and values. Native and fallback
  history menus and expanded Python/prompt previews now compute `start` (left in
  this page); the ranked menu retains `left`. Shared menu files are unchanged.
- Eight browser combinations passed: native/fallback at 1440×1000 and 390×844,
  light/dark, with cache disabled by routing. Label/value/control centers remain
  within 0.504px of card centers; cards keep equal heights. Popup width stays within
  the viewport, and Escape closes it and restores Run focus. All eight viewport
  screenshots were visually inspected in output/playwright/ome2048-correction-*.png.
- Full scoreboard gates pass against the pinned base above, including the append-only
  guard and existing exact-blob test approvals. No tests or approvals changed.
  The initial sandbox run could not access uv's cache; the authorized rerun passed.
- This correction adds no shared behavior, dependency or public contract. Automated
  browser closed; the local synthetic-data preview remains available. No commit,
  push, PR update or ticket-state change was made in this correction round.


## Owner-requested scrolling integration

Make the history Run popup follow the same scrolling behavior as PR #2279. Stack
PR #2280 on `OME-2128-run-menu-scroll`, frozen at
`4d182d3709dee32d21916f5fa4a4df62252a1674`; merge #2279 first. Integrate its shared
run-menu implementation, preserving both branches' tests and adding standalone
history-control coverage for visible movement and fully hidden/header-covered anchors.
No page-specific scrolling handler. Refresh only the combined menu test's approved
blob, retaining the original main base. Verify history/ranked, native/fallback,
desktop/mobile, light/dark; run full scoreboard gates against
`a513de1e0cbfc21d37ae20d94b8c1154d62e2520` before the independent combined review.

### Scrolling integration outcome

- Shared run-menu.js merged cleanly from #2279. The sole conflict joined appended
  menu tests; both branches' assertions and the dependency's scrolling harness remain.
  Added two standalone history regressions (native/fallback) for follow-on-scroll,
  retaining an exposed edge, and dismissing fully header-covered/offscreen triggers.
  Both new cases fail against the pre-integration implementation; all 36 menu tests
  pass with the merged implementation. No separate history scrolling handler was added.
- Refreshed OME-2048's exact approved menu-test blob while retaining the original
  main base blob, because pre-push compares against main even for this stacked PR.
  Full scoreboard gates pass against the original pinned base, including approvals,
  Ruff lint/format, Pyright, the Python coverage suite and every prescribed portal suite.
- Actual-app browser matrix: history/ranked × native/fallback × 1440×1000/390×844 ×
  light/dark (16 combinations), cache disabled by routing. Menus follow a 40px visible
  scroll by exactly 40px, remain open with 0.75–1.21px exposed below the sticky rail,
  and close when fully rail-covered or above the viewport. Python/prompt previews
  stay left/start-aligned; history label/value/control centers remain within 0.504px.
  Screenshots under output/playwright/ome2048-scroll-*.png; representative screenshots
  inspected across both surfaces, popover modes, sizes and themes. The synthetic
  ranked board has only four rows, so its boundary checks used a temporary 1000px
  page spacer to provide enough scroll range; no tracked fixture or layout change.
- Browser closed. The integration was committed as
  `39d2aa054f4fbe76f3d012bde065f64591633f84`; its independent combined review
  was clean. No push, PR update or ticket-state write occurred during the corrector
  integration round. The dependency subsequently landed as recorded below.


## Landed-dependency review preparation

PR #2279 was squash-merged to main at
`5a8e40eea0dc869d4a95efeba016ce9a102e4c6e`. Merge that exact main commit into
PR #2280 without rewriting history, then run fresh independent reviews against it.
The only merge conflict concerns the already-reviewed standalone menu tests; preserve
the complete pre-merge source, portal and test trees byte-for-byte. Update only the
menu-test approval base to main's landed blob, retaining its approved combined blob.
Other dependency records stay untouched. Run required scoreboard gates against the
landed main commit; the prior browser matrix applies because application files are
unchanged. This preparation does not commit, push or change PR/ticket state.

### Landed-dependency preparation outcome

- Resolved only the existing standalone-test conflict, preserving the exact file
  bytes from `39d2aa054f4fbe76f3d012bde065f64591633f84`. Git confirms identical
  pre/post subtrees: source `440809eaa524c2a147b4e4048a8a41f79d2ebe8d`, portal
  `69a1654134f971d49cbfe3e7c1c53bc6b5c95a4b`, tests
  `af26ba4e5364f51b780f6a800cfce9e0c9edd405`.
- Updated the menu-test approval base to
  `1d268a3c92941a46861cdf4740627aed19f6bbe5`; approved blob remains
  `c6bb7f354f2905fd968132c2fef9a6710ef07128`. All four approval entries match
  their exact landed-main and current-file blobs. Dependency records are untouched.
- Full scoreboard gates pass against
  `5a8e40eea0dc869d4a95efeba016ce9a102e4c6e`: append-only approvals, Ruff
  lint/format, Pyright, the Python coverage suite and every prescribed portal suite.
  The prior 16-case browser matrix remains applicable to the unchanged application.
- Merge is staged and uncommitted, with no unresolved conflicts or preparation
  questions. Fresh reviews against landed main are next; no external write occurred.
