---
id: OME-2227
linear_url: https://linear.app/openmined/issue/OME-2227/recognize-dormant-router-input-ref-v1-engine-capability
status: In Progress
type: task
priority: high
labels: [screamingface-engine, agentic, autonomous]
parent: OME-1306
created: 2026-12-21
closed:
---

# Recognize dormant router-input-ref-v1 Engine capability

Register dormant `router-input-ref-v1` capability recognition in
`apps/screamingface-engine/src/screamingface_engine/config.py` (`URL4_CLOUD_ADVERTISED_CAPABILITIES`
default remains `[]`, so no capability advertisement or activation occurs in this release):

- Define `ROUTER_INPUT_REF_CAPABILITY_ID = "router-input-ref-v1"`, add it to
  `RECOGNIZED_CAPABILITY_IDS`, and bind it in `_CAPABILITY_DEPENDENCIES` to require
  `ROUTER_CAPABILITY_ID` (`router-v1`) on both environment and settings validators.
- Add unit coverage in
  `apps/screamingface-engine/tests/unit/test_router_input_ref_capability_config.py` for config and
  prepared-input store constant parity, dormant `[]` default, lexically sorted
  `GET /v1/capabilities` output when explicitly configured with `router-v1`, startup refusal
  naming `router-input-ref-v1 requires 'router-v1'` when `router-v1` is absent, and near-variant
  and duplicate guards.
- Apply owner-approved transitions in
  `apps/screamingface-engine/tests/unit/test_router_capabilities_config.py` and
  `apps/screamingface-engine/tests/unit/test_prepared_input_wiring.py` under
  `.claude/test-change-approvals/OME-2227.json`, leaving `tests/unit/test_rest_capabilities.py`
  and `runs/` unchanged.

Spec: `docs/spec/2026-11-16-router-recipe-extension/contracts.md` (`OME-1306 spec C12`).
Plan: `docs/plan/2026-11-16-router-recipe-extension.md` section 10.
Ledger: `docs/work/2026-12-21-OME-2227-engine-dormant-router-input-ref-capability.md`.
Branch: `OME-2227-engine-dormant-router-input-ref-capability`.
