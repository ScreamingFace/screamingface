---
ticket: OME-2065
stack: screamingface
status: in_progress
started: 2026-11-29
finished:
---

# sdk-result-parser-import-isolation - defer the streaming parser import

## Intent

Keep SDK event and display modules importable from consumers that do not install the stored-result
streaming parser. Candidate result streaming still requires and uses the SDK's pinned `ijson`
dependency when that path is called.

## Changes

- Move the `ijson` imports in `_results/result_contract.py` from module load to the two streaming
  functions that use it.
- Add a fresh-process regression that blocks `ijson` and imports `_engine.contract`.
- Do not change result validation, dependency declarations, locks or public APIs.

## Verification

- RED: the fresh-process import regression failed at the module-level `ijson` import.
- GREEN: the regression plus candidate-result v2 reader, index and read-back suites passed 46/46.
- The three Engine tests that failed in CI passed on Python 3.12 and 3.13.
- Full Engine gates passed on Python 3.12 and 3.13.
- Full SDK gates passed on Python 3.12 and 3.13.
- Full repository gates passed.

## Outcome

- Exact files: `_results/result_contract.py`, the new import-isolation test and this ledger.
- Streaming behavior is unchanged; only import timing changes.
- No dependency, lock, API, writer, capability or deployment change.
