---
ticket: OME-2102
stack: aigateway
status: done
started: 2026-12-02
finished: 2026-12-02
---

# gateway-call-memory-copies — stop the gateway holding request bodies it no longer needs

## Intent

A chat call that names its Case files by blob reference is charged 7.7 bytes of memory per
resolved byte (`DISPATCH_MEMORY_FACTOR`, `core/blob_limits.py`), so a 512 Mi pod runs one call at
the 30,000,000-byte cap at a time. A traced run on 2026-12-02 (the PR 6 image, arm64 Docker,
stub provider, one cap call of 29,333,782 resolved bytes) showed what that memory is:

- While a call runs it holds three allocations of 1.0 x its resolved size each: the `data:` URI
  strings built per call (`core/blob_refs.py`), LiteLLM's JSON string of the body, and httpx's
  encoded bytes of that JSON. Measured 2.97-3.02 per byte, flat for the whole call.
- After a call ends, its httpx request, body included, stays alive. The usage-accounting
  collector keeps it in `_PendingSend.request_ref` (`plugins/taxonomy/collector.py`), and the
  collector outlives the call: the pooled provider connection, LiteLLM's logging worker and the
  inbound keep-alive connection each captured its context. Two finished 29 MB bodies were alive
  beside the running call; one stayed at rest. A forced `gc.collect()` freed none. Four queued
  cap calls peaked at 5.7-6.75 per byte (the ledger of PR 6 measured 7.63 at 512 Mi).

The same reference holds every inline request body too, on every provider call.

This unit removes both: the collector lets go of a request once its send is resolved, and the
store holds each file as its ready-made `data:` URI so a call shares that one string and builds
none. `DISPATCH_MEMORY_FACTOR` and the 262,000,000 total stay as they are (owner decision,
2026-12-02): lowering them is a follow-up with its own 512 Mi runs on arm64 and amd64.

## Planned changes

- `apps/aigateway/src/aigateway/plugins/taxonomy/collector.py`: drop `request_ref` when a send
  resolves (a response arrived, or it was finalized as failed).
- `apps/aigateway/src/aigateway/core/media_store.py`: `StoredMedia` holds `data_uri` in place of
  `base64_text`; the charge stays the base64 length plus the entry overhead.
- `apps/aigateway/src/aigateway/core/blob_upload.py`: `base64_text` takes an optional prefix, so
  the upload builds the URI in the same two-copy encode.
- `apps/aigateway/src/aigateway/routes/blobs.py`: store the URI.
- `apps/aigateway/src/aigateway/core/blob_refs.py`: the swap hands the stored URI over; the size
  check and the lookup read it.
- `apps/aigateway/src/aigateway/core/request_cache/reference_digest.py`: `ReferencedFile` holds
  the URI; the cache key hashes the same bytes as before.
- `apps/aigateway/src/aigateway/core/blob_limits.py`, `core/dispatch_budget.py`: the comments
  that list a call's copies.
- Existing tests that build a `StoredMedia` or a `ReferencedFile` follow the field (owner
  approved, 2026-12-02; recorded in `.claude/test-change-approvals/`).

## Test plan

- Collector: after a response completes, and after a send is finalized as failed, nothing in the
  collector refers to the request (a weak reference to it dies). A send still waiting for its
  redirect hop keeps its request. A late callback for a resolved send changes no record.
- Store: the provider body's URI is the stored string itself (identity, so no copy). A
  `StoredMedia` whose URI does not start with its own type's prefix is refused. The charge of a
  file is unchanged to the byte.
- Upload: `base64_text` with a prefix equals the prefix plus one whole encode, and still peaks at
  two copies.
- Cache key: the reference request's key still equals the inline request's key (existing tests).

## Acceptance

- The new tests fail on `main` and pass on the branch.
- Four queued cap calls in the built image peak lower than before, measured the same way.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, except `core/dispatch_budget.py` (its docstring was already
  true and is untouched). Added: `tests/unit/usage_accounting/test_collector_releases_request.py`,
  and new tests appended to `tests/unit/test_request_body_release.py`,
  `tests/unit/core/test_blob_refs.py`, `test_media_store.py` and `test_blob_upload.py`.
- **Commits:** `7d1517e68` fix(aigateway): free a call's request when its send resolves and
  store each Case file as its data URI, plus the docs commit that closes this ledger.
- **Gates:** the 53 gateway test files that touch or import a changed module: 1,239 passed,
  16 xfailed. ruff check, ruff format and pyright clean on the touched files. The append-only
  check passes with `.claude/test-change-approvals/OME-2102.json`.
- **Red on main:** with `collector.py` as on `main`, 5 of the new tests fail (the three
  "no longer holds its request" tests and the two provider cases of
  `test_a_litellm_call_frees_its_request_body_while_its_collector_lives_on`); the other three
  collector tests pass there, because they pin behaviour this change keeps. The store and upload
  tests cannot run on `main` at all: they build `StoredMedia(data_uri=...)` and call
  `base64_text` with a prefix.
- **Hand mutants:** 11 of 11 killed (the collector keeping the request after a response, after
  a failure, or dropping an open send's request; the swap or the lookup rebuilding the URI; a
  file charged its URI length; a stored file accepting any text; the upload dropping the prefix;
  the route storing bare base64; the cache key skipping a character; the size check ignoring the
  prefix). No mutation tool is set up for this stack.
- **Measured** (the gateway's own image built from this branch against the image of PR 6's head,
  arm64 Docker on a Mac, 1 CPU, 512 MiB limit, a stub provider holding each answer 10 s, no
  egress, throwaway key; peak = `VmHWM` of the gateway process per wave; not prod, not amd64):

  | Load | Before (MiB) | After (MiB) |
  | --- | --- | --- |
  | 4 queued calls of 29,333,782 bytes, 4 waves | 444.9, 445.7, 430.1, 457.8 | 351.8, 352.7, 342.3, 342.3 |
  | 1 such call at a time, 3 waves | 386.5, 386.7, 386.7 (2 GiB limit) | 331.2, 331.3, 331.0 |

  At rest with the two files stored: 275.3 MiB in both images. Worst peak above that: 182.5 MiB
  (6.5 per resolved byte) before, 77.4 MiB (2.8) after; one call alone 2.0 after. Only one such
  call runs at a time, so the 0.8 per byte between the two (about 21 MiB) is memory that outlives
  a call or overlaps the next one: a finished call leaves far less behind, not nothing, and that
  rest is not traced yet. The trace that named the copies, and a mid-wave dump of what referred
  to each finished request, ran on the PR 6 image the same day. The kit and raw JSON stayed in
  the session scratchpad, so which provider route the stub answered as (OpenRouter's, which
  forwards the URI unchanged, or Anthropic's, which LiteLLM splits into a new string) was not
  recorded.
- **Owner-verify:** watch `sf-aigw` memory under a reference run once the Engine's `blob_refs`
  flag is on. The follow-up re-measure that may lower the factor must cover an Anthropic-routed
  call (LiteLLM 1.102.1 splits the URI into a new string there, a third copy of the files) and
  repeat the mid-wave dump of what refers to a finished request, to trace the 0.8 per byte above.
- **Review round (2026-12-03, one commit):** the two-copies claim now names OpenRouter, and the
  Anthropic route's extra copy is written beside it (`core/blob_limits.py`, `StoredMedia`, the
  PR body); "leaves none behind" became the measured "2.0 alone, 2.8 queued"; `base64_text` is
  renamed `prefixed_base64_text`, since the one production caller passes the URI prefix
  (`test_blob_upload.py` follows the rename, recorded in the approval file); a test comment no
  longer names a recycled-id case it does not build. 142 passed in the 6 touched or affected test
  files; ruff and pyright clean.
- **Deviations:**
  - 14 lines of 7 existing test files changed, not the "about 9" the owner was asked about:
    `ReferencedFile` had to hold the URI too, or the cache key would have copied each file
    (5 more constructor lines and one helper line in `test_reference_cache_key.py`). Same
    approval, recorded in `.claude/test-change-approvals/OME-2102.json`.
  - `DISPATCH_MEMORY_FACTOR` and `DEFAULT_BLOB_MEMORY_MAX_BYTES` are unchanged (owner decision,
    2026-12-02); only the factor's comment gained a dated note.
  - Not measured: amd64, the cgroup's `memory.peak` per wave (the earlier ledger's metric), and
    inline requests.
