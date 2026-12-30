---
ticket: OME-1493
stack: scoreboard
status: in_progress
started: 2026-12-22
finished:
---

# Conditional benchmark details

## Intent

Make available benchmark metadata readable without requiring an authored overview.
The user approved implementation on 22 December: show usable values, omit missing
fields and empty containers, and let the layout close up naturally.

## Planned changes

- Add a small portal module for conditional Sources details; integrate before citation rendering.
- Reuse the overview source-link model, citation controls, disclosure styling and URL guard.
- Add content warning markup and responsive metadata styling.
- Add portal tests and explicit CI/card commands; keep existing tests unchanged.
- Record scope in the OME-1493 mirror.

## Test plan

New failing tests: full, partial, empty and malformed metadata; zero scores; unsafe
URLs; no overview; current/historical count; clearing and revision replacement;
no duplicate Sources, case count or citation. Full scoreboard gates, CodeGraph
caller/data-path review, local desktop/mobile and light/dark browser checks.

## Acceptance

No empty fields/sections or placeholder values. Case count uses selected revision.
Metadata clearly says current; published scores retain source/model/month when
available. Warnings are visible before results. Citation copy remains exact.
No API/storage/Engine changes. Catalogue fields remain a separate slice.

## Outcome

- **Actual files:** benchmark-details.js (new), benchmark.js, leaderboard-logic.js,
  benchmark.html, portal.css, new portal test, CI/card registration, spec/plan/mirror.
- **Commits:** prepared as `feat(scoreboard): show available benchmark details`.
- **Gates:** full `run_gates.py scoreboard` passed: append-only, ruff, format,
  pyright, full pytest with coverage, every registered portal test command.
  Nine new portal tests pass; existing tests remain unchanged. PostgreSQL cases
  remain skipped locally (no database configured).
- **Review:** CodeGraph traced showBenchmarkText → details/citation/overview and
  clearBoard/load revision paths. Found and fixed mixed-asset sourcesFold failure;
  regression verifies existing citation fallback. Public asset boundary gate caught
  internal comment markers, removed before the successful gate run.
- **Browser:** public GSM8K snapshot from 22 December (metadata and 19 score rows,
  local-only SQLite copy); four fixture boards with/without overview and sparse/empty
  metadata. Desktop 1440×1000 and mobile 390×844, both light/dark: no page errors or
  horizontal overflow; exact citation copy; current → historical → current switching;
  known historical case count 7; empty metadata produces no Sources section.
  Collapsed Sources keeps desktop summary above the fold at the checked viewport.
  Mobile results require scrolling; the existing header/description occupy the top.
- **Preview:** http://localhost:9301/benchmarks/inspect-gsm8k/ (local only).
- **Deviations:** board-page slice only; no catalogue/API/Engine/storage change.
  Native citation remains available without JS; other metadata enhances the JS page.
  Original sidebar is superseded by the user-approved compact existing Sources layout.

## Wisdom review

One small present-only renderer reuses the established source-link model, URL guard,
score formatting, native disclosure and copy control. It does not recompute scores,
compare submissions to reference values, or assume current metadata is historical.
No dependencies, migrations, public API changes or existing test edits. Source fields
reach DOM text nodes only. Scope is limited to the approved board metadata display.

Implementation verified; draft review/merge remains pending. OME-1493 stays open for
catalogue work and any remaining metadata/product decisions.

## 24 December review correction — description folding

- Accepted finding: metadata makes the shared overview host visible even when no
  authored overview exists. The loader used that visibility to disable the ordinary
  description fold, exposing long descriptions and removing Show more.
- Planned correction: derive the fold mode from the same validated overview model
  used to choose the displayed text. Preserve full authored overview summaries.
- Validation plan: add a separate loader-integration regression file covering metadata
  without an overview, a real overview, and revision transitions; keep existing tests
  unchanged. Register it in the scoreboard card and CI, demonstrate RED before the
  fix, then run targeted tests and all scoreboard gates. Browser verification and
  publishing remain with the coordinating review session.

Correction outcome:

- `showBenchmarkText` now returns whether it used a valid overview model. The
  loader passes that boolean to `syncDescriptionFold`; shared host visibility no
  longer controls description mode. Metadata remains visible, ordinary long
  descriptions retain Show more/Show less, and authored summaries remain full.
- Added `benchmark-details-description.test.js`, which runs the real loader,
  overview/details/citation renderers and revision selector. It covers the
  no-overview metadata case, the authored-summary case, and switching from an
  expanded description to an overview and back. Transport and measured DOM
  heights are simulated; this is not a browser layout test.
- RED before the production edit: the two description cases failed specifically
  at the missing clamp; the authored-overview case passed. GREEN afterward:
  all three new tests and all 60 targeted description, overview, details, citation
  and revision-switch tests passed. Existing test files are unchanged.
- Registered the new file explicitly in `.claude/sdlc.local.md` and
  `.github/workflows/scoreboard-tests.yml`.
- Required validation passed:
  `uv run .claude/scripts/run_gates.py scoreboard --base 18868bcdb7c69c98ffad8f53b71d2044b81afd61`:
  append-only check, ruff, format, pyright, full pytest with the 80% coverage floor,
  and every registered portal command, including the new regression file.
  The initial sandbox run could not access the uv cache; the permitted retry
  completed successfully. `git diff --check` also passed.
- Wisdom check: the fix reuses the already validated overview model, with no
  duplicate validation or new state. No dependency, API, catalogue, Engine,
  storage or public contract change. The worktree remains uncommitted for the
  coordinator's browser verification and fresh independent review; this correction
  did not publish, push, change PR/Linear state, or merge anything.

Coordinator completion of the 24 December review loop:

- Fresh independent reviewer B checked the entire original PR plus correction against
  base `18868bcdb7c69c98ffad8f53b71d2044b81afd61` with CodeGraph traces. No remaining
  verified actionable findings within approved scope. It ran all 481 portal tests,
  78 Python citation/page/revision tests, and diff checks successfully.
- Real-browser checks on the frozen corrected code passed at 1440×1000 and 390×844,
  in light and dark. GSM8K description starts at 77px (three lines); Show more expands
  to 154px on desktop and 435px on mobile, and Show less folds again. Sources stays
  collapsed initially, exact BibTeX copying works, and historical/current switches
  preserve the selected count. No page errors or horizontal overflow. All four
  screenshots were visually inspected in `output/playwright/` (untracked evidence).
- Two independent passes, one bounded fix round. No deferred findings or scope
  expansion. PR stays draft; no ready/merge/ticket changes requested by this review.
