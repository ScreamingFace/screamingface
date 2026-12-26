---
id: OME-2221
linear_url: https://linear.app/openmined/issue/OME-2221/write-a-case-id-list-one-time-in-the-recipe
status: In Progress
type: task
priority: high
labels: [screamingface-engine, autonomous, agentic]
parent: OME-1294
created: 2026-12-21
closed:
---

# Write a Case id list one time in the recipe

A `cases=` run wrote its Case id list three times in the url4 recipe: the Cases step, the
early-result intent and the aggregate intent. Three copies cost 21 to 24 URL bytes for each id, so
1,000 ids (the cap) did not fit the 16,384-byte limit of `GET /?q=`. This is the fix for
`OME-2214`.

The list is now one named source, `case_selection`, and the three steps refer to it as
`$case_selection`. Each route receives the same intent text as before, a `limit=N` recipe keeps
its bytes, and a stored recipe with three copies still runs.

Three prior tests pinned the three copies. Their expected text changed with the owner's approval
(2026-12-21); the record is `.claude/test-change-approvals/OME-2221.json`.

Spec: `docs/spec/2026-12-21-url4-get-run-starts.md` (R11 to R14), in the docs PR of `OME-2220`.
Ledger: `docs/work/2026-12-21-case-selection-single-copy.md`.
Branch: `OME-2221-case-selection-single-copy`.
