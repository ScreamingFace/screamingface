---
ticket: OME-1970
stack: screamingface-engine
status: blocked
started: 2026-11-30
finished:
---

# engine-reupload-blob-unknown — the Engine uploads a Case file again when the gateway no longer holds it (OME-1970 PR 8 of 9)

## Intent

With `blob_refs` on (PR 7), a call names its Case file by a **blob reference** and the gateway
swaps the stored file in. The gateway keeps files in one pod's memory with one shared
least-recently-used order, so a file can be dropped for room or lost on a restart; the call then
gets 503 `blob_unknown`. Today the Candidate retry asks again twice with the same reference, which
the gateway answers the same way, so the Case fails. This unit makes the Engine forget that
upload, upload the file again (one upload shared by every call of the run that hit the same
loss), and repeat the call once with the identical request. A second `blob_unknown` fails the call
with the new Engine code `x.blob_unknown`, declared in the Engine's and the SDK's failure
vocabularies together (decision 5).

Scope addition (owner-approved review of PR 7): one failed upload fails every member of a Fusion
with no retry, because the upload runs once before the chat retry loop and makes one PUT. The
upload now follows the chat post's retry rule: a lost connection is asked again once, a busy
upload slot (503 `blob_upload_busy`, `Retry-After`) or a read timeout (408 `blob_upload_timeout`)
once more after the gateway's hint, and a Candidate's upload is asked again twice on 429/5xx with
the Candidate waits (`candidate_call_retry`). 411, 413 and 422 stay permanent.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/world/case_file_refs.py`: record which
  upload each call relied on (`stored_type(..., used=)`, `reference_parts(..., used=)`),
  `RunCaseFiles.forget(used)` (drops only the exact uploads this call used), the code
  `BLOB_UNKNOWN = "x.blob_unknown"` and its error.
- `world/gateway_transport.py`: in `_post_answered`, a 503 `blob_unknown` on a call that sent
  references forgets, re-uploads and repeats once before the Candidate retry; the second one
  raises `x.blob_unknown`. `_GatewayUploader.upload` gets the chat post's retry rule.
- `benchmarks/contract.py`, `packages/screamingface/src/screamingface/_report_primitives.py`:
  declare `x.blob_unknown`.

## Test plan

- New `tests/unit/test_connector_case_file_reupload.py` (connector against a fake gateway):
  blob_unknown once → one re-upload, two identical chat requests, one answer, usage reported once;
  5 concurrent members hit blob_unknown → one re-upload between them; a second blob_unknown fails
  with `x.blob_unknown`, retryable, after exactly 2 uploads and 2 chat calls, no Candidate retry; a
  capture run records one outcome for the call; the reviewer's repro (503 once on the upload, then
  201, 5 concurrent members → 2 upload tries, 5 answered calls); busy honours `Retry-After`;
  408 retried once; 411/413/422 not retried; a lost connection on the upload asked again once.
- New unit test in `tests/unit/test_case_file_refs.py`'s sibling for `forget`.
- New `tests/unit/test_blob_unknown_failure_code.py` (Engine) and
  `packages/screamingface/tests/unit/test_blob_unknown_vocabulary.py` (SDK): the code is declared;
  the existing conformance tests bind the two copies.

## Acceptance

- Each new test red on PR 7's head (`4026bb035`) and green after; each production change removed
  by hand turns its test red.
- Relevant Engine and SDK tests, ruff, ruff format and pyright clean on the touched files.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, plus `tests/unit/case_file_gateway_support.py` (a fake gateway
  whose file store a test can empty) and `tests/unit/test_case_file_upload_retry.py`; the
  `forget` unit test sits in `test_connector_case_file_reupload.py`. The `x.blob_unknown` error
  is built in `gateway_transport.py` (`_blob_unknown_again`), because `case_file_refs.py` may not
  import url4's engine (`test_only_engine_extensions_import_url4`).
- **Decisions:** the upload anew sits in `_post_answered` between the try and the Candidate
  retry (stage 1b), per post; only a call that sent references takes it. Worst case per file per
  post: 2 uploads (the shared one, then one anew) × 6 PUTs each (3 Candidate tries × 2 quick
  sends) = 12 PUTs; a judge's post: 2 × 2 = 4.
- **Commits:** (local, not pushed yet)
- **Gates:** 1,109 passed, 2 failed, 1 skipped in the 58 relevant Engine test files; 56 passed in
  the 8 SDK files; ruff, ruff format, pyright clean on the touched files. New tests: 10 of 13 red
  on PR 7's head (`4026bb035`) plus the two code tests (import error / assertion); 3 guard
  tests (refused uploads not retried) green there by construction. 10 hand mutations, each red.
- **Deviations:** BLOCKED on two pre-existing tests that pin the declared vocabulary exactly and
  must gain `x.blob_unknown` (`test_failure_classes.py::test_the_declared_vocabulary_is_exactly_the_agreed_set`
  and `test_e4b_catalog_pins.py::test_declared_failure_codes_gain_only_logprobs_unsupported_in_e4b`,
  69 → 70). Editing an existing test needs the owner's go-ahead, so nothing is pushed yet.
