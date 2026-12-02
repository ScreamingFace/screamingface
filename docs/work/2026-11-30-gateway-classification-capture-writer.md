---
ticket: OME-2092
stack: aigateway
status: done
started: 2026-11-30
finished: 2026-11-30
---

# gateway-classification-capture-writer — record classification answers for replay

## Intent

Allow opt-in classification calls to record their response in an open, caller-owned frozen copy
using the same request and call identity as classification replay.

## Planned changes

- Add private capture handling to `apps/aigateway/src/aigateway/routes/classifications.py`.
- Add `apps/aigateway/tests/unit/test_frozen_copy_classification_capture.py`.
- Record behavior and verification in this ledger.
- Mirror the Linear task in `docs/tasks/2026-12-01-OME-2092-gateway-classification-capture-writer.md`.

## Test plan

- Reproduce missing capture for a successful classification, then check exact stored input and key
  using a credential-injecting provider double.
- Cover no header, malformed or refused capture, unavailable storage, HTTP and unexpected errors,
  kept `Retry-After`, and client disconnection. Run both Gateway interpreter lanes and repo gates.

## Acceptance

- Record only the credential-free request snapshot and replay-compatible response/error.
- Match Router binding, attempt, case key and occurrence. Do not store a disconnect.
- Preserve the live response if a capture operation fails. No capture request performs no copy I/O.

## Outcome

- The classification route records the frozen-copy snapshot before authorization can add provider
  credentials. The store uses the full classification call key, including binding and attempt.
- Capture records delivered HTTP errors with their retry hint and records unexpected errors using
  the Gateway's sanitized 500 detail. A disconnected call is not stored. Capture refusals and
  failures preserve the live response.
- RED reproduced the missing capture header on a successful call. The focused classification
  suite passed 121 tests and detected nine capture mutations. Full Gateway gates passed on Python
  3.12.9 and 3.13.11, and repository checks passed. The change includes the classification route,
  its regression tests, this ledger and the task mirror.
