---
ticket: OME-2196
stack: screamingface-engine
status: in_progress
started: 2026-12-17
finished:
---

# engine-url-limit-16384 — every Engine route with a URL limit takes up to 16,384 bytes

## Intent

OME-2196: the Engine refused a root `GET /?q=` target above `L = 8,192` bytes (C16, OME-2067).
A grantee could not send compiled routing and ensemble recipes on ZeroBench (five attempts for each
Case) inside that limit. The owners decided on 2026-12-16 (Linear thread of OME-2196) to keep `GET`
for URL4 execution and to double the limit: `L = 16,384` bytes. C16 calls a higher bound a contract
change; that thread is the decision.

The count, the order of the checks and the 414 `uri_too_long` answers do not change. Only the value
changes. The owner decided in session on 2026-12-17 that the new value applies to every route with
this limit, so the direct mounts (`/classify`, `/route-answer`, each model mount;
`job_env.MAX_DIRECT_TARGET_BYTES`) move to 16,384 bytes too. The first build of this unit kept them
at 8 KiB; that was corrected. The two symbols stay separate (C16: two contracts), with one value.
`POST /runs` is unchanged.

The Client SDK holds a copy of each limit for its local checks: `ROOT_TARGET_LIMIT_BYTES` (an inline
`sf.Router` call) and `REQUEST_LIMIT_BYTES` (`sf.classify`, `route_answer` with a named profile).
With the old copies the SDK refuses a call above 8,192 bytes before the Engine sees it, so the
copies move in the same change.

## Planned changes

- Engine `rest/routes.py`: `MAX_ROOT_TARGET_BYTES = 16 * 1024`, its WHY comment, the OpenAPI 414 text.
- Engine `job_env.py`: `MAX_DIRECT_TARGET_BYTES = 16 * 1024`; `rest/mounts.py`: the three texts
  that name the limit; `world/classification.py`: one comment; `README.md`: the `q` is a URL rule.
- Engine prior tests that pin a value: `test_root_target_limit.py`, `test_classification_hosted.py`,
  `test_routing_mount.py`, `test_mount_routes.py`, `test_private_route_denial.py`,
  `test_selector_mounts.py`. One new test pins the direct-mount limit at 16,384.
- SDK `_engine/root_get.py`: `ROOT_TARGET_LIMIT_BYTES = 16 * 1024`; `_engine/direct_get.py`:
  `REQUEST_LIMIT_BYTES = 16 * 1024`; docstrings in `inline_router.py`, `classification.py`,
  `routed_answer.py`, `client.py`.
- SDK prior tests and fixtures: `_inline_router_fixtures.py`, `test_classify.py`,
  `test_route_answer.py`, `test_router_answer_preflight.py` (a comment).
- `public-docs/src/pages/sf-client/api/ClassifyPage.vue`: the size rule and its example.
- One Unreleased entry in each `CHANGELOG.md`; `docs/tasks/OME-2196-engine-url-limit-16384.md`;
  this ledger.
- Not in this change: the dated specs and plans that name 8 KiB (history), the SDK 0.1.11 classify
  diagrams in `docs/diagrams/`, the chart, and the edge configuration in the infrastructure
  repository.

## Test plan

Each test that pins a value is a prior test, so the RED step is its new value. That needs the
owner's approval record (`.claude/test-change-approvals/OME-2196.json`) before the push.

- Root, `test_root_target_limit.py` with `L = 16_384`: `L-1` and `L` go on to the 428 gate; `L+1`
  gets the permanent 414 with `the limit is 16384`; the order of the checks is unchanged; escapes
  count as wire bytes; through uvicorn's pinned httptools parser, in one write and in 1 KiB
  fragments, `L` reaches the App, `L+1` and 65,535 get 414, and 65,536 gets the parser's 400.
- Direct mounts: `/classify` admits 16,374 query bytes and refuses one more with 414;
  `/route-answer` the same at its own path length; a model mount target of 17,000 bytes gets 414;
  an undeclared route still answers as undeclared for a target over the limit.
- SDK: an inline `sf.Router` call of `LIMIT` is sent and `LIMIT + 1` is refused before the mint;
  `sf.classify` sends the largest input that fits for five character classes (16267, 2711, 4066,
  1807, 1355) and refuses one more; `route_answer` the same, with `limit_bytes == 16384`.

## Acceptance

- On the root route and on each direct mount, a target of 16,384 bytes passes the size check and
  16,385 answers 414.
- The SDK sends a call of 16,384 encoded bytes and refuses 16,385 locally, on all three surfaces.
- `run_gates.py screamingface-engine` and `run_gates.py screamingface` are green.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned.
- **Commits:** one commit on the branch `OME-2196-engine-url-limit-16384`:
  `feat(screamingface-engine): raise the URL limit to 16,384 bytes on every route (OME-2196)`.
- **Gates:** RED first, in two steps. Root: with the tests at 16,384 and the code at 8,192, the
  Engine root file and the SDK Router files failed. Direct mounts: 3 Engine cases and 9 SDK cases
  failed in the same way. GREEN after each code change. On Python 3.13,
  `run_gates.py screamingface-engine --skip-append-only` and
  `run_gates.py screamingface --skip-append-only` are all green, and `run_gates.py repo` is green.
  The owner approved the prior-test changes in session on 2026-12-17 (six Engine test files and
  four SDK test files; record `.claude/test-change-approvals/OME-2196.json`). With the record, the
  full `run_gates.py screamingface-engine`, `run_gates.py screamingface` and `run_gates.py repo`
  are green on Python 3.13, the append-only check included.
  A real `serve --local` Engine over a socket: on `/`, `/classify` and `/route-answer`, targets of
  8,193 and 16,384 bytes passed the size check (428 on the root; 400 for an escape that is not
  UTF-8 on the mounts, so no run started), and 16,385 got 414. On the root, 65,535 got 414 and
  65,536 got the parser's 400.
- **Deviations:** the first build kept the direct mounts at 8 KiB; the owner corrected the scope in
  session and the mounts moved too. The first full gate run after that found one more prior test
  with a sized target (`test_private_route_denial.py`, 9,000 bytes), and
  `test_selector_mounts.py` had the same size, so both now use 17,000. The default Python of this
  machine is 3.14.10; on it the Engine pytest gate has two failures that are not from this change
  and pass on 3.13, so the gates ran with `UV_PYTHON=3.13` (CI runs 3.12 and 3.13). The hosted
  edge was not measured: Cloudflare documents a URL limit of 16 KB, so a URL near 16,384 bytes can
  get the edge's answer first.
  After the PR opened, `main` took the SyftHub route (`OME-2135`, PR 2375). The branch was rebased
  on it. One conflict, in the module docstring of `rest/mounts.py`: the result keeps the
  `URL4-Auth-Token` line from `main` and the 16 KiB value. No test file of the approval record
  changed on `main`. One test that `OME-2135` added pinned the old limit with a 9,000-byte input
  (`packages/screamingface/tests/test_source_fetch.py::test_root_path_names_the_label`); it now uses
  17,000. The owner approved this change in session and the record names the file. The gates ran
  again on the new base.
