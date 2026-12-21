---
ticket: unfiled   # slug-named ledger; set to OME-N when the issue is filed at PR-open
stack: screamingface-engine
status: in_progress
started: 2026-12-21
finished:
---

# case-selection-single-copy — write a Case id list one time in the recipe

## Intent

A `cases=` run writes its Case id list three times in the url4 recipe (the Cases step, the
early-result intent and the aggregate intent). That costs 21 to 24 URL bytes for each id, so a long
list does not fit the 16,384-byte limit of `GET /?q=` (`OME-2214`). This unit writes the list one
time, as a named source `case_selection`, and the three steps refer to it. It is PR 2 (unit S1)
of `docs/plan/2026-12-21-url4-get-run-starts.md` (spec R11 to R14, in the docs PR of the branch
`url4-get-run-starts`).

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/benchmarks/protocol.py`:
  `CASE_SELECTION_BINDING`, `selection_text`, the three writers, the binding in
  `build_evaluation_protocol`.
- `apps/screamingface-engine/src/screamingface_engine/benchmarks/selection.py`: the comment on the
  cap (no code change).
- `apps/screamingface-engine/tests/unit/test_case_selection_single_copy.py` (new).
- Three tests that exist pin the three copies and must change, with the owner's approval:
  `test_case_selection_ids.py` (2 tests) and `test_benchmark_selection_route.py` (1 test).

## Test plan

- The recipe for `[3,17,42]` holds that text one time (hand-built recipe and MedXpert).
- On a url4 node, the Cases route, the early-result route and the aggregate route receive the
  same intent text as before the change.
- A recipe with the list three times (the shape before the change) still runs the same way.
- A `limit=N` recipe keeps its bytes (stored copies from the base commit 25a5df4b7).
- 1,000 ids (five digits; and four digits on MedXpert) with a 3,000-byte Candidate fit 16,384 bytes.
- Invariant protected: the handlers and `CaseSelection.parse` read the same text as before.

## Acceptance

- The new tests pass; all prior tests pass, apart from the three listed, changed with approval.
- The Engine gates are green.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned: `protocol.py`, `selection.py` (comments only),
  `test_case_selection_single_copy.py` (new, 12 tests), and the three prior tests that pinned the
  three copies (`test_case_selection_ids.py` x2, `test_benchmark_selection_route.py` x1; expected
  text only). The owner approved these three test edits in session on 2026-12-21.
- **Commits:** `fix(engine): write a Case id list one time in the recipe`.
- **Gates (2026-12-21, by hand, `UV_PYTHON=3.13`):** ruff check and format clean; pyright 0 errors;
  layering OK; full Engine suite 16,233 passed, 846 skipped, coverage 96.46% (floor 80%).
  With the `inspect` extra, `tests/unit/inspect/test_imported_case_selection_run.py` (a real GSM8K
  recipe on selected Cases, end to end): 3 passed. Client: `test_case_selection.py`,
  `test_case_selection_cap_conformance.py`, `test_replay.py`: 63 passed.
  `run_gates.py screamingface-engine` stops at the append-only test check until the approval
  record `.claude/test-change-approvals/OME-N.json` exists; the record needs the ticket number,
  so it is written at PR-open.
- **Deviations:** none in the code. Finding for the plan: the Client's replay compares the url4 a
  caller passes with the published url4, never with a newly built recipe, and a `cases=` run is
  never published; so plan decision P5 (make the two shapes compare as equal) is probably not
  needed.
