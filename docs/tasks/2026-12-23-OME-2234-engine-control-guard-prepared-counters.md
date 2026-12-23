---
id: OME-2234
linear_url: https://linear.app/openmined/issue/OME-2234/guard-exited-child-worker-stop-and-add-prepared-terminal-counters
status: In Progress
type: task
priority: high
labels: [screamingface-engine, bug]
parent: OME-1306
created: 2026-12-23
closed:
---

# Guard exited-child worker stop and add prepared terminal counters

Fix an exited-child worker crash on `url4.runctl.*` stop requests and add two label-free
Prometheus counters for prepared root `GET` outcomes and terminal appends (`C14`) in
`screamingface-engine` with zero database schema changes or migrations:

- **Shared worker terminate guard (`worker/loop.py`):** Extract `_terminate_child(proc)` (skip
  when `proc.returncode is not None`; suppress `ProcessLookupError` on `proc.terminate()`), used
  by both `_handle_control` and `_drain`. When a stop lands for an exited-but-unreleased child,
  `_handle_control` replies `b"ok"` with no signal and no `self._cancelled` mark so
  `ProcessLookupError` never escapes into the worker's shared `TaskGroup` and the exit keeps its
  own classification.
- **Label-free prepared terminal counters (`metrics.py`, `app.py`, `ports.py`,
  `adapters/jetstream.py`, `adapters/queue_runner.py`, `runs/prepared_outcomes.py`,
  `runs/prepared_stops.py`, `runs/prepared_wiring.py`):** Add scrape-time `CounterMetricFamily`
  metrics via `_PreparedCollector` (absent while unwired, zero `prometheus_client` imports
  outside `metrics.py`):
  - `screamingface_engine_prepared_proposal_unbound_total` (`PreparedOutcomes.unbound_proposals`),
    counted only after both store answers when a proposal with an `admission_id` finds no
    committed kind.
  - `screamingface_engine_prepared_terminal_mismatch_total` (`PreparedStops.terminal_mismatches`),
    fed via `JetStreamPublisher.append_next(..., on_terminal=)` reusing the existing tail read
    before `TERMINAL_PRESENT` (no second tail read, no fifth `AppendOutcome`, `timed_out`
    normalized to `failed`).
- **Tests:** Add 6 new unit test modules under `apps/screamingface-engine/tests/unit/`. Zero
  existing test files modified, zero DDL/migrations touched, and
  `URL4_CLOUD_ADVERTISED_CAPABILITIES` remains `[]`.

Ledger: `docs/work/2026-12-23-OME-2234-engine-control-guard-prepared-counters.md`.
Branch: `OME-2234-engine-control-guard-prepared-counters`.
