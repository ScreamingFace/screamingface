---
ticket: OME-1972
stack: scoreboard
status: done
started: 2026-12-17
finished: 2026-12-18
---

# Retain evaluation credit for solo-model runs

## Intent

The user chose to retain names and links, distinguishing evaluation credit from
model authorship, and authorized implementation. Chart shapes already shipped.

## Original planned changes (superseded by E30 alignment below)

- Ranked table: neutral Credit heading and role labels from each row's existing
  candidate_kind. Retain all name formatting, links, masking and compact expansion.
- Match initial server HTML and JavaScript rendering, including old revisions.
- History table: neutral Credit heading; it has no per-run composition information,
  so do not borrow a newer run's type or add API/database work to guess one.
- Add behavior tests and use the sdlc-python/design workflows, full scoreboard
  gates, desktop/mobile light/dark preview and CodeGraph review loop.

## Original test plan and acceptance (superseded below)

- Solo model: Evaluated by; fusion: Authors; unknown: neutral credit without a role label.
- Missing credit remains an em dash without an empty role label.
- Preserve names, safe links, long-name access, sorting and supplied data unchanged.
- Imported external results retain no author credit; chart behavior is unchanged.
- Native server rendering matches the enhanced ranked table. No API/schema change.

## Original outcome (17 December)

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

## E30 alignment — 18 December (complete)

The user approved replacing the role-based proposal after comparing E30 (OME-2195).
Existing authors can differ from submitted_by; candidate kind does not establish a
person's role. The earlier label contract and its review conclusions are superseded.

Plan: retain neutral Credit headers and all credited names/links, remove inferred
role labels and role CSS, use neutral credit-list disclosures. Change the PR's new
role tests to the explicitly approved neutral contract, preserving safety/absence/
compact/link assertions. Add a distinct submitter-versus-author regression on both
rendering paths. No new fields, migration, ownership rules or E30 implementation.
Test plan: failing credit tests first; full scoreboard/repo gates; desktop/mobile
light/dark and no-JavaScript previews; independent CodeGraph review before PR update.
Acceptance: Alice credited on Bob's run stays Alice, without an evaluator/author role
inferred from composition. Existing sorting and historical rendering remain intact.

Validation/outcome: 5 Python and 5 JavaScript failures demonstrated the obsolete role
behavior before the fix. All 22 updated/new credit cases pass; full scoreboard and
repository gates are green. Test changes are pinned to this explicitly authorized
contract replacement; no other existing test expectations were weakened.

Fresh independent CodeGraph review found no actionable issues. It ran 55 Python and
94 JavaScript cases plus a database → current/historical API → SSR → actual JavaScript
renderer check for different submitter/author with masked names and safe profile links.
Full reviewed diff fingerprint: 9a1f17ae1c6a9341b3148c6c7bafd0e5e362e5384dbf97dd1aad040045cd5570.
No fix round was needed. Desktop 1440×1000/mobile 390×844 light/dark screenshots inspected;
no page overflow. Native credit disclosure opens/closes by keyboard/click. No-JavaScript
HTML retains names/links, neutral heading/disclosure and zero role wrappers. New images
replace the obsolete role-label screenshots on Linear. The local fixture remains a
public IFEval snapshot, with a separately labelled synthetic long-name/profile case.

Wisdom/confidence: this removes an unsupported interpretation rather than inventing a
new attribution model. Preserve the existing authors field and submitter independently;
leave E30's model/run relationship, migration and ownership to E30. No dependencies,
schema/API changes or extra UI controls. PostgreSQL-only checks await new-head CI.

## Merge and closure — 21 December

PR #2405 squash-merged as 5b77782726ffd6d64184f27e36fca82b341afe0b after all
21 active CI checks passed (5 intentional skips). The final additional independent
CodeGraph review passed 55 Python and 101 Node tests and a current/archived SSR
reproduction with distinct submitter/author. No findings or code changes were needed.
OME-1972 is Done; E30 remains separate. Deployment has not been verified.
This documentation follow-up only synchronizes the task mirror with Linear.
