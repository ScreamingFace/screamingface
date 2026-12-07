---
ticket: OME-2106
stack: repo
status: in_progress
started: 2026-12-02
finished:
---

# Unit 6a root Router Recipe metadata

## Intent

Define the closed root Router node, ADMIT binding and definition validation, canonical rebuild,
and replay topology before the Client compiler writes this metadata. Keep the existing binding
patterns and Model and Gate behavior. Use `router` as the unnamed Router's name.

## Planned changes

- Update the Router Recipe extension plan, overview, contract, placement contract, and test plan.
- Add the task mirror and this work ledger.

## Test plan

- Verify the documentation patch applies cleanly, its links resolve, and the repository checks pass.

## Acceptance

- Pin the first compiler slice to root `select: "one"`, with or without a default. The Model
  synthesizer `select: "all"` case and its dedicated checks wait on approved C4 panel goldens.
- Preserve preflight for classifier-only routes and keep the reader-first sequence.

## Outcome

- The five planned contract documents changed. Their comparison-base blobs were identical to the
  integration-base blobs, and the reviewed patch applied cleanly.
- The documentation patch passed `git diff --check`; all 13 relative links and anchors resolved.
- The repository checks passed with `uv run .claude/scripts/run_gates.py repo --base 9406c6cb`,
  including the task mirror and ledger status check.
- Runtime tests were not run for this documentation change.
