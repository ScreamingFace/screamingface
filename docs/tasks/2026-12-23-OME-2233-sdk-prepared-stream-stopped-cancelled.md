---
id: OME-2233
linear_url: https://linear.app/openmined/issue/OME-2233/map-prepared-router-stream-stopped-terminals-to-cancelled-in-client
status: In Progress
type: task
priority: high
labels: [client-sf, bug]
parent: OME-1306
created: 2026-12-23
closed:
---

# Map prepared Router stream stopped terminals to cancelled in Client SDK

Map a `stopped` terminal frame read from the event stream of a prepared-input `sf.Router` call to
`ExecutionError(code="cancelled", permanent=True)` so it matches the pending root `GET`
`409 cancelled` outcome (`C13`/`C14`):

- **`packages/screamingface/src/screamingface/_engine/inline_router.py`:** Thread
  `prepared=by_reference` into both `_recovered` and `_recorded` (including when the capture
  reader already holds the terminal frame).
- **`packages/screamingface/src/screamingface/_engine/topic_events.py`:** Add
  `recover(..., prepared: bool = False)` and `_terminal_failure(status, *, prepared)`. When
  `prepared` is `True` and `status == "stopped"`, raise
  `ExecutionError(code="cancelled", permanent=True)` with fixed safe may-have-billed text, no HTTP
  status, no frame code or message, and `retryable=False`. Ordinary `stopped` frames and all
  `failed`/`timed_out` terminals remain `execution_failed`.
- **`docs/spec/2026-11-16-router-recipe-extension/contracts-entry.md`:** Amend the C13 failure
  table to document the prepared-call `stopped` row.
- **`packages/screamingface/tests/test_router_prepared_stream_stopped.py`:** Add 12 tests covering
  prepared `202` and `503 start_unconfirmed` streams, capture/replay paths (reader-held and
  post-reader stops), unchanged `failed`/`timed_out`, and unchanged ordinary `stopped`.

Zero changes to existing tests, `packages/screamingface/tests/public_surface_snapshot.json`, the
Engine, or URL4.

Ledger: `docs/work/2026-12-23-OME-2233-sdk-prepared-stream-stopped-cancelled.md`.
Branch: `OME-2233-sdk-prepared-stream-stopped`.
