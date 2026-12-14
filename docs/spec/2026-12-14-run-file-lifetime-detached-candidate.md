---
status: approved
ticket: OME-2130
approved: 2026-12-14, by the owner ("let`s do what you recommend then. but keep everything as a single issue though")
parent: OME-1837
related: OME-2085, OME-2129, OME-2141, OME-1970
corrects: docs/spec/2026-11-30-detached-candidate-deadline.md (A7, C13)
---

# Spec: the run-file lifetime stays 16 h 20 min, and it is not a limit on a long Candidate (OME-2130)

## 1. Problem

Since `OME-2085`, a Candidate of a detached Run runs until the Run's deadline, up to 7 days. The
gateway keeps the files of one run for 58 800 s (16 h 20 min) after the run's first upload
(`AIGW_BLOB_SCOPE_TTL_SECONDS`). Three texts say that this is a limit on such a Candidate:

- The `OME-2085` spec, clause C13: "a Candidate that uploads files can use them for 16 h 20 min".
- The Client SDK README and CHANGELOG: "a longer Candidate with such files can fail after that
  time".
- The `OME-2130` issue: "A Candidate that runs longer cannot read or write run files after that
  time".

These texts are wrong. `OME-2130` asked the owner to choose between three options on that wrong
statement.

## 2. Facts (read in the code on `origin/main` at `a97e5a42e`)

| # | Fact | Where |
|---|---|---|
| F1 | The gateway keeps run files in memory only. A scope is the caller's account id plus the SHA-256 of the run token. The first upload creates it with an expiry of now + the lifetime. The caller cannot send a lifetime. | `apps/aigateway/src/aigateway/core/media_store.py` (`put`), `routes/blobs.py` |
| F2 | A read of an expired scope drops the scope and reads as nothing. The call gets 503 `blob_unknown` before any upstream spend. | `media_store.py` (`get`), `core/blob_refs.py` |
| F3 | On the first 503 `blob_unknown` of a call, the Engine forgets its uploads for that call, uploads each file again from the inline request it still holds, and repeats the call one time. A second `blob_unknown` on the same call fails it as `x.blob_unknown`. | `apps/screamingface-engine/src/screamingface_engine/world/gateway_transport.py` (`repeat_after`), `world/case_file_refs.py` |
| F4 | The upload after an expiry finds no scope record, so it starts a new lifetime of 58 800 s. | `media_store.py` (`put`, `_drop_scope`) |
| F5 | The Engine's capability token (`capability_lifetime_s`) is not sent on a file call or a model call. It is for the topic routes only (re-attach, stop). | `rest/routes.py` (`mint_token`), `gateway_transport.py` (sends `X-AIGW-Run-Token`) |
| F6 | The run token gives access to files only. No spend limit, budget or key is bound to it. | `media_store.py`, `core/blob_refs.py`, `routes/blobs.py` |
| F7 | A gateway restart, a file dropped for room, and a second gateway pod drop files at any time. The Engine handles each one with the same upload-again path (F3). | `world/case_file_refs.py` (module text, PR 8) |

Result: a Candidate that runs 7 days meets 10 expiries (604 800 / 58 800). Each expiry costs one
refused call and one new upload of each file that the call names (15 MB at most for one file). No
call fails because of the lifetime. A call fails with `x.blob_unknown` only when the gateway loses
the file a second time between the new upload and the repeat. An expiry cannot cause that second
loss, because the new upload has a whole new lifetime.

Check on 2026-12-14: `MediaStore` with a hand-wound clock and a lifetime of 58 800 s gave a hit at
58 799 s, nothing at 58 800 s, a hit after the new upload, and a hit 58 799 s after that upload.
No Candidate longer than 16 h ran on a cluster for this spec.

## 3. Decision

| # | Decision | Why |
|---|---|---|
| D1 | **The lifetime stays 58 800 s.** No change to `AIGW_BLOB_SCOPE_TTL_SECONDS`, to the Engine, or to the upload contract. | The lifetime does not fail a long Candidate (F2 to F4). |
| D2 | **Not built: a lifetime that follows the Run's deadline** (one global number of 8 days, or a lifetime that the Engine sends for each run). | It saves 10 uploads for each file of a 7-day Candidate. It does not protect a file from a gateway restart (F7), which is the more frequent loss. A global 8 days also keeps the files of a short run in gateway memory for up to 8 days. |
| D3 | **Not built: renewal of the scope while the run is live.** | F3 and F4 are already a renewal, started by the run when it needs the file. |
| D4 | **The wrong texts are corrected** (section 4). | A reader of the SDK text would think that a long Candidate with files is not safe. |
| D5 | **One gateway test pins F4**: an expired scope starts a new lifetime when its run uploads again, with and without a read between the expiry and the upload. | No test asserts F4 today. A later change to the store could remove it and break every Candidate longer than 16 h 20 min. |
| D6 | **One issue, `OME-2130`, for the gateway and the Client SDK text.** | Owner's decision, 2026-12-14. It replaces rule 8 of CLAUDE.md (one issue for each component) for this unit. |

Spend is not a part of this decision (F6). The owner accepted the spend of a 7-day Candidate on
2026-11-30 (`OME-2085` spec, Q1).

## 4. Changes

- `apps/aigateway/src/aigateway/config.py`: the comment of `blob_scope_ttl_seconds`. The sum is
  16 h + 20 min, not 16 h + 1 h. The Engine does not end every run after 16 h. The comment states
  F2 to F4 and D1.
- `apps/aigateway/tests/unit/core/test_media_store.py`: two new tests (D5), added at the end.
- `apps/aigateway/tests/unit/test_blob_store_settings.py:41`: the comment "16 h run deadline +
  1 h" becomes "16 h run deadline + 20 min". This is a change in an old test; the owner approved
  it on 2026-12-14 (`.claude/test-change-approvals/OME-2130.json`). No assertion changes.
- `packages/screamingface/README.md` and `CHANGELOG.md`: the "Known limit" text.
- `docs/spec/2026-11-30-detached-candidate-deadline.md`: a correction note on A7 and C13.
- `docs/spec/2026-11-11-attachment-blob-refs.md`: the sum, and the rule F4 for an expired scope.
- `docs/tasks/2026-12-05-OME-2130-run-file-lifetime-detached-candidate.md` and the Linear issue.

## 5. Out of scope

- A test of one Candidate longer than 16 h 20 min on a cluster.
- Release of a run's files when the run ends. Today they stay until the expiry or until the store
  needs the room.
