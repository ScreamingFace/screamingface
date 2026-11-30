---
ticket: OME-2067
stack: screamingface-engine
status: done
started: 2026-11-29
finished: 2026-11-30
---

# engine-root-target-limit — the Engine refuses a root `GET /?q=` target above 8,192 bytes

## Intent

C16 of the Router Recipe extension bounds the request target of a root `GET /?q=` at
`L = 8,192` bytes of the final origin-form `path?query`, inclusive. The Engine answers a larger
target with a sanitized 414 `uri_too_long` problem after authentication and the selector refusal,
and before any application processing: the runner-availability 503, `q` validation, `Prefer`
parsing, the subscriber 428, topic claim and scheduling. The count is taken over the raw ASGI
scope, never over the decoded `q`. The limit is qualified only for the httptools parser, so every
Engine server built by the CLI pins `http="httptools"`; h11 and `auto` are not qualified.

`POST /runs`, the direct mounts and their own limits are unchanged.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/cli.py`: `_run_server` builds its
  `uvicorn.Config` with `http="httptools"` (the chart command and `serve --local` share it).
- `apps/screamingface-engine/src/screamingface_engine/rest/routes.py`:
  - `MAX_ROOT_TARGET_BYTES = 8 * 1024`, a symbol distinct from `job_env.MAX_DIRECT_TARGET_BYTES`;
  - `_root_target_bytes(scope)`: `len(raw_path)`, less `len(root_path)` once when `root_path` is a
    non-empty prefix of `raw_path`, plus `1 + len(query_string)` for a non-empty query; a scope
    with no `raw_path` counts the route path `/` as 1 byte;
  - `_refuse_oversized_target(scope)`: the 414 problem, with counts only in its detail;
  - `start_run` calls it between `refuse_selector` and `_deps`, inside the accept span;
  - a 414 entry in `_START_RESPONSES`.
- New `apps/screamingface-engine/tests/unit/test_root_target_limit.py`.
- `apps/screamingface-engine/tests/unit/test_cli_server_drain.py`: three parser-pin tests appended
  to this prior test file, an approved addition that changes no existing line.
- This ledger.
- Not in this change: the C16 contract text in `docs/spec/2026-11-16-router-recipe-extension/`.

## Test plan

New tests, plus three tests appended to the prior `test_cli_server_drain.py`; no existing test
line changes.

- The server the CLI builds is configured with `http == "httptools"`; that value loads uvicorn's
  `HttpToolsProtocol` with an empty `root_path`; without `httptools` (and with uvicorn's httptools
  module evicted) the load fails closed with `ModuleNotFoundError` instead of falling back to h11.

- `L-1` and `L` with a valid capability, `Prefer: respond-async` and no subscriber answer 428
  with nothing scheduled; `L+1` answers 414 `application/problem+json`, `code: uri_too_long`,
  `permanent: true`. With no job runner, `L` answers 503 and `L+1` answers 414, so the check
  precedes `_deps`. The accept span ends refused with status 414. `GET /` documents 414 in
  OpenAPI. Status and body are asserted, never the reason phrase.
- At `L+1` a missing, expired or invalid capability answers 401, never 414.
- `_root_target_bytes` over synthetic scopes: `GET /` counts 1; a non-empty query counts
  `1 + len(query_string)`; no `raw_path` counts 1; a `root_path` prefix is removed once; a
  non-prefix `root_path` is not removed. Through the App, a `q` whose decoded length is far below
  `L` but whose raw length exceeds `L` (multibyte `%XX`, `%25`, `+`) answers 414.
- A sentinel in `q` is absent from the 414 body, the `uvicorn.access` and `uvicorn.error` records
  and the accept span attributes.
- Raw request bytes through uvicorn's own `HttpToolsProtocol`, in one write and in 1 KiB
  fragments: a 65,535-byte target reaches the App; 65,536 gets 400 with zero App calls and no
  sentinel in `uvicorn.error`.
- `MAX_ROOT_TARGET_BYTES == 8192`; with `job_env.MAX_DIRECT_TARGET_BYTES` patched to 1, a root
  target of `L` is still not refused for size.

## Acceptance

- All tests above pass on Python 3.12 and 3.13.
- The Engine stack gates and the repo stack gates are green, including the append-only check.
- No existing prior test line changes; the one prior file gains only the three parser-pin tests.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, five paths: `cli.py`, `rest/routes.py`, the new
  `tests/unit/test_root_target_limit.py` (33 cases), the prior `tests/unit/test_cli_server_drain.py`
  (three tests appended, 9 cases in all) and this ledger. No other file changed.
- **Commits:** none yet; the change is an uncommitted candidate for review.
- **Gates:** RED first: on the unchanged code 21 of the 33 new cases failed (`L+1` answered 428,
  503 or 400 instead of 414; the count and the constant did not exist; OpenAPI had no 414) and the
  12 controls passed (`L-1` and `L`, 401 precedence, the selector refusal, the parser ceiling, the
  direct-mount isolation). Of the three parser-pin tests, the pin and the fail-closed load failed
  (the server was built with `auto`, which falls back to h11 without httptools) and the httptools
  load passed. GREEN: the 42 cases of the two files on Python 3.12.9 and 3.13.11.
  `run_gates.py screamingface-engine` green on Python 3.13.11, including the append-only check,
  which accepts the appended parser-pin tests with no recorded approval. Over the current main
  with these five paths, the same gate commands are green on Python 3.13.11 (13635 passed, 577
  skipped, coverage 96.58%) and on Python 3.12.9 (13634 passed, 578 skipped, coverage 96.58%;
  ruff, format, pyright and layering clean). `run_gates.py repo` green; its six scripts also pass
  on 3.12.
- **Deviations:** `rest/routes.py` was already over 450 lines (926) and grows to 974 within the
  start route's own request validation. The parser-pin tests (the configured `http`, the
  httptools load and the fail-closed load) are an approved addition to the prior
  `tests/unit/test_cli_server_drain.py`: 36 added lines, no existing line changed. The C16
  contract text is not edited here. An unrelated worker-claim test
  (`test_a_cancel_acked_during_a_slow_respond_is_still_enacted`) hung once in a full run under host
  load; the rerun was green, and the test passes alone.
