---
ticket: OME-2078
stack: scoreboard
status: in_progress
started: 2026-12-03
finished:
---

# Coding-agent prompt in the Run menu

## Intent

Copy a ready-to-paste evaluation request for a coding agent from a leaderboard row.
Follow the approved separate coding-agent section in the shared Run-menu design.

## Planned changes

- `apps/scoreboard/portal/run-menu.js`: prompt builder and Copy prompt section.
- `apps/scoreboard/portal/run-menu.css`: shared-design secondary button and responsive section.
- Portal tests: exact payload, hostile recipe quoting, available/uncaptured states and feedback.
- Preserve existing clipboard/replay tests; update only their complete button lists for the
  explicitly requested additional action, recording exact blobs in a test-change manifest.
- Spec, plan and task mirror; no backend, SDK, storage, dependency or Colab changes.

## Test plan

Failing tests first, then full scoreboard gates. Parse/run the generated Python against a
local stub to prove recipe fidelity without network calls. Inspect desktop/mobile in both
themes, clipboard feedback, keyboard order, viewport bounds and unavailable replay.
Use CodeGraph for the final self-review.

## Acceptance

One extra Copy prompt action in the Run menu, available with any existing recipe.
Exact recipe retained as data. Prompt explains setup, browser sign-in, provider connections,
full evaluation and reporting; the user explicitly chose confirmation before execution.
No automatic submission, no unconditional cost or identical-score claim.

## Outcome

Implemented the planned JS/CSS action and tests. Existing replay/raw-copy behavior stays
intact; four whole-button-list expectations now include Copy prompt, with exact approval
blobs (the main-based gate also needs the inherited OME-2083 approvals on this branch).

- RED: four new coding-agent cases failed before implementation; GREEN: all 22 Run/replay
  tests pass. Generated Python was parsed and executed with a stub SDK, including hostile
  quotes, newlines, backticks, Unicode and script-like input. Exact input is preserved.
- Full scoreboard gates passed (Ruff, format, Pyright, pytest/coverage and Node suites).
- Actual-asset browser checks passed at 1440/390/320px in light/dark, with exact recipe copy,
  live feedback, keyboard order/Escape, disabled replay, 320x180 scroll and simulated
  non-Popover fallback. Screenshots visually inspected. No page errors.
- CodeGraph isolated index traced createCell → agentSection → agentPrompt; shared clipboard
  helper and SDK evaluate/report fields checked against source. Self-review, no new issues.
- Prompt authored from OME-2078, the approved design, current SDK source/README and the
  owner's confirmation choice. No official Codex/Claude template used; no full agent-led
  or paid evaluation run. The report example prints a compact summary rather than all cases.
- Local preview: http://127.0.0.1:9214/benchmark.html?id=gpqa-diamond
- Branch created from main, then stacked on #2248 at e590b538692cfb760b9ec337cbf8e3aa6abb45b2.
  No changes to the parent PR. Draft PR targets that branch until #2248 merges.
- No schema, backend, SDK or dependency changes. No broader future actions implemented.

## Approved compact-menu correction — 3 December

Owner approved `.docs/prompt-options/responsive-copy-popup.html` (wrapper `copy.html`) and
requested fixes plus fresh independent review. Replace the old vendor subtitle and long prompt
with the approved compact actions, preview/docs row and short install/docs/exact-recipe request.
Preserve confirmation before evaluation cost, replay guards, raw clipboard bytes, escaping and
missing-recipe handling. Successful copy has button-only visible feedback; failures show a
manual-copy field. All work remains local until coordinator validation and review.

Model evidence: `LeaderboardEntry` exposes `url4_expression`, `benchmark_revision` and
`ran_with_providers`, but no model IDs. `source_id` is store-only. No heuristic model extraction
or backend expansion is authorized here; the exact recipe remains available for agent inspection.

Correction validation:
- RED: 10 of 24 targeted assertions failed against the old layout/prompt before implementation.
- GREEN: 30 Run-menu/replay/shared-copy checks passed, including Python parsing/execution of
  hostile quoted recipes, exact preview/copy equality, generic labels, docs target and all three
  manual-copy payloads. An additional focused board-link/Run-menu run passed 34 checks.
- Full gates caught the new docs link bypassing the shared DOM link helper in a route test;
  changed implementation to use `P.link`, preserving the existing assertion unchanged.
- CodeGraph index is local to this worktree's `apps/scoreboard`; refreshed and traced
  `renderBody → renderRunCell → createCell → agentPrompt/agentSection/manualCopy`.
  Dynamic `P.createCopyButton` calls were corroborated against source and the shared copy tests.
- Desktop/mobile and both-theme visual inspection is pending coordinator validation of the
  frozen, rebased assets. No browser or paid agent-led evaluation is claimed in this correction.
- Full scoreboard gates are green against `origin/main`, including byte-exact test-change
  approvals, Ruff, formatting, Pyright, Python coverage and every configured Node suite.
  Local log: `.docs/compact-prompt-gates.log`.
- Rebased onto corrected parent `7c52e330e2c83565b7fe1ee0786c5262c35ae1e1`, preserving
  all fallback Tab/Shift+Tab/blur tests and the parent's implementation. Resolved only the
  shared test harness/appended-test conflicts. All 34 combined Run-menu/replay/copy tests pass.


## Parent-stack integration — 3 December

Rebased only the two prompt commits onto validated homepage integration
`e0b9bbb29d19efefbc4076686f47bb5f76e60c5d`, including the integrated Run menu and merged
initial-render/date-cell work. Both prompt commits remain identical (`=`) in range-diff;
independent review found no actionable integration issues. No source or tests changed.
Updated only the two prompt test approval entries to this final parent tree's exact blobs
(`reproduce-button.test.js` and `run-menu.test.js`). Required gates use this parent as base;
the normal pre-push check will still run against actual main after the parent PRs merge.
PR #2249 remains draft. No external writes or repeated browser checks in this unchanged-UI step.
