---
ticket: OME-2080
stack: screamingface-engine
status: in_progress
started: 2026-12-01
finished:
---

# c14-x5-m2-worker-claim — child disposition and expected lost on the real local Engine seams

## Intent

Qualify the OME-2080 owner decision for local qualification on the Engine's own broker-free seams.
**D2:** a child refused `superseded` or `terminal` steps aside with exit 0, no terminal frame and no
Candidate settlement, while `expired`, `revoked` and `unavailable` fail closed with zero provider
calls and one `failed` settlement coded `router_input_unavailable`. **D3(a):** when a step-aside
acknowledgement finishes the claim and the superseding execution then dies, the Candidate is an
expected `lost` after reconciliation. That is a failure outcome, not a success or a recovery
guarantee.

A review of the first candidate found that it exercised no Engine code. Its delivery queue, registry
and worker were stubs that checked their own branches, and an import guard forbade the Engine. This
revision drives the real worker, supervisor, claim gate, outcome writer, run store and sweeper.
Every wire-level fault stays with the separately authorized broker run.

## Planned changes

The same six files under `apps/screamingface-engine/tests/qualification/c14_x5/`, plus this ledger.
None of them has landed, so the first candidate's synthetic tests are replaced, not preserved.

- **`x5_worker.py`** (cap 260):
  - **Peers.** Each peer is built by the real `Worker`, which wires `RunSupervisor`, `ClaimGate`,
    `FinishingMessage` and `OutcomeRetries` exactly as production does. The `DirectLauncher` seam is
    asserted before the launcher is swapped.
  - **In-memory transport.** The shared run subject (`InMemoryEventStream`), the shared claim bucket
    (`InMemoryTopicClaims`), the recording outcome stream (`InMemoryCandidateOutcomeStream`) and a
    delivery log that delivers only unacknowledged messages. A peer may instead get a bucket it
    cannot reach: its `claim` either raises `TopicClaimsUnavailable` at once (cut) or never answers
    (frozen), so the gate's own budget ends it.
  - **Authority terminal.** A Candidate's first published outcome marks the authority terminal.
- **`x5_child.py`** (cap 260): the fake child and launcher.
  - **Reads.** The landed in-memory fence decides every read. The child may park at a barrier
    between `begin` and `release`. It calls a provider stub only after a verified release, and it
    records the byte count the fence reports on a refusal.
  - **Reporting.** It publishes its own root terminal frame and reports its settlement through
    `launcher.settlement`. A fail-closed child exits 1, or 0 like the real runner after any outcome.
  - **Planted defects:**
    - a fence with no epoch comparison on release;
    - a step-aside child that exits 1;
    - a step-aside child that reports a settlement;
    - a child that steps aside on a fail-closed refusal.
- **`test_x5_claim.py`** (cap 455):
  - the slow or unreachable claim bucket lets both copies run, and the stale child steps aside;
  - the full expected-lost schedule through a disposable SQLite `TortoiseRunStore`, built by the
    real migrations, fed by the real `OutcomeWriter` and swept by `RunSweeper`;
  - a live replacement settles and never becomes `lost`;
  - a redelivery to a worker with no claim gate launches a third child (control);
  - S2c, the slow claim bucket again on the pinned local broker (`test_s2c_slow_kv_on_jetstream`),
    opt-in and one node per seed, reusing the M0 fixtures: the second worker's separate
    claim-bucket path is frozen until its gate fails open, the first worker's stale child is
    refused `superseded`, the second settles once, and an independent bucket read shows the first
    worker still holding its finished claim. The fixture thaws that path before the second worker
    drains, always closes its private proxy, and bounds its wait for the broker clock. It reads
    what the workers send up the main proxy: while the second child is parked, the stale copy's
    payload-free ACK is the only acknowledgement apart from in-progress ones; at the end exactly
    two payload-free acknowledgements and no run event have been sent.
  - S2d, the dead replacement on the pinned local broker
    (`test_s2d_dead_replacement_on_jetstream`), opt-in and one node per seed, added beside S2c
    with the M0 helpers and the S2c node unchanged. The first worker's stale child is refused
    `superseded`, and its payload-free ACK finishes the claim. The second worker reaches its copy
    over a frozen claim-bucket path, fails open, and its child dies with exit -9 before any
    release, provider call, frame or settlement; that worker is then stopped. The broker
    redelivers the second copy once, on the same stream sequence, and the finished claim
    acknowledges it away with no third launch. The Candidate is still `scheduled` at the
    `lost_after` cutoff and becomes an expected `lost` one tick later, with no cost and no error
    code, through the real reconcile on a disposable SQLite `TortoiseRunStore`.
- **`test_x5_partition.py`** (cap 285):
  - a holder that does not answer loses its claim by takeover while its child is parked;
  - a takeover parked between mint and confirm supersedes the first `begin`;
  - an unfinished claim's redelivery takes the run over.
- **`test_x5_expiry_drain.py`** (cap 320):
  - a late copy after the claim and the frames expired is refused `terminal`, after a settled run or
    after a drain;
  - before expiry, the terminal frame alone and the finished claim alone each ack a late copy;
  - `expired`, `revoked` and `unavailable` fail closed, with the child exiting 1 and exiting 0.
- **`test_x5_publish.py`** (cap 300):
  - a start delivered after its read cutoff fails closed at `begin`;
  - the exact-file and line-cap guard;
  - the corrected import guard: both helpers must import the Engine and may not import `asyncpg`,
    `nats` or `testcontainers`, and loading them never imports `testcontainers`.

Combined technical cap: 1,880 lines. The claim and partition caps began at 320 and 420; by owner
decision they are now 455 and 285, and the combined cap never changed. Preserve every M0, M1 and
X4 byte. Add no production source,
dependency, lockfile, CI, task mirror, `__init__.py`, `conftest.py`, broker, database server or
provider path.

## Test plan

- **RED first:**
  - New tests against the first candidate's helpers fail on the missing real-seam harness.
  - The first candidate's import guard fails once the helpers import the Engine.
  - Each planted defect must fail its named oracle on the real seams.
- **Claim decision.** `RunSupervisor` decides every ack, frame and outcome; `ClaimGate` decides
  every admission and finished-claim skip. Observations are taken at the run subject, the outcome
  stream, the claim bucket, the delivery log, the authority ledger and the SQLite store.
- **Step-aside versus fail-closed.**
  - A refused child that exits 0 with no frame gets no worker frame and no settlement.
  - The same child exiting 1 is classified `child_exited` and poisons the Candidate.
  - A fail-closed child yields exactly one `failed` / `router_input_unavailable` outcome.
  - Mapping a fail-closed refusal to step-aside leaves the Candidate with no settlement.
- **Expected lost.** In order:
  1. The stale copy's ack finishes its own claim.
  2. The superseding supervision is stopped before it publishes or acks.
  3. Its redelivery is acked away by the finished-claim branch, with no launch, `begin` or outcome.
  4. No message remains, and the Candidate is still `scheduled`.
  5. A sweep at the exact `lost_after` age changes nothing; one tick later the Candidate is `lost`,
     with no cost and no error code; a second sweep does nothing.
- **Broker schedules.** S2c and S2d run only when opted in (`URL4_CLOUD_X5=1` with the pinned
  NATS release archive), one node per seed, under the profile and seed range set by
  `URL4_CLOUD_X5_PROFILE` and `URL4_CLOUD_X5_SEEDS`; by default both are skipped.
- **Checks.** Focused directory runs on Python 3.12 and 3.13, Ruff, format, Pyright, layering, the
  full Engine stack, repository gates, disposable-copy mutations of the decisive Engine lines, and
  exact path and cap verification.

## Acceptance

- Every D2 and D3(a) decision under test is made by unmodified Engine code; fakes are limited to the
  transport, launcher, child, fence and stores named above.
- A superseded or terminal child yields zero released bytes, zero provider calls, exit 0, no
  terminal frame and no outcome. The superseding or original execution settles exactly once.
- `expired`, `revoked` and `unavailable` yield zero bytes and zero provider calls, one `failed`
  frame and one `failed` / `router_input_unavailable` outcome, and no granted release after the
  fault.
- The authority order oracle holds on every real schedule. Grant count and epoch high-water are 2
  wherever two executions began, and stay 2 after a finished-claim redelivery.
- Each planted defect is caught by its intended oracle.
- The expected-lost history, the live replacement and the ordinary takeover after an unfinished
  claim are observably distinct.
- Six files remain within their individual caps (claim 455, partition 285) and the 1,880 combined
  cap.
- Broker evidence is partial and historical. S2c and S2d passed once on the pinned broker, SCALED
  profile only, at the base and bytes recorded in the Outcome: 2 of the 24 M2 schedules. Every
  other broker schedule is unrun, among them publish-window, acknowledgement loss, a partition
  longer than `ack_wait`, proxy and restart, and so is every EXACT-profile run. The PostgreSQL
  authority milestone, post-release overlap, CI pinning, live or paid work, production activation
  and issue completion remain on hold; OME-2080 stays open.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** the six planned files, 1,439 of 1,880 lines: `x5_worker.py` 259/260,
  `x5_child.py` 255/260, `test_x5_publish.py` 95/300, `test_x5_claim.py` 455/455,
  `test_x5_partition.py` 196/285, `test_x5_expiry_drain.py` 179/320. Each basename is unique under
  `tests/`. This ledger is the only additional file in the package.
- **Caps:** the earlier cap blocker is resolved. The owner-approved caps (claim 455, partition
  285, combined 1,880) are the literals in `test_x5_publish.py`, and its exact-file and line-cap
  guard passes.
- **RED/GREEN:**
  - **RED.** Against the first candidate's helpers, all four test modules fail at import on 3.12.9
    and 3.13.11: the barrier and the `router_input_unavailable` code do not exist there. The first
    candidate's import guard, run against these helpers, fails at its `isdisjoint` assertion.
  - **GREEN.** On the final bytes, the four test modules give 30 passed and 2 skipped (the S2c and
    S2d broker nodes) on 3.12.9 and 3.13.11, with `RuntimeWarning` as an error. The whole
    `c14_x5` directory gives 80 passed and 34 skipped, and every skip is an opt-in guard.
  - **Planted defects.** Each is a passing test that asserts its oracle fails: the fence with no
    epoch check, the step-aside child that exits 1, the step-aside child that settles, the
    fail-closed refusal mapped to step-aside, and the redelivery with no claim gate.
  - **Stale ack.** The takeover test pins the stale delivery acked, the new one not, at its barrier.
  - **Engine mutations.** Each was applied to a disposable copy of `src/` placed first on the import
    path. Each turned the suite red:

    | Mutation of Engine source | Failing tests |
    |---|---|
    | `_classify` drops the exit-0 branch, so a clean step-aside gets a worker frame | 11 |
    | `ClaimGate` admits a finished claim | 2 |
    | `FinishingMessage.ack` skips `finish` | 6 |
    | `InMemoryTopicClaims.finish` ignores the holder | 1 |
    | `reconcile` uses `<=` instead of `<` at `lost_after` | 1 |
    | the worker frame is published without reading the tail | 4 |
    | the tail's terminal frame no longer acks a copy | 1 |
    | `ClaimGate.admit` fails closed on an unreachable bucket | 8 |

    The tail-frame mutation first survived, because the finished claim also refused the copy. The
    adjacent test now removes one guard at a time. A fence that reports released bytes on every
    refusal turns 14 tests red. These mutation runs are recorded from an earlier revision of the
    in-memory tests; this revision does not repeat them.
- **Broker run (historical, partial):** the only broker evidence, bound to its own seal.
  - **Seal.** Base `ef11678cb4e1c3e319e369ae4d14d0501583b938`, exactly these six technical files
    and the previous revision of this ledger: fingerprint
    `7ecaf973a89069bc8763fb836089e4ea25035acbbc49430d75ca9d377b8d3bb3`, composition tree
    `bcb952ec14b487e5d3f876f464939fc6c9e3d4f8`.
  - **Run.** `test_s2c_slow_kv_on_jetstream[1-5]` and `test_s2d_dead_replacement_on_jetstream[1-5]`
    ran once on one pinned NATS 2.10.18 broker bound to `127.0.0.1`: SCALED profile, seeds 1 to
    5, CPython 3.13.11, nats-py 2.16.0, pytest 9.2.0. 10 of 10 passed, with no failure, error or
    skip, in 168.853 s, and the broker shut down cleanly. The run was not repeated.
  - **Limits.** It covers 2 of the 24 M2 schedules under the SCALED profile at that seal. It is
    not EXACT-profile, full M2, PostgreSQL authority or production evidence.
- **Teardown diagnostic (disclosed, not fixed here):** that run's log holds 15 asyncio
  `Task exception was never retrieved` groups, three per S2d seed and none for S2c. Each is a
  subscription iterator that ended with `StopAsyncIteration` after connection teardown. No node
  failed, and no task, process or listener was left. A later diagnosis traced them to production
  worker code: `Worker._serve_subject` (`worker/loop.py:529-548`) creates a message-fetch task it
  does not own, so when S2d's crash seam cancels the second worker, that worker's three fetch
  tasks are never retrieved. It is tracked separately.
- **This revision, on base `de73d5f8`:** only this ledger changed; the six technical files keep
  their sealed blob ids.
  - **Base.** `de73d5f88d9c945b86fc086ea0f64e22a5e7b059` tracks none of the seven paths. Its
    Engine and url4 lock and pyproject files are byte-identical to `ef11678c`.
  - **Engine drift.** Six Engine source files loaded with these tests changed between `ef11678c`
    and `de73d5f8`. `job_env.py` (docstring only), `config.py` and `world/config.py` are reached
    from the six files. `benchmarks/contract.py`, `benchmarks/definition.py` and
    `router_decision.py` are reached only through `tests/conftest.py`. In the broker-free run,
    where the S2c and S2d bodies are skipped, the changed lines that executed are definitions
    evaluated at import (imports, constants, function headers and field defaults); no changed
    function body ran.
  - **No transfer.** The broker run is not repeated on this base, so its result does not transfer
    to this revision's seal.
- **Broker-free checks on `de73d5f8`:** each ran in a sandbox that denies every network operation,
  loopback included, with an emptied environment, on 3.13.11 and 3.12.9:
  - default collection of `tests/qualification/c14_x5`: 114 nodes;
  - opt-in collection (`URL4_CLOUD_X5=1`, SCALED, seeds 1-5, no archive): 146 nodes, among them
    exactly the ten broker node ids above, in the same order; no broker started;
  - the directory: 80 passed, 34 skipped, `RuntimeWarning` as an error;
  - `test_x5_publish.py`: 4 passed, including the exact-file and line-cap guard and both import
    guards;
  - on 3.13.11 only: Ruff check and format on the directory and Pyright on the six files, all
    clean.
- **Gates on `de73d5f8`:** the Engine gates passed on Python 3.12.9 and 3.13.11, and the
  repository gates passed on 3.12.9. The 3.13.11 lane launched the gate runner with 3.12.9
  because the offline cache lacked its 3.13 PyYAML wheel. Ruff, Pyright and pytest ran on
  3.13.11. The layering check also passed when run separately on 3.13.11. The opt-in broker
  tests were not run in either lane.
- **Publication base `61d81b8d`:** the later changes affect the Scoreboard only, including its
  test list. The Engine, URL4, their locks and the Engine and repository gate commands are
  unchanged. The six test files still match the historical seal byte for byte.
- **Deviations/limits:**
  - **Fail-closed outcome.** The `failed` / `router_input_unavailable` frame and settlement come
    from the fake child; no Engine source emits that code yet. Established: the real supervisor
    relays the child's own frame and settlement as exactly one terminal frame and one outcome, with
    no `child_exited` frame or outcome, whether the child exits 1 or 0. Not established: that the
    production runner emits this code.
  - **Authority.** Mint and order are observed on the landed in-memory qualification fence, reached
    through the real launch seam. No production fence exists yet.
  - **Worker internals.** The in-memory tests call the supervisor's `supervise` with hand-made
    deliveries instead of the pull loop. They swap the private launcher and read the worker's
    private id and child map, and the drain case sets the worker's private terminating event. The
    opt-in broker cases run the real pull loop through the M0 worker, with the same swapped
    launcher; only S2c and S2d have run that combination, once, as recorded above.
  - **Publish.** The publish-window schedules stay with the broker run. An unanswered send is mapped
    to `PublishOutcomeUnknown` by the existing `tests/unit/test_run_queue_stream_config.py`.
  - **Claim bucket.** Fail-open on an unreachable bucket is exercised in memory, and on the broker
    only through the frozen claim-bucket path of S2c and S2d; the KV proxy cut is unrun.
  - **Broker fixture.** The thaw order, proxy close, clock bound and upstream frame checks were
    exercised only without a broker: the fixture ran against fake proxies, workers and clock on
    success, every wire fault, a stalled clock and cancellation, and each of ten disposable
    mutants of it was caught. On the broker, it has run only in the S2c and S2d run above.
