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
