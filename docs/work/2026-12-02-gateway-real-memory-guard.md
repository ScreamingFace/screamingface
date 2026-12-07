---
ticket: OME-2004
stack: aigateway
status: done
started: 2026-12-02
finished: 2026-12-02
---

# gateway-real-memory-guard — hold back Case-file calls when the pod's real memory nears its limit (OME-2004, PR 4 of 4)

## Intent

Since #2164 (OME-1970 PR 6) the gateway charges every Case-file pool against one memory total
(`core/blob_memory.py`): a stored file its base64 + overhead, an upload 2.7 x + 65,536, a resolved
call 7.7 x its resolved size. Those charges are estimates measured once; nothing looks at the
pod's real memory. If a request path copies the body once more, the rest of the gateway grows, or
the total is set for a bigger pod than the one it runs in, the charge is too low and the pod is
OOM-killed. This unit adds a **real-memory guard**: before a resolved call or an upload is
admitted, the gateway reads its container's cgroup v2 memory (limit and non-reclaimable use) and
holds the request back while real use plus the request's charge would pass a high-water mark
(85% of the limit). The estimate budget stays as it is; the guard is one more condition.

## Planned changes

- `apps/aigateway/src/aigateway/core/container_usage.py` (new): read the container's limit and
  non-reclaimable use from cgroup v2 files (root injectable); `RealMemoryGuard` (the check, the
  pending charges of requests not yet visible, the poll that re-checks waiters, the logs, and the
  learned per-call factor from this process's peak resident memory).
- `apps/aigateway/src/aigateway/core/dispatch_budget.py`: an optional guard; a call short of real
  memory waits in the same FIFO line, uploads wait behind it.
- `apps/aigateway/src/aigateway/core/upload_gate.py`: an optional guard in the gate's fit check.
- `apps/aigateway/src/aigateway/main.py`: build the guard once, pass it to both.
- `apps/aigateway/tests/unit/core/test_container_usage.py` (new): the tests below.
- `docs/tasks/OME-2004-gateway-httpx-body-leak.md`: PRs 3 and 4, closed date.

## Test plan

Fake cgroup files in a temp dir, driven by the test:
- real use counts anon, not page cache (file LRU, reclaimable slab subtracted);
- under the mark: admitted as today;
- over the mark with a call in flight: the next call waits; admitted once the fake use drops (the
  poll, no give()), and once the call in flight ends (nothing left to wait for);
- the queue deadline still fires (503 `provider_queue_timeout`, nothing sent) when use never drops;
- nothing held + over the mark: admitted with a warning (no deadlock);
- two calls in one loop turn: the first's charge counts until its memory can show;
- an upload waits over the mark and gets its bounded-wait refusal;
- guard off (no limit, missing files): exactly today's behaviour;
- wiring: `create_app` builds one guard that both pools use.
Red on upstream/main (module missing), green on the branch. Related files only.

## Acceptance

- A wrong estimate that OOM-kills the gateway's own image at `--memory 512m` on upstream/main does
  not on the branch (Docker, stub provider, $0).
- Existing budget, gate, admission and chat byte-budget tests pass unchanged.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned: `core/container_usage.py` (new), `core/dispatch_budget.py`,
  `core/upload_gate.py`, `main.py`, `tests/unit/core/test_container_usage.py` (new, 18 tests), the
  mirror, this ledger. `core/container_limits.py` (PR 3) not touched.
- **Commits:** `49e80829e` feat(aigateway): hold back Case-file calls and uploads while the pod's
  real memory nears its limit; `a312c90d2` feat(aigateway): learn what a call really peaks at and
  admit one call per ramp; then this ledger and the mirror.
- **Design, as built:**
  - **Real use** = `memory.current` − `active_file` − `inactive_file` − `slab_reclaimable`
    ([cgroup v2 memory interface files](https://docs.kernel.org/admin-guide/cgroup-v2.html#memory-interface-files)):
    what reclaim cannot free before the OOM killer runs. Unreadable, no limit (`max`), cgroup v1
    → guard off, logged once; files that stop reading later → off, logged once.
  - **Check:** real use + pending + charge ≤ 85% of the limit (`HIGH_WATER_FRACTION`). Pending =
    every upload being read (its reservation) + the call admitted in the last second. Over it with
    nothing the guard admitted in flight → admitted with a warning (no deadlock). Store files do
    not count as in flight: waiting never frees them.
  - **Waiting:** a call short of real memory waits in the dispatch budget's FIFO line under the one
    admission deadline (`_admitted`, unchanged) and uploads wait behind it; an upload waits at its
    gate, 10 s then 503, unchanged. Both re-checked on every give-back and every 0.25 s.
  - **Learning (added after the first Docker run):** each call of ≥ 10,000,000 resolved bytes
    resets this process's peak (`/proc/self/clear_refs` = 5) at admission; after its 1 s ramp the
    guard reads `VmHWM`; peak above the start, per resolved byte, is the **learned factor** (the
    worst seen, never lowered); later calls are charged at least that. Calls start one per second
    (`RAMP_SECONDS`) so each is checked after the one before was measured.
  - **Logs for on-call** (module `aigateway.core.container_usage`, structured fields
    `container_memory_*`): guard off; starts/stops holding work back (use, pending, charge, mark,
    limit); admitted over the mark with nothing in flight (warning); a new learned factor.
- **Why learning was added (deviation from the first design):** the first guard (commit 1) passed
  case A but not B. With the 2 x factor it admitted two cap calls (272 + 56 + 56 MiB < 435 MiB),
  and the second call's encode spike, a few ms inside synchronous code, never shows in a 50 ms
  sample of real use: wave 1 peaked at exactly 512.0 MiB and wave 2 was OOM-killed. Real use can
  only show memory that already exists; a too-low charge for the *next* call needs a measurement
  of what calls really take.
- **Ramp time measured** (base image, 512 Mi, one cap call, cgroup sampled every 50 ms): real use
  272 → 356 MiB plateau, reached 0.15-0.2 s after the call was sent; the spike itself is under
  50 ms and invisible to sampling.
- **Docker measurement** (2 Dec 2026, Ho Chi Minh evening; the gateway's own image built from
  `addab2504` and from this branch, arm64 Docker on a Mac, `--memory 512m`, 1 CPU, prod chart env,
  stub provider holding each answer 10 s, internal network, $0; per wave 4 concurrent calls at the
  cap, 29,333,782 resolved bytes on two stored files of 15,000,000 + 7,000,000; 3 waves; peak =
  container `memory.peak` per wave; kit and raw JSONL: session scratchpad `ome-2004/kit`,
  `ome-2004/results/runs.jsonl`):

  | Case | upstream/main | first guard (`49e80829e`) | this branch (`a312c90d2`) |
  | --- | --- | --- | --- |
  | A: total set for a 2 Gi pod (1,700,000,000, dispatch cap 220,000,000) | OOM-killed in wave 1, 2 of 2 runs | 12/12 200, peaks 481.7, 480.1, 468.0 MiB | 12/12 200, peaks 426.8, 466.9, 453.4 MiB |
  | B: call charge 2 x not 7.7 x (dispatch cap 120,000,000) | OOM-killed in wave 1, 2 of 2 runs | wave 1 peak 512.0, OOM-killed in wave 2 | 12/12 200, peaks 491.0, 450.4, 459.5 MiB |
  | C: defaults (no wrong estimate) | not rerun (#2164: 451.5 MiB worst) | — | 12/12 200, one at a time, peaks 454.4, 439.7, 434.8 MiB |

  Learned factors: 2.92-3.65 per resolved byte. Lower than the 7.7 the estimate uses because
  `VmHWM` is the process's resident memory only; the cgroup also counts kernel memory such as the
  socket buffers of a 39 MB send. B's worst wave left 21 MiB under the limit.
- **Tests:** new file, 18 tests. On `addab2504`: collection error (module missing); with only the
  new module copied in, no wiring: 16 failed, 2 passed (the two that test the file reader alone).
  On the branch: 18 passed. Relevant run (the new file, `test_blob_memory`, `test_dispatch_budget`
  (core), `test_dispatch_byte_budget`, `test_blob_upload_inflight`, `test_blob_upload_memory`,
  `test_blob_upload_route`, `test_chat_byte_budget`, `test_failed_call_keeps_its_bytes`,
  `test_provider_admission`, `test_admission_accounting`, `test_blob_store_settings`): 139 passed.
  ruff, ruff format, pyright clean on the 5 touched Python files. No existing test changed.
- **Hand mutants:** 16 of 16 killed (page cache counted; no nothing-in-flight admit; no poll;
  ramp not counted for uploads; uploads not pending; calls not serialized; nothing learned; the
  learned factor unused; small calls teach; peak not reset; mark ignored; a call never ends; the
  gate ignoring the guard; uploads passing a call short of real memory; the budget ignoring the
  guard; a bad read leaving the guard on). No mutation tool is set up in this app.
- **Gates:** relevant files only, per the owner rule; CI runs the full suite.
- **Added after review (owner, 2026-12-03)** (review of #2231; supersedes "Pending", "Learning"
  and "Calls start one per second" above):
  - **A call counts until its slot plus the ramp.** The budget's hold hands `_admitted` a
    `building` hook, called once the call has its provider slot; a call's charge counts on top of
    real use from its bytes until `RAMP_SECONDS` after that, and its peak is reset there. Before,
    it stopped counting 1 s after its bytes, so with slots busy every later call was checked
    against real use that showed none of the waiting ones.
  - **Only calls of 10 MB or more (`LEARN_MIN_RESOLVED_BYTES`) are ramped**, one at a time: the
    next waits until the last has had its slot for 1 s or has ended. That wait is its own reason
    (not "short of memory"), so uploads do not wait behind it, and it is logged. Smaller calls
    start at once. At ~20 s per call, one large call a second still allows ~20 in flight, above
    the 7 cap calls the 2 Gi byte budget holds.
  - **The peak is read on a timer at the ramp's end, or when the call ends**, never at the next
    request: a later rise is not billed to it.
  - The limit is read with PR 3's `read_memory_limit_bytes` from the directory of
    `CGROUP_V2_MEMORY_MAX_PATH` (one parser, one test knob; 0 or negative is no limit); a conftest
    fixture also points `PROC_SELF` at a missing path; one holding-back log state per pool; the
    over-the-mark warning is logged only once the pool has really admitted the request.
  - Declared, not covered: an overload retry re-encodes the body inside the same slot, usually
    after the ramp; its spike is not pending or measured (`core/admission.py`, AIDEV-NOTE).
  - Tests: 8 new (26 in the file), each red on `ff27f2fd4` and green here; two wiring mutants
    (no `guard=` on the gate; the gate's own guard) red. Changed in this PR's own tests: the
    `_held` helper calls `building()`, and the wiring test points PR 3's path at the fake cgroup
    instead of the removed `CGROUP_ROOT`. Relevant run: 176 passed in the 13 budget, gate,
    admission, sizing and guard test files.
- **Owner-verify:** after deploy, the prod pod's restart count (`sf-aigw`, OOMKilled) stays at 0
  under reference runs, and the gateway's logs show `real-memory guard` lines (on AKS cgroup v2:
  no "guard off" line; on cgroup v1 the guard is off and logs it once). Still pending: the Docker
  table above is arm64 Docker with a stub provider only, so an amd64 run; `clear_refs` writable
  by the non-root gateway user on AKS (it was in the Docker image); CI green on the new head;
  and PR 3 (#2223), which this PR is stacked on, merged first.
- **Deviations:** the learned factor and the one-call-per-second ramp were not in the brief; added
  because the brief's own check (B) failed without them. Ramp cost: reference calls start at most
  one per second. At 512 Mi every call at the cap logs the over-the-mark warning (272 + 220 MiB >
  435 MiB), since the estimate total already runs them one at a time there.
- **From the second review of #2223 (owner, 2026-12-04):** PR 3's branch merged in (its fixes: the
  exact recommended limit, and `os.sysconf`'s -1 no longer clamping the limit to 1 byte, which here
  had made the guard's mark 0 and every Case-file call run one at a time).
  - The guard is built only at the gateway's own entry (`RealMemoryGuard(read_container=...)`
    from `create_app`'s `read_container_limit`); an embedder such as the Client SDK's local runtime
    gets it off without reading its shared container, as PR 3 does not size from it there.
  - The "limit above physical memory" clamp warns once, at the guard's build-time read; the read
    on every check clamps silently (`warn_on_clamp=False`), instead of one warning line per call.
  - `test_create_app_gives_both_pools_one_guard_on_the_containers_cgroup` (new in this PR) now
    builds the app at the gateway's own entry; two new tests, both red on the old source, green
    after; 79 passed across the guard, sizing and wiring files; ruff and pyright clean.
