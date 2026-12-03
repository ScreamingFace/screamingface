---
ticket: OME-2078
stack: scoreboard
status: in_progress
started: 2026-12-03
finished:
---

# Coding-agent prompt in the Run menu

## Intent

Copy a ready-to-paste evaluation request for Codex or Claude Code from a leaderboard row.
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
