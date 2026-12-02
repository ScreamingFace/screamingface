---
ticket: OME-2059
stack: screamingface-engine
status: done
started: 2026-11-29
finished: 2026-11-29
---

# c9-engine-classification-replay-reader — read retained Router classifications

## Intent

Add the dormant Engine reader half of Unit 6 C9 after the Gateway reader. A Router scoring classify
call in replay mode computes the exact Gateway identity, takes its run-scoped occurrence once, sends
only the replay route and decodes recorded scores/errors plus replay accounting. Capture remains
unsupported until the writer leaf, and direct `/classify` / `client.classify` keep refusing capture
and replay. No live classifier fallback, writer, capability or deployment change.

## Scope

- `apps/screamingface-engine/src/screamingface_engine/capture_outcomes.py`: add the classify lane,
  replay path, binding/Attempt headers, exact canonical digest and complete call-key header builder.
- `apps/screamingface-engine/src/screamingface_engine/world/classification.py`: add Router-only
  replay transport/decoder using the existing replay primitives without editing
  `gateway_transport.py`; keep live and direct-mount behavior unchanged.
- `apps/screamingface-engine/src/screamingface_engine/world/gateway_endpoints.py`: bind the Router
  port to live or replay result while preserving failure mapping.
- `apps/screamingface-engine/src/screamingface_engine/world/router_admit.py`: permit replay but not
  capture, and carry optional replay signal accounting into the existing operation record.
- `apps/screamingface-engine/tests/unit/test_router_classification_replay.py` (new): model-free
  wire, identity, accounting, refusal and zero-live tests.
- `apps/screamingface-engine/tests/unit/test_router_admit.py`: split the existing capture/replay
  placeholder so capture remains unsupported and replay reaches preflight/reader.
- This ledger.

No `gateway_transport.py`, Gateway, SDK, schema/public surface, model/migration, capture writer,
capability, config/chart/dependency/lock, deployment or hosted/live path.

## Test plan

- **Identity.** Exact Gateway digest/body/headers. Canonical `router_[1-9][0-9]*`; Attempt 1
  omitted and Attempts 2+ explicit. Sibling bindings, repeated occurrences and Case Attempts never
  cross; physical retries reuse the already allocated key.
- **Success.** Only the frozen-copy classification route is posted. Strict score JSON is unchanged;
  `_aigw` is metadata only. Attempt fact is one Engine attempt, zero upstream and not billed.
- **Accounting.** Missing/malformed, measured-zero and positive captured price references decode
  fail-open. Replay signal numbers equal the original call while current direct spend is zero and
  no unpriced live classification record is emitted.
- **Recorded error/refusal.** Original status/code/permanence preserved; miss/unavailable, old route
  404, non-replay non-2xx and transport exhaustion map to fixed permanent Engine failures; no live
  fallback or second occurrence.
- **Admission/regression.** Scoring capture remains `router_unsupported`; scoring replay reaches
  preflight/reader. Direct `/classify` capture/replay refusal, live classification accounting,
  existing chat/tool identities and C15 result bytes stay unchanged.
- **Negative paths.** Detect omitted binding/Attempt, body-only occurrence, Attempt 1 header, retry
  occurrence advance, live fallback, unpriced replay report, dropped/reference-misread accounting,
  upstream-zero loss, capture admission and direct-mount relaxation.

## Acceptance

- Exact Gateway C9 wire and identity; zero live inference; strict response/error/accounting.
- Capture and direct classify refusal unchanged; no writer or activation.
- Sole prior-test transition is the exact blob pair below; no other prior test changes.
- Focused negative-path coverage and full Engine 3.12/3.13 plus repo gates are green.

## Verification

- **Actual files:** exactly the planned seven paths and no others.
  - Product: `capture_outcomes.py`, `world/classification.py`,
    `world/gateway_endpoints.py`, `world/router_admit.py`.
  - New model-free test: `test_router_classification_replay.py`.
  - Prior-test transition: `test_router_admit.py`
    `c9a2f7e9737f1994d7606b67c2064a6ce7b874ac` to
    `4a56de52d109b2d33e8a255fbc18468a95b9ee34`.
  - This ledger.
- **Gates:**
  - Focused Engine reader, Router, direct classification, replay accounting and occurrence
    regressions: 207 passed on Python 3.12 and 207 passed on Python 3.13.
  - Gateway C9 wire and accounting tests: 61 passed.
  - Full `run_gates.py screamingface-engine --base
    a92980df53016ef7136ee920c97ce27b3d03f8b3 --skip-append-only` on Python 3.12 and 3.13: format,
    lint, type, layering, full pytest and coverage green.
  - `run_gates.py repo --skip-append-only`: all repo gates green. `git diff --check` clean.
  - The append-only check requires a manifest entry for the exact prior-test blob pair above; rerun
    the Engine, repo and pre-push gates without `--skip-append-only` after that entry exists.
- **Negative-path verification:** 15 of 15 variants were detected: binding grammar,
  binding/Attempt digest fields, Attempt 1 header, body-only occurrence, live-path fallback, missing
  replay-header acceptance, dropped price reference, replay unpriced report, dropped attempt
  observer, capture admission, dropped signal accounting, relaxed direct replay refusal, mapped
  control-plane terminal outcomes and unmapped ordinary transport exhaustion.
- **Technical notes:**
  - `gateway_transport.py` remains unchanged; `classification.py` reuses its existing private replay
    primitives in the same order.
  - Control-plane terminal `ResolutionError` codes propagate unchanged with no OperationCall;
    ordinary exhausted transport still maps to permanent `frozen_copy_unavailable` after one
    occurrence allocation and identical retry headers.
  - The direct `/classify` mount and live classification path remain byte/behavior compatible.
  - All new/changed hand-maintained files remain below 450 physical lines.
