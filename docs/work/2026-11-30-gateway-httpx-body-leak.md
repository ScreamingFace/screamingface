---
ticket: OME-2004
stack: aigateway
status: done
started: 2026-11-30
finished: 2026-11-30
---

# gateway-httpx-body-leak — free each model call's request body when the call ends

## Intent

The production gateway pod is OOM-killed again and again (OME-2004). A $0 repro on the gateway's
own image (stub upstream, LiteLLM's OpenRouter path, 2 calls per wave of 45.7 MB picture requests)
grew 213 → 295 → 378 → 464 → 549 → 637 → 719 MiB and fell to 197 MiB on one `gc.collect()`.
memray showed the retained bytes are the encoded JSON request bodies. httpx makes every
`Response` and its `BoundAsyncStream` point at each other, and the `Request` (holding the body)
hangs off that loop, so reference counting never frees it; only CPython's full cyclic GC does, and
the gateway rarely reaches one. This unit breaks the loop once a response is closed, so each call's
body is freed as the call returns, at every gateway send site that carries a model-call body.

## Planned changes

- New `apps/aigateway/src/aigateway/core/response_release.py` — `release_request_body(response)`:
  once a response is closed, replace its bound stream with an empty `httpx.ByteStream`.
- `apps/aigateway/src/aigateway/core/usage_accounting/hooks.py` — `AccountingAsyncHTTPHandler.post`
  override (covers every LiteLLM provider: OpenRouter, Anthropic, Ollama, Hugging Face).
- `apps/aigateway/src/aigateway/plugins/local_provider/transport.py` — release after the response.
- `apps/aigateway/src/aigateway/plugins/remote_endpoint/transport.py` — same.
- `apps/aigateway/src/aigateway/plugins/codex_provider/chat_handler.py`,
  `gemini_provider/chat_handler.py`, `antigravity_provider/chat_handler.py` — release after the
  inference send.
- New test `apps/aigateway/tests/unit/test_request_body_release.py`.

## Test plan

- RED first, per fixed send path: with `gc.disable()`, send a multi-MB request through the real
  send path to a fake transport, drop every reference, and assert a weakref to the `Request` is
  already dead, without `gc.collect()`. Must fail on `upstream/main`.
- Error path: a non-2xx answer on the local provider also frees the body.
- Invariant: a still-open (streaming) response keeps its stream and its body stays readable.

## Acceptance

- Every new freed-body test fails on `upstream/main` and passes on the branch.
- The kit's $0 LiteLLM-waves run stays flat across waves on the branch image.
- Existing tests of the touched files stay green and unmodified.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned — new `core/response_release.py`; `core/usage_accounting/hooks.py`
  (a `post` override on `AccountingAsyncHTTPHandler`, so both the accounting and the attempt
  handler carry it); `plugins/local_provider/transport.py`, `plugins/remote_endpoint/transport.py`
  (close, then release, in a `finally`, so a refused request is freed too);
  `plugins/codex_provider/chat_handler.py` (both its own client and an injected handler),
  `plugins/gemini_provider/chat_handler.py` (API-key and OAuth inference sends),
  `plugins/antigravity_provider/chat_handler.py` (every Code Assist post); new test
  `tests/unit/test_request_body_release.py` (14 tests). Plus this ledger and the
  `docs/tasks/OME-2004-gateway-httpx-body-leak.md` mirror.
- **Commits:** `fix(aigateway): free each model call's request body when the call ends (OME-2004)`.
- **Gates:** new test file: 13 failed / 1 passed on `upstream/main` `c1bc9e3af` (the module copied
  in, no call site fixed); 14 passed on the branch. 72 relevant test files (the new one, every test
  importing a touched module, `tests/unit/remote_endpoint/`, `test_gateway_error_codes.py`):
  1316 passed. ruff check, ruff format --check and pyright clean on the 8 touched Python files.
  Hand mutation: 11 of 11 mutants killed (each site's release removed, the close-before-release
  removed on the two error paths, the helper's closed-only guard removed). Full gates run in the
  pre-push hook.
- **Added on review (owner, 2026-11-30):** `test_two_concurrent_calls_each_get_their_own_answer_and_free_their_own_body`
  pins that releasing a response never mixes answers up: two OpenRouter calls in flight at once,
  a stub that answers each by what its request says ("call A" → "A"), each caller gets its own
  answer and both bodies are freed. With the release skipped in the handler's `post`, the answers
  still match and the freed-body assert fails. File now 15 passed.
- **Review of `b3206476f` (2026-11-30):** a LiteLLM call the provider refuses (400/413/429/5xx)
  still keeps its body until a full GC: LiteLLM raises before the handler's `post` returns, and
  catching `httpx.HTTPStatusError` there was not enough (the error chain keeps the loop). Declared
  as a Known limitation, the PR's rule narrowed to answered calls, and pinned by
  `test_a_refused_litellm_call_frees_its_request_body` as a strict xfail (16 cases, each failing on
  the freed-body assert under `--runxfail`). The fix is the follow-up that breaks httpx's
  response/stream loop at its source. The local and remote refused-call tests now use
  `pytest.raises(HTTPException)`, so they fail if the 500 stops raising. File: 15 passed,
  16 xfailed.
- **Measured ($0, stub upstream, gateway image built from each tree, arm64, `--cpus 1`, the kit's
  `litellm_waves.py`, 2 × 45.7 MB calls per wave, retained RSS 5 s after each wave):**
  OpenRouter path main 217.4 → 304.7 → 392.0 → 479.2 → 566.5 → 652.5 → 739.8 MiB (one full GC →
  216.4); branch 217.4 → 217.4 → 217.5 → 217.5 → 217.5 → 217.2 → 217.3 MiB (the full GC finds 0
  objects). Anthropic path main 222.4 → 745.8 MiB, branch 222.4 → 217.0 MiB.
- **Deviations:** the brief named two sites; the sweep of gateway httpx call sites found four more
  that send model-call bodies (remote endpoint, Codex, Gemini, Antigravity), fixed with the same
  helper. Not fixed: the direct OpenAI provider (the `openai` SDK inside LiteLLM owns the httpx
  response; the plugin never sees it), streaming through LiteLLM (`stream=True`: the response is
  still open when `post` returns and LiteLLM's stream reader owns it), and the small non-model
  sends (OAuth refresh, project setup, discovery, credits, key validation, object store), whose
  bodies are small. The tests wait for the event loop to finish LiteLLM's fire-and-forget logging
  tasks (they copy the request context, which holds the accounting collector, which holds each
  send's request until the gateway request ends) before asserting.
- **Owner verify:** after deploy, the prod pod's memory between requests should stay near its
  idle level instead of climbing after picture runs; watch the restart count on the `sf-aigw` pod.
  Keep OME-2004 open in Linear until that restart count drops: the PR calls the leak a likely
  cause of the OOM kills, not a proven one.
