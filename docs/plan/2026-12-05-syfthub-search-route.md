# Plan: SyftHub route `/syfthub` on the Engine

Spec: [docs/spec/2026-12-03-syfthub-search-route.md](../spec/2026-12-03-syfthub-search-route.md)
Ledger: [docs/work/2026-12-03-syfthub-search-route.md](../work/2026-12-03-syfthub-search-route.md)

**Status:** the owner approved the spec and ordered the build on 2026-12-05 ("great, spec
approved. create a new worktree/branch and use the tiered build to start implementing it
completely"). This plan completes the spec. It changes no owner decision.

Amended on 2026-12-07: unit U5 (spec D14, owner decision A10), built in the main session.
Amended again on 2026-12-07 (spec revision 5): U5 is now the rule for each call, and the new
unit U6 adds the label of upstream routes to `packages/url4`. PD20 and PD21 are replaced.
Amended a third time on 2026-12-07 (owner decision A11, spec point N7): U5 has the chat rule
(PD24, tests SC-30 to SC-34).
Amended a fourth time on 2026-12-08 (owner decision A12, spec D15, revision 6): the new unit U7
adds the token to the chat calls of `packages/screamingface` (PD25 to PD27, tests ST-1 to ST-12
and SC-35).
Amended a fifth time on 2026-12-08 (owner decisions A13 to A22, spec D16, revision 7, approved
with "do it"): the new units U8 to U11 add a source value to the recipes of the `sf` client and
make a benchmark run with a source possible (PD28 to PD47, tests SR-25 to SR-29, SC-36, CAP-1,
CAP-2, SB-1 to SB-17, SV-1 to SV-17, SE-1 to SE-13, DOC-2). These units are NOT built. The build
starts only on the owner's word.
Amended a sixth time on 2026-12-10 (owner decisions A23 to A29, spec D17, revision 8, after a
review of the epic report): the new units U12 to U15 change the surface of the `sf` client. The
value becomes `sf.DataSource`, the marker becomes `sf.REQUEST`, the query can be a model, and
the token goes in `sf.connect` (PD48 to PD63, tests DS-1 to DS-8, SB-18, SB-19, DQ-1 to DQ-10,
DC-1 to DC-13, DOC-3). The owner approved this amendment on 2026-12-10 ("plan approved"). The
build runs one unit at a time, in the order of PD63.

## 1. Approach

- **Base.** Branch `syfthub-route`, worktree `.claude/worktrees/syfthub-route`, on origin/main
  `10b9ff902`. Rebase on `origin/main` before the pull request opens.
- **One pull request**, one landing (the Engine). The units are separate commits in the order of
  section 3. No commit and no push before the owner's word.
- **Who builds.** The tiered build of the owner: an Opus planner makes waves of complete task
  specs, Haiku implementers write the code, the gates run, and an Opus design review checks the
  result against the spec. Run 1 builds U1. Run 2 builds U2, U3 and U4.
- **Each task writes its tests and then its code.** No wave has a check that must fail.
- **Offline only.** No test and no build step calls a live Hub or a live Space. Tests use the
  SDK's `FakeHub` and `httpx.MockTransport`. One live call is possible only on the owner's word,
  after the build.
- **Plain text.** The token is plain text in each place (owner decision N5). The build adds no
  seal, no encryption, no key and no Secret.
- **Gates** (from `apps/screamingface-engine`):
  `uv run ruff check`, `uv run ruff format --check`, `uv run --isolated --frozen pyright`,
  `python3 ../../.claude/scripts/check_layering.py`, and
  `URL4_CLOUD_TEST_NATS_URL=nats://localhost:1 uv run --isolated --frozen pytest -n auto --dist worksteal --cov=screamingface_engine --cov=url4.streaming --cov-fail-under=80 -q`.
- **Existing tests.** An existing test changes only when the new field makes it necessary (a
  pinned list of environment keys, a fake with a fixed signature, the migration count). Each
  such change is listed in the ledger.

## 2. Plan decisions (they complete the spec; none changes an owner decision)

| PD | Decision | Reason |
|---|---|---|
| PD1 | Dependency `syfthub-sdk==2.0.0rc1` is in `pyproject.toml` and `uv.lock` (done in the main session, before the build) | The lock step needs the network. The implementers work offline |
| PD2 | Settings: `URL4_CLOUD_SYFTHUB_URL` (default `https://syfthub.openmined.org`, the SDK's `DEFAULT_URL`) and `URL4_CLOUD_SYFTHUB_SPACE_URL` (no default). `world/config.py` reads them into the world configuration, as it reads `AIGATEWAY_MODEL` | Engine names, not the SDK's `SYFTHUB_URL` / `SYFTHUB_TOKEN` (spec D5, D7) |
| PD3 | A URL setting that is not https is a configuration error, except when its host is a loopback host or the run is a local-runtime run | Spec D7: https, except in local mode |
| PD4 | New module `source_credentials.py` (beside `request_scope.py`): the header name `URL4-Auth-Token`, the parser, the error type, and the JSON form for the environment and the Run row | One reader for all entry points (spec D6.5) |
| PD5 | Parser rules: exactly one header value; one entry (a comma is refused); `<host>:<base64url>` split at the last `:`; padding is optional; the payload is a JSON object; `target_identity` equals the prefix host (letter case ignored); `target_type` is `http_source`; `credential_type` is `Bearer`; `credential_value` is non-empty text; other payload keys are ignored; the full value is at most 8192 bytes. The error text never contains a part of the header value | Spec D6.4. A caller that follows Spec H can send `rid` and `timestamp`; v1 ignores them (spec D6.3) |
| PD6 | `RequestScope.source_credentials: Mapping[str, str]` (host in lower case, with the port if the header has one, to token). Default: empty. Read-only. `repr=False` on the field | A log of the scope must not show the token (spec D6.4) |
| PD7 | The route uses the credential whose key equals the host (and port, if any) of the configured Hub URL | Spec D6.4 |
| PD8 | Per-run environment key `URL4_CLOUD_SOURCE_CREDENTIALS`: a compact JSON object, keys sorted. The key is absent when there is no credential. It is in `job_env.WRITTEN_BY_APP`, so the warm pool removes it from the base environment of a child. `job_env.SECRET` stays empty, and its text records owner decision N5 | Spec D6.5. The queue message is the environment mapping, so one key covers the queue and the child |
| PD9 | `schedule_run` and the job runner port get one keyword argument, `source_credentials`, default `None`. The queue adapter and the in-process adapter write it. The in-process adapter removes an ambient copy first, as it does for the identity | The same path as the identity (spec D6.5) |
| PD10 | Run row: column `source_credentials = fields.TextField(null=True)`, the same JSON text as PD8. Migration `0004_run_source_credentials.py` with one `ops.AddField`. `RunSpec` and `StartPlan` get the field with `repr=False`. `RunRecord` and the wire models do not get it | Spec D6.5. No response of the run API shows it |
| PD11 | The local sync producer `request_scope_from_headers` reads the header too, and `local.py` gives a 400 `malformed_header` for a bad one | Local mode runs a direct call without the queue. The route must work there |
| PD12 | Hub errors: `AuthError` gives `syfthub_credential_refused`. `SourceNotFound` gives `syfthub_source_unavailable`. A `SyftHubError` whose text starts with `Hub returned 403` gives `syfthub_source_unavailable` (access denied). Each other SDK error, a timeout and an HTTP error give the transient `syfthub_unavailable`. A test pins the 403 text against the pinned SDK | Spec D4 and section 11. The SDK keeps the status only in the text |
| PD13 | The origin rule is an `httpx.AsyncBaseTransport` wrapper around the real transport. The client has `follow_redirects=False`. A request to a different origin raises an error that the route reports as `syfthub_source_unavailable` (not on the configured Space) | Spec D7. A wrapper is simple to test with `MockTransport` |
| PD14 | The world makes the HTTP client only when the Space URL is configured, and closes it in `aclose`. A test can inject a transport | Spec D5 |
| PD15 | The handler has no I/O slot code. It follows the path of the other internal routes (`/classify`) | The fair-share gate is applied around the I/O layer, not in a handler. Spec D10 names no new mechanism |
| PD16 | If an import-cost test or the layering check is red because of `import syfthub`, the module imports the SDK inside the call function. If `tests/unit/test_url4_executor.py` needs an allow-list entry for the new world module, the entry is added (precedent: `world/combine.py`) | Keep the existing guards green with the smallest change |
| PD17 | Chat with `/syfthub` as the last step of a recipe: no code. The README names the supported chat form | Spec section 11 |
| PD19 | The route name `SYFTHUB_ROUTE` is in `source_credentials.py`. `world/syfthub_source.py` imports it | `world/source_flow.py` names the route and must not import the SDK |
| PD20 | url4 keeps the label in a `ContextVar` that holds one mutable flow object for the step that resolves. `Executor._resolve` binds it around `node.resolve` and stores the label of the result by node id. A node records an endpoint path immediately before it calls the handler (`peer/_inprocess.py`, `peer/_dispatch.py`, both through `calling`), and binds a flow for a handler that no step encloses | A task copies the context of its creator, and the copy points at the same object. Thus a call in a nested task is visible to the step that started it. Precedent: the attachments side channel |
| PD20a | A run reads the label of its starter one time, in `Executor.execute_payload`. `MapNode` gives each row the label that the iteration had before any row ran | Rows and branches give no text to each other. A read at each call makes the label depend on timing (design review S1) |
| PD20b | A list fetch of run admission runs under a flow of its own. The flow has the label of the code that started the run, and no link back to it. Its routes are kept with the outcome (`attachments.Kept`), and `RunFiles.take_prefetched` records them on the step that takes the outcome | No handler runs for a replay, so the label would be too narrow (design review M1). The text enters the run only at the replay, so the routes are recorded there |
| PD20c | One starter for each `Executor`. `run()` and the spawn hooks build a new `Executor` for each run | The label of a memoised node holds no inherited routes |
| PD21 | The Engine reads the label in one function, `world/source_flow.follows_private_source()`. `gateway_transport._post_completion` adds the opt-out only when the path is `/v1/chat/completions`. The web search cache is not changed | One send function for each chat call, so no caller can forget the rule. A replay body must not change, and the classification route refuses a `cache` field. The key of the web search cache has the caller's account |
| PD22 | `current_upstream_routes` is a public name of `url4` (`__all__`, 62 names). The pinned count in `tests/unit/test_hygiene_ratchets.py` changes in the same diff | The Engine imports only public names of url4 |
| PD23 | No new error code. The per-run rule of spec revision 4 (`scheduling.source_cache_policy`, the refusal `syfthub_request_cache_unsupported`) is removed | Spec revision 5 |
| PD24 | The chat rule is one context manager, `source_flow.private_source_turn(recipe)`, around the evaluation in `ChatTurnRoute._run_turn` (`world/chat_turn.py`). It sets a `ContextVar` flag that `follows_private_source()` reads first. The recipe is read with `relative_references(build(recipe), as_executed=True)` (new in `benchmarks/expression_routes.py`; `relative_route_paths` now uses it). A data reference whose path has a `$` counts as the route. A recipe that cannot be read gives the wide answer | The handler runs in the run process and has the recipe as text. A task copies the context of its creator, so each model call of the turn sees the flag. The same walker reads the recipe for model admission, so the two cannot drift. No flag goes through the queue |
| PD25 | The client keyword is `source_tokens: Mapping[str, str] \| None` on `Completions.create`, `AsyncCompletions.create` and `sf.chat.completions.create`, beside `use_cache`. `RecipeCompletions.create` does not get it and passes `None` | The value follows the path of `use_cache`: `_checked` → `chat_call` → `ChatCall` → `chat_headers`, which runs one time for each try. A dict of host to token is the form that the Engine itself uses for its mapping |
| PD26 | One new module, `_inference/source_auth.py`, makes the header value (`source_auth()`), and has the header name. `_checked` calls it with the other argument checks, so a wrong value raises before a request and before a default client exists. `ChatCall.source_auth` has `repr=False`. `chat_headers` takes `source_auth` as a keyword with no default | One place knows the wire form. The client has no copy of the Engine rules except the form of the value. No url4 code makes or reads this header, so there is nothing to share |
| PD27 | `syfthub-sdk==2.0.0rc1` is added to the `[runtime]` extra and to the dev group of `packages/screamingface/pyproject.toml`, with `uv.lock` | `tests/test_runtime_extra_parity.py` requires each direct dependency of a bundled app in the extra. `tests/test_router_llm_prompt.py` runs `world/connector.py` of the Engine, which imports the SyftHub SDK |
| PD18 | Chart: `config.syfthubUrl` and `config.syfthubSpaceUrl` go only into the runner environment ConfigMap. Each key is rendered only when it has a value | The route runs in the run child. `AIGATEWAY_MODEL` has the same shape |
| PD28 | The envelope rule is in `world/syfthub_source.py::_checked_request`, on the query only. One new private function reads the query with `benchmarks.candidate_input.parse_candidate_input`. For a plain text it gives the text with no change. For an envelope it gives the text of the last message with the role `user`: a text content as it is, and for a list of parts the `text` parts joined with a line break. An envelope with no user text, and an envelope that the parser refuses, give `syfthub_request_invalid` before a call to the Hub | Spec D16.2, owner decision A22 (N15). `world` can import `benchmarks.candidate_input` by the layering rules (`world/fusion_context.py` imports `benchmarks.contract`). The route stays text in, text out: only the query view changes. A picture never goes to the Hub |
| PD29 | A credential error stops a benchmark run with the mechanism of `world/refused_key_stop.py`. One new function there, `note_source_refusal(code)`, records the refusal on the open Case. The route calls it where it raises `syfthub_credential_missing` and `syfthub_credential_refused`. When that Case ends with no answer, the run stops at once, as it does for a 401 of a provider key. Changed on 2026-12-15 (spec D18.2): the run stops only when the Case fails with one of the two credential codes. The stop error keeps the code of the route, and its message says that the run stopped at the first Case. Each other `syfthub_*` failure stays an error row of its Case | Spec D16.6, owner decision A22 (N16). The two codes are the same for each Case. A failed Candidate call is already an error row and not a wrong answer (`benchmarks/protocol.py`, `on_error="collect"`). Outside a Case (a chat run, the run route) nothing changes: SC-35 stays |
| PD30 | One new capability id, `SYFTHUB_SOURCE_CAPABILITY_ID = "syfthub-source-v1"`, in `config.py`, in `RECOGNIZED_CAPABILITY_IDS`, with no dependency. The operator advertises it with the setting that exists (`URL4_CLOUD_ADVERTISED_CAPABILITIES`). The Engine does not advertise it by itself. The two stale comments (`config.py`, `rest/capabilities.py`) are corrected. No chart change: the chart of this repo has no value for advertised ids | Spec D16.6. An id is a claim of the deployment (comment in `config.py`), so it stays a setting. The README says that a deployment with the Space setting also advertises the id |
| PD31 | The benchmark proofs are one new Engine test file, `tests/unit/test_syfthub_benchmark_candidate.py`, with `FakeHub` and the gateway stub of `test_syfthub_request_cache.py`. Its expressions are the exact forms that the client compiles (PD34, PD37). SB-1 is written and run first. If SB-1 fails, the fix is in the Engine: the Candidate adapter records the routes of its nested run on its own step with the url4 function of U6. The owner gets a report before the build goes on | Spec D16.6 and F33. The judge is a step of the benchmark expression that reads `$candidate_invocation`, so by the label rule of url4 it gets the label of the Candidate step. This was read, not run. It is the only place where text from a private source could reach the shared cache |
| PD32 | The value is the class `SyftHub(Recipe)` in the new module `packages/screamingface/src/screamingface/source.py`, a frozen dataclass with slots in the pattern of `model.py`. Fields: `source`, `query`, `limit`, `name`, `optional`. `sf.INPUT` is the one instance of a private final class in the same module, with the text form `sf.INPUT`. Checks at build time: `source` matches `owner/slug` with the characters of spec D2 and has no `.` or `..` part; `query` is `sf.INPUT` or text that is not blank; `limit` is an `int` from 1 to 20 and not a `bool`. The default name is the slug | Spec D16.1. The client checks only the form. The Engine stays the authority |
| PD33 | `source` is a node kind and a member kind. It is not a Candidate kind: `_CANDIDATE_KINDS` does not change. `_recipe_kind`, `_is_supported_recipe` and `RecipeKind` get the kind. `compile_candidate` refuses a recipe that is a source alone, and a recipe that ends with a source, with one sentence that names the rule | Spec D16.4, owner decisions A17 and A22 (N14). The refusal is at compile time and not in `>>`, because a chain is built step by step and can end with a source for a moment |
| PD34 | One compiled form: `source_N:0.0:/syfthub(<owner/slug>)!'<query>';limit=<L>`, from one new branch of `_CandidateCompiler._recipe` and one function that makes the call (the function of PD44 uses the same one). `limit` is always written. A query text goes through `_url4_text`, the escape of a prompt (a `$` is doubled, a quote gets a backslash). `sf.INPUT` writes the input reference of the step (`$input`, or `$model_N` after a stage). The call has an operation `op_source_N` of the kind `source`. It is not a model call: it is not in `models`, it has no parameter record and no fingerprint claim | Spec D16.3. The probes of 2026-12-08 gave the forms and the escape rule. Text of the user must stay text |
| PD35 | One call for equal values: the compiler keeps a memo with the key (source id, compiled query, limit). A second equal value gets the binding of the first. The metadata reader accepts a `source` node that is there more than one time only when the copies are equal | Spec D16.3, F26 (url4 runs a named source one time). This is the part of U9 with the highest risk: the reader walks each binding one time today. If the reader change is a STRUCTURAL finding, the build stops and the owner decides between the reader change and one binding for each occurrence |
| PD36 | Positions. `recipe._recipe` gets a keyword `allow_source=False`. Only a `Pipeline` stage and a `Fanout` member pass `True`. So each other place that takes a recipe (the writer of `sf.Synthesize`, `sf.Judge`, `sf.Fusion`, a Gate, a Cascade, a Router, the corrective pieces) refuses a source with no code of its own. A `Fanout` with a source member refuses `signals=`. A block with a source member is checked when it closes: its steps can be only `sf.Concat` and `sf.Synthesize`. `sf.Fanout(prompt=...)` keeps its rule FA-1 | Spec D16.3, owner decision A22 (N17). One switch is easier to check than a rule in each piece. The message of each refusal names the piece and the position |
| PD37 | `sf.Model(..., context=None)` takes `None` or a sequence of one or more `SyftHub` values and keeps a tuple. The model call then has the Fusion object as its context: `{input: '<input of the model>', outputs: {member_1: '$source_1', ...}}`. The operation of the model depends on the source operations. A model with `context` is refused, at compile time, as a writer, a judge, a selector, and inside a Gate, a Cascade, a Router or a corrective piece. A model with no `context` compiles to the same bytes as today | Spec D16.3, owner decision A14. F25 and the probe of 2026-12-08: the Engine reads this object for each model call, and a Case with pictures keeps its pictures. The bytes of a recipe with no source are cache keys and published text |
| PD38 | Metadata. The schema id stays `screamingface.recipe.v1`. A `source` node has `binding`, `kind`, `name`, `named`, `source`, `query` (the text, or the input mark) and `limit`. A model node has the key `context` only when the model has one. `OPERATION_BINDING` (`_operation_bindings.py`) gets `source`, so the reader compares each source call with its node: the path `/syfthub`, the one param `limit`, the query. `_surface/rebuild.py` and `_surface/render.py` get the kind | Spec D16.4. A text with no source has the same bytes as before, so the id does not change. An older client refuses a text with a source at decode, with its error for metadata that it does not know. That is what a closed reader is for |
| PD39 | Results. A source member has `kind="source"`, `models=()` and `usage=None`. The report view and the cards show the label `source` and the source id, and no line reads `models[0]` of such a member | Spec D16.4, D11 (the route records no cost) |
| PD40 | `source_tokens: Mapping[str, str] \| None = None` is a keyword of each `evaluate` form: the overloads and the body of `Client.evaluate`, `AsyncClient.evaluate` and the module function in `_default_client.py`. `source_auth()` of U7 makes the value, with the first argument checks. The value goes on as `source_auth: str \| None` through `evaluate_sync` / `evaluate_async`, `evaluate_url4_sync` / `_async`, the two `register_run` protocols of `_core/ports.py`, `_engine/transport.py`, `RunClient.register` and `runs.create_sync` / `create_async`. The request function of `runs.marked_request` and `marked_async_request` gets an optional `headers` argument. The token is in no body, no `RunRequest`, no `StartRequest`, no record and no saved file | Spec D16.5, F29. `RetryingTransport` sends the same request object again, so a header on the request goes with each try |
| PD41 | Checks of `evaluate` before a request, in this order: the form of `source_tokens`; a replay with `source_tokens` (`TypeError`, as the other options of a replay); a recipe with a source and no token (`ValueError`); a recipe with a source and `capture=True` (`ValueError`); the capability id (PD42). One helper says if a compiled Candidate has a source, from its operations | Spec D16.5 and D16.6. The refusal pattern is `_replay_options` in `client.py` |
| PD42 | The client asks for the id `syfthub-source-v1` when a plan has a source: `capabilities_for` gets a keyword for it, and `chat_capabilities` finds a source node in the metadata. A chat call with hand-written URL4 text has no metadata, so it asks nothing, as before. The refusal is the `EngineCapabilityError` that exists | Spec D16.6, D15 (no check for URL4 text) |
| PD43 | `RecipeCompletions.create` gets `source_tokens` and passes it on. The test `test_recipe_chat_has_no_source_tokens` (ST-8) is replaced by SE-10 | Spec D16.8. The reason of PD25 for `None` is gone |
| PD44 | `SyftHub.fetch(*, source_tokens)` is a sync method only. A new module `_engine/source_fetch.py` makes the expression with the function of PD34, asks for the capability id, gets a run capability as the inline Router does, and sends one request with `_engine/root_get.py` (`send` gets an optional argument for more headers). 200 gives the text. Each other answer raises: an error with the code of the route, or an error that says that no answer came. No retry, no wait for a later answer, no async form. A source with `query=sf.INPUT` raises `ValueError` | Spec D16.7, owner decision A21: the call is for tests, so it stays small |
| PD45 | Leaderboard: no code change. SE-12 pins what a submission of a run with a source has | Spec D16.6, owner decision A19 |
| PD46 | Docs: a new part "Read a SyftHub source in a recipe" in the recipe section of the client README, and changes in "Query a SyftHub source" of the chat section; the changelog; the public docs pages `RecipesPage.vue`, `ChatPage.vue` and the page of `evaluate`; the Engine README (the envelope rule beside the `$input` rule, the capability id, the run stop). `tests/public_surface_snapshot.json` is made again with the command of `tests/test_public_surface.py`, and the diff is read | Spec D16 landings. The READMEs said that `$input` is the text of the conversation, which was not exact (F28) |
| PD47 | Order: U8, then U9, then U10, then U11. The gates of a package run after each unit of that package, never the two packages at the same time, and `uv sync --dev --locked` runs in the Engine after each run of the client gates | U8 proves the forms that U9 compiles. The gate rule is from the earlier units (ledger) |
| PD48 | `sf.DataSource` replaces `sf.SyftHub` in `source.py`, and `sf.REQUEST` replaces `sf.INPUT` (a private class with the text form `sf.REQUEST`; a copy gives the one object). The old names go away with no alias: no release has them | Spec D17.2, D17.3, owner decisions A24, A26 |
| PD49 | The id is `<provider>/<id of the provider>`. One frozen table in `source.py` has the providers: for `syfthub`, the id rule `owner/slug` of the build and the route `/syfthub`. No registry and no plug-in. The value keeps the full id in `source`; the compiler gets the route and the part after the provider from the table. `name` defaults to the last part. An unknown provider raises `ValueError` with the known providers and the form `syfthub/owner/slug` | Spec D17.2. One provider in v1 |
| PD50 | Compiled bytes do not change for a text query: the call of PD34 with `owner/slug`. The metadata node of a source has the full id in `source`. The schema id `screamingface.recipe.v1` stays. The Engine does not read the metadata (`chat/recipe.py`), so the Engine does not change | Spec D17.2. Checked by reading on 2026-12-10 |
| PD51 | `sf.REQUEST` compiles to `'$input'` in each position. The metadata keeps `query: null` for the marker | Spec D17.3, F37 |
| PD52 | The key of the memo of PD35 changes. For a text query and for `sf.REQUEST` it has no input part: source id, query, limit, name, named, optional. For a query model it has also the value of the model and the input of the step | Spec D17.3, "one call for one value" |
| PD53 | The refusal of A28 is in `_surface/source_positions.py`: a source that is a stage of a chain, not the first stage, with a query that is not a model, raises `ValueError` when the chain is built. The text names `query=sf.Model(...)` and `context=` | Spec D17.3, owner decision A28 |
| PD54 | `query: str \| _Request \| Model`. Checks when the value is built: a `sf.Model` with no `context` and not `optional`. A string is always the text of the query. Each other value raises `TypeError` | Spec D17.3, owner decision A25 |
| PD55 | Compile of a query model: one model call, made by the function that compiles a model leaf (the counter `model_N`, the parameter record, the route in `models`), with the input of the step of the source. The source call then has the query `'$model_N'`. A query model with no prompt gets the constant of A27 through `with_prompt` of `_surface/lowering.py`. `op_source_N` depends on the operation of the query model | Spec D17.3, owner decision A27. Each form compiles today (F34, F35) |
| PD56 | Metadata of a query model: the `query` key of the source node holds a model node with the keys of a model leaf and the new role `query` in `_OperationRole`. The reader checks that the query of the source call is `$<binding of that node>` | Spec D16.4 pattern (PD38) |
| PD57 | The token of the Client: `connect("syfthub", api_key=...)` on `Client` and `AsyncClient` keeps the token in a private field and sends no request. It runs before the Engine path of `connect`, so the origin check for a provider key does not apply. `method="oauth"` raises `ValueError`. `disconnect("syfthub")` removes the token. The call gives a `Connection` with the status `connected` and the method `api_key`. `connections.list()` and the panel do not change. The store is beside the header maker in `_inference/source_auth.py` | Spec D17.1, owner decision A23. No unasked hardening (D15) |
| PD58 | The Hub host: the constant `syfthub.openmined.org`, and the environment variable `SCREAMINGFACE_SYFTHUB_HOST`, read at connect time and checked with the host rule of `source_auth`. A wrong value raises at connect with a text that names the variable | Spec D17.1, owner decision A29. The pattern of `SCREAMINGFACE_ENGINE_URL` |
| PD59 | The public keyword `source_tokens` goes away from each place of PD25, PD40, PD43 and PD44. The private value `source_auth: str \| None` and its path of PD40 (protocols, transport, `runs`) stay. The Client makes the value from its connection for a request that can read a source: for `evaluate`, when a Candidate has an operation of the kind `source` (`has_source`); for a chat call and `recipe.chat`, when the URL4 text has a call of the route `/syfthub` (a parse with the `url4` package; text that does not parse gets no header) | Spec D17.1. Closes finding F7 of the U10 review |
| PD60 | Checks before a request. `evaluate`: a replay skips all of them and sends no header; then a source and no connection (`ValueError` that names `sf.connect("syfthub", api_key=...)`); a source and `capture=True`; the capability id (PD42). A chat call: the same `ValueError` when the text has a call of the route and the Client has no connection; the capability rule of PD42 does not change. `check_replay_tokens` goes away | Spec D17.1 |
| PD61 | `DataSource.fetch()` has no keyword. It uses the connection of the default Client. It refuses `sf.REQUEST` and a query model with `ValueError` | Spec D17.2, D17.3, owner decision A21 |
| PD62 | A new default Client from `sf.configure` has no token. The refusal of PD60 tells the user to connect again. The token is in no text form of a Client or a Connection, no error text, no log line and no saved file | Spec D17.1 |
| PD63 | Order: U12, then U13 (the Engine tests first), then U14, then U15. The gate rule of PD47 applies. Docs: PD46 again with the new names; the parts on `context=` come first (spec D17.4) | The names of U12 are in each later unit |

Checks of spec section 11 that are closed by reading the code:

- `$input` is not bound for a plain expression on `GET /?q=`: the executor gives `env` only for
  a chat run and a benchmark Candidate (`runner/executor.py`, `benchmarks/invocation.py`).
- Warm child: the per-run values go to the child on a private pipe, the child runs one run and
  then stops, and `warm_pool.deploy_env` removes each `WRITTEN_BY_APP` key from the base
  environment. PD8 puts the new key in that set. SC-8 pins it.
- Edge: no rule in the chart removes an unknown request header. The kind walkthrough confirms it.

Checks of spec section 11 for D16 that a probe or a reading closed on 2026-12-08:

- The label of D14 follows a named source and a `$name` reference, and a named source that two
  calls read runs one time (probe with the url4 package).
- The chat recipe checks accept the compiled form, and the chat rule of D14 finds the route in
  it (probe of `check_recipe` and `_names_the_route`).
- The Fusion object is read for each model call, with no tie to a writer. A text Case goes out
  as written. A Case with pictures gives the pictures first and then the text (probe of
  `fusion_picture_messages`).
- The escape of prompt text: a `$` is doubled and a quote gets a backslash (probe of
  `compile_candidate`).
- `POST /runs` is sent again by `RetryingTransport` with the same request object.
- A failed Candidate call is an error row of its Case, and the run goes on.

Checks that the build makes first. Each can change a decision, so a failure goes to the owner:

1. SB-1: the judge call has the label of D14 (PD31).
2. A block with `sf.Concat` and a source member, through the combine route of the Engine
   (SB-5). That route was made for model members.
3. A source member with `optional=True` and a quorum (SB-6): url4 leaves a failed optional
   source out of the panel.
4. The metadata reader with a source node that is there two times (PD35).
5. How a local Engine from `screamingface[runtime]` gets its advertised ids, so that the
   README can give the exact setting.
6. The answers of the run route that `fetch()` can get (PD44): the status of a `syfthub_*`
   code is 502 by reading, and no test pins it.
7. The Case views and the progress events of the client with an operation of the kind
   `source`.

Results of these checks in the build (2026-12-08):

- Checks 1, 2 and 3 passed with no change of production code (unit U8).
- Check 4 passed: the reader of the client accepts a binding that is there more than one time
  when the copies are equal. No change of how the reader walks the bindings was necessary.
- PD34, the text that the client writes: the url4 renderer writes a call with params in its
  canonical form, `source_N:0.0:/syfthub?limit=<L>&q=(<owner/slug>)!'<query>'`. This text and
  the form of PD34 parse to the same node (checked with `url4.build`), so the Engine gets the
  same expression.
- PD38, one deviation: `OPERATION_BINDING` does not get `source`. The pattern is pinned to a
  fixture that the Engine shares (`tests/unit/test_binding_pattern_conformance.py`), and a
  change needs a change of Engine production code. The client has its own `SOURCE_BINDING`
  (`source_N`) for the reader, the topology check and the reference scan. Result: the Engine
  sends no operation output for `op_source_N`, so the Case view of a run does not show the text
  of the documents. The answers made from the documents are in the results (spec D16.6).
- A member of a block always owns its own producer operation in the Case views
  (`_case_views.py::_label_members`), so a source that is a direct member and also in the
  `context` of a model member has its place.
- PD35, one deviation: the memo key of a source has more than the source id, the compiled query
  and the limit. It also has the name, whether the name was given (`named`), `optional`, and the
  input of the step (its reference and its operation dependencies). The key has the input also
  for a text query. WHY: two values that share one binding must write equal metadata nodes and
  equal operation edges, and spec D16.3 says "equal and that get the same input". Result: one
  equal text-query source at two different inputs (for example a direct member and the last
  stage of a member chain) makes two Hub calls in one run. (Code:
  `_evaluation/candidate.py::_CandidateCompiler._source`.)
- PD36, one more caller: `sf.WithBudget` also passes `allow_source=True`. WHY: spec D16.3 does
  not refuse a budget. A budget wraps the whole Candidate at the root, and each compile check of
  the Candidate still applies. (Code: `_surface/budget.py`; test:
  `test_a_budget_keeps_a_block_with_a_source`.)
- PD36 and SV-12, one deviation: a source as a member of `sf.Fusion` is permitted. `sf.Fusion`
  gives the same value as `sf.Fanout(...) >> sf.Synthesize(...)`, which spec D16.3 permits, and
  one value cannot have two answers. A source as the writer of `sf.Fusion` is refused (spec
  point N21).
- A block with a member `sf.Model(..., context=[...])` can close with each step (`sf.Vote`, a
  panel `sf.Gate`, and the others), because the member is a model and gives a model answer. The
  limit to `sf.Concat` and `sf.Synthesize` is only for a block with a direct source member
  (spec point N22).
- The refusal of a position is in one module, `_surface/source_positions.py`. The check also
  reads the steps of a closed block, so a block with a source inside a Gate or a Cascade is
  refused (design review of U9, finding F1).
- U10, two rules for "has a source" (design review of U10, finding F6): the evaluate paths use
  `has_source(candidate)` (`_evaluation/source_run.py`), which reads the operations of the kind
  `source`. The chat path uses `screamingface.url4._has_source(topology)`, which reads the Recipe
  metadata (`chat_capabilities` in `_evaluation/capability_requirements.py`, and `_call_ids` in
  `_inference/calls.py`). WHY: a chat call has no compiled Candidate; this is the owner's choice
  for PD43. The compile writes an operation and a metadata node for each source, so the two rules
  agree today. If a later change makes them disagree, the evaluate path and the chat path can ask
  for different capabilities and token checks for the same Recipe.
- U10, SE-6 and SE-7 for `sf.evaluate`, one deviation (design review of U10, finding F10): spec
  D16.5 and SE-6 say that the refusal comes before a request. The checks of PD41 steps 3 and 4
  run after the compile, and the compile of a Recipe needs the benchmark document. Thus the
  client sends one `GET` of the benchmark document before the refusal. This request is free: it
  starts no run and calls no model. The client sends no capability read, no mint and no
  `POST /runs`. The tests assert `engine.log == [BENCHMARK]`
  (`tests/test_evaluate_source_tokens.py`).

Results of the build of U12 and U13 (2026-12-10), where the build is different from the text
above:

- U12, PD49: the first argument of `sf.DataSource` keeps the name `source`. Spec D17.2 writes
  `id`, which hides a Python built-in.
- U12, PD52: the operation of a source with a text query or `sf.REQUEST` depends on no
  operation (`depends_on=()`), in each position. Without this, one shared call in two positions
  gives two different sets of edges, and the reader refuses the text. The helper
  `_with_source_edges` of `_evaluation/url4.py` went away.
- U12, PD53: the refusal also covers a named `sf.Pipeline` that starts with a source and that
  is put after a stage (design review of U12, finding F1).
- U13, PD55: the default prompt of A27 does not go through `with_prompt`. `_model` takes the
  default prompt of its role from `role_default_prompt` in `_evaluation/policy.py`, and the URL4
  reader uses the same function. One rule for the two sides (design review of U13, finding F3).
- U13, PD52: a query model has a memo of its own. Its key has the route in the form that the
  call writes, the name, the prompt after A27, the params, and the input of the step. Two
  different sources with equal query models at one input thus share one call of the query
  model (design review of U13, findings F1 and F10; spec N29 for the owner). The key of a
  source with a query model has the reference of that call in the place of the query text.
- U13, one function: `_source` in `_evaluation/candidate.py` makes the source call for each
  kind of query. The first build of U13 had a second function with a copy of its second half
  (finding F2).
- U13, SB-18 and SB-19: the Engine does what the rows say, with no change of production code.
  A Case whose query model fails has the error of the gateway (for example
  `aigateway_http_400`), the route is not called, and the run goes on: its summary says
  `succeeded`, as for a failed source (SB-12). A blank query gives `syfthub_request_invalid`
  before a Hub request.
- U13: the role of a query model in the metadata is `query`, and the label of its operation
  ends with `query`. In a block, the trace row of a query model is under the member of its
  source. The source member has no usage of its own: the cost of the query model is in the
  usage of the run, which the Engine sends.
- U13, second review: the memo key of a query model has the params in the form that the call
  writes (`resolved_params`), so `{"seed": 1}` and `{"seed": "1"}` are one call. The key of a
  source no longer has a flag for "has a query model": the reference of the call says it.

Results of the build of U14 (2026-12-10), where the build is different from the text above:

- PD57: the store is the class `SourceConnection` in `_inference/source_auth.py`. It keeps
  the finished header value, not the token. The host is read at connect time (PD58), so a
  change of `SCREAMINGFACE_SYFTHUB_HOST` needs a new connect.
- PD59: a new module `_inference/source_route.py` answers "does this chat text call
  `/syfthub`". It is a copy of the walk of the Engine (`benchmarks/expression_routes.py`),
  because U14 changes no Engine code. A test compares the two walks (spec N30).
- PD60, the words "a replay skips all of them": this is true for the token checks only. A
  replay needs no connection and sends no header. The refusal of spec D16.6 stays: a replay of
  a published URL4 that has a source raises `SOURCE_NO_REPLAY`. No frozen copy with a source
  can exist today (a capture with a source is refused), so no run can reach this path.
- PD60, chat: URL4 text written by hand that calls `/syfthub`, on a Client with no
  connection, now raises `ValueError` before a request. Before U14 the request went out with
  no header, and the route refused it.
- Test files: `test_evaluate_source_tokens.py` and `test_model_inference_source_tokens.py`
  have the new names `test_evaluate_source_connection.py` and
  `test_model_inference_source_connection.py`. Shared helpers are in
  `tests/_source_connection_support.py` (design review of U14, finding F2).
- Rows that went away, each one replaced by a DC row or not possible with no keyword:
  SE-1 and SE-4 at the door (4 tests, DC-2); SE-5 (3 tests, DC-1 and DC-10); SE-6 (2 tests for
  a benchmark run and 1 for chat, DC-4); SE-7 (4 tests, DC-5); SE-9 (2 tests, DC-8); PD40 (2
  tests, DC-12); SE-10 (1 test, DC-7); ST-9 (1 test with 10 rows, DC-1 and DC-6); 2 tests of
  `test_source_fetch.py` (the token form); `test_a_replay_refuses_a_token` of
  `test_source_capability.py`. The ledger has the names.

Results of the build of U15 (2026-12-10), where the build is different from the text above:

- The Engine README changed in three sentences, not one: each place that had a name of the
  first design (`sf.SyftHub`, `SyftHub.fetch`, the token keyword). One Engine test is new.
- `test_routers_cascades_docs.py` and `test_sum_band_docs.py` changed one constant: they use
  the heading of the README part as a boundary.
- The exception of spec N28 is wider than "a quorum": a number as `quorum`, an optional member
  or a `sf.Gate` member. The docs and a test say the three cases.
- The cache sentence for a query model is for a benchmark run only. In a chat call, each model
  call has the cache off (plan PD24).
- No lint, format or build of `public-docs` ran. Some lines of the four pages are longer than
  the 100 columns of the Prettier setting; the pages had such lines before this unit.

Owner decision of 2026-12-10 after the build (spec A30, "for all points, go with the recommended
version"): the points N28 to N32 are closed, and the build stays as it is. One follow-up item
after this epic: one URL4 walk in the `url4` package, for the Engine and the client (N30). It
has no ticket yet.

Owner decision of 2026-12-11 (spec A31, "yes, it covers them too"): the older points that were
open after the build of U8 to U11 are closed, and each keeps what the build does. The points
are: spec N13 (the names `fetch` and `syfthub-source-v1`), N20 and part (a) of N22; U8
findings F5 and F12; U10 finding F9; U11 finding F10 (the Helm chart has no value for
`URL4_CLOUD_ADVERTISED_CAPABILITIES`). No code changed for this decision.

Owner decision of 2026-12-15 (spec A32, "yeah, do all of them"), after a code review of PR
`#2375`: each finding gets a fix, with a test first. Spec D18 has the rules. The changes:

- Engine, `world/syfthub_source.py`: `OriginGuardTransport` refuses the pay route of the Hub
  (`SyftHubPaymentRefused`); the reason is "not free" (D18.1).
- Engine, `world/refused_key_stop.py`: rule 1b reads the failure code of the Case (D18.2).
- Engine, `runs/store_core.py`: `forget_ended_credentials`, called by `settle`, by `stop` and
  by `reconcile` (D18.3). No migration: the column stays.
- Engine, `world/config.py`: `SyftHubSettings.credential` reads a host with the default port
  as the same Hub (D18.4); a bad port or a host that is not ASCII fails at load (D18.5).
- Engine, `world/connector.py`: `aclose` closes each client also when one close fails (D18.7).
- Client, `_inference/calls.py`: `chat.endpoint()` gives the header, or raises with no
  connection (D18.6). The test of PD43 for `endpoint()` is replaced.
- Client, `_case_views.py`: the D-c rule is only for a source operation (D18.7).
- No change for the web search cache (spec N8).

## 3. Units

Paths are under `apps/screamingface-engine/src/screamingface_engine/` unless they start with
another root. Tests are in `apps/screamingface-engine/tests/unit/`.

| # | Unit | Tests | Main files |
|---|---|---|---|
| U1 | The route | SR-1 … SR-24 | new `source_credentials.py`; `request_scope.py`; `world/config.py`; new `world/syfthub_source.py`; `world/factory.py`; `world/connector.py` (client ownership, `aclose`) |
| U2 | The credential lane | SC-1 … SC-20 | `job_env.py`; `runner_queue.py`; `ports.py`; `scheduling.py`; `adapters/queue_runner.py`; `adapters/inprocess.py`; `runner/main.py`; `local.py`; `rest/routes.py`; `rest/mounts.py`; `rest/chat_completions.py`; `rest/runs.py`; `rest/runs_boundary.py`; `runs/models/run.py`; new `runs/migrations/0004_run_source_credentials.py`; `runs/records.py`; `runs/store.py`; `runs/store_driver.py`; `runs/driver.py`; comment text in `world/gateway_transport.py`, `catalog/port.py` |
| U3 | Chart values | CH-1, CH-2 | `apps/screamingface-engine/deploy/helm/values.yaml`; `templates/configmap-runner-env.yaml`; a chart render test |
| U4 | Docs | DOC-1 | `apps/screamingface-engine/README.md` (new section "SyftHub sources") |
| U5 | The cache rule in the Engine (spec D14) | SC-21 … SC-34 | `source_credentials.py`; new `world/source_flow.py`; `world/gateway_transport.py`; `world/chat_turn.py`; `benchmarks/expression_routes.py`; README |
| U7 | The token on the chat calls of the `sf` client (spec D15) | ST-1 … ST-12, SC-35 | new `packages/screamingface/src/screamingface/_inference/source_auth.py`; `_inference/request.py`; `_inference/calls.py`; `_inference/transport.py`; `inference.py`; `chat.py`; `packages/screamingface/pyproject.toml`, `uv.lock`, `README.md`, `CHANGELOG.md`; `public-docs/src/pages/sf-client/api/ChatPage.vue`; Engine test `test_syfthub_lane_chat.py`, Engine README |
| U8 | Engine: a benchmark Candidate that reads a source (spec D16.2, D16.6; `OME-2155`) | SR-25 … SR-29, SC-36, CAP-1, CAP-2, SB-1 … SB-17 | `world/syfthub_source.py`; `world/refused_key_stop.py`; `config.py`; `rest/capabilities.py`; new test `test_syfthub_benchmark_candidate.py`; new test `test_syfthub_run_stop.py`; `test_syfthub_route.py`; `test_syfthub_lane_chat.py`; the capability tests |
| U9 | Client: the source value and its compile (spec D16.1 to D16.4; `OME-2156`) | SV-1 … SV-17 | new `packages/screamingface/src/screamingface/source.py`; `__init__.py`; `recipe.py`; `model.py`; `fusion.py`; `_surface/chain.py`; `_surface/fanout.py`; `_surface/rebuild.py`; `_surface/render.py`; `_evaluation/candidate.py`; `_evaluation/model.py`; `_evaluation/topology.py`; `_evaluation/url4.py`; `url4.py`; `_operation_bindings.py`; `_evaluation/results.py`; `report.py`; `_ui/cards.py`; `_ui/report_view.py` |
| U10 | Client: the token, the checks and the test call (spec D16.5 to D16.8; `OME-2156`) | SE-1 … SE-13 | `client.py`; `_default_client.py`; `_evaluation/runner.py`; `_evaluation/url4.py`; `_evaluation/capability_requirements.py`; `_core/ports.py`; `_engine/transport.py`; `_engine/run_client.py`; `_engine/runs.py`; `_engine/root_get.py`; new `_engine/source_fetch.py`; `inference.py`; `_inference/calls.py`; `tests/public_surface_snapshot.json` |
| U11 | Docs for U8 to U10 | DOC-2 | `packages/screamingface/README.md`, `CHANGELOG.md`; `public-docs/src/pages/sf-client/api/RecipesPage.vue`, `ChatPage.vue`, the page of `evaluate`; `apps/screamingface-engine/README.md` |
| U12 | Client: `sf.DataSource` and `sf.REQUEST` (spec D17.2, D17.3; `OME-2156`) | DS-1 … DS-8 | `packages/screamingface/src/screamingface/source.py`; `__init__.py`; `model.py`; `recipe.py`; `url4.py`; `_surface/source_positions.py`; `_surface/chain.py`; `_surface/rebuild.py`; `_surface/render.py`; `_evaluation/candidate.py`; `_evaluation/topology.py`; `_evaluation/url4.py`; `_ui/cards.py`; each text of a refusal; `tests/public_surface_snapshot.json` |
| U13 | A model that writes the query (spec D17.3; `OME-2155` for the Engine tests, `OME-2156`) | SB-18, SB-19, DQ-1 … DQ-10 | Engine: `tests/unit/test_syfthub_benchmark_candidate.py` (tests only). Client: `source.py`; `_surface/lowering.py`; `_evaluation/candidate.py`; `_evaluation/topology.py`; `_evaluation/model.py`; `_case_views.py`; `_ui/report_view.py`; `_engine/source_fetch.py` |
| U14 | Client: the token in `sf.connect` (spec D17.1; `OME-2152`, `OME-2156`) | DC-1 … DC-13 | `client.py`; `_default_client.py`; `_inference/source_auth.py`; `_inference/calls.py`; `inference.py`; `chat.py`; `_evaluation/source_run.py`; `_evaluation/runner.py`; `_engine/source_fetch.py`; `source.py`; `tests/public_surface_snapshot.json` |
| U15 | Docs for U12 to U14 (spec D17.4) | DOC-3 | `packages/screamingface/README.md`, `CHANGELOG.md`; `public-docs/src/pages/sf-client/api/RecipesPage.vue`, `ChatPage.vue`, `ClientsPage.vue`, `ModulesPage.vue`; `apps/screamingface-engine/README.md` (one sentence) |
| U6 | The label of upstream routes in url4 (spec D14) | `test_upstream_routes.py` | new `packages/url4/src/url4/dag/upstream.py`; `packages/url4/src/url4/dag/executor.py`; `packages/url4/src/url4/dag/nodes/iteration.py`; `packages/url4/src/url4/dag/attachments.py`; `packages/url4/src/url4/dag/_materialize.py`; `packages/url4/src/url4/peer/_inprocess.py`; `packages/url4/src/url4/peer/_dispatch.py`; `packages/url4/src/url4/__init__.py` |

### U1. The route

Module `world/syfthub_source.py` is the only module that imports `syfthub`. It has three parts:
the request check, the adapter (SDK calls), and the formatter. `world/factory.py` installs the
route in `_install_internal_routes_or_close(world, cfg)`, as it installs the Router steps.

Handler order (spec D4): request check, frozen-copy check, configuration check, credential
check, source read, search.

Adapter rules: one `AsyncHub(hub_url, token=token, options=Options(http_client=<world client>, retry=<2 attempts>))`
for each call, closed at the end of the call; the Hub URL and a non-empty token are always
given (spec D5 INVARIANT); the source is read one time before the search and is refused when
its Space origin is not the configured origin or when `Source.free` is false; the search is
`hub.search(query, [source], limit=limit).execute()`; the full call is inside
`asyncio.timeout(45)`; `CancelledError` is not caught. A failed source row gives a transient
error when the SDK marks the row retryable, and `syfthub_source_unavailable` when it does not.

| Test | What it proves |
|---|---|
| SR-1 | The parser accepts a valid header, with and without base64 padding, and gives `{host: token}` |
| SR-2 | The parser refuses: two header values, a comma, no `:`, bad base64, a payload that is not a JSON object, a host that is not `target_identity`, `target_type` not `http_source`, `credential_type` not `Bearer`, an empty `credential_value`, a value larger than 8192 bytes |
| SR-3 | The error text of each SR-2 case does not contain the token or the payload |
| SR-4 | `RequestScope` keeps `source_credentials` read-only, the default is empty, and `repr(scope)` does not contain the token |
| SR-5 | The world configuration reads the two settings; the Hub default is the public Hub; an `http` URL is refused for a host that is not loopback, and accepted for a loopback host |
| SR-6 | The route `/syfthub` is installed, also when the Space URL is not configured, and it is not a direct mount |
| SR-7 | Request check: a source id that is not `owner/slug` (two lines, a slash at the start, an empty text), an empty query, an unknown param, and `limit` of `0`, `21` and `x` give the permanent `syfthub_request_invalid`. White space at the two ends is removed |
| SR-8 | A capture run and a replay run give the permanent `syfthub_frozen_copy_unsupported`, with no HTTP call |
| SR-9 | No Space URL gives the permanent `syfthub_unconfigured`, with no HTTP call |
| SR-10 | No credential, or a credential for a different host, gives the permanent `syfthub_credential_missing`, with no HTTP call |
| SR-11 | The order of SR-7 to SR-10: a request that breaks all of them gets `syfthub_request_invalid`, and so on down the table |
| SR-12 | Success with `FakeHub`: the result has the numbered blocks of spec D3, best score first, with `URL:` and `Published:` only when the metadata has them as text |
| SR-13 | No documents gives `No documents found in owner/slug.` |
| SR-14 | A result above 32768 bytes is cut by `truncate_tool_result`, and the mark is at the end |
| SR-15 | `limit` reaches the SDK; the default is 5 |
| SR-16 | The same Space reply gives the same bytes two times |
| SR-17 | A source on a different Space gives `syfthub_source_unavailable`, and no request goes to that Space |
| SR-18 | A source that is not free gives `syfthub_source_unavailable`, with no search and no wallet call |
| SR-19 | The Hub refuses the token (401): `syfthub_credential_refused`, permanent |
| SR-20 | Source not found, and Hub 403: `syfthub_source_unavailable`, permanent. A Hub 500, a network error and a rate limit: `syfthub_unavailable`, transient |
| SR-21 | The time limit: a Space that does not answer gives the transient `syfthub_unavailable` (the test uses a small limit) |
| SR-22 | The origin rule: the client refuses a request to a third origin, and does not follow a redirect from the Hub or from the Space |
| SR-23 | With `SYFTHUB_TOKEN` and `SYFTHUB_URL` set in the process environment and no credential in the scope, the route gives `syfthub_credential_missing` and makes no HTTP call |
| SR-24 | The token is in no error text and in no log record of SR-12, SR-19 and SR-20. The world closes the HTTP client in `aclose` |

### U2. The credential lane

One helper reads the header from a request (`headers.getlist`) and gives the mapping. Each entry
point gives its own form of the 400 `malformed_header` refusal.

| Test | What it proves |
|---|---|
| SC-1 | The environment form: a mapping goes to `URL4_CLOUD_SOURCE_CREDENTIALS` and back; an empty mapping writes no key |
| SC-2 | The key is in `WRITTEN_BY_APP`; the contract tests of `job_env` hold |
| SC-3 | The queue message carries the key, and `request_scope_from_env` gives `RequestScope.source_credentials` |
| SC-4 | The in-process runner writes the key for this run and removes an ambient copy when the run has none |
| SC-5 | `GET /?q=` with the header: the scheduled run carries the credential. A bad header gives 400 `malformed_header`, and no run is scheduled |
| SC-6 | A mount call: the same two cases, with the mount's error form. The verified identity rule of the mount (MC-D3) still holds for each other header |
| SC-7 | The chat path: the same two cases, with the chat error form |
| SC-8 | `warm_pool.deploy_env` removes the key from the base environment of a child |
| SC-9 | The local sync path (`request_scope_from_headers`, `local.py`): the scope has the credential; a bad header gives 400 |
| SC-10 | `POST /runs` with the header: the Run row has the JSON text. Without the header the column is null |
| SC-11 | A bad header on `POST /runs` gives 400 `malformed_header`, and no Run row is written |
| SC-12 | A second `POST /runs` with the same client key and a different header does not change the stored value |
| SC-13 | The RunDriver starts each Candidate of the Run with the credential of the row |
| SC-14 | The migration adds the column to a database at 0003, and the autodetector then proposes no change |
| SC-15 | No body of the run API (`POST /runs`, `GET /runs`, `GET /runs/{id}`) contains the token or the column name |
| SC-16 | The upstream headers to aigateway (`gateway_transport._headers`, `forwarded_headers`) do not contain the credential or the `URL4-Auth-Token` header |
| SC-17 | `repr` of `RunSpec` and `StartPlan` does not contain the token |
| SC-18 | End to end in local mode with `FakeHub`: a request with the header and the expression `/syfthub(alice/notes)!'query'` gives the documents text |
| SC-19 | End to end without the header: the run fails with `syfthub_credential_missing` |
| SC-20 | The log records of SC-5, SC-10 and SC-18 do not contain the token |

Text changes: the INVARIANT text of `job_env.py` ("no bearer token is carried anywhere in this
app"), the text of `job_env.SECRET`, and the same statement in `world/gateway_transport.py`,
`adapters/queue_runner.py` and `catalog/port.py` say the new rule: the Engine carries one
source credential when the caller gives the `URL4-Auth-Token` header (owner decision A2), as
plain text (owner decision N5), and never forwards it to aigateway.

### U3. Chart values

| Test | What it proves |
|---|---|
| CH-1 | With the two values set, the runner environment ConfigMap has `URL4_CLOUD_SYFTHUB_URL` and `URL4_CLOUD_SYFTHUB_SPACE_URL` |
| CH-2 | With no values, the ConfigMap has neither key, and the default render is the same as before |

### U4. Docs

DOC-1: the README section "SyftHub sources" has the call contract, the forms of the spec D2
table, the seven url4 rules, how to make the header (a short shell example), the two settings,
the failure codes, and the limits (no frozen copy, no payment, one Space, the chat form). Each
expression of the section parses with the url4 package (one test).

### U5. The cache rule in the Engine

Test file: `tests/unit/test_syfthub_request_cache.py`. Each test builds the world with
`build_world`, a `FakeHub`, and a mock aigateway that records each request body.

| Test | What it proves |
|---|---|
| SC-21 | A model call that receives the documents has `cache: {"use-cache": false}`, for a run policy that is not stated, on, or off |
| SC-22 | A model call before the route (a rewrite step) has no `cache` field, for a run policy that is not stated or on; the call after the route has the opt-out |
| SC-23 | A model call in a branch beside the route has no `cache` field |
| SC-24 | A run that does not call the route sends no `cache` field |
| SC-25 | The default reduce of a fan-out with the route has the opt-out; the other branch does not |
| SC-26 | A second model call on the answer of the first has the opt-out |
| SC-27 | Each request of a tool loop after the route has the opt-out. The tool call still asks the web search cache and fills it |
| SC-28 | A replay call keeps its body; the live path gets the opt-out |
| SC-29 | Code that no handler call encloses does not follow a private source |
| SC-30 | In a chat turn whose recipe names the route, a model call before the route reads the history and has the opt-out, for a run policy that is not stated or on (contrast: SC-22) |
| SC-31 | In a chat turn whose recipe names the route only inside the context of one model call, a call beside it has the opt-out (contrast: SC-23) |
| SC-32 | A chat turn whose recipe does not name the route sends no `cache` field |
| SC-33 | The chat rule starts with the turn and stops with it. A recipe that cannot be read gives the wide answer |
| SC-34 | In a chat turn, a data reference with a variable path (`/$x`) that calls the route at run time counts as the route: a call beside it has the opt-out |

### U6. The label of upstream routes in url4

Test file: `packages/url4/tests/unit/test_upstream_routes.py`. One node with small endpoints
that record `current_upstream_routes()`.

| Group | What it proves |
|---|---|
| Outside a run | The label is empty, and a note does nothing |
| The label follows the data | The handler has its own route; a call that receives the result has the source; a second hop keeps it; a named value carries it; the default reduce of a fan-out has the labels of all its sources; each row of an iteration and its reduce have it; a run nested in a handler labels the handler and the calls after it |
| The label does not go where the data does not go | A call before the source, a call beside the source (it reads its label after the source call), an expression with no source, a later run on the same node, and a second run at the same time do not have the source |
| Failure and guards | A source call that fails still labels the step that made it; a source with `;optional;retry` labels the step that reads it |
| Runs nested in a step | A call beside the source in a nested run does not have the source; a second run of a handler has the routes of its first run; a row does not have the routes of an earlier row (two rows, one at a time); a handler that is called directly has a label |
| Early fetch | Text that url4 fetched before the run started keeps its label; a fetch that url4 makes before the run starts reads the label of the code that started the run |
| The flow object | A nested flow records through its enclosing flows; a step reads the label of its starter one time; a task started under a flow records on that flow; a step with one input shares the label object of that input |

### U7. The token on the chat calls of the `sf` client

Test file: `packages/screamingface/tests/test_model_inference_source_tokens.py`. The mock Engine
of `tests/_chat_engine.py` records each request. SC-35 is in the Engine,
`tests/unit/test_syfthub_lane_chat.py`.

| Test | What it proves |
|---|---|
| ST-1 | The header value is `<host>:<base64url JSON>` with the four payload keys of spec D6.2, and no padding |
| ST-2 | The `model` field is the recipe text with no change. The token is not in the body or the URL |
| ST-3 | `None` and an empty dict send no header, and the body is the body of a call without the keyword |
| ST-4 | The header goes with `use_cache=False` (the two headers are there) and with `stream=True` |
| ST-5 | A second try of a call sends the header again |
| ST-6 | `client.chat` of an `AsyncClient` sends the header, plain and stream |
| ST-7 | `sf.chat` sends the header through the default client |
| ST-8 | `recipe.chat` refuses the keyword with `TypeError`, and sends no request |
| ST-9 | Each wrong value raises before a request, and the error text has no part of the token |
| ST-10 | The header parser of the Engine (`parse_source_credentials`) reads the value that the client makes, for a host with a port, an IPv6 host and a host with capital letters |
| ST-11 | The token and its encoded form are not in the text form of the call object, in a log line, or in the text of an error |
| ST-12 | `502 syfthub_credential_missing` raises `ExecutionError` with that code, permanent. `400 malformed_header` raises `PlanningError` |
| SC-35 | (Engine) A chat run that the route fails gives status 502, the code of the route, its message and `x-should-retry: false` |

Checks outside the test files, each run one time by hand:

- The design review tried 12 hosts and 9 tokens (non-ASCII, a newline, a quote, spaces, IPv6, a
  port): the Engine parser reads each value that the client accepts, except a value above the
  size limit of the Engine, which gets `400 malformed_header`.
- With the header line of `chat_headers` removed, six of the ST tests fail.

### U8. Engine: a benchmark Candidate that reads a source

Sub-issue `OME-2155`. New test files: `test_syfthub_benchmark_candidate.py` (SB-1 to SB-13) and
`test_syfthub_run_stop.py` (SB-14 to SB-17). SR-25 to SR-29 go in `test_syfthub_route.py`, SC-36
in `test_syfthub_lane_chat.py`, CAP-1 and CAP-2 in the capability tests. All tests are offline,
with `FakeHub` and a gateway stub. The expressions of the SB tests are the forms of PD34 and
PD37, written as text.

| Test | What it proves |
|---|---|
| SB-1 | FIRST. In a benchmark run, the judge call that reads an answer made from source text has the cache off |
| SB-2 | Control: with a Candidate that has no source, the judge call keeps the policy of the run |
| SB-3 | Block form: `source_1` and a model are members, and the writer gets `{input, outputs}` with the documents in the slot of the source |
| SB-4 | The writer and each later model call of SB-3 have the cache off. A member model beside the source keeps the policy of the run |
| SB-5 | Block form with `sf.Concat` (the combine route) and a source member: the writer gets the joined text |
| SB-6 | Panel form: a source member with `;optional` that fails is left out, and a quorum that is met gives an answer |
| SB-7 | Pipeline form: a model writes the query (`'$model_1'`), the Hub gets that text, and the next model gets the documents |
| SB-8 | Context form on a model that is not a writer, text Case: the model gets the system prompt and the object with the Case input and the documents |
| SB-9 | Context form, Case with a picture: the model gets the picture and the text. The Hub gets no picture (PD28) |
| SB-10 | One named source that two models read: one call to the Hub |
| SB-11 | `'$input'` as the query: a text Case gives the Case text. A Case that is an envelope gives its last user message |
| SB-12 | A source call that fails with `syfthub_source_unavailable` gives an error row with that code for its Case. The run goes on, and the next Case can answer |
| SB-13 | The cost summary of a run with a source member stays `complete`: the route records no cost |
| SB-14 | `syfthub_credential_missing` stops the run at the first Case. The run fails with that code. The Hub gets no call for a later Case |
| SB-15 | `syfthub_credential_refused` stops the run in the same way |
| SB-16 | Each other `syfthub_*` code does not stop the run |
| SB-17 | `POST /runs` with the token header and a Candidate with a source: the Candidate run gets the token from the Run row and answers |
| SR-25 | A query that is a v1 envelope: the Hub gets the text of the last user message |
| SR-26 | A v2 envelope with picture and file parts: the Hub gets the text parts only, joined with a line break |
| SR-27 | An envelope with no user text: `syfthub_request_invalid`, and no call to the Hub |
| SR-28 | Plain text goes with no change, also text that starts with `{` and JSON that is not an envelope |
| SR-29 | An envelope that the parser refuses: `syfthub_request_invalid` |
| SC-36 | A chat run with the README recipe `/syfthub(nasa/news)!'$input'`: the Hub gets the last user message, and not the JSON of the conversation |
| CAP-1 | The settings accept `syfthub-source-v1` as an advertised id, with no dependency. An unknown id is refused as before |
| CAP-2 | `GET /v1/capabilities` has the id when it is advertised, and not when it is not |

Checks outside the test files, each run one time by hand:

- With the envelope function of PD28 removed, SR-25, SR-26, SB-9, SB-11 and SC-36 fail.
- With the call of `note_source_refusal` removed, SB-14 and SB-15 fail.
- A search of the test output and the log records of SB-14 and SB-15 for the token text finds
  nothing.

### U9. Client: the source value and its compile

Sub-issue `OME-2156`. New test files in `packages/screamingface/tests/`:
`test_source_value.py` (SV-1, SV-2), `test_source_compile.py` (SV-3 to SV-12, SV-15),
`test_source_topology.py` (SV-13, SV-14), `test_source_results.py` (SV-16) and
`test_source_engine_forms.py` (SV-17). Each test of an emitted text compares the full text.

| Test | What it proves |
|---|---|
| SV-1 | Each wrong argument of `sf.SyftHub` raises at build time: a source id with no slash, with a scheme, with a `.` or `..` part; a blank query; a query that is not text; a limit of 0, 21, `True` or `1.5`; a wrong name; an `optional` that is not a `bool` |
| SV-2 | The value is frozen. Two equal values are equal. Its text form builds an equal value. `sf.INPUT` is one object with the text form `sf.INPUT`. `sf.SyftHub` and `sf.INPUT` are public names |
| SV-3 | Three recipes with no source (a model, a block, a pipeline) compile to the same bytes as before this unit |
| SV-4 | A source as a `Fanout` member: the call `source_1:0.0:/syfthub(nasa/news)!'...';limit=5`, and the writer reads `$source_1` in the slot of the member |
| SV-5 | A query text with a `$`, a quote and a backslash is in the call as text of the user (the escape of a prompt) |
| SV-6 | `sf.INPUT`: `'$input'` at the start of a recipe, `'$model_1'` after a stage, and `'$model_1'` for a member of a block that follows a stage |
| SV-7 | A source member with `optional=True` and a quorum compiles to the panel form with `;optional` |
| SV-8 | A source as a stage: the next model reads `$source_1`. A `Pipeline` with a source stage as a `Fanout` member is made flat |
| SV-9 | `context=` on a model: the model call has `{input: '$input', outputs: {member_1: '$source_1'}}`. Two sources give two slots. A model after a stage has `input: '$model_1'` |
| SV-10 | The same source value in the `context` of two `Fanout` members compiles to one `source_1` call |
| SV-11 | Two different values, and one value with `sf.INPUT` at two different inputs, compile to two calls |
| SV-12 | Each refusal of spec D16.3 raises before a request, with a message that names the piece: a recipe that is a source alone; a recipe that ends with a source; a source as the writer of `sf.Synthesize`, as the model of `sf.Judge`, as a member of `sf.Fusion`, inside a Gate, a Cascade, a Router and a corrective piece; a block with a source member and `sf.Vote`, `sf.Median`, `sf.Mean`, `sf.Rank`, `sf.Filter`, `sf.First`, `sf.Merge` or `sf.Judge`; `signals=` with a source member; `sf.Fanout(prompt=...)` with a source member; a model with `context` as a writer, a judge or a selector; a `context` item that is not a `sf.SyftHub`; an empty `context` |
| SV-13 | For each form of SV-4 to SV-10: the metadata has the nodes of PD38, and decode, rebuild and compile give the same bytes. The rendered text of the recipe builds an equal recipe |
| SV-14 | The reader refuses a text with a source call and no node, a node and no call, a source call with a different path, a second param, or a query that is not the query of the node |
| SV-15 | The Candidate of a recipe with a source: `models` has model routes only, the operations have `op_source_1` with the kind `source` and the right dependencies, and there is no parameter record for the source |
| SV-16 | A result with a source member: the member has `kind="source"`, no models and no usage. The report view and the cards render it with the source id and raise no error |
| SV-17 | Cross-check with Engine code (as ST-10): each compiled form passes `check_recipe` of the Engine, and runs on a url4 node with test handlers for `/syfthub` and the model routes |

Checks outside the test files, each run one time by hand:

- With the memo of PD35 removed, SV-10 fails.
- With `allow_source` set to `True` by default, the writer rows of `sf.Synthesize` and
  `sf.Fusion` and the rows of the corrective pieces of SV-12 fail (result of the build: 9 rows).
  The other rows have a check of their own.
- The diff of each existing golden text in the client tests is empty.

### U10. Client: the token, the checks and the test call

Sub-issue `OME-2156`. New test files: `test_evaluate_source_tokens.py` (SE-1 to SE-9, SE-12),
`test_source_fetch.py` (SE-11). SE-10 goes in `test_model_inference_source_tokens.py` in the
place of ST-8. The run tests use the mock Engine of `tests/test_runs_wire.py`.

| Test | What it proves |
|---|---|
| SE-1 | `sf.evaluate(..., source_tokens=...)` sends the header of spec D6 on `POST /runs`. The body has no token. Each other request of the run (the reads, the WebSocket) has no token header |
| SE-2 | `None` and an empty dict send no header, and the body is the body of a call without the keyword |
| SE-3 | A second try of `POST /runs` sends the header again |
| SE-4 | The async client, the module function `sf.evaluate` and a run with `detach=True` send the header |
| SE-5 | Each wrong value raises before a request. The token and its encoded form are in no error text, no text form of a run object, no log line, and no file that the client saves for the run |
| SE-6 | A recipe with a source and no token raises `ValueError` before a request, for `sf.evaluate`, `recipe.chat` and `fetch()` |
| SE-7 | A recipe with a source and `capture=True` is refused before a request. A replay with `source_tokens` raises `TypeError` |
| SE-8 | Capability: an Engine that does not advertise `syfthub-source-v1` gives `EngineCapabilityError` before `POST /runs`. A recipe with no source asks for nothing. A chat call with hand-written URL4 text asks for nothing |
| SE-9 | An evaluation URL4 text that has a Candidate with a source runs with the header and the same checks |
| SE-10 | `recipe.chat` sends the header, plain and stream (replaces ST-8) |
| SE-11 | `fetch()`: one `GET /?q=` with the exact expression of PD34, the run capability header and the token header. 200 gives the text. A `syfthub_*` answer raises with that code. An answer that is not final raises, with no second request. `query=sf.INPUT` raises `ValueError` |
| SE-12 | A submission of a run with a source: `url4_expression` has the source call, `models` has no route, there is no `frozen_copy_id`, and the token is not in the payload |
| SE-13 | The public surface snapshot has `SyftHub`, `INPUT` and the new keywords, and the changelog names them |

Checks outside the test files, each run one time by hand:

- With the `headers` argument of `runs.create_sync` removed, SE-1, SE-3 and SE-4 fail.
- The header parser of the Engine reads the value of SE-1 (the function of ST-10 makes it, so
  no new test).

### U11. Docs for U8 to U10

DOC-2: the code blocks of the new README parts are run by the README tests of the client
(`tests/test_model_inference_readme.py` is the pattern) and of the Engine
(`test_syfthub_readme.py`). The public docs pages get the same examples. No lint of the public
docs runs in these gates; the ledger says so.

### U12. Client: `sf.DataSource` and `sf.REQUEST`

Sub-issue `OME-2156`. The test files of U9 stay, with the new names. The rows below are new or
replace a row of U9. Each test of an emitted text compares the full text.

| Test | What it proves |
|---|---|
| DS-1 | The id. `syfthub/owner/slug` is accepted. Refused when the value is built: an id with no provider (`nasa/news`), an unknown provider, a provider alone, one part too many, a `.` or `..` part, a character that is not ASCII. The text of the refusal has the known providers and the form `syfthub/owner/slug`. The other argument checks of SV-1 hold |
| DS-2 | The value is frozen, and two equal values are equal. Its text form, `DataSource('syfthub/nasa/news', query=sf.REQUEST)`, builds an equal value. `sf.REQUEST` is one object, also after a copy. `DataSource` and `REQUEST` are public names. `SyftHub` and `INPUT` are not names of the package (replaces SV-2) |
| DS-3 | The compiled bytes of each text-query form of SV-4, SV-5 and SV-7 to SV-10 are the bytes of the build of U9 |
| DS-4 | `sf.REQUEST` compiles to `'$input'`: at the start of a recipe, for a member of a block that follows a stage, and in the `context=` of a model that follows a stage (replaces SV-6) |
| DS-5 | One value with `sf.REQUEST` in the context of a model at the start and of a model after a stage compiles to one `source_1` call. Two different values compile to two calls (replaces SV-11) |
| DS-6 | The refusal of A28: `model >> source >> model` with a text query and with `sf.REQUEST` raises before a request, and the text names `query=sf.Model(...)` and `context=`. A source as the first stage compiles |
| DS-7 | Metadata: the source node has `source: "syfthub/nasa/news"`. Decode, rebuild and compile give the same bytes, and the rendered text builds an equal recipe. The reader refusals of SV-14 hold |
| DS-8 | The report view and the cards show the full id. The cross-check with Engine code of SV-17 holds for each form |

Checks outside the test files, each run one time by hand:

- With the input part put back in the memo key of PD52, DS-5 fails.
- With the check of PD53 removed, DS-6 fails.
- A search of the client for `SyftHub(`, `sf.INPUT` and `_Input` finds nothing in the source
  code and in the tests.

### U13. A model that writes the query

The Engine tests come first (sub-issue `OME-2155`, tests only): they prove the form that the
client compiles. Then the client (sub-issue `OME-2156`): new test file
`packages/screamingface/tests/test_source_query_model.py`.

| Test | What it proves |
|---|---|
| SB-18 | Engine. A benchmark Candidate in the form of spec D17.3: `model_1` reads `$input`, the source call has the query `$model_1`, and `model_2` reads `{input: '$input', outputs: {member_1: '$source_1'}}`. The Hub gets the answer of `model_1` as the query. The call of `model_1` can use the shared cache, and the call of `model_2` cannot (D14) |
| SB-19 | Engine. When the query model fails, the route is not called and the Case is an error. When the query model gives blank text, the Case has the code `syfthub_request_invalid` |
| DQ-1 | `query=sf.Model(...)` is accepted. A route string stays the text of the query. Refused when the value is built: a model with `context=`, a model with `optional=True`, a recipe that is not a `sf.Model`, a reducer |
| DQ-2 | The compile in `context=`, as full text: the call of the query model with `($input)`, the source call with the query `'$model_1'`, and the model call with `{input: '$input', outputs: {member_1: '$source_1'}}` |
| DQ-3 | A query model with no prompt compiles with the text of A27. A query model with a prompt keeps it. The default answer prompt of a model leaf is not in the call of a query model |
| DQ-4 | Positions: for a `Fanout` member the query model reads the input of the block; for a stage after a stage it reads `$model_1`, and the recipe is not refused by PD53; in the `context=` of a model after a stage it reads the input of that model |
| DQ-5 | One call for one value: the same value in the context of two `Fanout` members compiles to one query model call and one source call. The same value at two different inputs compiles to two of each |
| DQ-6 | The Candidate: `models` has the route of the query model, the operations have its operation with the kind `model`, `op_source_1` depends on it, and the query model has a parameter record as a model leaf has |
| DQ-7 | Metadata: the `query` key of the source node is a model node with the role `query`. Decode, rebuild and compile give the same bytes, and the rendered text builds an equal recipe. The reader refuses a source call whose query is not the binding of that node |
| DQ-8 | A result of a run with a query model: the Case view and the report render, the cost summary counts the call of the query model, and the source member has no usage of its own |
| DQ-9 | Cross-check with Engine code (as SV-17): the forms of DQ-2 and DQ-4 pass `check_recipe` of the Engine and run on a url4 node with test handlers. The handler of `/syfthub` gets the answer of the query model as its query |
| DQ-10 | `fetch()` refuses a value with `sf.REQUEST` and a value with a query model (`ValueError`) |

Checks outside the test files, each run one time by hand:

- With the default prompt of PD55 removed, DQ-3 fails.
- The diff of each existing golden text in the client tests is empty.

### U14. Client: the token in `sf.connect`

Sub-issues `OME-2152` (the chat calls) and `OME-2156`. New test file
`packages/screamingface/tests/test_source_connection.py`. The files
`test_evaluate_source_tokens.py` and `test_model_inference_source_tokens.py` change to the
connection form: each row of SE-1 to SE-11 and ST-1 to ST-12 that gives a `source_tokens`
keyword becomes a row with a connected Client, or goes away when a row below replaces it. The
ledger lists each row that goes away.

| Test | What it proves |
|---|---|
| DC-1 | `sf.connect("syfthub", api_key=...)`, the same call on `Client` and on `AsyncClient`: a `Connection` with the provider `syfthub`, the status `connected` and the method `api_key`, and no request. `disconnect` removes the token, and a second `disconnect` raises nothing. `method="oauth"` and a blank key raise. A plain `http` Engine address is not refused |
| DC-2 | After connect, `sf.evaluate` of a recipe with a data source sends the header of spec D6 on `POST /runs`, with the host `syfthub.openmined.org`. The body has no token, and each other request of the run has no token header. A second try sends the header again. The async client, the module function and a run with `detach=True` do the same (replaces SE-1, SE-3, SE-4) |
| DC-3 | A connected Client and a recipe with no data source: no request has the header |
| DC-4 | A recipe with a data source and no connection raises `ValueError` before `POST /runs`, for `sf.evaluate`, `recipe.chat` and `fetch()`. The text names `sf.connect("syfthub", api_key=...)` (replaces SE-6) |
| DC-5 | A data source and `capture=True` is refused before a request. A replay sends no header and raises nothing, also on a connected Client (replaces SE-7) |
| DC-6 | The setting of A29: with `SCREAMINGFACE_SYFTHUB_HOST` set, the header has that host before the colon and in `target_identity`. A value that is not a host raises at connect, and the text names the variable |
| DC-7 | `recipe.chat` sends the header, plain and stream (replaces SE-10) |
| DC-8 | URL4 text. A chat call whose text has a call of `/syfthub` sends the header. Text with no such call, and text that does not parse, send no header. Text with the call and no connection raises the error of DC-4. An evaluation URL4 text with a Candidate that has a source runs with the header (replaces SE-9) |
| DC-9 | `fetch()` has no keyword and uses the connection of the default Client. Its requests are the requests of SE-11 |
| DC-10 | The token and its encoded form are in no error text, no text form of a Client, a Connection or a run object, no log line and no file that the client saves (replaces SE-5) |
| DC-11 | After `sf.configure`, the new default Client has no token, and a run with a data source raises the error of DC-4 |
| DC-12 | The public surface snapshot has no `source_tokens` keyword, and it has `DataSource`, `REQUEST` and `fetch()` with no keyword |
| DC-13 | The header parser of the Engine reads the value that the client sends (the function of ST-10) |

Checks outside the test files, each run one time by hand:

- With the rule "only for a request that can read a source" of PD59 removed, DC-3 fails.
- A search of the client and of the docs for `source_tokens` finds nothing.

### U15. Docs for U12 to U14

DOC-3: the tests of U11 (`test_source_readme.py`, `test_source_changelog.py`,
`test_source_docs_pages.py`, `test_model_inference_readme.py`, the Engine
`test_syfthub_readme.py`) change to the new texts, and each code block runs offline. The client
README part gets the name "Give a model the documents of a data source". Its first example is
the one of spec D17.3 (connect, a query model, `context=`). The forms with a source as a
`Fanout` member and as a stage come after it, with the sentence that a model stage after a
source gets only the documents. The docs name the setting of PD58 and say that the token lasts
for the session. No lint of the public docs runs in these gates; the ledger says so.

## 4. After the build

- Ledger outcome, then a commit on the owner's word.
- Kind walkthrough (spec phase 3) and one live call: only on the owner's word.
- U8 to U11 (fifth amendment): built on 2026-12-08 and 2026-12-09 with the tiered build, one
  unit at a time, in the order of PD47, after the owner's word ("plan approved. go ahead"). No
  benchmark run against a real gateway was part of the build or of its checks. The ledger has
  the result of each unit.
- Pull request: the Linear issue and the proposed epic "SyftHub sources in url4 expressions"
  are made at PR-open, after the owner confirms.
- U12 to U15 (sixth amendment): the build starts only on the owner's word, with the tiered
  build, one unit at a time, in the order of PD63. The texts of `OME-2152` and `OME-2156` and
  the epic report change only on the owner's word.
