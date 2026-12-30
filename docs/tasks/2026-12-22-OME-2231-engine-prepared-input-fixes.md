---
id: OME-2231
linear_url: https://linear.app/openmined/issue/OME-2231/fix-prepared-router-input-refusals-explicit-fleet-drain-switch-and
status: In Progress
type: task
priority: high
labels: [screamingface-engine]
parent: OME-1306
created: 2026-12-22
closed:
---

# Fix prepared Router input refusals, explicit fleet drain switch, and error permanence

Fix prepared Router input failure classification, fleet drain wiring, and terminal error permanence
in `screamingface-engine` without schema changes or migrations:

- **Integrity classification and evaluation order (`runs/prepared_authority_rules.py`,
  `runs/prepared_authority.py`, `prepared_input_wire.py`, `runner/prepared_input_client.py`,
  `world/router_prepared_input.py`):** Return `Refusal.INVALID` / `router_input_invalid`
  (`permanent=True`) for corrupt stored definitions or questions while evaluating identity, group
  match, terminal state, supersession, expiry, revocation, tombstone, and hold before `_whole`
  so refused reads hash zero bytes.
- **Explicit off-by-default fleet switch (`config.py`, `runs/prepared_inputs.py`,
  `runs/prepared_wiring.py`, `runs/wiring.py`, `runs/prepared_input_serving.py`):** Add
  `prepared_input_fleet_enabled` (`URL4_CLOUD_PREPARED_INPUT_FLEET_ENABLED`, default `False`).
  When `False`, hosted PostgreSQL apps keep the legacy DB-free path for ordinary `DELETE /`,
  WebSocket stop, and `RunReaper` without stop-marker writes or lookup, and `install_runs` fails
  closed (`PreparedInputConfigError`) if `router-input-ref-v1` is advertised on a hosted Runs
  app. When `True`, unadvertised hosted PostgreSQL nodes keep prepared outcome settlement, stops,
  keyed serving, and GET sweeps active while keeping admission closed (`PUT` and prepared `GET`
  return `400 invalid_request`; prepared `POST /runs` checks `client_key` replay/conflict first,
  then returns `422 invalid_request`).
- **Terminal permanence propagation (`candidate_outcomes.py`, `child_protocol.py`,
  `run_evidence.py`, `runner/main.py`, `worker/supervisor.py`, `runs/prepared_outcomes.py`):**
  Carry `permanent` from the child terminal through worker settlement to committed frames and
  synchronous prepared `GET` `502 internal_error` answers (`permanent=True` for unavailable or
  invalid definitions, `False` for outages).
- **Begin release and protected test transitions (`prepared_begin.py`,
  `tests/unit/test_prepared_claim_read.py`, `tests/unit/test_prepared_input_wire.py`):** Keep
  `Step.RELEASE` pre-begin revocation behavior (`failed(max_deliveries)`) and align the
  `BeginAnswer` docstring; apply owner-approved transitions recorded in
  `.claude/test-change-approvals/OME-2231.json`, add 5 focused unit test modules, and keep
  `URL4_CLOUD_ADVERTISED_CAPABILITIES` dormant `[]`.

Ledger: `docs/work/2026-12-22-OME-2231-engine-prepared-input-fixes.md`.
Branch: `OME-2231-engine-prepared-input-fixes`.
