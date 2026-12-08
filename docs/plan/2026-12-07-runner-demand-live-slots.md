---
status: approved   # owner, in session, 2026-12-07
spec: docs/spec/2026-12-07-runner-demand-live-slots.md
ticket: OME-2133
date: 2026-12-07
---

# Plan: runner demand counts the runs that live runners report

Stack: `apps/screamingface-engine`. Worktree: `.claude/worktrees/runner-demand-live-slots`.
One PR. Each unit is TDD: write the failing tests first, then the code.

RULE for all units: no existing test file changes (the append-only gate). New
behaviour goes in new test files. All new constructor parameters are optional and
default to today's behaviour.

## Unit 1. The shared leaf: report codec and table

Files:
- `src/screamingface_engine/subjects.py`: add `SLOT_REPORT_SUBJECT_PREFIX = "url4.runslots"`
  and `slot_report_subject_for(runner_id: str) -> str`; add both to `__all__`.
- NEW `src/screamingface_engine/runner_slots.py` (shared leaf: the worker and the App
  import it; it imports only `subjects` and the standard library).

Contents of `runner_slots.py`:
- `REPORT_INTERVAL_S = 15.0`, `REPORT_EXPIRY_S = 45.0`, `WARMUP_S = 20.0`.
- `@dataclass(frozen=True, slots=True) SlotReport(runner_id: str, busy: int, slots: int,
  draining: bool = False, gone: bool = False)`.
- `encode_report(report) -> bytes`: JSON of `busy, slots, draining, gone` (the id is in
  the subject).
- `decode_report(subject: str, payload: bytes) -> SlotReport | None`: `None` for a
  subject without an id token, bad JSON, a non-object, `busy`/`slots` that are not
  non-negative ints (a `bool` is not an int), or flags that are not bools.
  Missing `draining`/`gone` read as false.
- `@dataclass(frozen=True, slots=True) SlotCounts(live_busy, draining_busy, live_runners,
  draining_runners)` (all int).
- `class SlotReportTable(*, expiry_s=REPORT_EXPIRY_S, warmup_s=WARMUP_S,
  clock: Callable[[], float] = time.monotonic)`:
  - `started() -> None`: the subscription is live from now; clears the reports and
    restarts the warm-up.
  - `stopped() -> None`: the subscription is lost; clears the reports; `counts()` is
    `None` until `started()`.
  - `record(report) -> None`: stores `(report, now)` by `runner_id`; a `gone` report
    removes the entry.
  - `counts() -> SlotCounts | None`: `None` when not started or inside the warm-up;
    else drops entries older than `expiry_s` and sums the rest.

Tests (NEW `tests/unit/test_runner_slots.py`): codec round trip; each malformed
payload reads `None`; table: `None` before `started`, `None` in warm-up, counts after
it; live and draining sums are separate; expiry at 45 s (boundary: 45.0 kept, >45 dropped);
a refresh renews; `gone` removes; `stopped` clears and `started` restarts the warm-up.

## Unit 2. The runner's publisher

Files:
- NEW `src/screamingface_engine/worker/slot_report.py`. Exemplar:
  `worker/deletion_cost.py` (same shape, same invariants, same log rule).
- `worker/metrics.py`: add `slot_report_writes: Counter`
  (`screamingface_engine_worker_slot_report_writes_total`, label `outcome`).
- `worker/loop.py`: wiring.

`SlotReportPublisher(publish: Callable[[str, bytes], Awaitable[None]], *, runner_id: str,
slots: int, writes: Counter, interval_s=REPORT_INTERVAL_S, min_interval_s=1.0, retry_s=5.0)`:
- `notify(busy: int) -> None`: sync, no I/O, cannot raise; stores the count; wakes
  `run` only on a change.
- `set_draining() -> None`: sync; sets the flag once; wakes `run`.
- `async run() -> None`: loop: publish the current state (paced `min_interval_s` after
  the last attempt), then wait for a wake or `interval_s` (`retry_s` after a failed
  publish). Only `CancelledError` leaves it. Nothing is published before the first
  `notify`.
- `async aclose() -> None`: publishes one `gone` report; never raises.
- A failed publish: counter `error`, one WARNING per failure streak then DEBUG; the first
  good publish after a streak logs one INFO.

`worker/loop.py`:
- `Worker.__init__(..., slot_report: SlotReportPublisher | None = None)`.
- `Worker.run`: start the task beside `_start_deletion_cost` (first `notify(len(self._active))`,
  then `asyncio.create_task(run())`, NOT in the TaskGroup); in `finally`, cancel the
  task, await it, then `aclose()`.
- `_report_busy`: `self._slot_report.notify(busy)` ALSO after the drain signal (unlike
  the deletion cost).
- `_claim_loop`, after the loop ends (where the cost task is cancelled):
  `self._slot_report.set_draining()`.
- `run_worker._main`: build it from the control connection:
  `SlotReportPublisher(nc.publish, runner_id=uuid.uuid4().hex,
  slots=settings.run_queue_worker_slots, writes=metrics.slot_report_writes)`.

Tests (NEW `tests/unit/test_worker_slot_report_publisher.py`,
`tests/unit/test_worker_slot_report_wiring.py`; exemplars
`test_worker_deletion_cost_publisher.py`, `test_worker_deletion_cost_wiring.py`,
`test_worker_deletion_cost_drain_stop.py`): first publish after the first notify; a
burst gives one publish of the latest count; the refresh after `interval_s`; the
1 s pace; a failed publish is retried after `retry_s` and logs one WARNING per streak;
`set_draining` publishes `draining: true` and the refresh continues; `aclose` publishes
`gone` and swallows a failure; a publisher that always raises never fails a run
(worker test); `Worker` with `slot_report=None` acts as today.

## Unit 3. Demand from the reports

File: `src/screamingface_engine/runner_demand.py` (imports `runner_slots.SlotCounts`).
- `RunnerDemand`: add `running_broker: int | None = None` and
  `reported: SlotCounts | None = None`; property `running_source -> Literal["runners",
  "broker"]` (`"runners"` when `running_broker is not None`).
- `claimable_demand(readings, reported: SlotCounts | None = None)`: the broker sums as
  today. When `reported` has `live_runners > 0`: `running = reported.live_busy`,
  `running_broker = <broker sum>`. `reported` is stored whenever it is given.
  `claimable` always from the broker readings. With `reported=None` the result equals
  today's object.
- `RunnerDemandSampler.__init__(..., slots: Callable[[], SlotCounts | None] | None = None)`;
  `sample()` reads `slots()` after the bucket readings and passes it on. When the source
  is `runners` and the two counts differ, log the INFO line of spec D4, at most one
  each 60 s (by the sampler's `clock`).

Tests (NEW `tests/unit/test_runner_demand_reported.py`): 16 live busy + broker 4 →
running 16, running_broker 4, demand 16 + claimable; draining busy is not in running;
zero live runners → the broker count, `running_broker is None`; `reported=None` equals
today's object; claimable still uses the broker headroom; the sampler passes the
counts; the differ line logs once in 60 s and not when the counts agree.

## Unit 4. The App's listener, the route and the gauges

Files:
- NEW `src/screamingface_engine/adapters/runner_slots_nats.py`. Exemplar:
  `adapters/max_deliveries.py` (`run` / `_serve` / `aclose`, retry delay 5 s).
  `SlotReportListener(nats_url: str, table: SlotReportTable)`:
  `_serve` connects with `disconnected_cb` → `table.stopped()` and `reconnected_cb` →
  `table.started()`, subscribes to `url4.runslots.*`, calls `table.started()`, then
  records each decodable message. `run` calls `table.stopped()` and closes after each
  `_serve` exit, then sleeps 5 s. A malformed message is dropped (DEBUG).
- `app.py`, `_install_runner_demand_sampler`: when the sampler is installed AND
  `settings.runner == "queue"`, make the table and the listener (lazy import, as
  `_install_max_deliveries_advisor` does), pass `slots=table.counts` to the sampler,
  start the listener task on startup, cancel and close it on shutdown.
  `app.state.runner_slots_listener` / `runner_slots_task` (both `None` when off).
- `ops.py`, `runner_demand`: add the `"runners"` object of spec D4 only when
  `demand.reported is not None`.
- `metrics.py`, `_RunnerDemandCollector`: yield the 4 new gauges only when
  `demand.reported is not None`.

Tests (NEW): `tests/unit/test_runner_slots_listener.py` (a fake connection: records
reports, drops malformed ones, `stopped` on exit); `tests/unit/test_runner_demand_route_runners.py`
(the body with and without counts; the acceptance numbers of spec §7);
`tests/unit/test_runner_demand_metrics_runners.py`; `tests/unit/test_app_runner_slots_wiring.py`
(installed for the queue runner, absent for the others); one real-broker test
`tests/integration/test_runner_slots_nats.py` (publisher → broker → listener → table);
exemplar `tests/integration/test_runner_demand_nats.py` (same broker fixture and skip rule).

## Unit 5. Records

- `deploy/helm/README.md`, section "The signal": the new `running` source, the
  fallback, the `runners` object, the 4 gauges, the deploy order.
- `CHANGELOG.md`, "Unreleased": one entry (OME-2133).
- `docs/work/2026-12-07-runner-demand-live-slots.md`: outcome.

## Unit 6. Floor and warm-up (added after the design review; owner approved, 2026-12-07)

- Review F1. `runner_demand.claimable_demand`: with counts,
  `running = max(live_busy, max(0, broker running - draining_busy))`. `running_broker` is set
  whenever the table gives counts. `RunnerDemand.running_source` is `runners` when a live runner
  reports and `running == live_busy`, else `broker`. The "counts differ" line compares the live
  reported count with the broker's count.
- Review F2. `runner_slots.WARMUP_S`: 20 s → 35 s.
- Tests first, in this unit's own test files (`test_runner_demand_reported.py`,
  `test_runner_demand_route_runners.py`, `test_runner_slots.py`). Five tests of the first rule
  change with the rule. No test file from `main` changes.
- Spec D3, section 5 and section 7; `deploy/helm/README.md`; `CHANGELOG.md`.

## Order and checks

Units 1 → 2 and 3 (independent of each other) → 4 → 5.
Gates, from `apps/screamingface-engine`, once at the end and after any fix:
`python3 ../../.claude/scripts/run_gates.py screamingface-engine`. After the gates:
`uv sync --dev --locked` is NOT needed (no SDK gate run).
A design review follows the build, with the spec as the rubric.

## Not in this plan

- No chart value, no setting, no infra change.
- No change to `adapters/max_deliveries.py` or to the queue's NAK paths (OME-2058).
- No push, PR or Linear change before the owner's word.
