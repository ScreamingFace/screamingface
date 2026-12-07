---
ticket: OME-1970
stack: screamingface-engine
status: done   # planned | in_progress | done | blocked
started: 2026-12-02
finished: 2026-12-02
---

# engine-blob-refs-default-on — send Case files by blob reference by default in local runs too

## Intent

PR 9 (#2212) flipped the Engine chart's `config.aigatewayBlobRefs` to `true`, so every pod sends
Case files by blob reference. A run with no `AIGATEWAY_BLOB_REFS` env var (`serve --local`, the
local stack, notebooks) still takes the code default, `blob_refs = False`, so a Case over the
inline cap (12,320,768 bytes; EnigmaEval's Case 283 is 20,549,694) is refused at run admission
locally unless the env var is set by hand. This unit turns the default on in the Engine's own
world config (owner, 2 Dec), so local runs send references like the cloud does. A run whose first
upload finds no upload route still falls back to inline, and a reference request keeps today's
cache key (OME-1970 decision 2).

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/world/config.py`: `AigatewaySection.blob_refs`
  default and the `url4.toml` parse default flip to `True`, with a WHY comment.
- `apps/screamingface-engine/src/screamingface_engine/job_env.py`: the `AIGATEWAY_BLOB_REFS`
  docstring says the chart renders `false` by default; update to the current default.
- `apps/aigateway/src/aigateway/core/blob_limits.py`: the stale "blob_refs flag stays off until
  then" comment.
- New test pinning the default: no env var and no `url4.toml` key → references; explicit `false`
  → inline byte for byte.
- Existing tests that relied on the default being off get an explicit `blob_refs=False` /
  `AIGATEWAY_BLOB_REFS="false"` only (no assertion change); any assertion change waits for the
  owner.

## Test plan

- New: a world parsed with no env var and no `blob_refs` key sends a Case picture by reference
  (upload, then a reference part); `blob_refs = false` in the file and `AIGATEWAY_BLOB_REFS=false`
  each send today's inline bytes.
- Run unchanged first: the case-file connector tests, world-config tests, chart tests, golden
  request-shape tests and every test grepping `blob_refs` / `AIGATEWAY_BLOB_REFS`, to list each
  existing test that changes behaviour.

## Acceptance

- A local run with no env var sends Case files by reference; an explicit off still sends inline
  byte for byte.
- Every existing test that changed behaviour is listed; explicit-off edits recorded in
  `.claude/test-change-approvals/OME-1970.json` only after owner approval.

## Outcome (fill at the end — required before COMMIT)

- **Actual files (11 at d449fab38):** as planned (`world/config.py`, `job_env.py`, gateway
  `core/blob_limits.py`, new `tests/unit/test_connector_case_file_refs_default_on.py`, this
  ledger), plus an `AIDEV-NOTE` in `world/connector.py` on the connector's own
  `AigatewayConfig.blob_refs` default (still off; no run takes it, only a connector built
  directly), the approved default-on edit of `test_connector_case_file_refs.py`, three
  explicit-off edits (`test_world_golden_parity.py`, `test_fair_share_fetch_bytes.py`, the
  integration helper `tests/integration/_chat_sdk_stack.py`) and their entries in
  `.claude/test-change-approvals/OME-1970.json` (branch moved to this one, earlier entries kept).
- **Commits:** `feat(screamingface-engine): send Case files by blob reference by default in the
  Engine's world config (OME-1970)`; this ledger in a `docs(screamingface-engine)` commit; the
  approved test edit in a `test(screamingface-engine)` commit.
- **Gates:** 100 Engine test files that load the world config or touch the Case-file paths:
  1,409 total, 1 failed (below) before the approved edit, so 1,409 passed after it; 1,405
  passed on the PR 9 tip before the flip.
  4 inspect files: 9 passed (`--extra inspect`). 9 gateway files reading `blob_limits`: 126
  passed. ruff, ruff format and pyright clean on the touched files. New tests: 2 of 4 red on
  the PR 9 tip, all 4 green here; two hand mutants (each default flipped back alone) each fail
  one new test. mutmut is not set up in this repo, so no mutation-tool count.
- **Deviations:** three existing tests changed behaviour with the default on.
  `test_world_golden_parity.py::test_the_run_path_with_identity_sends_its_recorded_headers_and_body`
  (a reference world adds `X-AIGW-Run-Token` to every call) and
  `test_fair_share_fetch_bytes.py::test_a_gate_bound_run_with_an_https_attachment_reaches_the_model`
  (its stub answers the upload like a chat call) now pass `blob_refs=False`, the owner's
  pre-approved shape, no assertion changed. CI on #2222 then caught a third outside the 100
  files run here: `tests/integration/test_chat_completions_sdk.py::test_picture_parts_reach_model_steps_as_v2_parts`
  (502: its fake gateway answers chat calls only), fixed the same way in the shared
  `_chat_sdk_stack.py` helper; 7 passed across the two files that use it.
  `test_connector_case_file_refs.py::test_the_flag_is_off_unless_url4_toml_or_the_chart_turns_it_on`
  pinned "off by default"; the owner approved its edit on 2 Dec (renamed
  `test_the_flag_is_on_unless_url4_toml_or_the_chart_turns_it_off`, default assertions flipped,
  the file and env cases swapped so every combination stays pinned), recorded in the manifest;
  11 passed in that file after it. Side finding: running the Engine suite in a venv synced with `--extra inspect`
  installs `zstandard`, which adds `zstd` to httpx's `accept-encoding` and fails
  `test_connector_case_file_refs_review.py::test_flag_off_sends_the_request_upstream_main_sends`
  (unrelated to this change; CI runs the inspect lane after the main one).
- **Added after review (owner, 2026-12-03):** PR 9's branch merged in (its turned-inline refusal
  covers this PR's N1; a new test here pins it on a parsed default world: refused by name, one
  upload try, zero chat calls). A replay now sends Case files by reference with one upload anew
  on `blob_unknown` (`gateway_transport._fetch_replay`, new
  `tests/unit/test_replay_sends_case_files_by_reference.py`: 3 of 4 red on the merged tip before
  the change, all green after). An empty `AIGATEWAY_BLOB_REFS=` is a config error, not the new
  default (new test). Default-on run-level twins appended to `test_world_golden_parity.py` and
  `test_fair_share_fetch_bytes.py` (both red with the default flipped back off), so the default
  wire is pinned at run level, not only at connector level; the explicit-off tests stay, since
  the inline path is still supported. The spec gets a dated default-on amendment and its "stays
  off" line fixed; the mirror gets this PR's line and closes OME-1970 here (moved from #2212).
- **Second review of #2222 (owner, 2026-12-04):** a run whose world sends by reference skips
  run admission's inline cap check, so every call of it is now measured before it is sent, its
  text and any file still inline together (`case_file_refs.admission_skipped`,
  `case_file_refs.message_bytes`, `picture_admission.refuse_oversize_call`, which replaces
  `refuse_oversize_inline_call`): a text-heavy Case and a mixed Case on a turned-inline run are
  refused by name instead of meeting the gateway's 413. A replay failure after its occurrence is
  taken (a failed upload, a second `blob_unknown`) is now permanent with its own code, since a
  retry would read the next occurrence (`gateway_transport._post_replay`). New
  `tests/unit/test_reference_run_call_size_check.py` (5 tests) and two appended replay tests:
  the 4 behaviour tests red on the old source, all green after; the other 3 guard what must not
  change. The owner approved one edit on main (PR 9's turned-inline boundary test: its cap now
  includes the call's 55 bytes of text; same assertions), recorded in the manifest. 1,022 passed
  across the 6 touched and related files plus every test importing `case_file_refs`,
  `picture_admission` or `capture_outcomes`; ruff and pyright clean on the touched files.
