---
ticket: OME-2182
stack: screamingface-engine
status: done
started: 2026-12-10
finished: 2026-12-10
---

# agreement-missing-votes — count failed members as votes against the winner in sf.agreement()

## Intent

`sf.agreement()` is the winner's share of a vote. The Engine divided the winner's score by the
tally total, and the tally holds only the members that answered. When a member timed out or gave
an answer that could not be read, it was not in the denominator. A single readable vote then gave
agreement 1.0, and a gate such as `sf.escalate_if(sf.agreement() < 0.8)` did not escalate. This was
reported to lower accuracy on three boards (OME-2182, GitHub #2368).

## Owner decisions (2026-12-10, in session)

- **D1 — signal weights:** in `weighted_mode@1`, a failed member with no usable weight (a timeout
  has no signal to weigh by) counts with the mean weight of the members that voted. A failed
  member with a usable weight counts that weight.
- **D2 — test changes approved:** the pinned agreement of `vote_one_failed` and `regex_no_match`
  (1.0 -> 2/3) and the goldens, digests and hash pins that hold it.
  `.claude/test-change-approvals/OME-2182.json`.
- **D3 — versioning:** behavior changes in place under `mode@1`, `weighted_mode@1`,
  `first_holder@1` and `max_weight_holder@1`, as the E4b P4 precedent did. Replay impact: a gated
  vote that passed before can now take its fallback (judge, writer, escalation). That call is not
  in an older frozen copy, so a replay of that copy misses the entry; a new run makes the call.

## Scope decisions (agent, recorded for review)

- A member that a skip-Gate did not select was not asked: it does not count (`CombineInput.skipped`).
- A member that a narrow step (`sf.Filter`, `sf.Rank`) left out does not count. A member that
  failed before the narrow steps still counts: the narrow live set carries `failed_members`.
- `nearest@1` (median) agreement is unchanged: an agreement gate sits only on a vote
  (`spec.py` `_check_gate_reducer`, SDK `_surface/gate.py`).

## Changes

- `combine/ports.py`: `CombineInput.skipped`, `CombineInput.failed_members`, the `failed`
  property; `Reduction.failed_score`.
- `combine/operators/reduce.py`: `mode@1` and `weighted_mode@1` set `failed_score`.
- `combine/operators/select.py`: `first_holder@1` / `max_weight_holder@1` divide by tally total +
  `failed_score`.
- `combine/endpoint.py`: `_read_members` passes `context.skipped`; `_narrowed` carries the
  failed members into the live set.
- Tests: new `test_combine_agreement_failed_members.py`; new skip test in
  `test_e4c_skip_members.py`; re-pinned values (D2).
- SDK: README gate section, CHANGELOG Fixes entry; fixture copy and goldens re-pinned.

## Outcome

- **Gates:** Engine ruff, format, pyright 0 errors, 15047+ unit tests passed. SDK ruff, format,
  pyright 0 errors, 11081 passed; 1 failure (`test_partial_submission_notice`) also fails on a
  clean origin/main checkout in this environment (not related).
- **Review:** sf-code-review found the narrow-step and signal-weight gaps and the missing skip
  wiring test; all three fixed. Mutation check: removing `skipped=context.skipped` fails the new
  skip test.
- **Deviations:** none from the decisions above.
- **Merged:** PR #2370, squash commit `1649fb951` on 2026-12-10. Linear OME-2182 set to Done
  with the close comment on 2026-12-14.
