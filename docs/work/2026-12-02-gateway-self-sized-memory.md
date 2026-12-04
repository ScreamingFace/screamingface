---
ticket: OME-2004
stack: aigateway
status: done
started: 2026-12-02
finished: 2026-12-02
---

# gateway-self-sized-memory — the gateway sizes its Case-file memory total from its own pod's memory limit (OME-2004, PR 3 of 4)

## Intent

Prod runs the gateway in a 2 Gi pod but keeps the 512 Mi defaults (`AIGW_BLOB_MEMORY_MAX_BYTES`
262,000,000, `AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES` 40,000,000), so only one call at the
resolved-size cap runs at a time. The owner has no access to the infrastructure repo (owner, 2 Dec),
so no environment's values file can be changed. The gateway now reads its own container's memory
limit (cgroup v2 `/sys/fs/cgroup/memory.max`) at startup and derives both values from it whenever
the environment does not set them. Explicit environment values always win; no readable limit keeps
today's defaults; a limit too small for one call at the cap refuses startup.

## Planned changes

- `apps/aigateway/src/aigateway/core/container_limits.py` (new): read the limit; derive the memory
  total and the dispatch budget; one sizing result with each value's source.
- `apps/aigateway/src/aigateway/core/blob_limits.py`: the floor (one call at the cap plus its file)
  as a shared helper, so the startup validator and the derivation use one formula.
- `apps/aigateway/src/aigateway/config.py`: the memory-total validator calls that helper.
- `apps/aigateway/src/aigateway/main.py`: `create_app` sizes the two values before it builds the
  budgets, puts the effective values on `app.state.settings`, and logs one startup line.
- Tests: `apps/aigateway/tests/unit/core/test_container_limits.py` (new),
  `apps/aigateway/tests/unit/test_memory_sizing_wiring.py` (new), and an autouse fixture in
  `apps/aigateway/tests/conftest.py` so no test reads the host's cgroup.

## Test plan

- Reader: a file with `536870912` → 536,870,912; `max`, missing, garbage, `0` → None.
- Derivation: 512 Mi → 262,000,000 / 40,000,000; 2 Gi → 1,711,551,462 / 222,279,410;
  4 Gi → 3,644,286,745 / 473,283,992; no limit → 262,000,000 / 40,000,000.
- Explicit env values win over the derivation, one or both.
- A limit below 535,872,960 bytes (one call at the cap plus its file above the reserve) refuses
  startup with a message naming the limit and both remedies.
- Wiring: `create_app` with a fake 2 Gi cgroup file builds `app.state.blob_memory` and the dispatch
  budget at the derived values and logs one line naming the limit, both values and their sources.
- Each new test red on `upstream/main`, green on the branch.

## Acceptance

- A 2 Gi container with no `AIGW_BLOB_*` memory variables starts with a memory total of
  1,711,551,462 and a dispatch budget of 222,279,410 (Docker run, startup log line).
- A 512 Mi container starts with today's 262,000,000 / 40,000,000.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned: `core/container_limits.py` (new), `core/blob_limits.py`
  (`smallest_blob_memory_total`, and the default's comment no longer says to set 2 Gi by hand),
  `config.py` (its memory-total check calls that helper), `main.py` (`_with_sized_blob_memory`),
  `tests/conftest.py` (autouse: no test reads the host's cgroup), two new test files.
- **Commits:** `33f4d8edf` feat(aigateway): size the Case-file memory budget from the pod's own
  memory limit (OME-2004); this ledger.
- **Design decisions:**
  - Derivation in `create_app`, not in `Settings`: `Settings` stays env plus defaults, so every
    existing test of a default holds on any host; `create_app` hands `app.state.settings` the
    sized values so later readers see the numbers the budgets use. "Explicit" is
    `Settings.model_fields_set` (the environment's values land there; defaults do not).
  - An explicit total alone still sizes the dispatch budget from that total (total / 7.7, at least
    40,000,000), so the two never disagree; the default total gives exactly the 40,000,000 default.
  - A limit too small (under 535,872,960 bytes at the default cap) refuses startup with a message
    naming the limit, the least that starts and `AIGW_BLOB_MEMORY_MAX_BYTES`. Falling back to
    262,000,000 would let one call at the cap ask for more than such a pod holds. An explicit
    total still starts in any pod (the operator's value wins; `config.py` checked its floor).
  - cgroup v2 only; a cgroup v1 host keeps the defaults.
- **Gates:** 33 new tests: red on `upstream/main` (2 collection errors, `aigateway.core.container_limits`
  does not exist there, so all 33 fail), green on the branch. 27 related test files (the 2 new,
  every test file importing `blob_limits`, `blob_memory`, the dispatch budget, the settings
  checks or `main`'s wiring, `test_logs.py`, `test_main.py`): 273 passed. ruff, ruff format,
  pyright clean on the 7 touched files. Manual mutation check of `container_limits.py`, 11
  mutants: 10 killed; 1 survivor is equivalent (dropping the "derived from the limit" condition of
  the floor check: `Settings` already refuses an explicit or default total under the floor).
  The repo has no mutation tool set up.
- **Docker check ($0, 2 Dec 2026, the gateway's own image built from this branch and from
  `upstream/main`, arm64 Docker Desktop, cgroup v2, no provider calls; values read from the
  startup line and from `app.state` after `import aigateway.main`):**

  | `--memory` | `upstream/main` total / dispatch | branch total / dispatch | branch source |
  | --- | --- | --- | --- |
  | none (`max`) | 262,000,000 / 40,000,000 | 262,000,000 / 40,000,000 | default |
  | 512m | 262,000,000 / 40,000,000 | 262,000,000 / 40,000,000 | derived from the limit |
  | 2g | 262,000,000 / 40,000,000 | 1,711,551,462 / 222,279,410 | derived from the limit |
  | 4g | 262,000,000 / 40,000,000 | 3,644,286,745 / 473,283,992 | derived from the limit |
  | 256m | 262,000,000 / 40,000,000 | refused at startup | `MemoryLimitTooSmallError` |
  | 2g + both env vars | n/a | 262,000,000 / 40,000,000 | env |

  The served gateway then exits on the unmigrated scratch SQLite database (`no such table:
  credential_blobs`), the same on `upstream/main`; the sizing runs before it.
- **Owner-verify:** after deploy, the prod pod's first log lines should read `Case-file memory:
  container limit 2,147,483,648 bytes; memory total 1,711,551,462 (derived from the memory limit);
  dispatch budget 222,279,410 (derived from the memory total)`. This changes the owner decision of
  2 Dec (prod keeps the 512 Mi defaults on the 2 Gi pod until reference runs are too slow): prod
  now runs up to 7 calls at the cap at once, measured to peak at 924.3 MiB at 2 Gi (OME-1970 PR 6).
  A VPA or values change to the limit moves the total with it after the pod restarts (the limit is
  read once, at startup).
- **Deviations:** the autouse fixture went in `tests/conftest.py`, not `tests/unit/conftest.py`,
  so integration tests are covered too.
- **Added after review (owner, 2026-12-03)** (review of #2223; one `fix(aigateway)` commit):
  - Only the gateway's own entry reads the limit: `create_app(read_container_limit=False)` by
    default, and `aigateway.main.app` is now built on first read (module `__getattr__`) with it on.
    The image's `aigateway` command serves `"aigateway.main:app"`, so prod still self-sizes; the
    Client SDK's local runtime, which imports `aigateway.main` and embeds the gateway beside the
    Engine and the scoreboard, no longer reads the shared container's limit or builds an app at
    import (before: refused under `docker run --memory 500m`).
  - `Settings` checks the total and the dispatch budget against the resolved-size cap only when the
    environment set them; `_with_sized_blob_memory` runs both checks on the sized values and names
    the one that failed. A 2 Gi pod with only the cap raised to 50,000,000 now starts.
  - A limit above physical memory (`os.sysconf`) is clamped to it with a warning; fails open.
  - Derived values stay out of `model_fields_set`, so an app rebuilt from `app.state.settings`
    derives again.
  - `tests/conftest.py` sets the stand-in cgroup path at import time, replacing the autouse
    fixture. `DEPLOYMENT.md` gains a "Case-file memory is sized from the pod's memory limit"
    section; the ticket mirror gains this PR's line.
  - 10 new tests, each red without its fix (original code or a mutation of the fix), green with it.
- **Second review of #2223 (owner, 2026-12-04):**
  - The refusal's recommended limit is now the exact inverse of the sizing rule
    (`smallest_limit_for_total`), 10% headroom above 512 Mi included, and is also given in whole
    MiB (`whole_mib_limit`): at a 50,000,000-byte cap 729,095,410 (696Mi), where it said 709,872,960,
    which refused. Checked against the sizing rule for 271 caps from 30M to 300M: 0 mismatches.
  - `physical_memory_bytes` checks each `os.sysconf` value before multiplying: -1 x -1 = 1 had
    clamped a valid limit to 1 byte (#2231's guard reads the same function).
  - `DEPLOYMENT.md`: the floor is 512Mi as a whole-MiB limit (not "511 Mi"); the table gains the
    file store and upload caps as fixed, not derived; a bullet says a raised cap past the store's
    40,100,000 bytes needs `AIGW_BLOB_STORE_MAX_BYTES` raised too.
  - New: `test_the_recommended_limit_starts_and_one_byte_less_refuses` (4 caps) and
    `test_an_indeterminate_sysconf_leaves_the_cgroup_limit_intact` (4 cases); the 2 Gi wiring test
    pins the store and upload caps unchanged; this PR's own cap test now expects 729,095,410 (696Mi).
    6 red on the old source, green after; 51 passed in the two files; ruff and pyright clean.
