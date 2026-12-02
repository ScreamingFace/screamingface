---
id: OME-2104
linear_url: https://linear.app/openmined/issue/OME-2104/document-detached-runs-e5-p2-in-public-docs
status: in_progress
type: task
priority: medium
labels: [client-sf, agentic, autonomous, task]
parent: OME-1837
created: 2026-12-02
closed:
---

# Document detached runs (E5 P2) in public-docs

Public-facing documentation for E5 P2 detached runs, to land with the Client release
(Engine PR #1759 / Client PR #1878, both merged to main). E5 P1 (`sf.runs`) is already
documented; this folds the detach workflow into the existing run docs and corrects the
P1-era prose that P2 changed.

Decision (with Irina): fold into the existing **Managing experiments** guide — no new
sidebar page — with the **Run** reference carrying the facts; correct the cross-machine
`report()` story now, caveated for raw-url4/replay runs and for hosted users before the
prod result bucket (`OME-1966`).

## Pages changed (`public-docs/src/pages/sf-client/`)

- `guides/ExperimentsPage.vue` — new "Start it and walk away" section (detach, deadline,
  reattach from any machine), the attached-run orphan stop, the 24-Candidate capacity wait,
  and spending / sign-in / privacy notes; fixed `wait()` / `report()`; renumbered §1–§7.
- `api/RunsPage.vue` — `detached` / `deadline_at` / `stopped_by` attributes, `interrupted`
  tie-in, corrected `wait()` (`-> Report`) / `report()` + error table, 24/16h note.
- `guides/EvaluationPage.vue` — `detach` / `deadline` in the `sf.evaluate` signature + a
  "Run in the background" step.
- `api/ReportsPage.vue` — cross-machine `run.report()` pointer.

Verified against the shipped Client (`packages/screamingface`): `wait() -> Report` (no
`timeout`), `report()` rebuilds on any machine, `results_not_local` narrowed; `CandidateRun`
gained no public fields.

Gates: `npm run type-check` / `lint` / `build` all green. public-docs has no test runner.

Ledger: `docs/work/2026-12-02-e5-p2-detach-public-docs.md`
