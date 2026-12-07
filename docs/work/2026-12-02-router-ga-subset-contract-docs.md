---
ticket: OME-2109
stack: repo
status: in_progress
started: 2026-12-03
finished:
---

# Router subset execution and result contract

## Intent

Document how a subset Router checks quorum, prepares synthesis, and publishes a result. Describe the existing JSON re-encoding step and the distinction between reading a result and authorizing its publication.

## Planned changes

- Update the Router Recipe overview, contracts, and test plan.
- Document the inclusive 12,648,448-byte UTF-8 backstop for checked synthesizer inputs.
- Add the task record and this ledger.

## Test plan

- Check that the documentation patch applies and reverses cleanly and that relative links resolve.
- Run the repository checks on the documentation branch.

## Acceptance

- The specification preserves the existing Model synthesizer hold and the reader-first delivery sequence.
- Only the three specification files, task record, and ledger change. Runtime behavior is unaffected.

## Outcome

- The specification patch applies and reverses cleanly. The repository checks passed.
- The task and ledger record the scope of the documentation update.
