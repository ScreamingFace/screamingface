---
ticket: OME-1970
stack: screamingface-engine
status: done
started: 2026-11-30
finished: 2026-11-30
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
- **Commits:** `ca02e4a1c` feat (the change); `7fe444e68` merge of PR 7 at `f9ac0e1f9` (its 415 →
  not stored branch and `stored_type`'s decode callable kept; a 415 is never asked again); the
  approved pin edits, the approval manifest and a 415 guard test in the commit after.
- **Gates:** 1,216 passed, 1 skipped in the 62 relevant Engine test files; 56 passed in the 7 SDK
  files (with `notebook`); ruff, ruff format, pyright clean on the touched files; the append-only
  check passes for the Engine, aigateway and SDK stacks. New tests: every one red on PR 7's head
  (`4026bb035`) except 3 guards on the new retry that pass there by construction (the refused
  uploads 411/413/422), plus a guard that a 415 stays inline, which pins PR 7's later behaviour
  (`f9ac0e1f9`) and was not run on `4026bb035`. 10 hand mutations, each red.
- **Deviations:** two pre-existing tests that pin the declared vocabulary exactly gain
  `x.blob_unknown` (`test_failure_classes.py`, and `test_e4b_catalog_pins.py` 69 → 70), approved by
  the owner on 2026-11-30 and pinned in `.claude/test-change-approvals/OME-1970.json`, which now
  names this branch. `_case_files_by_reference` keeps `used` optional so PR 7's streaming test
  calls it unchanged. Owner-verify: no run has used the flag against a real gateway yet.
- **One fake gateway (owner-approved 2026-11-30).** Merged PR 7 at `cd645fe91`, which moved its
  two fake gateways into one `FakeGateway` in `tests/unit/case_file_gateway_support.py`.
  `LosingGateway` is now a thin subclass of it, added after it: the store that loses files
  (503 `blob_unknown`), the scripted upload answers, the chat-call gate and the capture header,
  with the constants and helpers defined once. WHY a subclass: once PR 7 lands on main, the
  append-only gate guards every function body in that module, and a class added after it is a
  pure addition. The 2 test files changed only their calls (`call_model`,
  `endpoint(client, blob_refs=True)`); no assertion changed and none failed. 61 passed in the
  9 Case-file and vocabulary files; 5 hand mutations of this PR's production changes, each red;
  ruff, ruff format and pyright clean on the touched files.
- **Review fixes (2026-11-30).** Merged PR 7 at `bc67ebebc` first (the approval manifest keeps
  every PR 7 entry, names this branch and keeps this PR's two pins, blobs re-checked). Each new
  test was red on `a485a0539` (the merge, before the fixes) and green after; the three pure pins
  were red under their hand mutation.
  - **A twice-timed-out upload now fails retryable.** A 408 `blob_upload_timeout` still standing
    after its one re-send raises non-permanent with the gateway's code
    (`_raise_for_upload_status`), as spec 5.8 says; before, `_raise_for_status` made it permanent.
    Pin: `test_an_upload_read_timeout_is_sent_again_only_once` (new in this PR) now asserts the
    code and `permanent is False`; red (`True is False`) before, green after.
  - **The three upload retry limits are pinned.** A Candidate upload answered 503 every time ends
    after 3 PUTs with waits [10, 30]; a judge's upload answered 503 makes 1 PUT; a deadline too
    short for the wait starts no second try. Red under, in turn: the deadline check removed, the
    judge given the Candidate's retries, the Candidate re-asked once.
  - **One lost file of two: forget-all kept, the failure says "one of".** Both files go up again
    (A, B, A, B), and `x.blob_unknown` now reads "no longer holds one of Case files sha256/…,
    sha256/…". Pin: `test_a_lost_file_of_two_uploads_both_again_and_the_failure_says_one_of_them`
    (`LosingGateway` gains `lost`, the files a loss drops). Red on the old message, green after.
  - **The repeat after an upload anew checks the deadline.** Stage 1b applies stage 3's "does one
    full try still fit" check before repeating; a repeat that does not fit returns the gateway's
    `blob_unknown` (retryable). Pin: `test_a_repeat_that_would_outlast_the_deadline_is_not_started`
    (30 s left, a try needs 125 s → 1 chat call); red (the repeat answered 42), green after, and
    red again with the check removed.
  - **The warning and the message say only what is always true.** The upload-anew warning names
    the digest prefixes (never the run token), and the message no longer claims "it was uploaded
    again" (a sibling call may have made the fresh upload): "the call was rebuilt from fresh
    uploads and repeated once". Pinned in the two-file test.
  - **Gates:** 105 passed in the 12 relevant Engine test files; ruff, ruff format, pyright clean on
    the 4 touched files. The SDK test was not rerun: the code and its shape are unchanged, only the
    message text. Worst-case PUT count unchanged (12 per file per Candidate post).
- **Merged PR 7's second-review fixes (2026-12-01)** at `bd4da6e57` (`f829fbf2c`; PR 7 now holds
  `upstream/main` at `88413c54e`): `gateway_transport.py` resolved to this PR's version, which
  already holds PR 7's ported `_raise_for_upload_status`; the approval manifest keeps this
  branch's name and its two pins, blobs re-checked, append-only check passes. 2,325 passed,
  3 skipped in the 133 Engine test files that import the Case-file, transport, executor or
  vocabulary code; ruff, ruff format and pyright clean on the touched files.
