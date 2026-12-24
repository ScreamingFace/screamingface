---
id: OME-2225
linear_url: https://linear.app/openmined/issue/OME-2225/add-engine-prepared-router-input-nats-delivery-stop-controls-and
status: In Progress
type: task
priority: high
labels: [screamingface-engine, agentic, autonomous]
parent: OME-1306
created: 2026-12-21
closed:
---

# Add Engine prepared Router input NATS delivery, stop controls, and cleanup

Implement NATS core prepared-input request/reply delivery, HTTP/WebSocket stop controls, and
cleanup in `apps/screamingface-engine` (0 DDL; `router-input-ref-v1` remains unadvertised):

- Implement App-held HMAC grant signing (`Settings.prepared_input_grant_key` via
  `URL4_CLOUD_PREPARED_INPUT_GRANT_KEY`, failing closed when empty/unset and never passed to
  worker environments or added to the Helm chart in this release) and core NATS request/reply
  delivery (`max 1 MiB` payload, direct raw-byte wire frames) with `zstd` compression boundaries
  and compiled definition caching / serving modules (`prepared_input_serving.py`,
  `adapters/prepared_input_nats.py`, `runner/prepared_input_client.py`).
- Enforce three-stage `t_read` cutoff across PostgreSQL savepoint recheck/rollback (`_release`),
  App post-commit remaining-budget gating (suppressing wire bytes with an empty `expired` reply
  while preserving the durable `granted` decision row), and worker handoff cutoff bounded by the
  canonical positive request-start budget and read timeout.
- Close the admission-vs-ordinary-stop race after live topic lookup, reserve `>= 20%` of usable
  Runs pool capacity (accounting for the active `LISTEN` connection) for non-marker stops, enforce
  an atomic non-overshooting global 4,096 unused-marker ceiling with computed `Retry-After`
  (`ceil`), enforce per-App 2 concurrent unused-marker transactions per verified caller, retain
  signed `exp` / `exp + 3600` marker bounds (failing unconfirmed on missing `exp`), keep
  admitted and live ordinary stops uncharged with zero queue stop/purge calls on refusal, and
  settle unread stops upon confirmed stop settlement (`adapters/queue_runner.py`,
  `rest/stopping.py`, `ws/bridge.py`).
- Implement bounded cycle-keyset sweeps preventing starvation under continuous arrivals plus
  orphan cleanup without modifying `0005` DDL (`runs/prepared_get_sweep.py`, `runs/store_expiry.py`).
- Keep durable cross-replica/restart 256-marker-per-caller accounting in a follow-up additive
  migration (`0006`) ahead of capability activation, and update
  `apps/screamingface-engine/tests/unit/test_catalog_wiring.py` under
  `.claude/test-change-approvals/OME-2225.json`.

Spec: `docs/spec/2026-11-16-router-recipe-extension/` (`OME-1306 spec C14`).
Plan: `docs/plan/2026-11-16-router-recipe-extension.md` section 10.
Ledger: `docs/work/2026-12-21-OME-2225-engine-prepared-router-inputs-transport.md`.
Branch: `OME-2225-engine-prepared-router-inputs-transport`.
