---
ticket: OME-2231
stack: screamingface-engine
status: in_progress
started: 2026-12-22
finished:
---

# engine-prepared-input-fixes -- prepared Router input refusals, fleet drain and permanence

## Intent

Fix three prepared Router input defects in `screamingface-engine` without any database schema
change or migration, and align the `BeginAnswer` docstring with the begin step it describes:

1. Corrupt stored definitions or questions previously read as `router_input_unavailable` because
   integrity verification folded size, digest, and codec into readability and the read channel
   lacked an `invalid` answer. Now an eligible, held, readable input whose bytes fail integrity
   refuses `invalid`, which the run presents as `router_input_invalid` (`permanent=True`).
   Identity, group match, terminal state, supersession, expiry, revocation, tombstone, and hold
   are decided BEFORE calling `_whole`, so ineligible or unreadable reads disclose nothing about
   integrity and hash zero bytes.
2. Mixed fleets previously lost prepared root `GET` outcomes on nodes not advertising
   `router-input-ref-v1`, while unconditionally opening prepared settlement stores on never-enabled
   legacy PostgreSQL clusters would break DB-free ordinary stops and reaps. Now the off-by-default
   `prepared_input_fleet_enabled` (`URL4_CLOUD_PREPARED_INPUT_FLEET_ENABLED`, default `False`)
   switch separates both states cleanly: when `False`, hosted PostgreSQL apps keep the legacy
   DB-free path with zero lookup/markers and fail closed in `install_runs` (`PreparedInputConfigError`)
   if a hosted Runs app advertises `router-input-ref-v1`; when `True`, unadvertised hosted
   PostgreSQL nodes keep settlement, stops, keyed serving, and `GET` sweeps active while admission
   stays closed (`PUT` and prepared `GET` return `400 invalid_request`; prepared `POST /runs` checks
   `client_key` replay/conflict first, then returns `422 invalid_request`).
3. Synchronous prepared root `GET` responses dropped failure permanence (`502 internal_error`
   always reported `permanent: false`). Now `permanent` travels from the child terminal through
   `SettlementWatch`, `CandidateOutcome`, worker supervisor, and `PreparedOutcomes` onto `ErrorInfo`
   and committed `502` frames (`permanent=True` for unavailable/invalid definitions, `False` for
   outages).
4. Keep `Step.RELEASE` pre-begin revocation behavior (`worker.prepared_start.pre_spawn` ->
   `failed(max_deliveries)`) unchanged and align the `BeginAnswer` docstring.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/runs/prepared_authority_rules.py`:
  `Refusal.INVALID`; `ReleaseFacts.readable`; integrity checked last in `release_refusal`.
- `apps/screamingface-engine/src/screamingface_engine/runs/prepared_authority.py`: split
  readability from integrity in `_read`, and call `_whole` only after eligibility passes.
- `apps/screamingface-engine/src/screamingface_engine/prepared_input_wire.py`: `invalid` answer.
- `apps/screamingface-engine/src/screamingface_engine/runner/prepared_input_client.py`: raise
  `PreparedInputInvalid` on an `invalid` answer.
- `apps/screamingface-engine/src/screamingface_engine/world/router_prepared_input.py`: port
  docstrings for the `invalid` refusal.
- `apps/screamingface-engine/src/screamingface_engine/config.py`: explicit off-by-default fleet
  switch `prepared_input_fleet_enabled` (`URL4_CLOUD_PREPARED_INPUT_FLEET_ENABLED`).
- `apps/screamingface-engine/src/screamingface_engine/runs/prepared_inputs.py`:
  `prepared_settlement_store`.
- `apps/screamingface-engine/src/screamingface_engine/runs/prepared_wiring.py` and
  `runs/wiring.py`: `fleet_settlement_store` and `check_fleet_switch` (`runs/prepared_input_serving.py`:
  `PreparedInputConfigError` docstring update).
- `apps/screamingface-engine/src/screamingface_engine/candidate_outcomes.py`,
  `child_protocol.py`, `run_evidence.py`, `runner/main.py`, `worker/supervisor.py`,
  `runs/prepared_outcomes.py`: propagate `permanent` from child terminal to committed frame.
- `apps/screamingface-engine/src/screamingface_engine/prepared_begin.py`: `BeginAnswer`
  docstring.
- Tests and publication metadata: 5 new unit test modules, 2 owner-approved protected test updates
  in `.claude/test-change-approvals/OME-2231.json`, `docs/tasks/2026-12-22-OME-2231-engine-prepared-input-fixes.md`,
  and this ledger. `URL4_CLOUD_ADVERTISED_CAPABILITIES` remains `[]` with zero DDL/migrations.

## Test plan

- Dual-Python (`3.12.9` and `3.13.11`) focused single-process unit tests covering release integrity
  rules, invalid read-channel answers, claim-read eligibility-before-integrity order, fleet switch
  and settlement wiring, permanence propagation, and unchanged base serving/capability/begin tests.
- Repository mirror, layering, pre-push hook, and full Engine gate checks on Python `3.12.9`.
- GitHub Actions CI (`screamingface-engine-tests`, `Mirror status`, `ScreamingFace E2E Replay`, `CodeQL`).

## Acceptance

- Focused tests and full Engine gates pass with `test_prepared_claim_read.py` (`1019b9b4`) and
  `test_prepared_input_wire.py` (`5436564b`) matching `.claude/test-change-approvals/OME-2231.json`,
  `test_prepared_input_serving_wiring.py` unchanged at `f2f16c2b`, zero DDL/migrations, and
  `URL4_CLOUD_ADVERTISED_CAPABILITIES` remaining `[]`.

## Outcome (fill at the end -- required before COMMIT)

- **Actual files:** 17 Engine source files, 5 new Engine unit test modules
  (`test_prepared_release_integrity.py`, `test_prepared_input_invalid_answer.py`,
  `test_prepared_claim_read_integrity.py`, `test_prepared_settlement_wiring.py`,
  `test_prepared_outcome_permanence.py`), 2 owner-approved protected test updates
  (`test_prepared_claim_read.py`, `test_prepared_input_wire.py`), approval manifest
  `.claude/test-change-approvals/OME-2231.json`, task mirror
  `docs/tasks/2026-12-22-OME-2231-engine-prepared-input-fixes.md`, and this ledger (27 files total).
- **Commits:** On branch `OME-2231-engine-prepared-input-fixes`.
- **Gates:** Verified locally via `.claude/scripts/run_gates.py` (`UV_PYTHON=3.12.9`), mirror/layering
  checks, and dual-Python (`3.12.9` / `3.13.11`) focused unit runs.
- **Deviations:** None.
