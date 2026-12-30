---
id: OME-2230
linear_url: https://linear.app/openmined/issue/OME-2230/redact-websocket-query-strings-on-engine-uvicornerror-logs
status: In Progress
type: task
priority: high
labels: [screamingface-engine]
parent: OME-1306
created: 2026-12-22
closed:
---

# Redact WebSocket query strings on Engine uvicorn.error logs

Redact query strings from WebSocket request targets logged to `uvicorn.error` in
`screamingface-engine` while keeping the client address, method, path, HTTP version, and outcome:

- **`apps/screamingface-engine/src/screamingface_engine/access_log.py`:** Add `ERROR_LOGGER`,
  `_TARGET_MESSAGES`, and `WebSocketQueryRedactingFilter` installed once per process alongside
  `QueryRedactingFilter` by `install_access_log_filter()`. Redact the request-target argument by
  its position in the four `uvicorn.error` WebSocket messages regardless of target form
  (origin-form, absolute-form, unslashed `root_path`, or bare relative target), retain the
  `"/"`-leading fallback for reworded lines, guard `record.msg` with `isinstance(record.msg, str)`,
  and keep `access_log.py` stdlib-only.
- **`apps/screamingface-engine/tests/unit/test_access_log_redaction.py`:** Apply exact-blob
  owner-approved update in lines 132-151 (`fe2a8f51f1e990d7cc16f0928fae3c72a515aee7 ->
  3a2fdbe35bafd617f86104dcb7c72c2989523c20`), recorded in `.claude/test-change-approvals/OME-2230.json`.
- **`apps/screamingface-engine/tests/unit/test_ws_log_redaction.py`:** Add 43 unit and synthetic
  end-to-end WebSocket protocol tests across origin-form, absolute-form, unslashed `root_path`, and
  bare targets at `INFO` and `DEBUG`, including real Engine App `403` ticket-refusal responses,
  non-target `?` preservation, and idempotent installation.
- Zero database schema changes or migrations, and `URL4_CLOUD_ADVERTISED_CAPABILITIES` remains `[]`.

Ledger: `docs/work/2026-12-22-OME-2230-engine-ws-log-redaction.md`.
Branch: `OME-2230-engine-ws-log-redaction`.
