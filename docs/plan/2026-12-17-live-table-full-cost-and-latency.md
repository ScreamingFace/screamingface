---
status: approved
ticket: OME-2168
spec: docs/spec/2026-12-17-live-table-full-cost-and-latency.md
---

# Plan: full cost in the live table (OME-2168)

One PR, one stack (`packages/screamingface`), branch
`callis/ome-2168-add-dual-cost-current-full-and-avg-latency`. Paths are relative to
`packages/screamingface/` unless they start with `docs/` or `.claude/`.

1. **Helper, RED.** `tests/test_candidate_figures.py`: the `full_cost_usd` cases of the ledger,
   with the 2026-12-16 draco-3pass fixture. They fail on import.
2. **Helper, GREEN.** `src/screamingface/_ui/candidate_figures.py`: one pure function over
   `Decimal | None`.
3. **Live saving, RED then GREEN.** In `tests/test_live_full_cost.py`: span savings add up per
   row, the result replaces them, a sibling run's span does not count. Then `_CandidateProgress`
   gains `cache_saved_cost_usd`, summed in `_observe_span` and replaced in `reconcile`.
4. **Table, RED then GREEN.** New tests for the Full cost column and the unchanged receipt. Then
   `evaluation_view.py`: the seventh column and widths.
5. **Prior tests.** Update only the assertions listed in the spec; record the file's base and
   approved blob in `.claude/test-change-approvals/OME-2168.json`.
6. **Gates.** `uv run .claude/scripts/run_gates.py screamingface` from the repo root, until green
   (at most 10 attempts).
7. **Visual check.** Demo notebook (draco-3pass, `limit=3`, `LABEL="after-2168"`), light and
   dark; compare with `~/sf-verify/before.json`.
8. **Docs.** Fill the ledger outcome; add `docs/tasks/OME-2168-*.md` and
   `docs/tasks/OME-2224-*.md`; close `docs/tasks/OME-2164-openai-provider-logo.md`
   (`status: Done`, `closed: 2026-12-14`).
9. **Commit, push, PR**, `Refs: OME-2168` in the body.
