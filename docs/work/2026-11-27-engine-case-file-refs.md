---
ticket: OME-1970
stack: screamingface-engine
status: done
started: 2026-11-27
finished: 2026-11-27
---

# engine-case-file-refs — the Engine uploads each Case file once per run and sends blob references (OME-1970 PR 7 of 9)

## Intent

A **Case** file (a picture or PDF) rides every model call inline as base64 today, so a 5-member
Fusion on a 13.76 MB PDF sends 6 requests of 18.35 MB each. The gateway now takes a file once per
run (`PUT /v1/blobs/sha256/{digest}`, PR 4) and accepts a **blob reference**,
`blob:sha256/<64 hex>`, where the file would be (PR 5). This unit makes the Engine use them, behind
a flag that defaults off: each Case file is uploaded once per run under a random per-run token,
and every call carries the reference plus that token. If the gateway has no upload route, the
whole run sends inline. On the inline path, run admission refuses a Case too big for the
gateway's 12 MiB body cap before any spend (decision 8).

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/world/case_file_refs.py` (new): the per-run
  state (token, uploads, inline fallback) bound per run, and `reference_parts`.
- `world/gateway_transport.py`: the uploader, and the swap plus the token header on the chat post.
- `world/config.py`, `world/factory.py`, `world/connector.py`, `job_env.py`: the `blob_refs` flag
  (`[aigateway] blob_refs`, env `AIGATEWAY_BLOB_REFS`), threaded to the post.
- `runner/executor.py`: bind the per-run state beside the capture tally.
- `benchmarks/picture_admission.py`, `benchmarks/case_selection.py`: the inline-path admission.
- `deploy/helm/values.yaml`, `values.schema.json`, `templates/configmap-runner-env.yaml`: the
  chart value `config.aigatewayBlobRefs`, default false.

## Test plan

- `tests/unit/test_case_file_refs.py`: a part becomes a reference with the right digest, type and
  size; one upload per file across concurrent calls; a failed upload is retried by the next call;
  no upload route → inline for the run; a declared type the gateway reads differently stays
  inline; two runs get different tokens; the token never appears in a repr; the inline cap
  mirrors the gateway's body cap default.
- `tests/unit/test_connector_case_file_refs.py` (fake gateway): flag off = byte-identical
  request, no upload, no token; flag on = one upload across a Fusion's 5 members and its
  synthesizer, the token on the upload and every call; no upload route → whole run inline;
  inline path refuses an oversize Case at admission before any call.

## Acceptance

- Flag off: today's requests byte for byte (no upload, no token header).
- Flag on: each file uploaded once per run; every call carries references and the run's token.
- No upload route: the whole run inline. Inline path: an oversize Case refused before any call.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned. Production: `world/case_file_refs.py` (new, 271 lines, most of it
  docstring), `world/gateway_transport.py` (+75), `world/connector.py`, `world/config.py`,
  `world/factory.py`, `job_env.py`, `runner/executor.py`, `benchmarks/picture_admission.py` (+59),
  `benchmarks/case_selection.py`, and the chart (`values.yaml`, `values.schema.json`,
  `templates/configmap-runner-env.yaml`). Tests: `test_case_file_refs.py` (9),
  `test_connector_case_file_refs.py` (10). No prior test changed, so no test-change approval.
- **Commits:** `9a656fb4c` — feat(screamingface-engine): upload each Case file once per run and
  send blob references behind a flag; `1ae9f7665` — feat(screamingface-engine): refuse a Case too
  big for the inline path when its Cases are served.
- **Gates:** relevant tests only (owner rule): the 2 new files plus 28 neighbours that import the
  changed code (connector, transport, retry, frozen copy, picture/PDF admission, Cases routes,
  config, chart contract, job_env contract, layering, executor scope/golden parity): 579 passed.
  ruff check + format clean; pyright 0 errors with and without the `inspect` extra;
  `check_layering.py` OK; `helm template` renders `AIGATEWAY_BLOB_REFS: "false"` by default and
  `"true"` with the value set.
- **Deviations:**
  - The flag reaches the post through a context value set by the connector around its round trip
    (`case_file_refs.sent_by_reference`), not a parameter: a dozen test fakes stub the transport's
    private functions with fixed signatures, and a new parameter would break them.
  - The swap happens in `_post_answered`, once per round trip before its retries, so the frozen
    copy's request digest keeps hashing the inline form (decision 2).
  - Digests are taken per round trip, not once per Case load: each call parses its Case anew
    from text, and a per-run memo keyed by the base64 would hold every Case's bytes for the run.
    Cost: one base64 decode and one SHA-256 per file per call, in a worker thread.
  - `reference_parts` returns `list[dict[str, Any]]`, not `list[CandidateMessage]`: a reference
    part has the `x_` fields no Case shape has, and the call's messages include tool turns.
  - Decision 8 is checked on the raw-rows Cases route only. An Imported Board's route reads no
    row sizes, and every board Case is under the importer's 8,000,000-byte seal cap, which
    `test_picture_case_limits_fit_the_gateway.py` pins under the inline cap. Flag on with no
    upload route falls back inline without the admission check; the gateway's own 413 (before
    any spend) is the backstop there.
  - A part whose declared type differs from what the gateway reads, or whose `data:` URI has
    parameters, stays inline so the swapped-back request equals today's bytes.

## Review fixes (2026-11-30)

From the owner-approved review of head `4026bb035`. Red runs: every new test errors on PR 5's
head `cd7458d33` (no `case_file_refs` module); the behaviour fixes also fail on `4026bb035`.

- **1. The request digest hashes the inline form.** New capture-run test
  (`test_a_capture_run_records_the_digest_of_the_inline_request_it_did_not_send`): the recorded
  `CaptureOutcome` digest equals `request_digest` of the inline twin while the posted body carries
  `blob:sha256/…`. Green on `4026bb035`; red under the reviewer's mutation (the swap moved to the
  top of `_recorded_completion`).
- **2. Merged the reviewed gateway PRs.** `upstream/OME-1970-pr5-gateway-reference-parts` at
  `cd7458d33` (contains PR 4 at `219fae491`); one conflict in `world/connector.py`, kept both the
  `sent_by_reference` wrap and PR 5's `observer=`. `upstream/main` has moved past PR 5's last
  merge of it; not merged here (stacked base). `.claude/test-change-approvals/OME-1970.json` kept
  all three entries, blobs re-checked with `git hash-object`, and now names this branch;
  the append-only check passes for the Engine and aigateway stacks.
- **3. The upload states its Content-Length.** httpx already sets it for a `bytes` body, so no
  code change; `test_the_upload_states_its_size_in_content_length` pins it (red under a streamed
  body). `world/gateway_codes.py` has `blob_upload_busy` and `blob_upload_timeout` after the merge;
  the parity test passes.
- **4. A run's uploads end with it.** `run_case_files` cancels uploads still in flight as the run
  leaves it (`RunCaseFiles.cancel_uploads`).
  `test_ending_the_run_cancels_an_upload_still_in_flight` fails on `4026bb035`.
- **5. A 415 file rides inline.** `_GatewayUploader.upload` maps 415 to `case_file_refs.NOT_STORED`
  (an empty type, never equal to a part's), so that part stays inline as in F4 and the answer is
  kept for the run. No prior test pinned the 415 failure. Connector test fails on `4026bb035`.
- **6. Flag-off baseline from main.** `tests/unit/fixtures/case_file_refs/flag_off_request_from_main.json`
  was recorded by running `upstream/main`'s connector (`c1bc9e3afa`) in a throwaway worktree;
  `test_flag_off_sends_the_request_upstream_main_sends` compares body, path and headers (less
  `user-agent`, which names the httpx version).
- **7. Raised gateway cap.** No code change; a Known limitations bullet in the PR body names PR 9.
- **8. Memory.** (a) `_measured` hashes the base64 64 KiB at a time and the upload alone decodes
  the whole file (`_decoded_upload`), so calls awaiting it hold no decoded copy; size comes from
  the chunks. `test_calls_waiting_on_an_upload_hold_no_decoded_copy_of_the_file` (tracemalloc)
  fails on `4026bb035`. (b) tracemalloc, fake gateway, $0, 5-member Fusion + synthesizer on one
  13.76 MB PDF: members' peak 202.0 MB flag off, 183.6 MB flag on before (a), 128.9 MB after;
  synthesizer 165.2 / 87.3 / 87.3 MB.
- **9. Mutants.** 46 hand mutants of the PR's production changes (applied and restored in place,
  never stashed), run against the PR's tests plus 14 neighbours. First pass: 10 survived; 4 were
  killed with new tests (mid-padding on an uploaded digest, a streaming body, an upload answer
  naming no type, an id-list selection). 6 survive: the inline-run shortcut in `reference_run`
  (same output, cached answer), both worker-thread offloads (no observable output), the text-only
  shortcut (same output), the upload transport error's `permanent=False` (PR 8 owns upload
  retries), and `AIGATEWAY_BLOB_REFS` in `job_env.DEPLOY_TIME`.
- **Tests:** `test_case_file_refs.py` 14, `test_connector_case_file_refs.py` 10,
  `test_connector_case_file_refs_review.py` 7, `test_gateway_codes_parity.py` 2; 372 passed with
  the 14 transport / frozen-copy / capture / job_env neighbours. ruff check + format and pyright
  (no extras) clean on the touched files.
- **One fake gateway (owner-approved 2026-11-30).** The two Case-file connector test files each
  had their own copy of the fake gateway, and the review file's copy had dropped the SHA-256
  check and the 404 branch. Both now use `FakeGateway` in `tests/unit/case_file_gateway_support.py`
  (both copies' abilities; a mislabelled upload is answered 422 `blob_digest_mismatch` like the
  real route), with the constants and helpers once. No assertion changed and no test failed
  against the stricter fake. Removing the fake's SHA-256 check killed no test, so
  `test_an_upload_whose_bytes_do_not_hash_to_its_digest_is_refused_for_good` pins it. With a
  production mutant that uploads one byte short, 8 tests go red with the check and 6 without.
  34 passed in the 3 Case-file files plus `test_gateway_codes_parity.py`; ruff and pyright clean.
- **Review fixes (2026-12-01).** From the second review of head `bc67ebebc` (four findings).
  Merged `upstream/main` at `88413c54e` first (clean; main now holds PR 4 and PR 5). Every new
  test is in `tests/unit/test_case_file_refs_second_review.py` (17 tests); 8 were red on
  `bc67ebebc` and are green after, 9 pass on both by design (named below). Five hand mutants,
  applied and restored in place, each red.
  - **1. An Imported Board's Cases route applies the inline cap.** `_admitted_by_modalities`
    now calls `refuse_oversize_inline_cases` on the served rows (only the selected ones, so
    O(selected)), parsed by a generator that a reference world never reads. Supersedes the
    "raw-rows Cases route only" deviation above. Pins:
    `test_an_imported_board_refuses_an_oversize_case_a_count_selects` and
    `test_an_imported_board_measures_only_the_cases_an_id_list_selects` (prefix and id list,
    flag off refused, flag on served); red on `bc67ebebc` (DID NOT RAISE), green after; red with
    the call removed.
  - **2. A run ends only after its uploads and their decodes stop.** New
    `RunCaseFiles.aclose`: refuses any new upload, cancels the ones in flight, then gathers them
    and their decode tasks; `_decoded_upload` runs the decode as its own task, shielded, so a
    cancelled upload no longer orphans its worker thread. `runner/executor.py` `_drive` awaits it
    in a `finally` inside the run's `with` (normal, error, cancel and terminal exits all pass it).
    What `bc67ebebc` actually did: in all four exits the cancelled upload task had finished
    before `execute` returned and no PUT was sent (the cancel lands on the decode's await), but
    the decode thread was still running, holding a whole decoded file after the run. Pins:
    `test_a_run_ends_only_after_its_uploads_and_their_decodes_have_stopped[normal|error|cancel|terminal]`
    (executor-level, the real `_drive`, a decode held in its thread) and
    `test_closing_the_run_files_joins_the_decode_and_starts_no_later_upload`; red on `bc67ebebc`
    (decode still running; no `aclose`), green after; red with the `aclose` call removed (4),
    with the decodes left out of the gather (5), and with the closed guard removed (1).
  - **3. A 408 upload timeout is retryable.** `_raise_for_upload_status` ported from PR 8
    (`9cf9c48ba`, same name and body; PR 8's re-send stays in PR 8). Pin:
    `test_an_upload_timeout_is_retryable_and_the_size_and_digest_refusals_stay_permanent[408-…]`
    red on `bc67ebebc` (`True is False`), green after, red with the 408 branch removed; the
    411/413/422 cases are guards that pass on both. The test pins one PUT only for the permanent
    refusals: PR 8 sends a 408 again once, so its count is PR 8's to pin (a follow-up commit,
    found when PR 8 merged this branch).
  - **4. Malformed base64: no change, evidence for a pushback.** The connector reads every
    Case's envelope (`candidate_input._data_uri_mime`, via `_native_messages`) before it builds
    a request, flag on or off, so invalid characters, early padding and wrapped base64 all fail
    as `invalid_candidate_input`, permanent, with no upload and no chat call; `_measured`'s
    `binascii.Error` is reachable only by a direct `reference_parts` caller (PR 7's unit tests).
    Pin: `test_a_case_with_malformed_base64_fails_typed_the_same_with_the_flag_on_or_off`
    (3 malformations × both flags), green on `bc67ebebc` and after.
  - **Housekeeping.** `.claude/test-change-approvals/OME-1970.json` restored to main's version
    (PR 7 edits no test that exists on main); the append-only check alone, run as the pre-push
    hook runs it, passes for the Engine and aigateway stacks against `88413c54e`.
  - **Gates:** 2,269 passed, 3 skipped in the 125 Engine test files that import a touched
    module (`case_selection`, `case_file_refs`, `gateway_transport`, `runner.executor`,
    `picture_admission`, the shared fake gateway), extra-less venv; ruff, ruff format and pyright
    clean on the 5 touched files.
