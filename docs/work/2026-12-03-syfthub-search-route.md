---
ticket: OME-2135, OME-2136, OME-2137, OME-2139, OME-2152, OME-2155, OME-2156   # OME-2155/2156 = D16, built 2026-12-09 (U8 to U11); epic OME-2134 (proposed 2026-12-07; Kevin's answer pending); OME-2139 = url4; OME-2152 = sf client; OME-2138 = infra egress
stack: screamingface-engine, url4, screamingface (client SDK), public-docs
status: in_progress   # planned | in_progress | done | blocked
started: 2026-12-03
finished:
---

# syfthub-search-route — a url4 route that queries Syft Spaces with the SyftHub SDK

## Intent

Let a url4 expression query a set of Syft Spaces (first use: news sources) through the Engine. The
run process uses `syfthub-sdk` 2.x and returns the documents as one string. Payments are out of
scope. The caller supplies the SyftHub token in a header beside the expression (url4 Spec H,
section 31). Spec: `docs/spec/2026-12-03-syfthub-search-route.md` (revision 3, approved by the
owner on 2026-12-05). Plan: `docs/plan/2026-12-05-syfthub-search-route.md`. Worktree
`.claude/worktrees/syfthub-route`, branch `syfthub-route`, base origin/main `10b9ff902`.

## Planned changes

- U1 the route, U2 the credential lane, U3 chart values, U4 docs (plan section 3).
- Dependency `syfthub-sdk==2.0.0rc1` added to `pyproject.toml` and `uv.lock` (2026-12-05).
- Build: the tiered build (run 1 = U1; run 2 = U2, U3, U4).
- U5 (2026-12-07, owner decision A10, spec D14 revision 5): a model call that can hold text of
  the route does not use the shared caches of aigateway. U6: `packages/url4` gives each call
  the label of the routes that its input can derive from. Built in the main session, with one
  design review.
- U7 (2026-12-08, owner decision A12, spec D15 revision 6): the chat calls of the `sf` client
  take `source_tokens={host: token}` and send the `URL4-Auth-Token` header. Built in the main
  session, with one design review. Sub-issue: `OME-2152` (filed on 2026-12-08 on the owner's word).
- U8 and U9 (2026-12-08, owner decisions A13 to A21, spec D16 revision 7): a source value in
  the recipes of the `sf` client, `source_tokens` on `sf.evaluate` and `recipe.chat`, and the
  Engine side of a benchmark run with a source. The owner approved D16 on 2026-12-08 ("do it"). The plan has the units U8 to U11 (fifth
  amendment, PD28 to PD47). The owner approved the plan on 2026-12-08 ("plan approved. go
  ahead"), and U8 to U11 were built on 2026-12-08 and 2026-12-09 (see Outcome). Sub-issues:
  `OME-2155` (Engine) and `OME-2156` (client), filed on 2026-12-08 on the owner's word ("yeah, do
  it all") with the Linear CLI. The text of `OME-2134` has the new scope ("IT is in this epic").
- D17 (2026-12-10, owner decisions A23 to A26, spec revision 8): after a review of the epic
  report, the surface of the `sf` client changes. The token goes in `sf.connect("syfthub",
  api_key=...)` and the keyword `source_tokens` goes away; the value is `sf.DataSource` with the
  id `syfthub/owner/slug`; `query=` accepts a model; the one marker is `sf.REQUEST` (the request
  of the run) and `sf.INPUT` goes away. The Engine route, the header and the compiled forms
  stay. The owner answered the three open points on the same day (A27 to A29): a default prompt
  for a query model, a refusal of a stage that nothing reads, and no Engine change for the Hub
  host (a default and a setting in the client). The plan has the units U12 to U15 (sixth
  amendment, PD48 to PD63). The owner approved the plan on 2026-12-10 ("plan approved"), and
  the build of U12 to U15 started on that day.

## Test plan

- Plan section 3: SR-1 … SR-24, SC-1 … SC-35, CH-1, CH-2, DOC-1, the url4 tests of U6, and
  ST-1 … ST-12 of U7. All offline (`FakeHub`, and the mock Engine of the client tests).

## Acceptance

- All tests of the plan pass, the Engine gates are green, and the design review has no open
  finding.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** new `source_credentials.py`, `world/syfthub_source.py`,
  `runs/migrations/0004_run_source_credentials.py`; changed `request_scope.py`, `job_env.py`,
  `error_text.py`, `ports.py`, `scheduling.py`, `runner_queue.py`, `local.py`,
  `adapters/{queue_runner,inprocess}.py`, `runner/main.py`,
  `rest/{routes,mounts,chat_completions,chat_errors,chat_openapi,runs,runs_boundary}.py`,
  `runs/{models/run,records,store,store_driver,driver}.py`,
  `world/{config,connector,factory,gateway_transport}.py`, `catalog/port.py` (comment text);
  chart `values.yaml`, `values.schema.json`, `templates/configmap-runner-env.yaml`; Engine
  `README.md`; `pyproject.toml`, `uv.lock`; 16 new test files `tests/unit/test_syfthub_*.py`
  and `test_chart_render_syfthub.py`. U5 (revision 5): new `world/source_flow.py`; changed
  `source_credentials.py`, `world/gateway_transport.py`, the README; new
  `tests/unit/test_syfthub_request_cache.py`. U6, in `packages/url4`: new
  `src/url4/dag/upstream.py`; changed `src/url4/dag/executor.py`,
  `src/url4/dag/nodes/iteration.py`, `src/url4/dag/attachments.py`,
  `src/url4/dag/_materialize.py`, `src/url4/peer/_inprocess.py`, `src/url4/peer/_dispatch.py`,
  `src/url4/__init__.py`, `ARCHITECTURE.md`; new `tests/unit/test_upstream_routes.py`. U7, in
  `packages/screamingface`: new `src/screamingface/_inference/source_auth.py`; changed
  `_inference/request.py`, `_inference/calls.py`, `_inference/transport.py`, `inference.py`,
  `chat.py`, `pyproject.toml`, `uv.lock`, `README.md`, `CHANGELOG.md`; new
  `tests/test_model_inference_source_tokens.py`. Also `public-docs`
  (`src/pages/sf-client/api/ChatPage.vue`, one table row), the Engine README (one sentence) and
  the Engine test `test_syfthub_lane_chat.py` (SC-35).
- **Commits:** none yet (waits for the owner's word).
- **Gates:** 2026-12-08 (after U7 and its design review), all green.
  Engine: ruff check, ruff format, pyright (0 errors), layering, pytest 14874 passed, 714
  skipped, coverage 96.71%. Client SDK (`packages/screamingface`): `uv lock --check`, ruff check,
  ruff format, pyright (0 errors), pytest 10761 passed, 54 skipped, coverage 97.09%. url4 was
  not changed on 2026-12-08; its last run is of 2026-12-07: ruff check, ruff format, pyright (0
  errors), pytest 3742 passed, 17 xfailed, coverage 98.91%. `helm lint` green (2026-12-06). The
  Postgres parameter of the new Run row tests did not run locally (no server); CI runs it.
  `public-docs` has no test runner; the two SDK tests that read it pass. Its lint and type
  check did not run (no `node_modules` in this worktree).
- **Existing tests changed (the new field made each change necessary):** `_fakes.py`,
  `test_queue_admission.py`, `test_answer_seed_threading.py`, `test_cache_policy_threading.py`,
  `integration/test_run_control_resilience.py`, `integration/test_e2e_compose_flow.py` (fakes
  with a fixed `schedule` signature); `test_deploy_time_chart_contract.py` (two new deploy-time
  names); `test_url4_executor.py` (allow-list entries for `world/syfthub_source.py` and
  `world/source_flow.py`); `test_terminal_error_detail.py` (the seven `syfthub_*` codes in the
  pinned list of public engine codes); in url4, `tests/unit/test_hygiene_ratchets.py` (the
  pinned count of public names of `url4`, 61 to 62); in the client SDK,
  `tests/test_model_inference_params.py` (`chat_headers` has one more required keyword) and
  `tests/test_model_inference_readme.py` (one more code block and two phrases in the README
  section).
- **Deviations:**
  - Spec D2 amended: the owner part and the slug part cannot be `.` or `..` (build review).
  - The seven `syfthub_*` codes are in `error_text.ENGINE_ERROR_CODES`, so the sync run route
    shows the code and the message to the caller. Each message is fixed text plus the caller's
    source id or an SDK reason word.
  - The handler has no I/O slot code (plan PD15). Spec F11 is not exact for a handler that
    makes its own HTTP calls.
  - A stored credential that cannot be read starts the Candidates without a credential and logs
    a warning with the Run id only (build decision; the Engine writes the column itself).
  - A header with an explicit default port (`host:443:<payload>`) does not match the Hub host
    and gives `syfthub_credential_missing` (plan PD6).
  - The new queue key does not change `SPEC_VERSION`. Deploy order: workers first, then the App.
  - Spec amended two times on 2026-12-07 (owner decision A10). Revision 4 had the rule for each
    run (`scheduling.source_cache_policy`, plus a refusal in the route). Revision 5 replaces it
    on the owner's word ("in this epic now"): the rule is for each call. url4 gives each call
    the routes that its input can derive from, and the Engine turns the cache off only for a
    call that has `/syfthub` there. The per-run code is removed; no code
    `syfthub_request_cache_unsupported` exists. The route name constant is in
    `source_credentials.py`.
  - The work now has a second landing, `packages/url4`. Its sub-issue is not filed (owner's
    word needed; spec N9).
  - The web search (Tavily) retrieval cache is not in the rule. The U5 review of revision 4
    named it as an exposure, and a draft of revision 5 turned it off. The design review of
    revision 5 showed that its key has the caller's account (aigateway Q30), so the draft code
    was removed (spec N8).
  - Design review of revision 5, three fixes in url4: a list that url4 fetches before the run
    starts keeps its routes (M1); a run reads the label of its starter one time, and rows are
    apart, so the label does not depend on timing (S1); a handler that is called directly gets
    a label of its own. The second review accepted the design with two fixes, both done: the
    row test now has two rows and fails without the row change, and a fetch that url4 makes
    before the run starts reads the label of the code that started the run.
  - The chat rule (spec N7, owner decision A11, 2026-12-07): in a chat turn whose recipe names
    the route, each model call skips the cache. Changed `world/source_flow.py`
    (`private_source_turn`) and `world/chat_turn.py`; tests SC-30 to SC-34. The new tests fail
    when the rule is switched off (checked by a mutation). One design review
    (ACCEPT-WITH-FIXES), fix done: a data reference whose path has a `$` can call the route at
    run time, so it counts as the route (SC-34; new `relative_references` in
    `benchmarks/expression_routes.py`).
  - U7 (spec D15, owner decision A12, 2026-12-08): `client.chat` and `sf.chat` take
    `source_tokens={host: token}` and send the `URL4-Auth-Token` header. `recipe.chat` and
    `sf.evaluate` do not take it. The mutation check: with the header line of `chat_headers`
    removed, six ST tests fail. One design review (ACCEPT-WITH-FIXES, no MUST), fixes done:
    ST-10 now reads the value with the header parser of the Engine; `chat_headers` requires the
    keyword; the pin has its place in the list and exact wording. Not done from the review, by
    choice: a test that compares the version of the copied pin with the Engine pin (the comment
    states the order), and a narrower host check (the Engine is the authority).
  - The gates of the client SDK found a gap of the earlier units: the `[runtime]` extra and the
    dev group of `packages/screamingface` had no `syfthub-sdk`, so `test_runtime_extra_parity`
    and five tests of `test_router_llm_prompt.py` failed. The pin is now in the two places
    (plan PD27).
  - The sub-issue for `packages/screamingface` is `OME-2152`, filed on 2026-12-08 on the owner's
    word, with the Linear CLI (the Linear MCP was not signed in). The text of `OME-2134` has the
    client part and a new approval point 6. The owner accepted the name `source_tokens` and the
    status 502 of spec N11.
  - U8 (spec D16.2 and D16.6, plan PD28 to PD31, sub-issue `OME-2155`, 2026-12-08): built with
    the tiered build, in `apps/screamingface-engine` only. The first checks passed with no
    production change: the judge call that reads an answer made from source text has the cache
    off (SB-1; SB-2 is the control), the Engine runs a `sf.Concat` block with a source member
    (SB-5), and it runs an optional source member with a quorum (SB-6). Code: the envelope rule
    (`world/syfthub_source.py::_query_text`), the run stop (`note_source_refusal` and rule 1b in
    `world/refused_key_stop.py`; `KeyRefused` has a `code`; `key_refusal_as_url4_error` keeps
    it), the capability id `syfthub-source-v1` (`config.py`), and the two credential codes in
    `source_credentials.py` (one place for the route and the stop). New test files:
    `tests/unit/_syfthub_benchmark.py` (shared helper), `test_syfthub_benchmark_candidate.py`,
    `test_syfthub_run_stop.py`. Existing test files with new tests only, no existing test
    changed: `test_syfthub_route.py` (SR-25 to SR-29), `test_syfthub_lane_chat.py` (SC-36),
    `test_router_capabilities_config.py` (CAP-1, CAP-2). The mutation checks: without the
    envelope function the SR tests fail, and without the `note_source_refusal` calls SB-14 and
    SB-15 fail. Gates: ruff, format, pyright and layering clean; 14946 passed, 715 skipped,
    coverage 96.71%. One design review (ACCEPT-WITH-FIXES, 13 findings, no STRUCTURAL), 11 fixed.
    Not fixed, for the owner: (F5) rule 1b also stops the run when the Case failed for a
    different reason and an optional source of the Case met a credential refusal, so the stop
    names the credential and not the other failure; (F12) nothing checks that a fleet that
    advertises `syfthub-source-v1` also has the Space setting (the plan keeps the id as a claim
    of the operator).
  - U9 (spec D16.1 to D16.4, plan PD32 to PD39, sub-issue `OME-2156`, 2026-12-09): built with
    the tiered build in three runs (the first stopped for a decision, the second was stopped
    with the session before any change, the third ended). All code is in
    `packages/screamingface`. New modules: `source.py` (`sf.SyftHub`, `sf.INPUT`) and
    `_surface/source_positions.py` (the refusal of a position). `sf.Model` has `context=`. The
    compiler has the source call, the shared call for equal values and the refusals; the
    metadata, the reader, rebuild, render, the results, the report view, the cards and the Case
    views know the kind `source`. New test files: `test_source_value.py`,
    `test_source_compile.py`, `test_source_topology.py`, `test_source_results.py`,
    `test_source_engine_forms.py` (this one runs each compiled form through Engine code:
    `check_recipe`, the route check of the cache rule, and a url4 node). The only existing test
    file that changed is `tests/public_surface_snapshot.json` (`INPUT`, `SyftHub`, and the
    `context` keyword and field of `sf.Model`). The mutation checks: without the memo SV-10
    fails; with `allow_source=True` by default 9 rows of SV-12 fail. Gates: lock, ruff, format
    and pyright clean; 11023 passed, 54 skipped, coverage 97.14%. One design review of the whole
    unit (ACCEPT-WITH-FIXES, 14 findings, no STRUCTURAL). Fixed: a closed block with a source
    inside a Gate or a Cascade was not refused (F1, high); a false duplicate-member warning for
    members that differ only in `context` (F3); a writer with `context` now raises an error and
    not an assert (F11); three more forms in the Engine cross-check (F9).
  - U9, differences from the plan text (all in the plan, section "Results of these checks"):
    the client writes the canonical url4 spelling `/syfthub?limit=<L>&q=(<id>)!'<query>'` (the
    same node as the form of PD34); `OPERATION_BINDING` does not get `source` (it is pinned to
    a fixture that the Engine shares), so the Engine sends no operation output for a source
    step; the memo key has more fields than PD35 names; `sf.WithBudget` also permits a source;
    a source as a member of `sf.Fusion` is permitted (spec N21). For the owner: spec N20 (the
    same source two times as a direct member of one `Fanout` is refused) and N22 (two forms
    that the spec does not name). Not changed from the review, by choice: the public signature
    shows the private type of `sf.INPUT` (F8, working names), the source column of the report
    view reads the call text and not the metadata (F10), and three nits (F7, F12, F14).
  - U10 (spec D16.5 to D16.8, plan PD40 to PD45, sub-issue `OME-2156`, 2026-12-09): built with
    the tiered build in two runs (the first run stopped after its first wave, because its check
    command named a test file that does not exist; the code was correct). All code is in
    `packages/screamingface`. `source_tokens` is a keyword of `Client.evaluate`,
    `AsyncClient.evaluate`, `sf.evaluate` and the `create` of `recipe.chat`; the value goes as
    the header `URL4-Auth-Token` on `POST /runs` only, and it is in no body, no run object and
    no saved file. New modules: `_evaluation/source_run.py` (the checks before a request) and
    `_engine/source_fetch.py` (`SyftHub.fetch`, for tests, one `GET /?q=`). The client asks for
    the capability `syfthub-source-v1` when a plan has a source. New test files:
    `test_evaluate_source_tokens.py`, `test_source_capability.py`, `test_source_fetch.py`.
    Existing test files that changed: `test_model_inference_source_tokens.py` (ST-8 replaced by
    SE-10, plan PD43); `public_surface_snapshot.json` (`source_tokens` on the three `evaluate`
    functions, `fetch` on `SyftHub`); and test doubles that got the new optional keyword and no
    other change (`_run_transport.py`, `_router_capability_fixtures.py`,
    `test_evaluation_capabilities.py`, `test_run_transport.py`, `test_run_follow_runner.py`,
    `test_credit_notice.py`, `test_runs_wire_p2.py`). The mutation check: without the `headers`
    argument in `runs.create_sync` and `create_async`, 13 tests fail. The token text is in 0
    lines of the test output. Gates: lock, ruff, format and pyright clean; 11123 passed, 54
    skipped, coverage 97.14%. One design review of the whole unit (ACCEPT-WITH-FIXES, 11
    findings, all low, no STRUCTURAL), 8 fixed. Recorded in the plan: `sf.evaluate` reads the
    benchmark document one time before it refuses a source with no token or with
    `capture=True` (the check needs the compiled Candidate). For the owner: (F7) a token that
    the caller gives goes on `POST /runs` also when no Candidate has a source; (F9) the header
    module is in `_inference` and `_engine` imports it, a move to `_core` is a possible
    follow-up.
  - U11 (plan PD46, sub-issues `OME-2155` and `OME-2156`, 2026-12-09): the docs for U8 to
    U10, built with the tiered build. Client README: a new part "Read a SyftHub source in a
    recipe" and changes in "Query a SyftHub source" (the envelope rule, `recipe.chat` with
    `source_tokens`). Client changelog: one entry under "Unreleased". Public docs pages:
    `RecipesPage.vue`, `ChatPage.vue`, `ClientsPage.vue` (the page of `evaluate`) and
    `ModulesPage.vue`. Engine README, section "SyftHub sources": the envelope rule, the
    capability id and its setting (`URL4_CLOUD_ADVERTISED_CAPABILITIES`, also for a local
    Engine), the run stop, the benchmark Candidate and the cache rule. New test files:
    `test_source_readme.py`, `test_source_changelog.py`, `test_source_docs_pages.py` (client);
    new tests in `test_syfthub_readme.py` (Engine). Existing tests that changed, each for a
    count or a list that the docs change moved: `test_model_inference_readme.py` (9 code blocks,
    was 8; three more phrases), `test_routers_cascades_docs.py` and `test_sum_band_docs.py` (the
    heading lists of the pages). No lint, type-check or build of `public-docs` ran (the worktree
    has no `node_modules`); the pages were checked by reading and by the client tests that read
    them. Gates, both packages, one after the other: client 11138 passed, 54 skipped, coverage
    97.14%; Engine 14952 passed, 715 skipped, coverage 96.71%; ruff, format, pyright and
    layering clean. One design review (ACCEPT-WITH-FIXES, 14 findings, 1 medium, no STRUCTURAL)
    that checked the doc statements against the code with about 25 compile probes; 11 fixed.
    After the review, by hand: three docstrings said that `fetch()` sends one request (it reads
    the capabilities, gets a run token, and then sends one search request) and one docstring of
    `client.chat` named only URL4 text; all four are corrected.
  - For the owner, from U11: the Helm chart has no value for
    `URL4_CLOUD_ADVERTISED_CAPABILITIES`, so a hosted Engine cannot advertise
    `syfthub-source-v1` through the chart (F10). The Engine README has an open line for the
    epic id that is filled at PR-open.
  - U12 (plan PD48 to PD53, spec D17.2 and D17.3, 2026-12-10): `sf.DataSource` replaces
    `sf.SyftHub`, with the id `syfthub/owner/slug` and one provider table in `source.py`.
    `sf.REQUEST` replaces `sf.INPUT` and compiles to `'$input'` in each position. A source that
    is a stage after a stage is refused when the chain is built (A28). The compiled call bytes
    of a text query did not change; the metadata node has the full id. Built with the tiered
    build (24 agents). Client gates after the fix round: 11170 passed, 54 skipped, coverage
    97.15%; lock, ruff, format and pyright clean. No Engine file changed. Design review:
    ACCEPT-WITH-FIXES, 8 findings (1 medium, 7 low), no STRUCTURAL; fixed: F1 (a named
    `sf.Pipeline` that starts with a source, put after a stage, is refused too), F4 (only the
    one `sf.REQUEST` object is a marker), F5 (a refused id says which part is wrong), F8 (line
    lengths in the docs).
    - Existing tests of U9 that changed meaning: SV-2 became DS-2, SV-6 became DS-4, SV-11
      became DS-5 (one value at two inputs is now one call), the rows of
      `model >> source >> model` became refusals (DS-6), and SV-15: the operation of a source
      with a text query or `sf.REQUEST` now depends on no operation (`depends_on=()`). The
      helper `_with_source_edges` of `_evaluation/url4.py` went away for this reason.
    - Differences from the plan text: the first argument keeps the name `source` (spec D17.2
      writes `id`, which hides a Python built-in). The docs got only the changes that the
      gates need; the example `search_then_answer` is now a source as the first stage. U15
      rewrites them.
    - Not fixed, for later: F3 (spec N28), F6 (the module `screamingface.source` has helpers
      with no underscore: `PROVIDERS`, `call_parts`, `id_of_call`, `is_source_id`,
      `source_text`), F2 and F7 (the text of the refusal names `query=sf.Model(...)`, which
      U13 builds).
  - U13 (plan PD52, PD54 to PD56, spec D17.3, 2026-12-10): `query=sf.Model(...)` on
    `sf.DataSource`. The query model reads the input of the step of the source, and a query
    model with no prompt gets the default prompt of A27. A source with a query model can be a
    stage after a stage. The metadata has a model node with the role `query`. Engine: tests
    only (SB-18, SB-19 in `test_syfthub_benchmark_candidate.py`, and one keyword on the helper
    `fake_hub`); no change of production code. New client test file:
    `test_source_query_model.py`. Built with the tiered build (15 agents). The run stopped at
    its design review (ACCEPT-WITH-FIXES, 11 findings, 1 medium; one finding had the class
    STRUCTURAL: a doubt for the owner), so the fix round was done by hand: the compile part in
    the main session (one function for each source call, a memo of its own for a query model,
    one rule for the default prompt of a role), seven small findings by one implementer agent,
    and then a second design review of the fixes (ACCEPT-WITH-FIXES, 9 findings, 1 medium).
    The medium one was a defect of the fix: the memo key had the params in a different form
    than the call, so two query models with `{"seed": 1}` and `{"seed": "1"}` gave a text that
    the client could not read again. Fixed, with a test. Gates after the last fix: client 11269
    passed, 54 skipped, coverage 97.15%; Engine (before the last one-line change of a test
    helper) 14957 passed, 715 skipped, coverage 96.71%, and after it the four SyftHub test
    files pass; lock, ruff, format, pyright and layering clean.
    - Decision of the agent, for the owner (spec N29): two different sources with equal query
      models at one input share one call of the query model.
    - Differences from the plan text: see the plan, "Results of the build of U12 and U13".
    - Not fixed, for later: the card of a recipe shows the route of a query model only when
      the source is a member or a stage, not when it is in `context=`; `_model` keeps two
      flags (`synthesis`, `query`) with a guard, not one role argument; two golden texts of the
      panel tests are cut at a fixed width.
  - U14 (plan PD57 to PD62, spec D17.1, 2026-12-10): the token goes in
    `connect("syfthub", api_key=...)` on `Client`, `AsyncClient` and `sf.connect`. The Client
    keeps the header value in memory (`SourceConnection` in `_inference/source_auth.py`), sends
    no request at connect time, and reads the Hub host from `SCREAMINGFACE_SYFTHUB_HOST` (default
    `syfthub.openmined.org`). The public keyword of the first design is gone from each place:
    the three `evaluate` forms, `recipe.chat`, `client.chat` (sync and async), `sf.chat` and
    `DataSource.fetch()`. The header goes only with a request that can read a source: a
    Candidate with a source operation, or chat text that calls `/syfthub` (new module
    `_inference/source_route.py`). A source and no connection raises `ValueError` before a
    request, with a text that names `sf.connect`. No Engine file changed. Built with the tiered
    build (23 agents); gates green. The run stopped at its design review (ACCEPT-WITH-FIXES, 11
    findings: 1 medium, 10 low; two had the class STRUCTURAL), so the fix round was by hand: one
    implementer agent for F2, F3, F7 and F11 and for a parity test for F1. Gates after the
    fixes: client 11324 passed, 54 skipped, coverage 97.16%; lock, ruff, format and pyright
    clean; Engine venv synced again. No second design review ran on the fix round: I read its
    source diff (14 lines of code and docstrings); the review of U15 reads the tree again.
    - New test file `test_source_connection.py` (DC-1 to DC-13, and a test that compares the
      client walk with the Engine walk on 18 texts). New helper `tests/_source_connection_support.py`.
      Renamed: `test_evaluate_source_tokens.py` to `test_evaluate_source_connection.py`, and
      `test_model_inference_source_tokens.py` to `test_model_inference_source_connection.py`.
    - Tests that went away (a DC row replaces each one, or the keyword that it checked is gone).
      From the evaluate file: `test_evaluate_sends_the_header_on_post_runs_of_a_detached_run`,
      `test_an_attached_run_sends_the_header_only_on_post_runs`,
      `test_the_async_client_sends_the_header_on_post_runs`,
      `test_the_module_function_sends_the_header_on_post_runs`,
      `test_a_wrong_value_raises_at_the_door_and_shows_no_token`,
      `test_the_async_door_refuses_a_wrong_value`,
      `test_the_token_is_in_no_log_no_text_form_and_no_saved_file`,
      `test_a_source_recipe_with_no_token_raises_before_a_request_that_spends`,
      `test_the_async_door_refuses_a_source_recipe_with_no_token`,
      `test_capture_with_a_source_is_refused_before_a_request_that_spends`,
      `test_a_replay_with_a_token_raises_type_error`,
      `test_a_replay_with_an_empty_dict_runs_as_with_no_keyword`,
      `test_a_replay_checks_the_form_of_source_tokens_first`,
      `test_a_linked_url4_with_a_source_sends_the_header`,
      `test_the_async_door_sends_the_header_for_a_linked_url4`,
      `test_each_door_has_the_keyword_with_no_default_token`,
      `test_the_module_function_passes_source_tokens_on`. From the chat file:
      `test_recipe_chat_sends_the_header_plain_and_stream`,
      `test_a_source_recipe_with_no_token_raises_before_a_request` (2 rows),
      `test_a_wrong_value_raises_before_a_request_and_shows_no_token` (10 rows). From
      `test_source_fetch.py`: `test_no_token_raises_before_a_request` (a row with no connection
      replaces it), `test_a_wrong_token_form_raises_before_a_request`. From
      `test_source_capability.py`: `test_a_replay_refuses_a_token`.
    - Review findings not fixed: F1 (the client has a copy of the URL4 walk of the Engine; a
      test now compares the two; spec N30 for the owner), F9 (two rules for "can read a source";
      spec N31), F4 (a text of the plan; see the plan, "Results of the build of U14"), F5, F8 and
      F10 (spec N32), F6 (one sentence of the Engine README; U15 changes it).
    - Changed behavior of the first design: URL4 text written by hand that calls `/syfthub`, on
      a Client with no connection, is now refused before a request.
  - U15 (plan DOC-3, spec D17.4, 2026-12-10): docs for U12 to U14. The client README part has
    the name "Give a model the documents of a data source"; its first example is connect, a
    query model and `context=`; the `Fanout` form, the `Pipeline` form and `fetch()` come after
    it. The changelog entries, the four public-docs pages (Recipes, Chat, Clients, Modules) and
    three sentences of the Engine README have the final names. No production code changed.
    Built with the tiered build (13 agents). The run stopped before its last wave, its gates and
    its review: it counted a search that must find nothing (`rg`, exit 1) as a failed check. Done
    by hand after that: the Engine README sentences and one new Engine test
    (`test_the_section_uses_the_names_of_the_sf_client`), the two gate sets, and one design
    review of the docs with a fact check of each sentence against the code (ACCEPT-WITH-FIXES,
    14 findings: 1 medium, 13 low). Gates at the end: client 11329 passed, 54 skipped, coverage
    97.16%; Engine 14958 passed, 715 skipped, coverage 96.71%; lock, ruff, format, pyright and
    layering clean; Engine venv synced after the last client run. The last client run was after
    the last text fix; the Engine run was after the last change of an Engine file.
    - Fixed from the review: the exception of "one call for one value" also has the case of a
      `sf.Gate` member (README, page, changelog, and a new case in
      `test_the_quorum_exception_of_the_part_is_real`); the cache sentence of a query model now
      says "in a benchmark run", and that a chat call has the cache off for each model call;
      "connect again" in place of "call `sf.connect` again", and `sf.close()` is named; the
      words "Only equal values share a call" are gone; the Clients page said one fact two times;
      the `fetch()` note of the Recipes page is back; one changelog entry of a different feature
      has its text of before; two docstrings.
    - Not fixed: long lines in the four pages (no Prettier run; the pages had long lines
      before); the Engine README does not name `SCREAMINGFACE_SYFTHUB_HOST`.
    - Tests: no test went away. `test_source_readme.py` has three new tests (the first example,
      the exception, the default prompt of a query model) and stricter counts.
      `test_source_changelog.py` has a test for the width of the source entries.
    - Not checked: no lint, format or build of `public-docs`; no live call.
  - Owner decision A30 (2026-12-10, "for all points, go with the recommended version"): the
    points N28 to N32 of the spec are closed, and the build of U12 to U15 stays as it is. No
    code changed for this decision. Follow-up after this epic, no ticket yet: one URL4 walk in
    the `url4` package for the Engine and the client (N30).
  - Owner decision A31 (2026-12-11, "yes, it covers them too"): the answer of A30 is also the
    answer for the older points from U8 to U11. Spec N13, N20 and part (a) of N22 are closed;
    U8 findings F5 and F12, U10 finding F9 and U11 finding F10 keep what the build does. No
    code changed for this decision.
  - Commit (2026-12-11, on the owner's word "commit and open the PR"): five commits (url4,
    Engine, client, public docs, records), then a rebase on `origin/main` `4169f44c7` (119
    commits after the first base). The rebase had conflicts in 15 files. In 12 Engine files
    main added the keyword `deadline_at` (`OME-2085`) in the places where this unit adds
    `source_credentials`: both stay. In 3 client files main changed the Router checks and one
    docstring: `_require_node_call` now passes `router_join`, and both texts stay. The branch
    is now `OME-2135-syfthub-route`. The Engine README names the epic `OME-2134`.
    - Gates after the rebase, with `run_gates.py --skip-append-only` for each stack (`url4`,
      `screamingface`, `screamingface-engine`, `repo`): all green. The `screamingface` stack
      also ran the two Node tests, the notebook check, the build and the distribution check,
      which the earlier runs of this unit did not include.
    - Not pushed, and no PR yet. The append-only check of the push hook lists 22 existing test
      files that this unit changed. Each change is a new optional keyword on a test double, or
      a new entry or count in a pinned list. The check needs an approval record
      (`.claude/test-change-approvals/OME-2135.json`) with the owner as approver. The owner
      did not approve these changes file by file, so the agent asked and did not write the
      record.
    - Approval (2026-12-11, "yeah, test changes approved", after the list of the 22 files and
      their changes): the record `.claude/test-change-approvals/OME-2135.json` pins the blobs.
      The append-only check then passes for the three stacks.
  - PR `#2375`, conflict with main and red CI (2026-12-14, on the owner's word): main moved 11
    commits. The rebase on `origin/main` `19f8e9f0f` had one conflict, in the changelog of the
    client: main added two entries at the place of the two source entries. All four stay.
    Main changed none of the 22 approved test files, so the approval record is the same.
    - CI of the first push had one red job, `tests (base install)` of url4 (three Python
      versions): the module size ratchet (`scripts/check_module_size.py`), which is a CI step
      and is not in the stack card. `dag/executor.py`, `dag/nodes/iteration.py` and
      `peer/_dispatch.py` were over their caps.
    - Fix, by reason to change and with no cap raised: the label state of a run and the resolve
      of a step under its flow are now `RunLabels` in `dag/upstream.py` (the executor has one
      and calls it); the row rule is the decorator `isolated` in `dag/upstream.py`, on
      `MapNode._row`; the call of an endpoint handler, with its label, is `call_handler` in
      the new module `peer/_handler.py`, for the wire path and the in-process path. Sizes now:
      executor 311 of 312, iteration 197 of 197, dispatch 210 of 214. For iteration the budget
      was one line: the import and the decorator are two lines, and one of two blank lines
      between two import blocks went away.
    - Checks: without the decorator, `test_a_row_does_not_have_the_routes_of_an_earlier_row`
      fails; without the label in `call_handler`, 11 label tests fail. `run_gates.py` green
      for `url4`, `screamingface`, `screamingface-engine` and `repo`, with the append-only
      check. The CI-only steps of url4 ran by hand: lock check, suppression ratchet, module
      size ratchet, and the tests with the `server` extra (3742 passed).
  - PR `#2375`, red Engine CI after the split (2026-12-14, on the owner's word): the job
    `test (3.13)` of `screamingface-engine-tests` failed in the inspect lane (the 3.12 job was
    cancelled by the matrix). Two tests: `test_memory_per_case_stays_bounded_in_both_phases`
    (Case phase slope 4.58 KiB per Case, limit 3.5) and
    `test_the_parked_aggregate_per_case_is_flat_in_the_case_count`. The old PR head and main
    were green in that lane.
    - Cause: the decorator `isolated` of the split above. It made the label objects of a row
      (a flow, its set, a wrapper coroutine) when the row was made. An iteration makes all its
      rows before one runs, so a 2,000-Case run held them for each waiting Case. The code
      before the split made them inside the semaphore. Measured on this machine: slope 1.65
      with the url4 sources before the split, 4.68 with the split.
    - Fix: `RowSemaphore` in `dag/upstream.py` replaces the decorator. It is the semaphore of
      the rows of one iteration; it reads the label of the iteration one time when it is made,
      and the row that gets a turn gets its flow then. `dag/nodes/iteration.py` has one new
      import and one changed line; the blank line between the import blocks is back (197 of
      197). No cap raised. Slope after the fix: 1.65.
    - New tests in `test_upstream_routes.py`: a waiting row costs what it costs with a plain
      semaphore (traced memory, 16 bytes of difference, limit 64); a row with a turn starts
      from the label at the start of the iteration; a failed row gives back its turn and its
      flow; a turn that ends under another flow is refused and given back.
    - Checks: with a plain semaphore in the iteration,
      `test_a_row_does_not_have_the_routes_of_an_earlier_row` fails; with the flow made before
      the wait, the memory test fails (418 bytes for each row). `run_gates.py url4` green; the
      CI-only steps of url4 green (lock, suppressions, module sizes, tests with the `server`
      extra: 3746 passed); the label tests green on Python 3.12 and 3.14. The full inspect
      lane of the Engine ran by hand with the `inspect` extra: 4281 passed.
    - Lesson: the inspect lane is a CI lane that the stack card does not run (its suites skip
      without the extra). It has the memory tests for each Case. Run it by hand after a change
      in the url4 executor or the iteration nodes.
  - PR `#2375`, code review round (2026-12-15, on the owner's word "yeah, do all of them"):
    the review read the full diff at head `17de3c527` and gave nine findings. Spec D18 has
    the rules (owner decision A32). Each fix has a test that failed first.
    - 1, payment: the SDK pays on each 402 challenge of the Space, with the caller's token,
      and does not read the listed price. `OriginGuardTransport` now refuses the pay route of
      the Hub with no request (`SyftHubPaymentRefused`, reason "not free"). A zero budget on
      the SDK session was not used: a currency with no cap always pays.
    - 2, web search cache: no change. Spec N8 has the reason.
    - 3, run stop: rule 1b of `refused_key_stop.py` now reads the failure code of the Case. A
      Case that fails for a different reason after a tolerated refusal does not stop the run.
    - 4, token lifetime: `forget_ended_credentials` in `runs/store_core.py` sets the column to
      NULL when a Run has no live Candidate. `settle` and `stop` call it in their transaction;
      `reconcile` calls it for all Runs (App start and each hour), for a Candidate that ended
      as `lost`. The token stays plain text while it is in the row. No migration.
    - 5, host with the default port: `SyftHubSettings.credential` finds the token for
      `hub.example.org:443` on an https Hub.
    - 6, `chat.endpoint()`: the endpoint headers of a source recipe have `URL4-Auth-Token`;
      with no connection the call raises before a request. The test of PD43 for `endpoint()`
      is replaced (the test file is new in this PR).
    - 7, bad Hub URL: a bad port or a host that is not ASCII fails at load.
    - 8, `AigatewayWorld.aclose`: an `AsyncExitStack` closes each client also when one close
      fails.
    - 9, member labels: a probe showed that a recipe object cannot make a producer that is
      not a source and is in two members; URL4 text written by hand can. The D-c rule is now
      only for a source operation, with a test on a graph made by hand.
    - Checks: with the Engine sources of `17de3c527`, 21 of the new Engine tests fail; with
      the pay guard removed, its 4 tests fail. The Postgres parameters of the Run store tests
      did not run on this machine (no Docker); CI runs them.
  - PR `#2375`, simplify round (2026-12-15, on the owner's word "run a round of /simplify"):
    four reviews read the source diff (reuse, simplification, efficiency, altitude). Twelve
    fixes are applied. No fix changes behavior, a wire format or an error text; no test file
    changed.
    - Engine: `forget_ended_credentials` puts the Run id in the subquery when it gets one, so
      `settle` and `stop` read only the Candidates of that Run. `_RunRefusals.stop()` gives
      the stop message and the stop code together at the three raises.
      `syfthub_settings` builds the settings one time.
    - Client: `_decode_model_leaf` replaces the two equal readers of a `sample` and a
      `query` model leaf. `SYFTHUB_ROUTE` comes from `PROVIDERS`. `sent_source_auth` does
      the source check and the "header only for a source run" rule in one call for the four
      evaluate paths. `Model._with` is the one copy of a model with a changed option
      (`cascade.py`, `lowering.py`). `_has_source`, `_has_gate` and `_topology_children`
      moved from `url4.py` to `_evaluation/topology.py`, which removes one lazy import.
      `_require_sync` and `_require_async` take the text again, as on `main`. Small: one
      unreachable guard removed, `_ordered_unique` used, `LABEL` used in the error text.
    - Skipped: the URL4 walk into `url4` (owner follow-up, A30); the SyftHub client and
      settings out of the gateway connector (needs changes in existing test lines; a
      follow-up); the result caches for the route walk (they would keep recipe text in
      memory); the changes that are only a matter of taste.
    - Checks: `run_gates.py screamingface` green, then `uv sync --dev --locked` in the
      Engine, then `run_gates.py screamingface-engine` green.
  - Not done: the kind walkthrough and one live call (owner's word needed); hosted egress
    (owner roadmap item).
