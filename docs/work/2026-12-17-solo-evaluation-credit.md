---
ticket: OME-1972
stack: scoreboard
status: done
started: 2026-12-17
finished: 2026-12-17
---

# Retain evaluation credit for solo-model runs

## Intent

The user chose to retain names and links, distinguishing evaluation credit from
model authorship, and authorized implementation. Chart shapes already shipped.

## Planned changes

- Ranked table: neutral Credit heading and role labels from each row's existing
  candidate_kind. Retain all name formatting, links, masking and compact expansion.
- Match initial server HTML and JavaScript rendering, including old revisions.
- History table: neutral Credit heading; it has no per-run composition information,
  so do not borrow a newer run's type or add API/database work to guess one.
- Add behavior tests and use the sdlc-python/design workflows, full scoreboard
  gates, desktop/mobile light/dark preview and CodeGraph review loop.

## Test plan and acceptance

- Solo model: Evaluated by; fusion: Authors; unknown: neutral credit without a role label.
- Missing credit remains an em dash without an empty role label.
- Preserve names, safe links, long-name access, sorting and supplied data unchanged.
- Imported external results retain no author credit; chart behavior is unchanged.
- Native server rendering matches the enhanced ranked table. No API/schema change.

## Outcome

Implemented against base 9e89ef9fd; delivery remains a draft pending remote CI/review.

- Ranked JavaScript and initial HTML use Credit, with Evaluated by for model rows
  and Authors for fusions. Unknown rows keep neutral names; history uses Credit.
- Names, website safety, masking, compact disclosure and imported empty credit remain
  on their existing paths. No migration, API or chart changes.
- RED: 10 JavaScript failures and 6 Python failures before implementation. GREEN:
  all 19 new cases pass; full scoreboard and repo gate runners passed, including
  typecheck, lint, formatting, coverage and existing browser-module suites.
  Local PostgreSQL-only cases remain skipped; remote CI runs that database lane.
- The user-approved wording change obsoletes one history heading expectation.
  Its exact Authors → Credit transition is pinned in the OME-1972 approval manifest;
  no name/link/masking assertion was weakened.
- Independent CodeGraph review of the complete frozen diff found no remaining
  verified actionable findings. Reviewer also ran 35 Python and 26 JavaScript
  cases, tracing per-row classification through current/historical rendering.
  Tracked diff fingerprint: ad19974a6e2ca8d97624217f649240ea9424a1a4562cce110e432e9a8c065959.
  No correction round was needed. Subsequent changes are delivery records only.
- Visually inspected actual local portal at 1440×1100 and 390×844, light and dark,
  with public IFEval data. No page overflow; existing horizontal table scrolling
  retained. Representative measured rows remain 70.7px tall with or without labels.
  A separately labelled synthetic long-name/profile-link case expands by keyboard
  and click. JavaScript-disabled initial HTML retains Credit, Evaluated by and links.
  Preview: http://localhost:9297/benchmark.html?id=ifeval . Screenshots attached to Linear.
- Preview limitations: local public-data fixture, no live submission/auth mutations;
  no PostgreSQL locally. Native summary controls were exercised via their actual
  summary selector after a browser-test locator incorrectly assumed button semantics.

Wisdom/confidence: reuse existing name and compact renderers; use only declared
per-row classification rather than guessing model authorship. History stays neutral
without adding response fields. The small Python/JavaScript label mapping is tested
on both paths. No new dependencies or permissions. Scope matches the user's decision.
