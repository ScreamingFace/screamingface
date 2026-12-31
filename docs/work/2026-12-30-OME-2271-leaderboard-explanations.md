---
ticket: OME-2271
stack: scoreboard
status: done
started: 2026-12-30
finished: 2026-12-30
---

# OME-2271 — Explain fusions, ranking and the Pareto frontier

## Intent

Help readers understand what a fusion does and why a lower-cost submission can have a lower rank. Explain the diamond separately from the top score.

## Planned changes

- Update the scoreboard portal index, benchmark HTML, benchmark script and portal styles.
- Update the two existing unit test files for launch and static copy with owner approval, record the test approval and exercise rendered rows with Node.
- Record the contract and plan in docs/spec and docs/plan.

## Test plan

- Check the homepage definition and the board note, rank explanation, symbol key and accessible row text before editing the portal.
- Exercise boards with and without marked rows, empty boards, cost sorting and mobile and desktop themes.
- Run the scoreboard and repository gates.

## Acceptance

- Readers can see how ranking works on populated tables. Explanations for the diamond and gold highlight only appear when the table includes those marks.
- Ranking, costs, frontier membership and sorting stay unchanged.

## Outcome

- **Actual files:** Planned portal files, two unit test files, test approval, task mirror, ledger, spec and plan.
- **Commits:** `fix(scoreboard): explain fusions, ranks and the Pareto frontier`
- **Gates:** Scoreboard and repo gates green against 1fafb641a. Both approved test transitions matched. All 58 focused Python checks passed. Five local Node checks passed, including marked row accessibility and legend visibility.
- **Browser checks:** At 390 and 1280 pixels in light and dark modes, all 39 IFEval submissions kept their ranks after sorting by cost. All nine marked rows had the visible Pareto definition as their accessible text. Unpriced, imported-only, mixed, empty and failed responses showed only applicable explanations.
- **Deviations:** The two additional Node checks ran in a local harness. The repository keeps its existing JavaScript tests unchanged. The owner approved the four existing copy checks on 2026-12-30.

## Initial HTML review

At `68728109c`, new cases in `test_readable_page_review.py` reproduced a hidden rank note on the populated Draco board and a missing hidden attribute on the gold key. `board_content.py` now reveals the legend only for rendered rows. Both keys in `benchmark.html` stay hidden until JavaScript adds the corresponding marks. The populated and empty cases passed along with the other focused checks (99 Python tests, 3 Node tests, Ruff lint and format).

## Unreadable scores

Check the rank explanation on a board where a missing score sorts ahead of a negative score. Use neutral wording for displayed rows with unreadable scores in the initial HTML and after revision changes. Keep the highest-score explanation for readable rows, including zero and negative scores. Preserve the existing order and cost explanation.

At `bf5a80363`, the new HTTP test reproduced “The highest score ranks first” above a dash followed by −0.2. The server and browser now say “Ranks are based on score” when any displayed score is unreadable. The HTTP cases for a dash and a real zero passed. An in-memory test using the existing Node revision harness failed before the fix and passed afterward, including switches in both directions. The focused suites passed (127 Python tests, 40 Node tests), along with Ruff lint and format.
