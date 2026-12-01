---
ticket: OME-2004
stack: aigateway
status: done
started: 2026-11-30
finished: 2026-11-30
---

# gateway-malloc-mmap-threshold — give freed request bodies back to the OS (OME-2004, PR 2 of 2)

## Intent

PR 1 (#2136) made each model call's request body unreachable when the call ends. Measuring the
full gateway server for OME-1970's byte budget showed the pod's memory still climbing across
waves of large calls: a full `gc.collect()` found 0 objects, while `malloc_trim(0)` gave back
88 MiB. The freed bodies sit in glibc's heap. glibc sends a block to the kernel (mmap) only when
it is over its **mmap threshold**, and it raises that threshold after the first large free (up to
32 MiB), so every later 10-32 MB body is served from the heap and kept there after it is freed.
This unit pins the threshold at 1 MiB in the gateway's runtime image.

## Planned changes

- `apps/aigateway/Dockerfile`: `ENV MALLOC_MMAP_THRESHOLD_=1048576` in the `runtime` stage.
- `apps/aigateway/tests/unit/test_image_returns_freed_memory.py` (new): the runtime stage sets it.
- `docs/tasks/OME-2004-gateway-httpx-body-leak.md`: one line about this PR; status unchanged.

## Test plan

- RED first: the new test fails on `upstream/main`'s Dockerfile and passes on the branch.
- Measurement ($0): the full gateway server in images built from `main` and from this branch,
  512 MiB limit, waves of reference PDF calls and of inline picture calls; RSS per wave, OOM;
  CPU time and latency per wave without a limit.

## Acceptance

- The new test is red on main, green here; ruff, ruff format, pyright clean on it.
- Under 512 MiB, the branch image's memory returns near idle between waves where main's climbs.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned.
- **Base image:** `python:3.13-slim-bookworm`, glibc (`ldd` reports Debian GLIBC 2.36), so the
  variable applies (musl would ignore it).
- **Commits:** `4aa8ab896` fix(aigateway): give freed request bodies back to the OS by capping
  glibc's mmap threshold (OME-2004); then this ledger.
- **Gates:** `test_image_returns_freed_memory.py`: 1 failed with `upstream/main`'s Dockerfile,
  1 passed on the branch. ruff check, ruff format --check, pyright clean on it. No Python source
  changed, so no other test imports anything touched.
- **Measurement:** $0, arm64 Docker on a Mac, not prod. Images built from `upstream/main`
  `376f7e156` and from this branch; the full gateway server (the image's `aigateway` entrypoint,
  OpenRouter's LiteLLM path pointed at a stub that holds each answer 10 s), prod chart env,
  `--cpus 1`, `--memory 512m`, no egress, throwaway key. Peak = exact `VmHWM` of PID 1 per wave.
  - 4 reference calls of an 18,346,668-byte PDF per wave, 6 waves: main 265 → peak 485 in wave 1,
    OOM-killed in wave 2; branch all 6 waves answered, 282 MiB between waves, peak 492 every wave.
  - 4 inline 8,000,000-byte pictures per wave (10.67 MB requests), 6 waves: main between waves
    396 → 435 → 455 → 451 → 395 MiB, peaks up to 477, cgroup pinned at the 512 MiB limit; branch
    256 MiB between waves, peak 419, cgroup peak 424.
  - Cost, no memory limit, stub answers at once: 4 reference calls × 6 waves, process CPU 2.21 →
    2.17 s, latency 0.3-0.4 s per call both; 8 inline pictures × 6 waves, CPU 3.18 → 3.36 s
    (+6%), latency 0.5 → 0.6 s per call.
  - Why: before the change a full `gc.collect()` freed 0 objects and `malloc_trim(0)` returned
    88 MiB (495 → 407), so the retained memory was glibc's heap, not Python objects.
- **Deviations:** none.
- **Owner-verify:** after deploy, watch the `sf-aigw` pod's restart count and memory graph; the
  ticket closes only when the OOM restarts stop.
- **Review fixes (2026-12-01).** The pin test read only the ENV value, so two inert mutations of
  the runtime stage still passed: an alpine (musl) base image, which ignores the variable, and an
  `env -u MALLOC_MMAP_THRESHOLD_` entrypoint. Added `test_the_runtime_image_uses_glibc_so_the_threshold_is_honoured`
  and `test_nothing_in_the_runtime_stage_removes_the_threshold`; each mutation now fails one test
  (removing the ENV line fails two). The Dockerfile comment now cites this ledger's figures (265 MiB
  idle, 485 MiB peak, OOM in wave 2, 282 MiB between waves with the cap) instead of an unrecorded
  474 → 509 MiB run, and "10-32 MB" (glibc's dynamic threshold stops at 32 MiB on 64-bit).
  File: 3 passed; ruff, ruff format, pyright clean.
