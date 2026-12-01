---
ticket: OME-1970
stack: aigateway
status: done
started: 2026-11-30
finished: 2026-11-30
---

# gateway-byte-budget — resolved reference calls share one gateway-wide byte budget (OME-1970, PR 6 of 9)

## Intent

PR 5 lets a chat request of a few KB name Case files by blob reference; the gateway swaps each
reference for the stored file's `data:` URI inside the upstream slot, so one call can serialise
up to 30,000,000 bytes (`AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES`). Nothing bounds how many such
**resolved calls** run at once: prod gives OpenRouter 50 slots per pod, so 50 calls of an 18 MB
PDF could be in flight in a 512 Mi pod. This unit adds the **byte budget**, a FIFO async semaphore
counted in bytes: a reference call takes its resolved size from it before it takes its upstream
slot (decision 6), holds it across the whole dispatch including retries, and gives it back on
every exit. A call that does not fit waits; a call larger than the whole budget is refused 413
`request_too_large` before any cache key. Text-only and inline calls never touch it. The default
size comes from a Linux measurement of the full gateway server. The Engine's `blob_refs` flag
stays off until this lands.

## Planned changes

- `apps/aigateway/src/aigateway/core/dispatch_budget.py` (new): `DispatchByteBudget` (FIFO,
  `hold(nbytes)` context manager, `held_bytes`, `max_bytes`).
- `apps/aigateway/src/aigateway/core/blob_limits.py`: `DEFAULT_DISPATCH_INFLIGHT_MAX_BYTES` with
  the measurement arithmetic.
- `apps/aigateway/src/aigateway/config.py`: `blob_dispatch_inflight_max_bytes`
  (`AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES`), refused below `blob_resolved_request_max_bytes`.
- `apps/aigateway/src/aigateway/main.py`: build the budget on `app.state`.
- `apps/aigateway/src/aigateway/core/blob_refs.py`: `RunFiles.resolved_bytes`, set by
  `checked_run_files`.
- `apps/aigateway/src/aigateway/core/admission.py`: bytes first, then the provider slot, under one
  admission deadline (the queue budget).
- `apps/aigateway/src/aigateway/routes/chat_dispatch.py`: pass the bytes to hold.
- `apps/aigateway/src/aigateway/routes/chat.py`: the over-budget 413 at admission; the resolved
  size to the dispatch.

## Test plan

- RED first. `tests/unit/core/test_dispatch_budget.py`: two holds whose sum is over the budget
  never overlap; FIFO (a small call that would fit waits behind a big waiting one); bytes come
  back on success, error, cancellation while waiting (also once granted but not yet resumed);
  a cancelled head waiter wakes the ones behind it; a hold over the whole budget is refused at
  once.
- `tests/unit/test_dispatch_byte_budget.py`, through `_dispatch_with_backpressure`: a call waiting
  on bytes holds no provider slot, so a text-only call proceeds; a reference call that does not
  fit waits, then answers; bytes come back after an upstream error, a client disconnect while
  waiting and while dispatching; a byte wait past the queue budget is the retryable 503.
- `tests/unit/test_chat_byte_budget.py`, through the real app: a reference call larger than the
  whole budget is 413 `request_too_large` with zero provider calls; a reference call holds exactly
  its resolved size during the provider call and nothing after; an inline call holds nothing;
  the setting's default and its refusal below the resolved-size cap.

## Acceptance

- The tests above pass and each was seen failing on `upstream/main`; the touched existing test
  files pass; ruff, ruff format and pyright clean on touched files; hand mutants of the five
  guards each turn a test red.
- Linux measurement of the full gateway server: peak RSS with the budget on stays under 512 MiB.

## Outcome (fill at the end — required before COMMIT)

**Blocked, then unblocked (2026-11-30).** The first measurement showed no allowed budget held
512 MiB, because glibc kept freed request bodies in its heap. The owner chose to cap glibc's mmap
threshold first: OME-2004 PR 2 (`OME-2004-pr2-gateway-malloc-mmap-threshold`, #2160), merged into
this branch (merge `fb3370135`). With it, the budget was measured again and set to 40,000,000.

- **Actual files:** as planned. `core/dispatch_budget.py` (new), `core/admission.py` (`_admitted`:
  bytes, then slot, one queue budget), `core/blob_refs.py` (`RunFiles.resolved_bytes`,
  `refuse_over_dispatch_budget`), `core/blob_limits.py`, `config.py`, `main.py`, `routes/chat.py`,
  `routes/chat_dispatch.py`. Frozen-copy replay makes no upstream call (it digests and reads the
  frozen-copy store only), so it takes no budget. No new error code: the over-budget refusal is
  the existing 413 `request_too_large`; a byte wait past the queue budget is the existing 503
  `provider_queue_timeout`. Setting name `blob_dispatch_inflight_max_bytes` /
  `AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES`, the twin of `blob_upload_inflight_max_bytes`.
- **Tests:** 3 new files, 26 tests. On `upstream/main` `33937bf1c`: 26/26 red (the module does
  not exist, collection errors). On main plus only the new `DispatchByteBudget` class (no wiring):
  the 15 wiring and settings tests red (10 failed, 5 errors). On the branch: 26 passed. Relevant
  run: the 3 new files plus 42 existing files that import a touched module or its settings:
  830 passed. ruff, ruff format, pyright clean on the 11 touched Python files.
- **Hand mutants:** 9 of 9 killed (release in `finally`, slot before bytes, the over-budget 413,
  the validator, FIFO, a cancelled head not waking the next, a granted-then-cancelled waiter
  keeping its bytes, the resolved size not passed, an over-budget hold waiting instead of refusing).
- **Measurement** (arm64 Docker on a Mac, not prod; the branch's image, prod env from the chart,
  `--cpus 1`; the real server via the image's `aigateway` entrypoint with OpenRouter's API base
  pointed at a stub that holds each answer 10-20 s; internal network, no egress, throwaway key;
  peaks are exact `VmHWM` of PID 1 after `clear_refs`, plus the cgroup's `memory.peak`):
  - Idle 244 MiB; after startup and one warm-up call 246 MiB; after uploading GDP.pdf (13,760,000
    bytes) 265-270 MiB.
  - Memory per resolved byte (first wave, budget off, all calls in flight): 1 × 18,346,668 → +49
    MiB (2.8); 4 × → +220 MiB (3.1); 8 × → +434 MiB (3.1); 4 × 29,333,782 → +357 MiB (3.2).
  - **Retained memory:** budget off, 4 calls per wave: 265 → peak 485, then 474 before wave 2,
    peak 561, retained 526. A full `gc.collect()` finds 0 objects; `malloc_trim(0)` returns
    88 MiB (495 → 407). So it is glibc keeping freed 18 MB blocks in the heap (its dynamic mmap
    threshold rises after the first large free), not live Python objects.
  - Budget 60,000,000 under `--memory 512m`: OOM-killed in wave 1 (8 PDF calls) and wave 1
    (4 calls of 29.33 MB). Budget 30,000,000 (one PDF call at a time, stub `max_in_flight` 1):
    wave peaks 476, 516, 512 MiB, OOM-killed in wave 4 after 24 answered calls.
  - With `MALLOC_MMAP_THRESHOLD_=1048576` (harness env only): budget off, 4 calls × 4 waves:
    peak 474, 492, 492, 492; retained back to 282 after each wave. Budget 60,000,000 under 512m:
    8 PDF calls × 4 waves all 200, cgroup peak 501 MiB, `max_in_flight` 3; 4 calls of 29.33 MB:
    OOM-killed. Budget off, 8 PDF calls under 512m: OOM-killed.
  - Kit and raw JSON: the session scratchpad `pr6-budget/kit` and `pr6-budget/results`.
- **Measured again with the allocator capped** (the branch image after the merge, same harness,
  `--memory 512m`, 4 waves, stub holds each answer 10 s; peak = `VmHWM`, cgroup = `memory.peak`):

  | Budget | Load per wave | Most in flight | Peak (MiB) | Between waves (MiB) | cgroup peak | OOM |
  | --- | --- | --- | --- | --- | --- | --- |
  | 40,000,000 | 4 cap calls (29,333,782) | 1 | 450, 430, 457, 475 | 257 → 316 | 470 | no |
  | 40,000,000 | 8 PDF calls (18,346,668) | 2 | 475, 492, 479, 478 | 264 → 286 | 501 | no |
  | 50,000,000 | 4 cap calls | 1 | 462, 455, 457, 476 | 274 → 317 | 461 | no |
  | 50,000,000 | 8 PDF calls | 2 | 475, 455, 473, 455 | 264 → 263 | 468 | no |
  | 60,000,000 | 4 cap calls (earlier run, env cap) | 2 | — | — | — | yes |

- **Default:** 40,000,000. It keeps cap-size calls one at a time (peak 475 MiB, 37 MiB left) and
  lets two GDP.pdf calls run (peak 492 MiB, 20 MiB left). 50,000,000 measured the same for these
  uniform loads, but it also admits a cap call beside a PDF call (47,680,450), which was not
  measured and is estimated at ~560 MiB; 60,000,000 admits two cap calls and was OOM-killed.
  The arithmetic is in the constant's comment (`core/blob_limits.py`).
- **Not measured:** the file store full (40,100,000) plus uploads in flight (60,000,000 budget)
  at the same moment as the dispatch peak; the between-wave floor still drifts up ~50 MiB over 4
  waves of cap calls (heap use below 1 MiB); amd64.
- **Gates (after the merge and the default):** 46 relevant test files (the 3 new, 42 existing
  importers of touched modules or their settings, and PR 2's image test): 831 passed. ruff, ruff
  format, pyright clean on the touched files.
- **Owner-verify:** the Engine's `blob_refs` flag stays off until this and OME-2004 PR 2 deploy;
  then watch `sf-aigw` memory under a reference run.
- **Deviations:** the measurement drove OpenRouter through a launcher that rewrites the pinned
  API base and skips the key check (both dial openrouter.ai), and set
  `AIGW_OPENROUTER_LIVE_MODELS=false`, `AIGW_OPENROUTER_DYNAMIC=false` (no egress). Raw JSON per
  run (`results/*.jsonl`) and the kit (`stub_upstream.py`, `run_gw.py`, `drive.py`, `measure.py`,
  `gc_diag.py`) stayed in the session scratchpad; the tables above are their summary.
- **Review fix (2026-12-01): one admission deadline.** The review showed the bytes wait and the
  slot wait each took their own timeout, the slot's recomputed by hand from the first; handing
  the slot a fresh `queue_s` let a call wait 2 x the queue budget with all 136 tests green.
  `_admitted` now wraps both waits in ONE `asyncio.timeout(queue_s)` (an `AsyncExitStack` keeps
  both held for the call, which runs outside it) and checks for an admission that finished past
  the deadline, as `provider_slot` did alone. `DispatchByteBudget.hold` takes no timeout any more;
  `provider_slot` keeps its optional one (a test on main calls it) but `_admitted` passes none.
  Pin: `test_the_byte_wait_and_the_slot_wait_share_one_queue_deadline` (budget full for half of a
  0.4 s budget, then every slot: the 503 comes before 0.5 s). It passes on the old code too (that
  code computed the remainder correctly); hand mutants on the new code, each red: the slot given
  its own fresh `queue_s` outside the shared deadline (the new test), and the late-admission check
  removed (`test_expired_waiter_never_dispatches_when_slot_wakes_before_timeout_callback`, main's).
  346 passed in the 27 test files touching admission, the slots or the budget; ruff, ruff format
  and pyright clean on the 4 touched files.
