---
ticket: unfiled   # slug-named ledger; set to OME-N when the issue is filed at PR-open
stack: repo       # public-docs (Vue 3 + TS); no sdlc.local.md stack maps to it
status: in_progress
started: 2026-12-02
finished:
---

# e5-p2-detach-public-docs — document detached runs (E5 P2) in public-docs

## Intent

E5 P2 (OME-1837, Engine PR #1759 / Client PR #1878) lets a user start an evaluation and
walk away: `sf.evaluate(..., detach=True)` returns a `Run` at once and the Engine runs it
after the notebook closes; the owner reattaches by `run_id` from any machine. E5 P1
(`sf.runs`) is already documented, but P2 changes the run story enough that the existing
P1-era pages are now out of date. Update public-docs so the run lifecycle reflects P2 —
present detached runs where people already manage runs, and correct the stale
`wait()` / `report()` / results-location prose. Decision (with user): fold the workflow into
the existing "Managing experiments" guide (no new sidebar page); the "Run" reference carries
the facts; correct the cross-machine `report()` story now.

## Planned changes

- `public-docs/src/pages/sf-client/guides/ExperimentsPage.vue` — detach/deadline/reattach
  workflow; attached orphan-stop; capacity; spending/sign-in/privacy notes; fix `wait()` and
  `report()` prose + examples.
- `public-docs/src/pages/sf-client/api/RunsPage.vue` — `Run.detached/deadline_at/stopped_by`;
  `interrupted` tie-in; fix `wait()` signature/return/examples; revise `report()` error table;
  capacity note. (No `CandidateRun` attribute changes — code confirms none.)
- `public-docs/src/pages/sf-client/guides/EvaluationPage.vue` — add `detach`/`deadline` to the
  `sf.evaluate` signature; "run in the background" step linking to Managing experiments.
- `public-docs/src/pages/sf-client/api/ReportsPage.vue` — align machine-local wording with the
  cross-machine `report()` rebuild.

## Step-0 verification against shipped code (packages/screamingface)

- `evaluate(..., detach: bool = False, deadline: timedelta | None = None) -> Report | Run`
  (`client.py`). `deadline` needs `detach=True` (ValueError), must be a `timedelta` ≥ 1 s;
  `detach` forbids `on_event`/`progress` (TypeError); a replay can't be detached.
- `Run` public fields add `detached`, `deadline_at`, `stopped_by`
  (`StopReason = "canceled"|"orphaned"|"deadline"`). `RunState`/`CandidateState` unchanged
  (`interrupted` = orphaned/deadline terminal). `runs.py`.
- **`CandidateRun` unchanged** (`name/state/cost_usd/error_code`) — no public `index`/`record`
  (those live on the internal wire `CandidateRecord`). Narrative's "final record" is behavior.
- **`wait() -> Report`, no `timeout`** (raises `login_expired` mid-follow). The current docs'
  `wait(timeout=…) -> Run` + `.wait().report()` are wrong → fix on both Run pages.
- `report()` keeps `run_not_finished` / `results_not_local` / `candidates_failed`, but
  `results_not_local` now only fires for a Run the Engine can't rebuild (pre-P2 /
  retention-deleted / lost context) that this machine didn't save.
- User-facing capacity label is exactly "waiting for Engine capacity" (`_evaluation/progress.py`).

## Acceptance

- The four pages render; `npm run type-check`, `lint`, `build` pass; links + prev/next intact.
- Every detach/deadline/`wait()`/`report()`/state claim matches the shipped Client source.
- Cross-machine `report()` is caveated (raw-url4/replay = no reproduction details; hosted
  depends on OME-1966).

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned — 4 pages changed:
  `public-docs/src/pages/sf-client/guides/ExperimentsPage.vue` (full rewrite: detach §2, orphan
  stop, capacity, spending/sign-in/privacy notes, fixed `wait()`/`report()`, renumbered §1–§7,
  cells 1–12), `api/RunsPage.vue` (`detached`/`deadline_at`/`stopped_by` attrs, `wait() -> Report`,
  `report()` rebuild + narrowed `results_not_local`, 24/16h note, repr fidelity),
  `guides/EvaluationPage.vue` (`detach`/`deadline` in signature + description, step 9, §7 pointer),
  `api/ReportsPage.vue` (one-line cross-machine `run.report()` pointer).
- **Commits:** not yet committed — awaiting user go-ahead for commit/push/PR + epic to file under.
- **Gates:** `npm run type-check` ✓ (vue-tsc, no errors); `npm run lint` ✓ (oxlint + eslint `--fix`,
  no errors); `npm run build` ✓ (all four pages + full site built in ~1 s; version tag resolved).
  Stale-claim sweep clean; section/cell numbering sequential. public-docs has no test runner; the
  two Engine/SDK docs tests read only Chat/OpenAiApi pages + snippets, none of which changed.
- **Deviations:** Step 0 added two corrections beyond the plan, both "code wins" over the request
  narrative — (1) `wait()` now returns a `Report` with no `timeout` (the P1-era `wait(timeout=) ->
  Run` + `.wait().report()` in the docs were wrong); (2) dropped the planned `CandidateRun`
  `index`/`record` attributes — those live only on the internal wire record, not the public
  `CandidateRun`. `results_not_local` was narrowed rather than removed (it still fires for pre-P2 /
  retention-deleted / lost-context runs with no local copy).
