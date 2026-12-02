---
ticket: OME-2073
stack: screamingface
status: done
started: 2026-11-30
finished: 2026-11-30
---

# sdk-router-panel-view — the report names the Router that decided a panel Gate (C18 view)

## Intent

The Router Recipe extension links a panel Gate that a Router decided as
`{"operation_id":"op_router_N","branch":null}`, keeps `screamingface.gate-decision.v1`, and retains
the completed C5 record on that Router's JOIN operation (C15, C18 "Result and ownership"). Today the
Branches view of a Case assumes every panel link is a combine step, so such a link prints
`decided by · combine · op_router_N · no evidence`, which C18 names as not the accepted Router
presentation. This unit makes the view print `decided by · router · <label>` for a link that fully
names `op_router_N`, with the same escaped operation label and ` · no evidence` unless the Case
holds that operation and its retained record names the same Router. Every other link keeps today's
combine line byte for byte. Reader only: no Engine producer writes a Router panel link yet, and no
decoder, export, schema or public symbol changes.

## Planned changes

- `packages/screamingface/src/screamingface/_ui/branch_view.py`: `_Pane._panel` only, reusing the
  existing C15 Router binding grammar; at most 12 added lines in the file.
- `packages/screamingface/tests/test_router_panel_view.py` (new, at most 450 lines).
- This ledger.

Unchanged: the decision decoder, `case_result.py`, result decoding, the Router record checks, the
Combine view, the `report.v1` export, the public surface snapshot, every prior test, the Engine,
url4, dependencies and locks.

## Test plan

RED first on the base, where every Router row below prints the combine line.

- **Verified.** A link to `op_router_7` whose operation retains a C5 record naming `router_7`
  prints `decided by · router · <label>` with no suffix, for every status in the shared contract
  fixture: answered (selected, default), abstained (no selection, synthesis) and failed (classify,
  admit). The status is not part of the link. The same holds for a Pipeline-shaped decision (an
  answered condition, no branch, an abstained result) and for a Case decoded from a v2 result body.
- **Label.** The label is the Candidate graph's label for the operation, else its id, and it is
  escaped: a label with markup shows as text.
- **Not verified** (` · no evidence`): no such operation in the Case; the operation with no
  retained record; a directly constructed operation whose record names another Router.
- **Not a Router link** (today's combine line, exact bytes): `op_router_0`, `op_router_01`,
  `op_router_7_block`, `op_router_7x`, `router_7`, `op_ROUTER_7`, `op_router_`, a trailing newline,
  and `op_synthesis_1`. The existing combine panel test stays unchanged.
- **Mutation check.** Each of these variants of the view fails at least one test: always the
  combine line; verified by the operation's presence only; verified by a record's presence,
  ignoring its binding; a prefix match instead of a full match; the label unescaped.

## Acceptance

- The focused suite is green, and every prior test is unchanged and green.
- `run_gates.py screamingface` and `run_gates.py repo` are green on Python 3.13 and 3.12.
- `branch_view.py` grows by at most 12 lines; the new test file is at most 450 lines.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, three paths: `_ui/branch_view.py` (+10 lines: the import of the
  existing C15 Router binding grammar and the Router case in `_Pane._panel`), the new
  `tests/test_router_panel_view.py` (228 lines, 22 cases) and this ledger. No other file changed.
- **Commit:** this reviewed change is published as one focused commit.
- **Gates:** RED first on the base: 13 of the 22 cases fail, each because the view prints
  `decided by · combine · ... · no evidence`; the 9 non-Router links already print the combine
  line. GREEN: 22 of 22 on Python 3.13.11 and 3.12.9. Each of 8 broken variants of the view fails
  at least one case: always the combine line, resolved by the operation's presence only, resolved
  by a record's presence ignoring its binding, a prefix match, the label unescaped, no `op_` prefix
  check, always resolved, never resolved. A fixed corpus of 30 Branches sections rendered with the
  base and with this change differs only in the 3 Router rows; the other 27 are byte-identical.
  `run_gates.py screamingface` green on Python 3.13.11 and 3.12.9; `run_gates.py repo` green.
- **Deviations:** none in scope. The panel link's `branch` is not read, as the combine line does
  not read it; enforcing the closed Router link shape belongs to the Engine writer leaf.
