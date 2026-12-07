---
ticket: OME-2133   # GitHub #2287; the ticket existed before the work, so none was filed at PR-open
stack: screamingface-engine
status: in_progress
started: 2026-12-07
finished:
---

# runner-demand-live-slots — runner demand counts the runs that live runners report

## Intent

The autoscaler reads about half the running runs (GitHub #2287 / OME-2133), so it keeps too few
runner pods and new runs wait up to 32 min. Each runner publishes its busy slots on a core
NATS subject (a heartbeat); the Engine keeps the reports in memory and sums the live runners'
reports as `running`.
Spec: `docs/spec/2026-12-07-runner-demand-live-slots.md`.

## Planned changes

- Plan: `docs/plan/2026-12-07-runner-demand-live-slots.md` (owner approved, 2026-12-07).
- New: `src/screamingface_engine/runner_slots.py`, `worker/slot_report.py`,
  `adapters/runner_slots_nats.py`.
- Changed: `subjects.py`, `runner_demand.py`, `worker/loop.py`, `worker/metrics.py`, `app.py`,
  `ops.py`, `metrics.py`, `deploy/helm/README.md`, `CHANGELOG.md`.
- No schema change, no migration, no chart value.

## Test plan

- New test files only (no existing test file changes): `tests/unit/test_runner_slots.py`,
  `test_worker_slot_report_publisher.py`, `test_worker_slot_report_wiring.py`,
  `test_runner_demand_reported.py`, `test_runner_slots_listener.py`,
  `test_runner_demand_route_runners.py`, `test_runner_demand_metrics_runners.py`,
  `test_app_runner_slots_wiring.py`, `tests/integration/test_runner_slots_nats.py`.
- Invariants: a report never stops or delays a run; the endpoint never answers a count it did
  not read; with no reports the result equals today's.

## Acceptance

- Spec §7.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned. New source: `runner_slots.py`, `worker/slot_report.py`,
  `adapters/runner_slots_nats.py`. Changed source: `subjects.py`, `runner_demand.py`,
  `worker/loop.py`, `worker/metrics.py`, `app.py`, `ops.py`, `metrics.py`. Also changed, not in the
  plan: one comment in `deploy/helm/values.yaml` (it said that a draining pod's runs count in the
  demand). 9 new test files (8 unit, 1 real-broker); no existing test file changed. No schema
  change, no migration. Also not in the plan: `.github/workflows/screamingface-engine-tests.yml`
  lists the new real-broker test in the conformance job and in its skip check (2 lines), as
  PR #2251 did for its test. Without this the test only skips in CI.
- **Commits:** `fix(engine): count running runs from the runners' slot reports`, then
  `fix(engine): keep the reported running count above the broker's floor` (plan unit 6).
- **Gates:** `run_gates.py screamingface-engine`: ALL GATES GREEN (append-only check, ruff, format,
  pyright, layering, pytest with coverage). An earlier run ended GATE FAILED while files were
  still being edited; its saved output held no failure line, so the failing gate is not known.
  The real-broker tests (`tests/integration/test_runner_slots_nats.py`, 2 tests) passed against
  nats-server 2.10 in Docker (`URL4_CLOUD_TEST_NATS_URL`); without a broker they skip. After
  unit 6: the gates again, all green, and the real-broker tests again (3 passed with
  `test_runner_demand_nats.py`, 0 skipped).
- **Deviations:**
  - Unit 1 was written in the main session, units 2 to 4 by implementer agents, then a design
    review (verdict: accept with fixes). Fixed from the review: four publisher tests that could
    fail on a slow machine (a refresh inside the counted window), a listener that could end for
    good when its connection close raised, the stale chart comment, the counter help text.
  - `RunnerDemand.broker_count` (a property) was added so the route and the gauges share one
    expression.
  - `Worker._reports_at_drain` holds the two drain-time actions; this kept `_claim_loop` inside
    the statement limit with no lint suppression.
  - Not done from the review, by choice: the runner id is not the worker id (two ids per
    process); the listener's run loop repeats the max-deliveries advisor's; no test starts the
    App lifespan with the listener.
- **Review F1 and F2 (owner approved, 2026-12-07; plan unit 6):** with the first rule, demand
  could read lower than before in two cases: (1) a runner that dies with no `gone` report drops
  out after 45 s while its runs are still the broker's for up to 60 s more, and are then
  redelivered; (2) a runner whose first report arrives after the 20 s warm-up. Now
  `running = max(live reported, broker count - draining reported)` and the warm-up is 35 s.
  - Five tests of the first rule changed with the rule, in `test_runner_demand_reported.py` and
    `test_runner_demand_route_runners.py`. Both files are new on this branch; no test file from
    `main` changed. For this reason the unit-6 gate run used `--base origin/main` for the
    append-only check (the default base, `HEAD`, held this branch's first commit).
  - Without a slot report from a draining runner on an old image, the floor counts its runs
    (today's number). Spec section 5 lists this.
