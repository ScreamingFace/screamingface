---
ticket: OME-1493
stack: scoreboard
status: done
started: 2026-12-14
finished: 2026-12-14
---

# Benchmark citation preview and copy

## Intent

Implement the small citation slice of OME-1493 authorized by the user. Reuse the
stored citation text, provide a compact preview and copy the exact original text.
This does not complete the broader provenance/sidebar/catalogue work.

## Planned changes

- Portal citation presentation, existing clipboard feedback, responsive styles.
- Server-readable citation fallback and safe revision scope as agreed with user.
- Additive behavior tests, required scoreboard gates and local real-data preview.
- Spec and plan before implementation; preserve all unrelated work.

## Acceptance

- Full citation is copied unchanged, including long and multiline text.
- Preview stays compact, keyboard accessible, and readable on mobile and in both themes.
- Missing citation has no copy action; supplied text is rendered as text, never HTML.
- One Sources area; no ranking, data ingestion, schema or homepage payload change.
- Historical provenance is never represented as a historical snapshot.

## Decisions

User chose to show citation controls on historical revisions too, clearly labelled
as current. Use the existing Sources area, with a fallback where no overview exists.
The consistent label is "Current benchmark citation"; no historical snapshot claim.

## Validation plan

Behavioral tests for citation presence, exact copy, errors, safe rendering and
revision switching; browser checks on IFEval, long HLE citation and AIME without
citation; full scoreboard gates and CodeGraph-assisted review.

## Outcome

- **Actual files:** portal citation module, page integration and styles; server HTML
  helper; two additive test files; named Node gate in local/CI configuration;
  spec, plan, ledger and ticket mirror. No schema or API changes.
- **Commits:** `feat(scoreboard): preview and copy benchmark citations` (this unit).
- **RED → GREEN:** 12 new Node cases failed before implementation, then passed.
  Six new server cases failed before implementation; all six plus 18 existing
  readable-page cases pass. No pre-existing test was edited.
- **Gates:** full scoreboard runner against 497e2dc13: ALL GATES GREEN (Ruff,
  formatting, Pyright, Python coverage gate, all registered portal Node suites).
  Repository runner: ALL GATES GREEN. Final CSS change additionally passed all
  30 static-portal tests. Initial public-asset comment-marker failure was fixed
  by removing internal ticket/invariant markers from served JS/CSS.
- **Review:** CodeGraph-assisted self-review traced showBenchmarkText → render,
  load/clearBoard → showBenchmarkText, and leaderboard_page → citation_markup.
  Checked actual diff, tests, escaping, private-board boundary and revision cleanup.
  Browser inspection caught and fixed inherited nested-disclosure indicator styling;
  computed markers now report plus closed and minus open. Not an independent review.
- **Visual checks:** Chromium, 1440×1000 and 390×844, light/dark. IFEval normal
  citation, HLE long citation, AIME absent citation, EnigmaEval existing Sources,
  historical layout fixture, keyboard Enter toggle, and JavaScript disabled.
  HLE copies all 21,864 characters exactly; preview client height 254px, scroll
  height 12,689px, no horizontal page overflow. No-JS preview is readable with
  no inert copy button. Copy rejection/unavailable clipboard covered by Node tests.
- **Data limits:** fresh public audit found 100/103 citations; AIME 2024–2026 lack
  them. Preview uses public snapshots; EnigmaEval adds the overview from main;
  the historical example is explicitly a layout fixture with no score rows.
  Bibliographic correctness was not independently verified. Local captures live
  outside the repository; desktop/mobile images are attached to the Linear issue.
- **Deviations:** user explicitly chose current-labelled citations on historical
  pages. Only this citation unit is complete; OME-1493 remains open for its broader
  provenance/sidebar/catalogue scope. No merge or deployment performed.
