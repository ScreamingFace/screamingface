---
id: OME-2207
linear_url: https://linear.app/openmined/issue/OME-2207/add-engine-c3-prepared-question-pair-dispatch-bounded-code-exclusion
status: In Progress
type: task
priority: high
labels: [screamingface-engine, autonomous, agentic]
parent: OME-1306
created: 2026-12-19
closed:
---

# Add Engine C3 prepared-question pair dispatch, bounded_code exclusion, and lease parity

Add the offline Engine C3 prepared-question pair dispatch, `bounded_code` upstream exclusion, and
prepared-lease parity in `apps/screamingface-engine`:

- Exclude internal `router_input_unavailable` and `router_input_invalid` from upstream-row
  `bounded_code` folding in `world/router_evidence.py` (`upstream_error`) while preserving
  existing error-code mapping and case folds.
- Record `Declaration.prepared = True` only for verified prepared definitions, return sorted
  `prepared_rows()`, and align prepared-definition snapshot parity including failed attempts in
  `world/router_definition_set.py` / `world/router_steps.py`.
- Harden `world/router_spec_ref.py` and `world/router_definition_set.py` so over-limit (`> 65,536`
  UTF-8 bytes) claim detection classifies only decodable root-level `schema ==
  "screamingface.router-spec-ref.v1"` claims with bounded non-recursive root scanning, keeping
  ordinary oversized inline `router-spec.v1` envelopes on their standard manifest/ADMIT
  lifecycle.
- Add standalone prepared-question pair handoff and isolated authority lifecycle
  (`world/router_prepared_input.py`, `world/router_prepared_run.py`, `world/router_question.py`,
  `world/router_answer.py`, `world/router_admit.py`, `world/gateway_endpoints.py`,
  `runner/executor.py`, `runner/main.py`) preserving the `16,384` vs `16,385` UTF-8 cap,
  capture/replay invariants, and phase isolation. Authorities use in-process test doubles only;
  mTLS transport remains separate.
- Add offline unit coverage across `tests/unit/test_router_*`.

Spec: `docs/spec/2026-11-16-router-recipe-extension/` C2, C3, C4, C11, C14.
Plan: `docs/plan/2026-11-16-router-recipe-extension.md` section 10.
Ledger: `docs/work/2026-12-19-engine-prepared-question-pair.md`.
Branch: `OME-2207-engine-prepared-question-pair`.
