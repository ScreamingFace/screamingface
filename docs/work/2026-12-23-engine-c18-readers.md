---
ticket: unfiled   # slug-named ledger; set to OME-N when the issue is filed at PR-open
stack: screamingface-engine
status: in_progress
started: 2026-12-23
finished:
---

# engine-c18-readers -- Engine Gate readers for a placed Router (C18)

## Intent

A Router placed as a Gate branch or before later Pipeline stages ends as its completed C5 record
says, never as its JOIN text. Today the Gate runtime (`world/branch.py`) reads only a nested Gate's
decision and a combine's result and calls every other terminal answered, so a Router branch that
abstained is recorded as answered, and an answered Pipeline gate refuses a Router decision call.
This unit makes the Gate's DECIDE and JOIN read a Router binding (`router_[1-9][0-9]*`) from the one
completed JOIN record of the same live capture, as `contracts-placement.md` C18 (Gate branch,
Pipeline stage before the last, Placement wire and decision identity, Pipeline) pins. Dormant: no
capability is advertised, no configuration, SDK, compiler or schema change.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/world/branch.py`: a Router binding reads its
  verified completed JOIN record (absent, ambiguous, foreign or malformed is
  `benchmark_contract_error`, with no fallback to an older call or to answered); `_call_result`
  reads `call.router` (abstained gives `abstain` with the C13 reason, answered gives answered); a
  Router panel gate (`{"binding": "router_N"}`, answered comparison, `recipe` then, `abstain`
  otherwise, no otherwise terminal or call) decides from the record and copies the Router's reason
  when it did not answer; any other Router panel shape is refused.
- New tests under `apps/screamingface-engine/tests/unit/`.
- Placement of the shared verified lookup: reuse the member read's existing check, exported by
  name from `world/router_member.py` (a rename only, no behavior change), never a local copy.

## Test plan

- RED first, through the real `_decide` / `_join` endpoints and recorded calls:
  - Gate branch with a Router terminal: abstained (`no_selection`, abstained synthesis) copies the
    reason; answered stays answered with the exact text, `""` included.
  - A missing, repeated, foreign-route, extra-param, accounted or mismatched Router record is a
    contract error, never the answered fallback.
  - Pipeline gate: an answered Router opens `then` and links `op_router_N` with branch null; an
    abstained Router opens nothing (`observed=false`, `passed=false`, `wanted=null`,
    `branch=null`) and JOIN copies the Router's reason, not `gate_not_met`.
  - A Router panel with any other comparison or branch shape is refused.
  - Non-Router bindings keep every existing behavior (prior tests unchanged).
- Discriminating mutants: revert to the base reader, drop the reason copy, accept an older call.

## Acceptance

- The new tests fail on the base and pass after the change; all prior tests pass unchanged.
- `run_gates.py screamingface-engine` green (ruff, format, pyright, layering, full pytest with
  coverage).

## Outcome (fill at the end -- required before COMMIT)

- **Actual files:** `world/branch.py` (Router panel shape check on the Gate spec, Router reads in
  `_call_result` and `_panel_reading`, `router_N` bindings through the verified lookup in
  `_recorded`, the Router link check in JOIN, no output beside an unanswered Router record),
  `world/router_member.py` (`_completed` renamed `completed` and exported, no
  behavior change), the new `tests/unit/test_router_gate_readers.py`, and this ledger. No
  configuration, SDK, compiler, schema or migration change; prior tests unchanged.
- **Commits:** none yet; the change is uncommitted over base
  `42bbba2748a4c7c9cbf82b48a88ed65d27b6172b`.
- **Gates:** `.claude/scripts/run_gates.py` for `screamingface-engine` and `repo` (append-only check
  against the base, ruff, format, pyright, layering, full pytest with coverage), with
  `UV_PYTHON=3.12.9`.
- **Deviations:** `world/router_member.py` joined the planned file list so the lookup is shared, not
  copied. A Gate read that fails the shared lookup keeps that lookup's existing message wording
  ("router member ..."). The Gate copies the reason R from the record (the outcome of a selection
  of none, else the abstained synthesis's reason) instead of naming a Router word, because
  `branch.py` is checked to write none. Added beyond the plan: refusal of record copies that
  skipped validation, of a read outside every capture scope, a check that an answered gate still
  refuses a decision call with neither a combine result nor a Router record, and a contrast with
  the member read, which still re-raises a failed record's code.
  Added after review: DECIDE and JOIN share one Gate intent, so JOIN checks that a Router panel on
  either side (the spec's binding or the decision's panel link) names the same `router_N`, linked
  with no branch, before it reads or publishes anything; a mismatch is `benchmark_contract_error`
  and records no completed Gate decision. A Gate also refuses output beside an unanswered Router
  record, as the member read does. Panels with no Router on either side keep their behavior.
