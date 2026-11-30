---
ticket: OME-2069
stack: screamingface
status: in_progress
started: 2026-11-29
finished:
---

# sdk-httptools-problem-codes — pin embedded HTTP parsing and preserve Engine codes

## Intent

Implement the SDK HTTP-parser and problem-code behavior. Both embedded runtime servers must use the
qualified httptools parser, and every shared Engine-problem caller must prefer a closed string `code`
over the generic problem `type`. This leaf adds no root sender, size limit, hosted claim or deployment.

## Planned changes

- `packages/screamingface/src/screamingface/_runtime/server.py`: pass `http="httptools"` to both
  embedded Uvicorn configurations without changing the runtime-only import allowlist.
- `packages/screamingface/src/screamingface/_engine/transport.py`: decode a string `code` before a
  non-generic string problem `type`.
- `packages/screamingface/tests/test_problem_code_decoding.py` (new): pin ordinary and remote-cache
  error-code precedence for Engine 414, generic problems, malformed bodies, parser refusals and auth.
- This ledger.

## Test plan

- RED first: recording Uvicorn stubs lack `http="httptools"`; Engine 414 currently reports the
  generic problem type rather than `uri_too_long`.
- Cover `_problem_parts`, `_require_success` and remote-cache `_raise_for` with the problem-code
  precedence matrix, including malformed JSON/body kinds, `code` type checks, parser refusals and
  class-default codes.
- Prove no dependency, lock, runtime allowlist, root sender or network behavior changes.
- Run focused tests, full SDK gates on Python 3.12 and 3.13, clean base-wheel import and repo gates.

## Acceptance

- Both embedded configs carry `http="httptools"` and the allowlist stays byte-identical.
- Every problem-code precedence row returns the specified code and permanence at both the parser and
  raised-error levels.
- Only the planned paths change; no prior test is edited.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** the two planned product files, new
  `packages/screamingface/tests/test_problem_code_decoding.py`, and this ledger. No prior test,
  dependency, lock or runtime allowlist changed.
- **Commits:** none; uncommitted candidate.
- **Gates:** RED first produced 6 expected failures and 8 controls passed; the final matrix is 14/14.
  Full `run_gates.py screamingface` is green on Python 3.13.11 and Python 3.12.9; full repo gates are
  green. The rebuilt wheel imports with its base dependencies and without Pydantic, Tortoise,
  LiteLLM or LiteLLM Enterprise.
- **Deviations:** the Uvicorn recording assertion lives in the new test file, so no prior test is
  changed. The first 3.12
  gate run timed out after its nested analytics probe had passed under concurrent load; its focused
  rerun passed 2/2. A package-local scratch venv then entered the sdist once; moving the venv outside
  the package made the repeated full gate green without a source or ignore-file change.
