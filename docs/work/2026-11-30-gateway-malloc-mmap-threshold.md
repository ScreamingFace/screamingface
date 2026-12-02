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
88 MiB. The freed bodies sit in glibc's heap. glibc serves a request at or over its **mmap
threshold** with its own mapping (mmap) only when no free heap chunk fits it, and it raises that
threshold after the first large free (up to 32 MiB), so later 10-32 MB bodies are served from the
heap and kept there after they are freed. This unit pins a static 1 MiB threshold in the gateway's
runtime image, so large allocations that miss the free list use mmap and go back to the kernel on
free; setting it also turns off glibc's dynamic threshold and trim adjustment, process-wide.

## Planned changes

- `apps/aigateway/Dockerfile`: `ENV MALLOC_MMAP_THRESHOLD_=1048576` in the `runtime` stage.
- `apps/aigateway/tests/unit/test_dockerfile_pins_mmap_threshold.py` (new): the runtime stage sets it.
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
  `--cpus 1`, `--memory 512m`, no egress, throwaway key. "High-water mark" = PID 1's `VmHWM` read
  after each wave: the process's approximate cumulative peak since start, not a per-wave peak and
  not the cgroup memory Kubernetes enforces. "Between waves" = PID 1's RSS.
  - 4 reference calls of an 18,346,668-byte PDF per wave, 6 waves: main 265 → high-water mark 485 in wave 1,
    OOM-killed in wave 2; branch all 6 waves answered, 282 MiB between waves, high-water mark
    492 MiB from wave 1 on.
  - 4 inline 8,000,000-byte pictures per wave (10.67 MB requests), 6 waves: main between waves
    396 → 435 → 455 → 451 → 395 MiB, high-water mark up to 477, cgroup pinned at the 512 MiB
    limit; branch 256 MiB between waves, high-water mark 419, cgroup peak over the run 424.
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
- **Review fixes (2026-12-01, second review).** Three findings. (1) `VmHWM` is a cumulative,
  approximate process high-water mark, and Kubernetes enforces the cgroup's memory, so the
  Measurement bullets now call it the process high-water mark instead of an exact per-wave peak,
  and the PR's "room left under 512 MiB" column is gone. The main-vs-branch result stands (main
  OOM-killed in wave 2, branch answered all 6). Capacity evidence is the container peak, measured
  per wave for the byte budget in #2164 (cgroup `memory.peak` reset before each wave, arm64
  Docker, an image carrying this ENV line, 512 MiB, 1 CPU, 4 waves): each 30 MB-class run's
  highest per-wave container peak was 426-479 MiB (process high-water mark 439-473), and the
  container sat at 233-306 MiB at rest after start-up, 248-334 after an upload, varying about
  70 MiB between runs; no per-wave cgroup numbers exist for this PR's own runs. (2) The allocator
  claim is narrowed in the Dockerfile comment, the test docstring, the mirror and this ledger:
  the variable pins a static 1 MiB threshold, so large allocations that miss the free list use
  mmap and go back to the kernel on free, and it turns off glibc's dynamic threshold and trim
  adjustment; the mirror's stale "10-40 MB" is now "10-32 MB". (3) The test module is renamed
  `test_dockerfile_pins_mmap_threshold.py` and worded as a Dockerfile config pin, and gains
  `test_the_runtime_stage_is_the_final_stage_the_build_ships` (the build workflows ship the last
  stage, no `--target`), `test_the_runtime_base_image_is_a_named_debian_glibc_image` (replaces the
  alpine-only check: the tag must name bullseye, bookworm or trixie, and an ARG-substituted base
  is refused) and `test_nothing_in_the_runtime_stage_overrides_malloc_tunables_or_clears_the_environment`
  (`GLIBC_TUNABLES` or an `env -i` entrypoint); the pin test is renamed
  `test_the_runtime_stage_pins_a_static_1_mib_mmap_threshold`. Each new guard was hand-mutated red.
