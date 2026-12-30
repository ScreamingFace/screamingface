---
ticket: OME-2230
stack: screamingface-engine
status: in_progress
started: 2026-12-22
finished:
---

# OME-2230-engine-ws-log-redaction -- Keep the WebSocket ticket out of the uvicorn.error log

## Intent

The Engine's WebSocket URL is `/ws?ticket=<JWT>`, and that ticket is a short-lived capability
credential. uvicorn 0.52.3 writes each WebSocket handshake line (`'%s - "WebSocket %s" [accepted]'`,
the `403` refusal and the `%d` denial-response twin) to the `uvicorn.error` logger with
`get_path_with_query_string(scope)`, and with `--ws auto` (the Engine default) the selected
`websockets-sansio` protocol hands that same logger to `websockets.ServerProtocol`, whose DEBUG
request line repeats the raw target. The App's existing `QueryRedactingFilter` covers
`uvicorn.access` only, so every attach wrote the ticket to the App's log. This change adds a
`uvicorn.error` logger filter that cuts the query from the request target, so the line keeps the
client, the path and the outcome and loses only the query. The target is found by its position
in the four known lines (the second argument of each), whatever its form: an absolute-form target
(`GET http://host/ws?ticket=...`) reaches the upgrade unchanged and is logged as
`http%3A//host/ws?...`, and a `root_path` without a leading slash prefixes the path, so neither
starts with `/`. Any other argument starting with `/` is cut as well, so an origin-form target in a
line uvicorn rewords later still loses its query. `create_app` installs the filter once per process
through the same `install_access_log_filter()` entry point, and `access_log.py` stays a
stdlib-only leaf.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/access_log.py`: add `ERROR_LOGGER` and a
  `WebSocketQueryRedactingFilter` for `uvicorn.error`; `install_access_log_filter()` adds each
  filter to its own logger once, however many Apps the process builds.
- `apps/screamingface-engine/tests/unit/test_access_log_redaction.py`: owner-approved exact-blob
  update (`.claude/test-change-approvals/OME-2230.json`, base blob
  `fe2a8f51f1e990d7cc16f0928fae3c72a515aee7`, approved blob
  `3a2fdbe35bafd617f86104dcb7c72c2989523c20`, lines 132-151 region): the `uvicorn.error`
  WebSocket record is no longer listed as untouched, since redacting it is the fix.
- `apps/screamingface-engine/tests/unit/test_ws_log_redaction.py` (new): unit and synthetic
  end-to-end WebSocket tests.
- Zero DDL, zero migrations, zero changes outside the Engine.

## Test plan

- RED first, against the unchanged module: uvicorn-shaped `[accepted]`, `403` and `%d` records and
  the websockets DEBUG request line on `uvicorn.error` keep their query; then, against an
  origin-form-only filter, the same lines with an absolute-form, unslashed-root-path or bare
  target keep theirs.
- Unit: path, client, method, HTTP version and outcome stay for each target form; a `?` inside
  the path (uvicorn percent-encodes it) is not taken for the query; only the target argument of
  a known line is cut; a record with no path argument and a non-path argument containing `?`
  (first or second argument) are unchanged; a non-string message passes; other loggers are
  untouched; two `create_app` calls install exactly one filter per logger.
- Synthetic end to end, no socket and no network: the Engine's
  `engine_protocol(HttpToolsProtocol)`, the parser it serves with, upgrades origin-form and
  absolute-form `ticket=<synthetic>` requests, and an origin-form one under an unslashed
  `root_path`, into the auto-selected WebSocket protocol against (a) a stand-in app that
  accepts, refuses before accept, or sends a denial response, at INFO and at DEBUG, and (b) the
  real Engine App refusing them; plus a plain `GET /ws?ticket=` on the Engine App. Records on
  `uvicorn.error` and `uvicorn.access` carry zero query values and keep the path and status.
- Engine gates on Python 3.12.9 and 3.13.11 (append-only test check with `OME-2230.json`, ruff,
  format, pyright, layering, full pytest with coverage).

## Acceptance

- No `uvicorn.error` or `uvicorn.access` record of an accepted or refused WebSocket handshake
  carries the query, for an origin-form or absolute-form target and under an unslashed
  `root_path`; each still names the client, the path and the outcome.
- `access_log.py` imports only the stdlib; one filter per logger after repeated `create_app`.
- Engine gates green on both Pythons; the only prior-test change is the approved region above.

## Outcome (fill at the end - required before COMMIT)

- **Actual files:** 6 files total:
  - `apps/screamingface-engine/src/screamingface_engine/access_log.py`
  - `apps/screamingface-engine/tests/unit/test_access_log_redaction.py`
  - `apps/screamingface-engine/tests/unit/test_ws_log_redaction.py`
  - `.claude/test-change-approvals/OME-2230.json`
  - `docs/tasks/2026-12-22-OME-2230-engine-ws-log-redaction.md`
  - `docs/work/2026-12-22-OME-2230-engine-ws-log-redaction.md`
- **Tests:** On branch `OME-2230-engine-ws-log-redaction` off `18868bcdb`: append-only check (`approved OME-2230 test transition: tests/unit/test_access_log_redaction.py`, both engine and repo stacks passed), `ruff check` and `ruff format --check` (`All checks passed!`, `3 files already formatted`), isolated `pyright` (`0 errors, 0 warnings, 0 informations` on modified/added Python files), `check_layering.py` (`LAYERING OK`), single-process focused pytest (`tests/unit/test_access_log_redaction.py tests/unit/test_ws_log_redaction.py`) on Python `3.12.9` (`57 passed in 6.22s`) and Python `3.13.11` (`57 passed in 9.98s`), and repository checks (`test_check_mirror_status.py`, `check_mirror_status.py`, `check_loop_parity.py`, `test_pre_push.py` `23 passed`, `test_fork_workflow_guards.py` `1 passed`, `test_workflow_triggers.py` `10 passed`, `test_run_gates.py` `49 passed`, `git diff --check`) all exited `0`. Full CI workflows (`screamingface-engine-tests`, `Mirror status`) run on the PR.
- **Deviations:** Ledger named `docs/work/2026-12-22-OME-2230-engine-ws-log-redaction.md` with `ticket: OME-2230`, accompanied by `docs/tasks/2026-12-22-OME-2230-engine-ws-log-redaction.md` and `.claude/test-change-approvals/OME-2230.json`.
