# Changelog

## Unreleased

### Added

* The leaderboard view of `sf.leaderboards.get(...)` shows a `cost` column: what reproducing each
  entry costs, as the Scoreboard serves it, with `—` for a baseline or an entry with no cost. The
  `kind` column is gone, the `action` header reads `Run` (the `fork` button still copies editable
  Python), and the header strip no longer shows the `notebook` field. The provenance label
  `licence` reads `license` on the leaderboard and on the Benchmark card. New members:
  `run_cost_usd` on `LeaderboardEntry` (`Decimal | None`, `None` from a Scoreboard that does not
  serve it).

* A `sf.Router` definition and an input text can be stored on the Engine before a call, and the
  call then sends them by reference. `Client.prepare_router_definition(router)` stores the
  definition and returns a `sf.PreparedRouterDefinition`. `Client.prepare_router_question(text)`
  stores the text and returns a `sf.PreparedRouterQuestion`. `AsyncClient` has the same two
  methods. Each value has the `sha256` digest, the `size_bytes` and the `expires_at` time (UTC,
  whole seconds) of the stored input, and a prepared definition also has the `revision` of its
  Router. Their constructors raise `TypeError`, so only these methods make one. `router.with_prepared_definition(ref)` returns a copy of the Router that sends its
  definition by reference. It checks at once that `ref` holds the definition of this Router; a
  Router with a `sf.Vote` synthesizer is checked when the call is compiled.
  `client.route_answer(router, question)` takes a `PreparedRouterQuestion` as `input`, and the
  classifier text limit counts its code points as for text. With a profile ID, `input` stays a
  `str`: a prepared question raises `TypeError` before any request. `Client.evaluate` takes a
  Router with a prepared definition as a candidate and raises `TypeError` for a prepared question.
  A plain string that looks like a reference stays text. Preparation limits: a definition is at
  most 65,536 bytes as canonical JSON and as the escaped text of the call; a question is not
  empty, has no lone surrogate, is at most 16,384 bytes as UTF-8, and is stored as given (no
  Unicode normalization). Preparing an input over a limit raises `PlanningError` with the code
  `invalid_request` and `details["field"]` set to `definition` or `input`, before any request. A
  prepared definition that no longer matches its Router raises the same error with the field
  `definition` before the run starts; the client never prepares it again by itself. Storing an
  input retries like other Engine requests. A stored answer cut off on the way back raises
  `EngineUnavailableError`, because the input may have been stored. This needs an Engine that
  advertises the capabilities `router-v1` and `router-input-ref-v1`; else the call raises
  `EngineCapabilityError`. New public names: `PreparedRouterDefinition` and
  `PreparedRouterQuestion`.

* A call that the SDK sends as one Engine URL can be up to 16,384 bytes once encoded, up from 8,192
  (OME-2196): `sf.classify`, `route_answer` with a named profile, and an inline `sf.Router` call.
  The Engine doubled its URL limit, and the SDK's local check follows it: a longer call still
  raises `PlanningError` with the code `uri_too_long` before any request. This needs an Engine with
  that change; an older Engine refuses a call above 8,192 bytes with the same code, and no run
  starts.

* The local leaderboard seed carries a Benchmark's `overview` (its description as a summary
  sentence, facts and titled sections) when the Engine catalogue serves one, so a local
  leaderboard page shows the same overview as the hosted one (OME-2159). No public API changes.

* `sf.Model(..., params={"web_search": False})` turns web search off for that model, as the chat
  guide describes. `sf.Judge` and `FieldRule.model` take the same opt-out in their `params`. Before,
  the SDK refused every `web_search` value, so a chat call built from `sf.Model` could not opt out
  of the search that OpenRouter routes run by default. `True` and the other search parameters stay
  reserved for Benchmark and Engine execution. Benchmark preflight accepts the opt-out on routes
  whose Gateway contract has no `web_search` parameter.

* A recipe can read a SyftHub source. `sf.DataSource(source, *, query, limit=5, name=None,
  optional=False)` is a recipe step that gets documents from one data source. It calls no model.
  The id is the provider, then the id of the provider: `syfthub/owner/slug`. `query` has no
  default. It is text, `sf.REQUEST` (the request of the run, in each place of a recipe), or a
  `sf.Model` that writes the query from the input of the step of the source, for example
  `query=sf.Model("anthropic/claude-haiku-4-5")`. A query model with no prompt gets a default
  prompt. `limit` is from 1 to 20. The main form is `context=[source, ...]` on `sf.Model`: the
  model gets the documents together with its input. A source can also be a member of a
  `sf.Fanout` block that closes with `sf.Synthesize` (with or without `sf.Concat` before it), a
  member of `sf.Fusion`, or a stage of a `sf.Pipeline`. A model stage after a source stage gets
  only the documents. A source after another stage raises `ValueError` when its query is text or
  `sf.REQUEST`. The client refuses a source in each other position before the run starts. Equal
  sources make one Hub call in each run of the recipe, except in a `sf.Fanout` with a number as
  `quorum`, with an optional member or with a `sf.Gate` member. Give your SyftHub token with
  `sf.connect("syfthub", api_key=...)`. No call takes the token as a keyword. The client keeps
  the token in memory for the session and sends no request at connect time. `Client.evaluate`,
  `AsyncClient.evaluate`, `sf.evaluate` and `recipe.chat.completions.create` send the token only
  in the `URL4-Auth-Token` request header of a request that can read a source, never in the
  recipe text or a request body. `SCREAMINGFACE_SYFTHUB_HOST` sets a different Hub host. A recipe
  with a source and no SyftHub connection raises `ValueError`. `capture=True` with a source
  raises `ValueError`. A replay (`pinned_cache=` or `score_id=`) sends no token. A recipe with a
  source needs an Engine that advertises the capability `syfthub-source-v1`; else the call
  raises `EngineCapabilityError`. A source member has the kind `source`, no models and no usage.
  `DataSource.fetch()` gets the documents of one source one time, as text, for a text query
  only. It uses the connection of the default client. It is for tests only. New public names:
  `DataSource` and `REQUEST`. New keyword: `context` on `sf.Model`. For a recipe with a
  source, the `headers` of `chat.endpoint()` have the header `URL4-Auth-Token` with your SyftHub
  token, so a different OpenAI client can call the recipe. Without a SyftHub connection,
  `endpoint()` raises `ValueError`.

* `client.chat.completions.create` and `sf.chat.completions.create` send the SyftHub token of
  `sf.connect("syfthub", api_key=...)` in the `URL4-Auth-Token` request header. They send it when
  the URL4 text calls the Engine route `/syfthub` (one data source on SyftHub), or when the recipe
  object has a `sf.DataSource`. The token is never in the recipe text or the request body. This
  needs an Engine that has the `/syfthub` route. The client keeps the token for the session.

* `Client.route_answer(profile, input)` accepts an authored `sf.Router` and returns a typed
  `RouterAnswer`. Set `capture=True` to get frozen-copy metadata, or pass `pinned_cache` to
  replay that copy without making a live provider call. Inline Router calls do not register
  a Run, so their `run_id` is `None`. Calls with a named string profile are unchanged.

* A detached Run's Candidates run until the Run's `deadline` (up to 7 days), not for 16 hours at
  most. This needs an Engine with that change; an older Engine still ends a Candidate after
  16 hours.
* The Engine has a new failure code, `worker_lost`, for every kind of run: a Candidate lost its
  worker, and the Engine found this more than 16 hours after it queued the Candidate or after the
  Run's `deadline`, so it does not start the Candidate again. An older Engine reports
  `queue_expired` for this case. Code that reads `queue_expired` must also read `worker_lost`.
* A root `sf.Router` can select one model per benchmark Case. Use `sf.ScoringClassifier` with
  `sf.RoutingPolicy(match="best")`, or a label classifier with `sf.RoutingPolicy(match="exact")`.
  A successful classification with no usable selection uses `default=` when set, or abstains
  otherwise. Classifier failures still fail the Case. The first implementation supports
  `select="one"` and requires an Engine with Router support.

* The notebook views show each Benchmark's provenance and saturation. A row of `sf.benchmarks.list()`
  carries a `saturation: ...` mark when the Engine served a verdict other than `unknown`. A
  Benchmark card shows the authors, the paper, harness and website links, the licence, the Human
  Baseline and Frontier Score, the saturation verdict, the content warning and the notebook that
  runs it, each only when the Benchmark declares it. `LeaderboardInfo` has `provenance` and
  `saturation`, read from the Scoreboard, and the leaderboard view shows the same strip above the
  rows. The card and rows no longer link an origin to a fixed collection page: every link comes
  from the Benchmark's own block. New members: `provenance` and `saturation` on `LeaderboardInfo`.

* A leaderboard submission from a run that failed to grade some of its Cases now says how many
  were graded (`graded_questions`), so the leaderboard can show "505 / 525 graded" beside the
  score. A fully graded run submits exactly what it did before.

* Each recipe has `chat`, so you can call an ensemble as a chat model with the call path of the
  OpenAI client: `recipe.chat.completions.create(...)`. `sf.Client().chat` and
  `sf.AsyncClient().chat` have the same path with `model` as a required keyword
  (`client.chat.completions.create(model=..., messages=...)`), and the module `sf.chat` is the
  same for the default client. The model is a recipe, a `sf.Url4`, URL4 text or a gateway model
  id. The reply has the OpenAI field names (`ChatCompletion`) and the short forms `reply.text`,
  `reply.tool_calls`, `reply.cost_usd` and `reply.trace_id`. `stream=True` gives a `ChatStream`.
  With an `AsyncClient`, the call returns an awaitable (an `AsyncChatStream` for a stream).
  `recipe.chat.endpoint()` and `client.chat.endpoint(model)` give the `base_url`, the `model`
  and the `headers` for another OpenAI client (`InferenceEndpoint`). A sampling parameter gives
  an `IgnoredParameterWarning` and is not sent. New public names: `InferenceEndpoint`,
  `ChatCompletion`, `ChatChoice`, `ChatMessage`, `ChatToolCall`, `ChatFunctionCall`,
  `ChatUsage`, `ChatCompletionChunk`, `ChatChunkChoice`, `ChatDelta`, `ChatDeltaToolCall`,
  `ChatStream`, `AsyncChatStream`, `InferenceInfo`, `FinalStep`, `IgnoredParameterWarning`, and
  the module `chat`. New member: `chat` on each recipe class, on `Client` and on `AsyncClient`.

* `sf.Client` and `sf.AsyncClient` accept the arguments of the OpenAI client, so code that
  uses chat completions needs a change only in the line that makes the client
  (`openai.OpenAI(...)` to `sf.Client(...)`). `api_key` is accepted, not kept and not sent.
  `base_url` is the Engine URL, with or without `/v1`. `timeout` and `max_retries` are the
  defaults of the chat calls of the client. Each other OpenAI argument is accepted and not used;
  an argument that is not used gives an `IgnoredParameterWarning`. In `create`, `messages`
  accepts the message object of a reply (`reply.choices[0].message`), `messages` and `tools`
  accept each iterable, `timeout` accepts an `httpx.Timeout`, and each other keyword of the
  OpenAI `create` (`extra_headers`, `extra_query`, `extra_body` and so on) is accepted and
  not sent. The reply types have `model_dump()`, `model_dump_json()` and
  `to_json()`, and the OpenAI attributes that the Engine never sets (for example
  `usage.prompt_tokens_details`) with the value `None`. Not in this change: a map of OpenAI
  model names, the OpenAI error classes, and the other OpenAI APIs (`client.responses`,
  `client.embeddings`).

* Tool calls are not available yet. A chat call that declares or uses a tool raises
  `PlanningError` with the code `tools_not_available`, before a request: `tools` or `functions`
  with at least one item, a `tool` message, or an assistant message with `tool_calls`.
  `error.details["param"]` names the place. `tools=[]` and `tools=None` are accepted;
  `tool_choice` and `function_call` are accepted and not sent. The Engine has the same check for
  each other client (HTTP 400, `tools_not_available`). The reply types keep `tool_calls`.

* `FinalStep.cached` (a `bool`, `False` by default) is `True` when the gateway cache served
  the final step. Then the counts of `FinalStep.usage` are 0, by the same rule as the top-level
  `usage`, so keep the last known context size on a hit. `FinalStep.to_dict()` has the key
  `cached` only when it is `True`.

* The `timeout` of a chat call is the limit of the full call: the model resolution (the
  catalogue read and the compile) counts too. When the limit passes before the request, the call
  raises the error of a client timeout and sends no request. Else the request and its tries get
  the time that is left. `timeout=None` is unchanged.

* A cancelled stream releases its connection. `AsyncChatStream` releases it on a task cancel,
  and `ChatStream` on each `BaseException` (for example `KeyboardInterrupt`). `close()` and
  `aclose()` mark the stream closed only after the release has ended, so a release that did not
  end runs again at the next call.

* Re-grading accepts `expected_target_revision` on sync and async clients. A catalogue or
  replay result on another revision is refused before submission (`regrade_target_mismatch`).
  The batch verifies returned score evidence and preserves unresolved journal state through
  tail recovery, log rotation and interrupted owner resolutions (OME-1958).

* `Client.regrade(score_id)` and `AsyncClient.regrade` move a published score onto its
  Benchmark's current revision (`OME-1909`): the score's url4 is rebuilt against today's
  Benchmark, replayed from its pinned cache with its answer seed at no Candidate cost, and posted
  as a new entry credited to the score's submitter, at no model cost: every Candidate and judge
  reply comes from the cache, and any cache miss submits nothing (`regrade_incomplete`). For ScreamingFace
  re-graders only; `LeaderboardError.existing_score_id` names the re-grade a repeat ran into.
  `LeaderboardScore.regraded_from` names the score a re-graded entry came from, and a re-grade
  of a re-graded entry is refused (`regrade_the_source`) naming that root score to re-grade.

- `Benchmark.provenance.contributors` names the GitHub handles of whoever wrote a Benchmark
  from outside the team; such a Benchmark's `origin` is `external`.

- The notebook filter of `sf.models.list()` and `sf.benchmarks.list()` matches each word of the
  query, in any order: `claude 5.5` shows the entries that contain both words.

- `sf.credits()` now renders as a notebook card in the connection panel's style, instead of
  the plain dataclass repr. An unavailable amount says why ("Not connected", "Key
  rejected", "Lookup failed", "Not supported", "Unreadable response", "Not available on
  hosted"), in the card and in the connection panel. When no amount is known, the card
  shows one "Credits unavailable" box (OME-1935). A hosted panel says "Lookup failed" when
  the credit request fails, and a rejected management key reads "Management key
  rejected" on the account box (OME-1968). A rejected execution key still reads "Key
  rejected" on both boxes.

- Notebook credits now show account credit separately from the key spending cap,
  with optional account settings and visible-only five-minute refresh. OpenRouter
  evaluations emit a nonblocking notice for a confirmed zero read within five minutes.

* `sf.credits()`, `Client.credits()` and `AsyncClient.credits()` expose independent provider
  account balance, key allowance, and hosted allowance observations. OpenRouter account totals
  require a verified management key; unknown amounts remain unavailable. Clients can set or
  remove the management key, and the connection card shows balances with manual refresh.
  Hosted allowance comes from the caller's limited OpenRouter execution key; the platform
  account balance is never exposed.

### Breaking changes

* **screamingface:** `sf.Gate` is the one branch construct (E4c, `OME-1291`). `then=` and `otherwise=` each take a reducer step (after a `sf.Fanout`), a recipe (a route, a `sf.Model`, a chain or another `sf.Gate`), `sf.abstain()` or `sf.fail()`. The E4b limits are gone: `then=` is not only `sf.Vote()`, and a gated vote can read `over=sf.Extract(...)`. A Gate whose condition reads a label of the input (`sf.label(sel) == "x"`) is a recipe, and nested Gates give an N-way choice. A Gate whose `otherwise=` is a recipe runs it only when the comparison is false: when the panel gives no answer, the Case abstains, and when the number is missing, the Case fails with `signal_missing`. See the README section "Choose whether a model runs".

* **screamingface:** the E4b gate fallback runs only on the Cases where the gate takes it (E4c, `OME-1291`). An `sf.JudgePick` or `sf.Synthesize` in `otherwise=` makes no call when the gate keeps the majority or the number is in the abstain band, and its failure fails only the Cases that take it. The cost of a gated recipe goes down, and its operation list changes: the fallback operation is not in the Cases that did not run it. A url4 that an E4b SDK compiled runs as before, with the fallback on every Case.

* **screamingface:** the Engine now runs every `evaluate` as a Run it drives (`OME-1837`). The
  Client sends the evaluation once and follows it on one connection; it starts no Candidate
  itself. `evaluate` therefore needs an Engine that runs Runs: an older Engine raises
  `EngineCapabilityError` with the upgrade to make, and an Engine with Runs off raises
  `ExecutionError("runs_off")` (an evaluation no longer runs without a Run). `Run.wait()` now
  follows the Run and returns its `Report` (it returned the `Run`, and took `timeout=`).

* **screamingface:** `run_transport` on `Client` and `AsyncClient` takes a transport that follows
  a Run (`OME-1837`): `register_run`, `follow_run`, `cancel_run` and `close`, the shape of the
  `SyncRunTransport` and `AsyncRunTransport` protocols. A custom transport that ran one Candidate
  at a time with `run()` and `cancel_active()` no longer works, since the Engine runs every
  Candidate: `Client(run_transport=...)` and `AsyncClient(run_transport=...)` now raise
  `TypeError` naming the methods it lacks.

* **screamingface:** `evaluate` no longer captures a pinned cache by default. Capture is now
  opt-in: pass `capture=True` to `sf.evaluate`, `Client.evaluate` or `AsyncClient.evaluate` to
  store the run's answers so the score can be reproduced. A run without `capture=True` has no
  `pinned_cache` and no `capture_status`. A replay still never captures.

* `sf.configure(engine_url=...)` with a non-default Engine now requires `scoreboard_url=`, and
  `SCREAMINGFACE_ENGINE_URL` requires `SCREAMINGFACE_SCOREBOARD_URL`. Previously the pair fell
  back to the hosted leaderboard, so a local or preview run could publish there.
  `sf.Client(...)` is unchanged.

* **screamingface:** the frozen copy is called a **pinned cache** in the Python API (`OME-1613`).
  `CandidateResult.frozen_copy_id` and `LeaderboardScore.frozen_copy_id` are renamed to
  `pinned_cache`, with no alias; the constructor keyword changes the same way. The report JSON
  (`to_json()` / `to_dict()`) and the Scoreboard wire keep the key `frozen_copy_id`, so exported
  reports are unchanged.

* **screamingface:** `sf.reproduce`, `Client.reproduce` and `AsyncClient.reproduce` are removed
  (`OME-1613`). Replay a published run with `sf.evaluate(pinned_cache="<id>")`, or a score you
  submitted with `sf.evaluate(score_id="<id>")`; `record=` is now `record_reproduction=`. The
  verdict is on `CandidateResult.reproduction`, and `Reproduction.result` is gone (the result is
  the object that carries the verdict). A replay that cannot start raises `sf.ReproductionError`
  instead of returning a `not_reproducible` or `replay_unsupported` verdict.

* **screamingface:** recipes are a chain of steps joined with `>>`: map, score, narrow, then
  reduce or write (E4b, `OME-1653`). `sf.Fanout(members, signals=, quorum=, name=, prompt=)`
  sends the input to every member, an optional `sf.Judge` scores them, the optional narrow steps
  `sf.Rank`, `sf.Filter` and `sf.Concat` keep some of them, and one reducer or one
  `sf.Synthesize(model, prompt=)` writer ends the block. The SDK is experimental, so the old names
  are gone with no alias, except the `sf.Fusion` shortcut (see "Kept" below). Move a recipe with
  this table:

  | Removed | Use instead |
  |---|---|
  | `sf.Pipeline([sf.Fusion(m, synthesizer=sf.Rank(...)), writer])` (also `sf.Filter`, `sf.Concat`) | `sf.Fanout(m) >> sf.Rank(...) >> sf.Synthesize(writer)` |
  | `recipe.then(next)` | `recipe >> next` |
  | `sf.Pipeline(stages=[...])` | `sf.Pipeline(steps=[...])` (or the list as the first argument); `stages=` raises `TypeError` |
  | `extract=` on `sf.Vote`, `sf.Median`, `sf.Mean` and `sf.Filter` | `over=` (the same rule names, `"field:<path>"`, or `sf.Extract(...)`) |
  | `sf.Filter(where=<signal comparison>, extract=...)` | no replacement: `over=` works only with `sf.matches(...)`, and `over=` with a signal comparison raises `ValueError` |
  | `sf.Pick(field, order="max")` / `order="min"` | `sf.ArgMax("field:<field>")` / `sf.ArgMin("field:<field>")` |
  | `sf.Pick(by_signal=s, order="max")` / `order="min"` | `sf.ArgMax(s)` / `sf.ArgMin(s)` |
  | `sf.Pick(field, equals=v, normalize=n)` | `sf.First(where=sf.field(field, normalize=n) == v)` |
  | `sf.Judge(j, returns="label", rubric=r)` | `sf.JudgePick(j, rubric=r)` |
  | `sf.Judge(j, returns="scores", rubric=r)` as the synthesizer | `sf.Judge(j, rubric=r) >> sf.ArgMax("score:judge")` |
  | `sf.Judge(j, returns="scores", rubric=r, order="min")` | `sf.Judge(j, rubric=r) >> sf.ArgMin("score:judge")` |
  | `sf.Rank(k, by=sf.Judge(...))` | `sf.Judge(...) >> sf.Rank(k, by="score:judge", order=...)` |
  | `sf.Rank(k, by_field=f)` | `sf.Rank(k, by="field:<f>")` |
  | `sf.Rank(k, by_signal=s, order=o)` | `sf.Rank(k, by=s, order=o)` |
  | `sf.Filter(where=sf.signal("score:judge") >= x, judge=sf.Judge(...))` | `sf.Judge(...) >> sf.Filter(where=sf.signal("score:judge") >= x)` |
  | `sf.Vote(weights=sf.signal("score:judge"), judge=sf.Judge(...))` | `sf.Judge(...) >> sf.Vote(weights="score:judge")` |
  | `sf.Vote(gate=sf.Gate(observe, cmp, threshold, otherwise=..., abstain_band=(lo, hi)))` | `sf.Gate(when=<ref> <cmp> threshold, then=sf.Vote(...), otherwise=..., abstain_if=<ref>.between(lo, hi))`, where `<ref>` is `sf.agreement()`, `sf.signal(name).chosen()` or `sf.signal(name).mean()` |
  | gate `otherwise=sf.Judge(..., returns="label")` / `otherwise=sf.Model(...)` | `otherwise=sf.JudgePick(...)` / `otherwise=sf.Synthesize(...)` |
  | `sf.Reduce(op, ...)` (the block forms) | the named steps: `plurality` and `weighted` → `sf.Vote`; `median` → `sf.Median`; `mean` → `sf.Mean`; `argmax` and `pick_field` → `sf.ArgMax`, `sf.ArgMin` or `sf.First`; `top_k` → `sf.Rank`; `filter` → `sf.Filter`; `concat` → `sf.Concat`; `judge` → `sf.Judge` or `sf.JudgePick`; `merge` → `sf.Merge`; `context` → `sf.Synthesize`. A field or regex read goes in `over=`. |
  | `fusion.members`, `fusion.synthesizer`, `pipeline.stages`, `isinstance(x, sf.Fusion)` | `chain.steps` (the `sf.Fanout` step keeps `members`); `sf.Fusion` is now a function, so `isinstance` does not work with it |

  **Kept:** `sf.Fusion(members, synthesizer=..., signals=None, quorum="all", name=None,
  prompt=None, optional=False)` still works as a shortcut. It returns the
  `sf.Fanout(...) >> ...` chain and compiles to the same bytes: a route, an `sf.Model` or a
  recipe as `synthesizer=` becomes `sf.Synthesize(...)`, and a reducer comes as it is. It still
  takes `quorum=`, `name=` and `optional=`. Its canonical forms:

  | Shortcut | Canonical form |
  |---|---|
  | `sf.Fusion(m, synthesizer=<reducer>)` | `sf.Fanout(m) >> <reducer>` |
  | `sf.Fusion(m, synthesizer=<model or recipe>)` | `sf.Fanout(m) >> sf.Synthesize(<model or recipe>)` |
  | `sf.Fusion(m, synthesizer=S, quorum=q, name=n)` | `sf.Fanout(m, quorum=q, name=n) >> S` (`quorum=` and `name=` are on `sf.Fanout`) |
  | `sf.Fusion(m, synthesizer=S, optional=True)` | `sf.Pipeline([sf.Fanout(m) >> S], optional=True)` (`sf.Fanout` has no `optional=`) |

  **Byte changes.** A recipe that has no scoring judge and no field pick keeps its url4 bytes.
  These change one time:

  - The combine spec v1 gets an optional `narrow` key, and the combine evidence v1 an optional
    `narrow` record and the exclude reason `not_selected`, for a narrow step before a reducer. A
    spec or an evidence without a narrow step keeps its bytes, and the schema ids stay `v1`.
  - A `sf.Judge` scores call uses the neutral template `judge-template@2 returns=scores`
    (`judge-template@2 returns=scores input=panel` with a quorum): the rubric alone says which
    way is better. Every recipe with a scoring judge gets a new url4, so its judge call misses
    the gateway cache one time, and its scores can differ from a run with the old template.
    `sf.JudgePick` keeps `judge-template@1 returns=label`. `Url4(...).to_python()` refuses a url4
    with the old `judge-template@1 returns=scores` template ("URL4 Candidate has an unsupported
    judge call"): build the recipe again.
  - A field pick reads a signal: `sf.ArgMax("field:x")`, `sf.ArgMin("field:x")` and
    `sf.Rank(k, by="field:x")` compile to `by_signal@1`, not to `json_field@1` with `by_field@1`
    or `scores@1`. A member whose field is missing or is not a number is left out with the reason
    `no_signal`. `sf.ArgMax("field:confidence", output="answer")` and the old
    `sf.Pick(by_signal=sf.signal("field:confidence"), output="answer")` are now one recipe. A
    url4 with an old max or min field pick, or an old field rank, does not rebuild:
    `Url4(...).to_python()` raises "cannot rebuild".

  **Requires an SF Engine with the narrow step** for a narrow step before a reducer.

### Deprecations

* **screamingface:** `CandidateResult.run_id` is renamed `attempt_id` (`OME-1785`), the same
  value: the Candidate's own attempt, which is not the evaluation's Run. `run_id` and the
  `run_id=` constructor keyword still work, with a `DeprecationWarning`, and will be removed in a
  later release. Exported reports keep the `run_id` key.

### Fixes

* `sf.agreement()` counts a member that timed out or gave an answer that cannot be read as a vote
  against the winner (OME-2182). Before, such a member was left out of the count, so one readable
  answer out of three gave agreement 1.0, and `sf.escalate_if(sf.agreement() < 0.8)` did not
  escalate. Now it gives 1/3, also after a `sf.Filter` or `sf.Rank` step. In a weighted vote, a
  failed member counts with its weight, or with the mean weight of the members that voted when it
  has no usable weight (for example a timeout in `sf.Vote(weights=sf.signal(...))`). A member
  that a skip-Gate did not select, or that a narrow step left out, is not counted. This needs an
  Engine with the same change; the SDK only reads the number. A gated vote that passed before can
  now take its fallback, so a replay of an older frozen copy can miss that call.

* A provider-connection error now says which address to set when the SF Engine redirects plain HTTP to HTTPS (`OME-2090`). With `engine_url="http://fusion.staging.screamingface.ai"`, `sf.connect()` showed only `SF Engine provider connection failed with HTTP 301`. The error now has the hint `The SF Engine redirected to https://fusion.staging.screamingface.ai. Set `engine_url` to that address.`, in the Connections panel and on `ProviderConnectionError.hint`. The hint is given only for a redirect from `http` to `https` on the same host. The SDK still does not follow redirects, and the message, the code (`connection_engine_error`) and the status are unchanged.

* A Fusion used as another Fusion's synthesizer now hands it the outer context as JSON text, so every synthesizer in the chain gets the Case's pictures as image parts, not base64 text (`OME-1741`). The outer context is bound once as a `context_N` source and read by reference. Every nested Fusion recipe, text-only ones included, compiles to new bytes and gets a new expression hash; single-level Fusions and every other recipe keep theirs. A recipe nesting more than 8 fanout blocks inside `sf.Synthesize` is refused at compile time, because the SF Engine reads at most 8 nested layers. Needs an SF Engine with the nested reader (#2139); an older Engine sends the nested text as written, as before.

* Two SDK messages drop the retired Profile wording (`OME-1779`). The `provider_not_connected` hint now says to connect the provider with `sf.connect()`, or to ask the operator of a hosted Engine to connect it in AI Gateway. A `model_not_found` error now reads `Model '<id>' is not in AI Gateway's catalogue`. The Model discovery docstrings call `ModelDetails` Connection-specific. Error codes are unchanged, and so are the messages for `profile_not_found`, `profile_pending_auth` and `auth_required`.

* `sf.leaderboards.submit()` can log in to a leaderboard whose Cloudflare Access application covers only `/v1/scores` (`OME-1649`). After a challenge, the browser login now returns to the challenged path instead of the origin root, where Access never handed the token back and the login timed out after 300 s. `Client.login()` is unchanged.

* **screamingface:** a median weighted by the confidence of a JSON reply returns the median number (E4b): `sf.Median(over="field:answer", weights="field:confidence", select="value")`. `select="value"` returns the number, and `select="nearest"` (the default of `sf.Median`) returns the text of the nearest member. Before this fix the README recipe for this median returned the nearest member's whole JSON reply. A `select` that is not `nearest` or `value` raises `ValueError`. No Engine change.

* **screamingface:** the `sf.Synthesize` writer after `sf.Rank` or `sf.Filter` now gets the input of the block with the selection: `{"input":...,"selected":[...]}` (E4b). Before, it got only `{"selected":[...]}`, and an empty cut gave it an empty text; now an empty cut gives `{"input":...,"selected":[]}`. **Behavior change:** the operator ids stay `top_k@1` and `kept@1`, so a Candidate from `0.1.3` or `0.1.4` that has a Rank or a Filter before a model stage sends a different prompt to that stage on an Engine with this change. No released Engine had `top_k@1` or `kept@1` before this change. **Requires an SF Engine with this change.**

* Show optional members in the `sf.Fanout` repr so member failure policy is visible (`OME-1557`). Required members retain their compact name-only representation.

* Preserve upstream answers across composed quorum panels and reject executable quorum/member policy that disagrees with default-valued Recipe metadata during export and replay (`OME-1557`). Composed quorum Recipes require an Engine containing the patched URL4 runtime; deploy the Engine operation-reporting update as well to retain member outputs and accounting.

* Stream compact accounting attribution and cache saved-run disclosure context lazily, without retaining every Case payload or accounting row. Invalid or stale caches rebuild; public breakdowns and report JSON remain unchanged.

* Stream complete report JSON exports through atomic, fsynced replacement while preserving report.v1 bytes, symlinks and existing permissions. Returning `to_json()` still allocates its full string.

### Features

* **screamingface:** route a question before any model answers (E4c, `OME-1291`). `sf.RegexClassifier([(label, pattern), ...])` gives the label of the first RE2 pattern that matches, with no model call; `sf.LLMClassifier(model, labels=[...])` is an LLM classifier: one chat model call that must name a declared label. It is not `sf.classify`, which returns the scores of a hosted classifier. `sf.Gate(when=sf.label(sel) == "x", then=..., otherwise=...)` runs one branch, and the branch that is not selected makes zero model calls. A reply that is not a declared label, or a failed label call, takes `otherwise=`. `multi=True` gives a set of labels that `sf.labels(sel).has("x")` and `.empty()` read. See the README section "Choose whether a model runs".

* **screamingface:** add `sf.Cascade(t1, sf.escalate_if(c1), t2, ...)` (E4c, `OME-1291`). The tiers are the arguments, from top to bottom, and each `sf.escalate_if(...)` line goes between two tiers. The first tier answers; the next tier answers the original question only when the line before it holds (`sf.agreement() < 0.8`, `sf.signal("lp") < 0.7`). Nothing escalates unless a line says so: a tier that fails fails the Case as its `sf.Fanout` quorum says, a tier whose number is missing fails the Case with `signal_missing`, and a tier that abstains makes the Case abstain. Two tiers with no line between them raise `ValueError`, because the second tier can never run. `sf.abstain()` or `sf.fail()` after the last line gates the last tier too. `sf.Cascade` returns nested `sf.Gate` values, so `repr`, `==` and the url4 show the Gate form. `sf.CascadeSeedWarning` warns when two tiers ask for the same samples; give the later tier new `seeds=`.

* **screamingface:** add `sf.escalate_if(condition)` and `sf.unanswered()` (E4c, `OME-1291`). `sf.escalate_if(...)` is the line between two `sf.Cascade` tiers. `sf.escalate_if(sf.unanswered())` calls the next tier when the tier failed or abstained (first success): the members of that tier become optional, with `quorum=0`, and the tier can be a route or a `sf.Model`. One line cannot escalate on a failure or on a low number; this has no spelling yet.

* **screamingface:** add `sf.abstain()` and `sf.fail()`, the two outcomes of a branch that makes no model call (E4c, `OME-1291`). Use them in `then=`, in `otherwise=` and as the last part of a `sf.Cascade`. `sf.abstain()` makes the Case abstain with `gate_not_met`; `sf.fail()` fails the Case with the code `fail_closed`. `repr` shows `abstain()` and `fail()`. The word `"abstain"` (the E4b spelling) still works.

* **screamingface:** skip a `sf.Fanout` member with a Gate (E4c, `OME-1291`). A member `sf.Gate(when=sf.labels(sel).has("x"), then=agent)` with no `otherwise=` runs only when its condition holds; a skipped member makes no call, and a numeric `quorum=` counts only the members that were selected. A writer after such a block gets the answers of the members that ran, with their names.

* **screamingface:** guard a recipe and fail closed (E4c, `OME-1291`). `then=sf.fail()` fails the Case with the code `fail_closed` when a guard label holds; no model runs after the Gate. A guard reads a label (`sf.RegexClassifier` or `sf.LLMClassifier`), never Python code.

* **screamingface:** cap the spend of each Case (E4c, `OME-1291`). `sf.WithBudget(recipe, budget_usd=..., max_tokens=...)` wraps the whole candidate one time, at the root, and the SDK writes the cap one time, on the candidate. Before each call that a Gate can skip, the Engine adds the spend so far and the branch's `sf.Estimate(branch, usd=...)`; a branch that would pass the cap is not sent. `sf.Gate(when=sf.budget.remaining() >= 0.02, ...)` reads what the cap has left. A call with an unknown cost counts as $0 against a USD cap, and the report warns.

* **screamingface:** show each Gate in the report (E4c, `OME-1291`). The Case pane has a "Branches" section for every Gate that ran: the condition, the label or number it read, the branch it took, and each branch that did not run, with its reason (`not_selected` or `budget_refused`). Each Candidate card has a summary of the branches over the Cases, and `report.export()` adds the decision record of each Gate.

* **screamingface:** new outcome words for a branch (E4c, `OME-1291`). The failure code `fail_closed` marks a Case that a guard stopped, `signal_missing` marks a Case where a cascade tier, or a Gate with a recipe `otherwise=`, has no number to compare, and `quorum_not_met` marks a block with skip-Gate members where fewer selected members answered than its `quorum=`. The abstain reason `budget_refused` marks a Case whose Budget refused the branch and no branch that makes no call could answer. The Engine writes these words only for a recipe that uses an E4c branch, so the Engine ships first: an older SDK cannot build such a recipe and is safe on the new Engine (the `OME-1233` rule holds). **Requires an SF Engine with the E4c branch calls:** on an older Engine, a recipe with a Gate pays every member and then fails each Case.

* **screamingface:** show the combine steps in the report (E4b part 4). The Case pane has a Combine section for every reducer step, with the step facts and one row per member (status and reason, value, weight, score, rank, each signal, chosen). Each Candidate card has a summary per reducer step: how often each member was chosen and excluded, and the mean of each declared signal with its count. Numbers show 4 significant digits, the exact value on hover, and a missing value is an em dash with its reason. `report.export()` adds a `trace` key to each Case with a combine step (the `report.trace_dict()` entries); the schema stays `report.v1`. No new Python API. No Engine change.

* **screamingface:** the README section "Signal sources" gives five recipes for the E4b declared signals (E4b part 3): S12 a vote weighted by the confidence that each member states (`sf.Verbalized`), S13 a vote weighted by token probability (`sf.Logprob("prob")`), S14 the member with the highest mean token log-probability, S15 the member with the lowest mean token entropy (`sf.Entropy`), and S16 a log-probability threshold before a larger writer (the writer still runs; the skip comes with E4c). Each recipe runs offline in the Engine's tests from the url4 that the SDK compiles. Two paid tests check `openrouter/openai/gpt-4o-mini` live, and check that a model that refuses logprobs fails with `logprobs_unsupported`. No API change.

* **screamingface:** gate a majority vote (E4b part 5). `sf.Gate(when=sf.agreement() >= 0.7, then=sf.Vote(), otherwise=...)` keeps the majority answer when the comparison holds; `>=` keeps the majority at equality. The gate reads the agreement (`sf.agreement()`, the winner's share of the votes), a declared signal of the chosen member (`sf.signal(name).chosen()`) or the mean of a declared signal over the members (`sf.signal(name).mean()`). When the comparison is false, the fallback gives the answer: `otherwise="abstain"` (the Case abstains with the new reason `gate_not_met`), an `sf.JudgePick(...)` that names a member, or an `sf.Synthesize(...)` that writes the answer. The fallback call runs on every Case and costs money, also when the gate keeps the majority; a cascade that skips it comes with E4c. If the fallback call fails, the Case fails, also when the gate keeps the majority. The combine evidence has a new optional `gate` record (`sf.report.CombineGate`: the observed number, the comparison, the threshold and the branch), and the Case pane, the run summary and the export show it. `sf.Vote(verify=None)` is a reserved place for a later verifier, and the evidence reserves an optional `verifier` key. See the README section "Gate the majority". **Requires an SF Engine with the E4b part 5 combine gate.**

* **screamingface:** sum declared signals and abstain in a band (E4b part 6). `sf.Sum({"sev_a": 0.5, "sev_b": 0.3})` in `signals=` declares one more signal that gives each member `0.5 × sev_a + 0.3 × sev_b`. Each component is another declared name of the same `sf.Fanout` (not an E4a key and not another sum); a sum has 1 to 7 components, and each coefficient is a finite number that is not zero. When a component is missing, the sum is missing, not zero. `sf.ArgMax`, `sf.ArgMin`, `sf.Rank`, `sf.Filter`, a vote weight and a gate on `sf.signal(name).chosen()` or `sf.signal(name).mean()` read a sum by its name, and the combine evidence records it like any declared signal. A sum that adds `sf.Logprob("mean")`, `sf.Logprob("sum")` or `sf.Entropy` cannot be a vote weight. `sf.Gate(..., abstain_if=<ref>.between(lo, hi))` adds a closed band on the gate's number that the Engine checks before the comparison: when the number is in the band, the Case abstains with the new reason `in_band`, also when `otherwise` is a judge or a writer; outside the band, the gate compares as before. The gate record has the new optional key `abstain_band` and the new branch `band`, and the Case pane, the run summary and the export show the sum and the band. A judge or writer fallback still runs and costs money on every Case, also when the number is in the band. `Url4(...).to_python()` rebuilds a sum and a band. See the README section "Sum signals and the abstain band". **Requires an SF Engine with the E4b part 6 signal sums and abstain band.**

* **screamingface:** measure how often a member repeats its answer (E4b part 7). `signals={"cons": sf.Consistency(n=5)}` makes each member of a `sf.Fanout` answer `n` more times, with distinct fixed seeds at the stated `temperature` (default 1.0); the member's other params do not change. The value of each member is the share of those extra answers that equal its own answer after the step's own extract and normalize (the last line and the `text` normalizer for a step with no extract), over the extra calls that answered. A failed extra call does not fail the Case; when every extra call of a member fails, or the member has no answer to compare, the value is missing, and a rule that reads it leaves the member out. The extra answers never vote. The rules: one `sf.Consistency` per `sf.Fanout`, each member one `sf.Model` or a route, `n` from 1 to 32, at most 1024 extra calls per `sf.Fanout`, and not inside a corrective loop. The free preflight checks that each member's model takes `seed` and `temperature` before any call. A `sf.Fanout` of M members makes M × n extra calls on every Case, and you pay for them. The combine evidence has the new optional record `consistency` (`sf.report.CombineSampleCount`: `member_id`, `matched`, `succeeded`, `failed`), and the Case pane, the run summary and the export show the value and the failed extra calls. `Url4(...).to_python()` rebuilds `sf.Consistency(...)` and leaves out the extra calls. See the README section "Consistency samples". **Requires an SF Engine with the E4b part 7 consistency source.**

* **screamingface:** an Evaluation now runs as many Candidates at once as the SF Engine admits for the caller (read from `GET /v1/limits`; 24 on a current Engine) instead of a fixed 8. Against an older Engine, or when the read fails, the Client keeps 8 and logs the cause (status code or error type) at DEBUG on `screamingface._engine.limits`. `evaluate()` has no new argument (OME-1314).

* **screamingface:** write a recipe as a chain with `>>` (E4b map, score, narrow, reduce). A
  narrow step can now come before a reducer, in one combine call:
  `sf.Fanout(m) >> sf.Filter(where=sf.signal("field:confidence") > 0.7) >> sf.Mean(over="field:answer")`
  and `sf.Fanout(m) >> sf.Judge(j, rubric=r) >> sf.Rank(3, by="score:judge") >> sf.Vote()`. The
  reducer reads only the kept members; a member that a narrow step leaves out is excluded with
  the new reason `not_selected`, and `CombineEvidence.narrow` holds one `sf.report.CombineNarrow`
  per narrow step (the select operator, the signal, the kept members, and for a Rank the cut,
  the scores and the ranks). The Case pane shows one chip per narrow step. `sf.Gate(when=...,
  then=sf.Vote(...), otherwise=..., abstain_if=...)` reads `sf.agreement()`,
  `sf.signal(name).chosen()` or `sf.signal(name).mean()`. `sf.First(where=sf.field(path) ==
  value)` returns the first member whose JSON field equals a value. Every `by=` and `weights=`
  takes a signal key as a string (`weights="cost_usd"`). The chain checks its rules when you build
  it, before any call: a block ends in one reducer or one `sf.Synthesize`, a narrow step never ends
  a recipe, `sf.Concat` is followed by `sf.Synthesize`, a block has at most one `sf.Judge` and at
  most 4 narrow steps, and a `sf.Judge` needs a step that reads `score:judge`. More stages can
  follow a closed block. `Url4(...).to_python()` writes the chain form. See the README section "How
  a recipe reads". **Requires an SF Engine with the narrow step for a narrow step before a
  reducer.**

* **screamingface:** keep the members that a judge scores high enough (E4b): `sf.Fanout(m) >> sf.Judge(j, rubric=r) >> sf.Filter(where=sf.signal("score:judge") >= 7) >> sf.Synthesize(w)`. One judge call scores every member, and the Filter keeps each member whose score passes, in author order; the writer gets the input of the block and the kept members. A `score:judge` comparison with no `sf.Judge` in the block, or a `sf.Judge` that no step reads, raises `ValueError` before any call. No Engine change.

* **screamingface:** add `Client.route_answer(profile, input)` and the `sf.RoutedAnswer` type (`OME-1823`). The call sends one question to a routing profile the Engine declares, such as `expert_router_v1`, through the Engine's `/route-answer`. The Engine classifies the question with the profile's classifier, takes the one label with the highest score and asks that label's model once. `RoutedAnswer` holds the answer, the selected label and model, the classifier's scores in its order, and the profile's ID, `revision`, `policy` and `contract`. The SDK checks the whole result: the expected object, contract and policy, the profile asked for, a `sha256:` revision, unique labels with finite scores in `[0, 1]`, and a selected label that alone holds the highest score; anything else raises `ExecutionError(code="engine_contract_error")`. The call asks the Engine to wait at most 60 s, reads for 75 s and is never re-sent, with the same artifact and sign-in rules as `classify`. An error is `retryable` only when nothing ran: the Engine was not reached, an ingress rate limit, or `routing_preflight_unavailable`. A `503` is not retryable here, with or without `Retry-After`, because asking again may bill the classifier and the selected model again. A `PlanningError(code="routing_profile_not_found")` carries the same hint: the Engine answers an unknown profile and a model the caller lost access to after the classifier ran with one `404`, so the two cannot be told apart. Sync only: there is no `sf.route_answer` and no `AsyncClient.route_answer`. `classify` is unchanged. **Requires an SF Engine that serves `/route-answer`.**

* **screamingface:** add `cases=[3, 17, 42]` to `sf.evaluate`, `Client.evaluate` and `AsyncClient.evaluate` (OME-1739): a run on a fixed list of Case ids, for example a development set and a held-out set, instead of `limit=`'s first N. A Case id is the Case's position in the Benchmark, 1 to N. The SDK posts the list to the Engine's selection route and refuses before any model call when the Engine does not echo it back, so an older Engine never runs and bills every Case. `Report.selected_cases` and `CandidateResult.selected_cases` name the Cases scored, ascending, and `Report.selection_fingerprint` is the `sha256:` of the sorted ids joined by commas, for a paper to cite. A run whose graded Cases differ from the list is refused. A selected run can't be submitted to the leaderboard. A list equal to Cases 1 to N is the same run as `limit=N`. Refused before anything is sent: `cases=` with `limit=`, an empty list, ids that are not whole numbers, below 1 or repeated, more than 1,000 ids, and `cases=` with a complete URL4 or a replay. **Requires an SF Engine with the Case selection route (OME-1739).**

* **screamingface:** read the judge scores with a lower number as better (E4b): `sf.Judge(j, rubric=r) >> sf.ArgMin("score:judge")` returns the original text of the member with the lowest score, for a rubric such as an error count; a tie goes to the first member in author order. The combine step is `best_holder@1 {"order":"min"}`, so no Engine change is needed. `sf.Rank(k, by="score:judge", order="min")` keeps the lowest scores. The rubric says which way is better: the judge template is neutral. `Url4(...).to_python()` rebuilds the step.

* **screamingface:** add `sf.Mean(over="last_number", select="value"|"nearest", weights=None)`, the mean and the weighted mean of the members' numeric answers (E4b). `select="value"` (the default) returns the mean as a number. `select="nearest"` returns the original text of the member nearest the mean; on a tie, the first member in author order wins and the evidence sets `tie`. `weights` takes one positive, finite number per member in author order, or a signal key, for example `weights="field:confidence"` for members that reply with JSON. A member with a missing, zero, negative or non-number signal weight is dropped: it is not in the mean, and `select="nearest"` never returns it. When no member is left, the Case abstains with `no_votes`. The sums are exact `Decimal` sums, and the one division is rounded to 34 significant digits (`ROUND_HALF_EVEN`): `1, 1, 2` gives `1.333333333333333333333333333333333`. Ask every member for the same confidence scale: the Engine cannot see that one member writes `80` and another writes `0.8`. A wrong number of weights raises `ValueError` at the `>>` that closes the block, and `weights="score:judge"` raises `ValueError` (a Mean does not read judge scores). `over="field:answer"` reads a JSON field. The combine evidence of a mean has `reducer: "mean"`, the new optional field `mean` (the mean as text) and `median: null`. `Url4(...).to_python()` rebuilds it. **Requires an SF Engine whose catalog has `mean@1` and `weighted_mean@1`.**

* **screamingface:** add weights to `sf.Median`: `weights=(…)` or a signal key, with the same weight rules as `sf.Vote`. A weighted Median compiles to `weighted_median@1`: the participants (members with a usable weight) are sorted by value, and the answer is the first value where the running weight reaches half the total, or the mean of that value and the next one at exactly half, so equal weights give the plain median. A member with a missing or non-positive weight is dropped and is never the `nearest` pick; when none is left, the Case abstains with `no_votes`. `weights="score:judge"` raises `ValueError` (a Median does not read judge scores). A Median without weights keeps its url4 bytes. **Requires an SF Engine whose catalog has `weighted_median@1`.**

* **screamingface:** add `output=` to `sf.ArgMax`, `sf.ArgMin` and `sf.First` (named `sf.Pick(..., output="answer")` in earlier E4b builds). `sf.ArgMax("field:confidence", output="answer")` returns one top-level field of the winner's JSON reply as the answer: a string as it is, any other value as canonical JSON. When the winner's field is missing, `null` or blank, or its reply is not a JSON object, the Case abstains with the new reason `output_missing` (`Answer.reason`, combine evidence `result.reason`); the next member is never used. A value that is not a field name raises `ValueError` (a non-string raises `TypeError`) before any call. A pick without `output` writes no `output` arg, so `output` adds nothing to its url4 (a max or min field pick has new bytes for another reason: it reads a signal now, see the byte changes under Breaking changes). `Url4(...).to_python()` rebuilds `output`. **Requires an SF Engine whose catalog has `by_field@1` and `best_holder@1` with the `output` arg (`sf.First`), or `by_signal@1` and `best_holder@1` with the `output` arg (`sf.ArgMax`, `sf.ArgMin`) (E4b); an older Engine refuses the spec with `combine_spec_invalid` after the member calls.**

* **screamingface:** show a member that a combine step left out (E4b). A member with no value for the signal that the step reads (`sf.Rank(k, by=...)`, `sf.ArgMax`, `sf.ArgMin` or `sf.Filter(where=sf.signal(...) ...)`) or with no usable signal weight (a weighted `sf.Vote`, `sf.Median` or `sf.Mean`) now has `status: "excluded"` and the reason `no_signal` or `no_weight` in `CombineEvidence.members`, also when the step abstains. `case.answers()` gives it `sf.Answer(status="excluded", ...)` with the value it read, and the trace `extract` entry shows the same status and reason. A failed member stays `fail` with its own reason. Fixed weights never leave a member out. `dropped` and the quorum count only failed members. The Case answer and the url4 do not change. `sf.Answer.status`, `MemberStatus` and `AnswerReason` get the new words, and `screamingface.answer.v1` keeps its field set. **Requires an SF Engine and an SDK from the same E4b release: an older SDK refuses evidence with an excluded member.**

* **screamingface:** show the rank and the cut of a Rank step (E4b). In the combine evidence of a `top_k@1` step, each member with a score has a `rank` (`CombineAnswerRow.rank`: 1 is the best, and equal scores take author order, so no two members share a rank), and the evidence has a `cut` with `k` and `order` (`CombineEvidence.cut`, a `sf.report.CombineCut`; the default order is written as `"max"`). The chosen members are exactly the members with a `rank` of `cut.k` or less. A member that failed or was left out has no rank. The ranks and the cut are written also when the step abstains with `cut_not_met`. Other steps have neither key, so their evidence keeps its `screamingface.combine-evidence.v1` bytes. The Case answer and the url4 do not change. **Requires an SF Engine and an SDK from the same E4b release: an older SDK refuses evidence with a `rank` or a `cut`.**

* **screamingface:** name the judge in the trace (E4b). The `reduce` entry of `case.trace()` and `report.trace_dict()` has two new keys, `judge_operation_id` and `judge_model`. For a step that reads a judge (`sf.JudgePick`, or a step that reads `score:judge` after a `sf.Judge`: `sf.ArgMax`, `sf.ArgMin`, `sf.Rank`, `sf.Filter` or a weighted `sf.Vote`), they name the judge's own operation and the `model` of its `model_call` entry. They are `None` for any other step, for a Case result with no operation graph, and for a step with no judge operation or more than one. `judge_model` is `None` when the judge call has no accounting. The SDK reads the link from the operation graph, so the combine spec, the combine evidence and the url4 do not change. No Engine change.

* **screamingface:** add `sf.JudgeWriterWarning`, an `sf.EvaluationWarning` (E4b). When a stage that reads a judge is followed directly by a model stage (an `sf.Model` or a route string) with the same model as the judge, or a block has a `sf.Judge` and a `sf.Synthesize` writer of the same model, the SDK warns when it compiles the recipe, before any call: the model that scored the members also writes the answer. The warning names the Pipeline (when you named it), the stage positions and the route. It never stops the run and never changes the url4. Two spellings of one route count as one model. The SDK sends it once per Pipeline object, and not again when it rebuilds a url4. A writer that is a block or a nested Pipeline is not checked. Silence it with `warnings.filterwarnings("ignore", category=sf.JudgeWriterWarning)`. No Engine change.

* **screamingface:** a `sf.Fanout` block with `quorum` or optional members may end in a reducer (`OME-1289`, `OME-1557`). The members reach the combine call as a broadcast panel with one row per member that answered; url4 checks the quorum and the required members first. A failed optional member is a failed Answer with the reason `missing`, never a vote. A judge in such a block gets a panel form of its template (`judge-template@2 returns=scores input=panel`, or `judge-template@1 returns=label input=panel` for `sf.JudgePick`) and scores only the members that answered. A block with no quorum and no optional member keeps its url4 bytes. **Needs an Engine from the same E4a release**: an older Engine refuses the `panel` context permanently.

* **screamingface:** add `quorum=N` (on `sf.Fanout`) and per-member `optional=True` on Model and Pipeline Recipes (`OME-1557`). Optional complete members can fail without stopping synthesis when enough members succeed; required members must still succeed. Defaults require every member, `all` includes optional members, and zero allows an empty panel when all members are optional. Quorum is checked after members finish. Gated blocks pass ordered successful `member_N: answer` sections in the `outputs` string of the writer JSON. Optional policy is only valid in `sf.Fanout` member positions. Quorum and optional settings survive editable Python and replay, which validates the executable policy against recipe metadata.

* **screamingface:** open a Case's pictures and files from its Case Result (`OME-1271`).
  `CaseResult.media` lists each one as a `CaseMedia` (kind, media type, size, sha256, filename)
  with no network call; `sf.fetch_media(item)` and `Client.fetch_media(item)` fetch it from the
  engine and return a `FetchedMedia` only when its size and sha256 match the placeholder. A
  picture shows inline in Jupyter; `.save(path)` writes either kind. In the report browser each
  placeholder line in a Case card gets a **Show picture** button (the picture is fetched on that
  click only and drawn in place) or, for a file, a **Save file** button. The
  local engine keeps parked pictures for 48 hours by default (a deployment sets no expiry yet);
  once one is gone the fetch raises the new `MediaUnavailableError` with code `media_not_kept`. Needs an engine with OME-1271 PR 5.

* **screamingface:** add opt-in local analytics via `sf.analytics.status()`, `enable()`,
  `disable()` and `reset_identifier()`, plus `screamingface analytics` CLI controls.
  Evaluation/submission events use random installation/process identifiers and bounded
  background delivery to the dev analytics service. Analytics defaults off, respects
  `DO_NOT_TRACK`, and excludes Colab and identity linking in this slice.

* **screamingface:** `submit(..., authors_metadata=, paper_metadata=)` and
  `sf.leaderboards.edit(...)` send open metadata about the credited authors (keyed by author email:
  `full_name`, `institution`, any other key) and the paper (`title`, `url`, `citation`, any other
  key) (`OME-1613`). On `edit`, an omitted field is unchanged, `None` clears it and an object
  replaces it whole. `LeaderboardScore.authors_metadata` and `.paper_metadata` read them back. The
  board checks keys, bounds and email matching; the SDK refuses only a shape the board never
  accepts. Needs a board with credit metadata (`OME-1596`).

* **screamingface:** replay a published leaderboard run at $0 from its pinned cache (`OME-1613`).
  `sf.evaluate(pinned_cache="<id>")` reads the run's recipe and answer seed from the public board,
  replays every call from the answers the run captured, and judges the result against the
  published score: `CandidateResult.reproduction` is a `Reproduction` object whose `.outcome` is
  `"exact"` or `"failed"`, with `.reason` and `.missed_cases` describing failures. It is `None`
  for unsubmitted captures and partial replays. An exact replay is recorded on the board (a leaderboard
  login is asked for only then) unless `record_reproduction=False`. `score_id=` replays a private
  score for its submitter. `url4=` must be the same parsed recipe as the published one, and a
  passed `answer_seed` must equal the captured run's; both fail before any run otherwise. A
  capture that was never submitted replays with `url4=` (and `answer_seed=` if it had one) and has
  no verdict. `capture` now defaults to `None`, which still means on; `capture=True` is refused on
  a replay. `limit=n` replays only the first n cases, for debugging: it is never judged or
  recorded, and it is refused before any run if the Engine can no longer rebuild the published run
  exactly (`partial_replay_unavailable`). Needs a board with the pinned-cache lookup (`OME-1596`).

* `SCREAMINGFACE_ACCESS_TOKEN` pre-seeds the Client's Cloudflare Access login, so a run a person
  started can reach a hosted Engine without a browser window. A malformed or expired token fails
  at Client construction with `access_env_token_invalid`.

* **screamingface:** pull the community request cache into a local engine (`OME-1311`). `sf.cache.pull_from_remote(models=None, *, url=None, progress=None)`, or `screamingface cache pull [--model M]… [--url U]` in a shell, copies the hosted cache's shareable rows into the local gateway database, so a local run answers from them for free the calls the community has already made. `models` limits it to those models (exactly as the hosted cache names them; a filtered pull loses no hits). The source is the production Engine unless `url` says otherwise — never the Engine runs go to. It signs in through the hosted Engine's Cloudflare Access, shows progress in a notebook or a terminal, retries a dropped connection, and continues an interrupted pull when called again in the same process; `PullResult` says how many rows were read, added and skipped (rows the local gateway could not serve are not loaded), and `CachePullError` how far a stopped pull got. Needs `screamingface[runtime]` and a local gateway database (`screamingface up` once), and a hosted Engine and gateway that serve `GET /v1/cache/entries`.

* **screamingface:** the local gateway caches by default (`OME-1311`): `screamingface up` now sets `AIGW_REQUEST_CACHE_ENABLED=true` unless it is exported otherwise. `evaluate(..., use_cache=False)` (on `Client`, `AsyncClient` and `sf.evaluate`) opts one evaluation out of the request cache: its runs are started with `Cache-Control: no-cache`, the Engine makes every model call fresh, and the report shows those calls as cache `bypass` / `opted_out`.

* Track saved-report evaluation, display and JSON export lifecycles, and show notebook recovery guidance when the previous local owner process exited unexpectedly. Explicit recovery preserves interruption metadata across destination stores; healthy and legacy reports remain quiet.

* **screamingface:** read Benchmarks that ask each Case several times (`OME-1458`). Such a Benchmark marks a Check met if any Attempt met it; `CaseResult.attempts` keeps every Attempt's own answer, finish reason, failures, grade and cost records (`CaseAttempt`), in order, and is `None` for every other Benchmark. The Case Result's `output` and `grade` stay the shown answer and the folded grade. The report pane says "any of 2 Attempts" (and how many failed) and lists each Attempt's answer and score (and a failed Attempt's failure); an inspect-log export keeps the folded score, marks it folded, and lists every Attempt in the sample's metadata; `CandidateResult.accounting` bills each Attempt's calls once. `Benchmark.attempts` carries the catalogue's count (absent means 1), shown as "any of N Attempts · N Candidate Invocations per Case". Failure code `attempt_grade_not_pass_fail` is declared.

  **Engines that send Attempts need this release first.** An older SDK refuses the run result of an Attempts Benchmark ("unsupported field `attempts`"); every other Benchmark is unaffected.

* Browse completed reports in live notebooks 25 Case results at a time, with Candidate filtering, exact Case-ID navigation and streamed full-report downloads. Static HTML shows a bounded first-page preview; install the notebook extra for live controls.

* Retain completed evaluation results on disk before decoding and reopen them with `sf.reports.list()`, `get()`, `get_async()`, and explicit `delete()`. Public Clients save results by default; `save_results=False` retains in-memory collection. Verified incremental indexing preserves full Case data and provenance, while fusion-member totals retain nullable values with bounded auxiliary memory.

* **screamingface:** add `sf.classify(model, input)` and `Client.classify(model, input)` (`OME-1796`). They send one text to a text classifier you configured on your own endpoint (a model ID such as `byom_<id>/classifier_v1`) through the Engine's `/classify`, and return a `sf.Classification`: the model, the result contract (`classification-scores-v1` today) and `scores`, a tuple of `sf.LabelScore(label, score)` in the classifier's order, ties included. The call asks the Engine to wait at most 30 s, reads for 45 s and is never re-sent by the SDK, neither after a sign-in nor through a redirect: a result spilled to an artifact is fetched only from the Engine's exact signed artifact path, and that fetch alone is sent once more when a Cloudflare Access sign-in interrupted it. An input whose encoded request passes the Engine's 8 KiB limit raises `PlanningError(code="uri_too_long")` before any call, and a model ID or input that UTF-8 cannot encode raises `PlanningError(code="malformed_source")` before any call; an Engine without `/classify` raises `EngineCapabilityError`. An error is `retryable` only when nothing ran (the Engine was not reached, a rate limit, or a refusal at admission); an Engine timeout, any other server failure, a connection lost after sending and a result that could not be read are not, because classifying again runs and may bill the classifier again. Sync only: `AsyncClient` has no `classify`. **Requires an SF Engine that serves `/classify`.**

* **screamingface:** every `evaluate` is recorded on the Engine as a Run (`OME-1785`), and
  `Report.run_id` names it. The new `sf.runs` lists, reopens, waits on and cancels your Runs from
  any notebook or machine: `sf.runs.list()`, `sf.runs.get(run_id)` and their async twins, which
  return `sf.Run`, with `sf.CandidateRun` and `sf.RunProgress`. Each start names its Run, a
  cancel from another notebook stops the Candidates not yet started, and Ctrl-C cancels the Run.
  An Engine that does not record Runs runs every `evaluate` as before, with one
  `EvaluationWarning`, and `Report.run_id` is `None`. The local Engine of `screamingface up`
  keeps its Runs in `engine.sqlite3` in the data directory.

* **screamingface:** `evaluate(..., detach=True, deadline=timedelta(...))` returns the
  evaluation's `sf.runs.Run` at once, and the Engine runs it whether or not the notebook stays
  (`OME-1837`). `sf.runs.get(run_id).wait()` and `.report()` give its Report from any machine,
  built from the Engine's records exactly as the evaluation that started it built its own,
  reusing the results already saved here. `Run` gains `detached`,
  `deadline_at` and `stopped_by`, and `refresh_async()`, `progress_async()`, `wait_async()`,
  `report_async()` and `cancel_async()` for async code. A Run an `AsyncClient` returns is read
  through that AsyncClient, so its synchronous methods raise `TypeError`. A detached evaluation
  refuses `on_event` and `progress`, which only a follower could show.

### Features
* **screamingface:** read benchmark datasets from a separate folder. `screamingface up --benchmark-assets-dir PATH` points the Engine's `URL4_BENCHMARK_ASSETS` at `PATH` instead of `<data-dir>/benchmark-assets`, so an app can ship the datasets read-only in its bundle. A missing folder fails `up` before any service starts. The running stack records the folder in `runtime.json`; `status --json` (new `benchmark_assets_dir` key) and `doctor` (a `benchmark assets dir` line) report it and the bundle status from it, and `restart` keeps it. `prepare` still writes to the data directory and refuses the option. Without the option nothing changes.

* **screamingface:** carry each Benchmark's provenance and saturation verdict from the Engine catalogue. `Benchmark.provenance` is a `BenchmarkProvenance` (paper, authors, citation, inspect porters as GitHub handles, website, harness pinned to a commit or tag, licence with any note, content warning, a `PublishedScore` human baseline and frontier score, the SDK notebook that runs it) and `Benchmark.saturation` is the Engine's derived verdict (`saturated` / `open` / `unknown`). An Engine that predates them serves neither: `provenance` reads `None` and `saturation` reads `unknown`. The local Scoreboard seed emits the same keys, so a local board shows what a deployed one shows.

* **screamingface:** publish a cached run's full cost when every cache hit is priced (`OME-1463`, decision D7 on `OME-1251`). `CandidateResult.cache_saved_cost_archive_usd` carries what the hits served from archive-matched cache entries would have cost, and `CandidateResult.cache_unpriced_hits` the Engine's count of hits with no price at all (`None` when the Engine sent no run summary). Both serialize into report.json. A leaderboard submission now sends the archive saving as `cache_saved_cost_archive_usd`, beside `run_cost_usd` and `cache_saved_cost_usd` and never added to either; the Scoreboard sums the three. **Behavior change:** a run with cache hits is sent as `complete`, with its spend as `run_cost_usd`, when the Engine's summary shows no unpriced hit and the spend is priced. Any unpriced hit, a missing summary, or an unpriced spend still sends `partial` with no amount. **Requires a Scoreboard that accepts the field** (`OME-1382`); against an older one, an archive-priced run's submission rejects with HTTP 422.

* **screamingface:** add `sf.Vote` and `sf.Median`, the first deterministic reducers. `sf.Vote(over="last_line", normalize="text")` returns the text of the first member that holds the most common answer, byte for byte; `sf.Median(over="last_number", select="nearest"|"value")` returns the nearest member's text or the median number, with the normalizer fixed to `numeric`. A member with no usable value does not vote. When no member votes, the Case abstains: its output is `""`, its score is 0.0 and `case.abstained` is true. It does not fail. Engine operator ids are pinned at compile time, and `to_python()` writes the pinned rule ids (`over='last_line@1'`).

* **screamingface:** add weights to `sf.Vote`: `weights=[2, 1, 1]` or a signal key such as `weights="field:confidence"` (the same as `sf.signal(key)`). A list gives one positive, finite number per member in author order. A signal (for example `field:confidence`, or an accounting key: `cost_usd`, `latency_ms`, `tokens_in`, `tokens_out`) weighs each member by a named number on its Answer. Each answer scores the sum of its holders' weights, and the highest-weight holder of the winning answer is returned (the first in author order on equal weights). A voter with a missing signal does not vote. When no voter is left, the Case abstains. A bad weight value (zero, negative, not finite, or above `sys.float_info.max / 256`) raises `ValueError` at `sf.Vote(...)`, a weight that is not a number raises `TypeError`, and a wrong weight count raises `ValueError` at the `>>` that closes the block; all before any call. `sf.Median` takes the same weights (see the weighted median bullet). `weights="score:judge"` needs a `sf.Judge` step in the block (see the judge-weighted vote bullet below). An accounting key adds `sources` to the combine context (the model calls each member made), and only an accounting key does: no other Candidate changes its url4. A member gets no accounting value when one of its model calls (the same route and params) also appears elsewhere in the Candidate, or in a later corrective round. The weights are part of the combine spec, so they are part of the url4 text, and `Url4(...).to_python()` rebuilds them. The Engine sums the weights as `Decimal` values, so the score does not depend on the order of the sum.

* **screamingface:** add the judge steps. `sf.JudgePick(model, rubric=..., params=...)` is a reducer: the judge names one member, and the answer is that member's text. `sf.Judge(model, rubric=..., params=...)` scores the members: the judge replies with one JSON object with one finite score per member, and a later step reads the scores as `score:judge` (`sf.Judge(...) >> sf.ArgMax("score:judge")`). Each compiles to one judge model call (`judge_N`, with the template `judge-template@1 returns=label` or `judge-template@2 returns=scores` at the head of its system prompt) and a strict combine step that copies the chosen member's text byte for byte. A reply that is not exactly one member id (label) or one JSON object with one finite score per member (scores) fails the case with `judge_reply_invalid`, and the judge's prose is never the answer. Members are shown to the judge in author order, so a judge can favor a position. The judge call carries its cost on `op_judge_N` and appears as a synthesis accounting row. `sf.Judge` is a hashable value. `Url4(...).to_python()` rebuilds the step from its model call. Model params now reserve the name `binding`. **Requires an SF Engine whose catalog has `label@1`/`scores@1`.**

* **screamingface:** add the judge-weighted vote: `sf.Judge(...) >> sf.Vote(weights="score:judge")`. The judge scores every member in one call and the vote weighs each answer by its member's score; the scores appear in the report as `members[].signals["score:judge"]` and `weight`. The vote's `combine` evidence has `judge` set to `None` (the scores are in `members[]`, and the raw reply stays on `op_judge_N`). The Engine reads `score:judge` strictly: a reply that is malformed, too large, or holds a `NaN` or an infinite score fails the Case with `judge_reply_invalid`; it never counts as "no weight". The two must be used together: `score:judge` weights with no `sf.Judge` in the block, or a `sf.Judge` that no step reads, raises `ValueError` at the `>>` that closes the block, before any call is paid. `Url4(...).to_python()` writes the vote back with its `sf.Judge` step.

* **screamingface:** add `sf.Vote(over="benchmark")`. The vote reads each answer with the selected benchmark's own grading rule (for `inspect-gsm8k`, its numeric match), so it groups answers the way the grade does. The SDK reads the rule from the benchmark resource it already fetches, before any spend, so the check adds no request. The Candidate url4 pins the rule's operator ids. It is therefore specific to that rule, and a replay of the url4 does not look the rule up again. `over="benchmark"` takes no `normalize` (the benchmark brings its own), and `sf.Median(over="benchmark")` raises `ValueError` (a Median needs the `numeric` normalizer). The SDK raises `ValueError` before any spend when the benchmark declares no answer rule. It raises `sf.EngineCapabilityError` (code `engine_capability_missing`) when the SF Engine does not serve the operators of the rule. For a rule with arguments, use `sf.Vote(over=sf.Extract("regex", pattern=...))`.

* **screamingface:** `Url4(...).to_python()` writes a recipe in the chain form (`sf.Fanout(...) >> <step>`), one stage per line for a long chain. A combine spec that no step can say raises "cannot rebuild". The generated Python recompiles to the same url4.

* **screamingface:** end a `sf.Fanout` block in a deterministic reducer. `sf.Fanout(members) >> <reducer>` compiles the reducer to ONE `/ensemble/combine/v1` url4 call whose intent is the canonical combine spec, with operator names pinned to exact `name@version` ids against the Engine's operator catalog. A reducer is valid only at the end of a block (anywhere else raises `ValueError`). The base type, `screamingface.reducer.Reducer`, is internal and not a supported public base class. The reducers are `sf.Vote`, `sf.Median`, `sf.Mean`, `sf.ArgMax`, `sf.ArgMin`, `sf.First`, `sf.Merge`, `sf.JudgePick` and `sf.Gate`, and a url4 with a reducer rebuilds with `Url4(...).to_python()`.

* **screamingface:** add `sf.ArgMax`, `sf.ArgMin`, `sf.First`, `sf.Merge` and `sf.FieldRule` for members that reply with JSON. `sf.ArgMax("field:<path>")` and `sf.ArgMin("field:<path>")` return the member whose field is the largest or the smallest number, and `sf.First(where=sf.field(path, normalize=None|'text'|'numeric') == value)` returns the first member whose field is equal to a value, each as that member's own text byte for byte. A field path longer than 256 characters raises `ValueError` before any call, because the Engine refuses it after the member calls are paid. `sf.ArgMax(key)` and `sf.ArgMin(key)` read any signal key (an accounting key, `field:<path>`, `score:judge` after a `sf.Judge`, or a declared name). A member with no value for the signal is skipped, and the Case abstains when no member has one. The same `order` goes into both steps of the combine spec (`by_signal@1` and `best_holder@1`). An accounting key (`cost_usd`, `latency_ms`, `tokens_in`, `tokens_out`) adds `sources` to the combine context, as for a weighted `sf.Vote`. `sf.Merge(fields={name: sf.FieldRule...})` builds one canonical JSON object with exactly the declared fields; each field has a rule: `majority`, `max`, `from_member(n)` (1-based author position, checked when the block closes), `union` or `model`. A member that is not a JSON object is skipped and the report says `not_json`. A merge field with no usable value abstains the combine step with `no_votes` for the `majority`, `max` and `union` rules only; a `from_member` field that is `null` and a writer's empty text are values. A model-written field adds a projection combine call and one `writer_N` call that sees only that field's values; the writer's system prompt is the fixed `writer-template@1` text (member values are data) and then the author's prompt, which is all that `to_python()` shows; the writer call carries its cost on `op_writer_N` and appears as a synthesis accounting row. `sf.FieldRule` is a hashable value: equal rules are equal and have the same hash, and a `True`, a `1` and a `1.0` in `params` stay three different rules. `Url4(...).to_python()` rebuilds all of them. **Requires an SF Engine whose catalog has `json_field@1`, `json_object@1`, `values@1`, `by_field@1`, `field_rules@1`, `project_field@1` and `built@1`; `sf.ArgMax` and `sf.ArgMin` also need `by_signal@1` and `best_holder@1`.**

* **screamingface:** add `sf.Rank(k, by=..., order="max"|"min")` and `sf.Concat(separator, label)`, the narrow steps that hand a selection to a writer. `Rank` keeps the top `k` original member texts (by a signal key: `score:judge` after a `sf.Judge`, `field:<path>`, an accounting key or a declared name) and `Concat` joins every member text in author order; neither rewrites a text, and `Concat` makes no model call. A selection is a hand-off, not an answer: `sf.Synthesize` (or, after a Rank, a reducer or another narrow step) must follow it, and the writer receives only the selection (`{"input":...,"selected":[{"id":...,"text":...}]}` for `Rank`, where `input` is the input of the block; the joined text for `Concat`). A chain that breaks this raises `ValueError` when you build it. A Rank that finds fewer than `k` members with a usable score abstains the combine step with `cut_not_met` (the writer gets the input and no member: `{"input":...,"selected":[]}`). `k` outside 1 to 256 or above the member count, an empty separator, and a label that is not a bool raise before any call. The two combine steps of a Rank (the scores and `top_k@1`) carry the same `order`; a Concat has no order. `Url4(...).to_python()` rebuilds both. **Requires an SF Engine whose catalog has `scores@1` and `top_k@1` (`Rank` by a judge), `by_signal@1` and `top_k@1` (`Rank` by another signal) or `join@1` and `all@1` (`Concat`).**

* **screamingface:** add `sf.Filter(where=..., over=None)`, the narrow step that keeps the members that pass a test. `where=sf.matches(pattern)` keeps a member whose original text matches a regex (`over=` reads each answer first, and a member whose answer cannot be read is dropped), and `where=sf.signal(key) >= 0.6` keeps a member whose named signal passes the comparison. `sf.signal` now builds a predicate with `>`, `>=`, `<`, `<=` and `==` (a number must be finite; there is no `!=`; `sf.signal(...) == sf.signal(...)` stays a plain bool). `sf.signal("field:x") == True` also passes a numeric `1.0`, because a signal holds a float. A threshold is stored as a float: `1` and `1.0` are one test and equal steps compile to equal bytes (`True` stays a different test, and `-0.0` is `0.0`). A writer after the Filter receives `{"input":...,"selected":[{"id":...,"text":...}]}`: the input of the block and the kept members in author order; a Filter must be followed by `sf.Synthesize`, a reducer or another narrow step, and a Filter that keeps no member abstains (the writer gets the input and no member: `{"input":...,"selected":[]}`). A filter on `sf.signal("score:judge")` needs a `sf.Judge` step before it (see the judge filter bullet above), and an accounting key (`cost_usd`, `latency_ms`, `tokens_in`, `tokens_out`) reads the members' own model calls. **Requires an SF Engine whose catalog has `filter@1` and `kept@1`.**

* **screamingface:** `sf.Fanout(members) >> sf.Synthesize(model)` is the named recipe: Fan-out, then one model writes the answer from the member answers. `sf.Fusion(members, synthesizer=model)` builds the same chain, and its url4 and operation ids are byte for byte those of a Fusion before this change.

* **screamingface:** add `sf.EngineCapabilityError` (a `sf.PlanningError`, code `engine_capability_missing`) for an SF Engine that lacks a capability an Evaluation needs. The operator catalog (`GET /v1/operators`) is fetched once per Client, kept for its `max-age`, then revalidated with `If-None-Match`; it is never served stale when the Engine cannot be reached.

  **Requires an SF Engine that serves `GET /v1/operators`.** Older Engines raise `EngineCapabilityError` for reducer candidates only; candidates without a reducer never request the catalog and are unchanged.

* **screamingface:** check the operator catalog before a raw url4 replay spends. `client.evaluate("<url4>")` (and `AsyncClient.evaluate`) now loads the same cached operator catalog as a Recipe evaluation when the url4 holds a `/ensemble/combine/v1` call, and requires every pinned `name@version` operator of every combine call to exist there in its stage. A missing id raises `ValueError` naming the id and stage before the run starts and before any model is called; an Engine without `GET /v1/operators` raises `EngineCapabilityError`. A bare operator name such as `mode` (no `@version`) in a replayed combine spec also raises `ValueError`, because the compiler always pins. A url4 with no combine call never requests the catalog.

* **screamingface:** report what a combine step decided. `CaseOperation.combine` holds a `sf.report.CombineEvidence` (the reading per member, the tally or scores, the agreement, the tie flag and the chosen member) for each reducer operation of a Case; it never holds the `output` copies (an extractor such as `whole@1` or `json_object@1` puts the extracted value, which can be the whole reply, in `raw` and `value`). The key is omitted from `to_dict()` when absent, and the decoder refuses unknown keys and schema ids. The scoreboard submission is unchanged.

* **screamingface:** add `sf.samples(model, n, *, seeds=None, temperature=None, prompts=None, params=None)`, which builds `n` Models of one route that differ in an integer `seed` (default `0` to `n - 1`), so a vote over them counts `n` real answers. A model whose provider does not accept `seed` fails before the run starts and before any model is called, with `sf.PlanningError` (code `unsupported_model_parameter`), through the existing parameter preflight. Add `sf.DuplicateMembersWarning` (an `sf.EvaluationWarning`): compiling a `sf.Fanout` block that ends in a reducer and whose direct Model members would send the same request warns once per group (the warning points at the caller's line and is not repeated by corrective rounds or url4 recovery), because identical requests may be served by one cached answer.

* **screamingface:** add `sf.FixedSeedSittingWarning` (an `sf.EvaluationWarning`). When a run sets `answer_seed` and a Recipe or a replayed URL4 has calls that set their own `seed` (every `sf.samples()` member, or any `sf.Model(params={"seed": ...})`), the SDK warns once per such Candidate before the run starts, naming those calls: they keep their seed, so they send the same request in every sitting and the spread across sittings is not measured. The run still goes on. If you already pass different `seeds=` in each sitting, silence it with `warnings.filterwarnings("ignore", category=sf.FixedSeedSittingWarning)`. The check covers Recipes and raw URL4 replays (`evaluate("<url4>", answer_seed=...)`), with the same text.

* **screamingface:** read the Answer-row combine evidence. `CombineEvidence.members` now holds `CombineAnswerRow` values (`member_id`, `raw`, `value`, `status` `answered|fail`, `reason`, `signals`, `weight`, `score`), and the evidence gains `signal` (`CombineSignal`), `result` (`CombineResult`: the computed answer or an abstain) and `dropped` (the failed-member count). `CombineMemberReading` and its `member`/`voted` wire keys are gone: this is the shape the E4a combine core writes.

* **screamingface:** add `sf.signal(key)`, a named number on a member Answer that a reducer reads. The E4a keys are `cost_usd`, `latency_ms`, `tokens_in`, `tokens_out`, `score:judge` and `field:<path>`; anything else (a `logprob` key, for example) raises `ValueError` at construction, and `budget.remaining` is refused: it is a request-level Budget value that E4c reads, not an Answer signal.

* **screamingface:** add `sf.Extract(rule, normalize=None, **args)` (how a member's answer is read: `boxed`, `last_number`, `field`, `regex`, `last_line`, `whole`, `json`, `benchmark`, `inspect_number`, `inspect_aime`, then an optional normalizer) and `sf.matches(pattern)` (a filter predicate). A `regex` pattern is checked when the block is built, before any spend: its syntax, its length (1 to 256), its group, and the constructs the Engine's `regex@1` refuses (backreferences, lookarounds, conditional and atomic groups, possessive repeats, repeat counts over 1000, and the ASCII, LOCALE or VERBOSE flags). The Engine runs `regex@1` on RE2, where `\d` and `\w` are ASCII (use `\p{L}` and `\p{N}` for Unicode letters and digits) and `$` is the end of the text (write `\s*$` to allow a trailing newline); the Engine refuses a compiled program over 5000 instructions. The SDK check is a pre-spend filter and the Engine's RE2 compile is authoritative: a pattern the SDK accepts but RE2 rejects fails the Case with `combine_spec_invalid` at run time. The SDK pre-spend check is stricter than RE2 for `\Q…\E`, `\C`, `\x{…}` and POSIX `[[:class:]]`; write `\p{…}`, `\xHH` or explicit escapes instead. `\z` (end of text) is accepted.

* **screamingface:** add `sf.Answer` and `CaseResult.answers(operation_id=None)`. For each combine step of a Case, `answers()` returns one `Answer` per member in author order, then the computed `Answer` of the step: `member_id`, `text` (the member's original output, joined through the Candidate's operations; `None` when the Engine could not attribute it), `raw`, `value`, `status` (`answered`, `abstain` or `fail`), `reason` and `signals`. A Case with no operations or no combine step returns `()`; an unknown `operation_id` raises `ValueError`. `Answer` has `to_dict()`/`from_dict()`. `answers()` is derived: `Report.to_dict()` and the report.v1 bytes do not change.

* **screamingface:** mark a Case the combine step abstained on. `CaseResult.abstained` is `True` for a scored empty answer with score 0.0 that the Engine marked `"abstained": true`, and `CandidateResult.abstained_count` counts them (derived; it is not in `to_dict`). `CaseResult.to_dict()` writes `"abstained": true` as its last key only when true, so every other Case exports the same bytes; a value other than `true`, or the mark on any other kind of Case, is refused. The report card adds ` · N abstained` to its context line when N is above zero. Only the final step of a Candidate can mark a Case: the Engine marks it when the root of the expression is exactly one combine step that abstained, so a combine step that feeds another stage (a Rank or a Filter before `sf.Synthesize`) never does. An abstained Case scores 0.0, also when its grader fails after it returned material (an asset-defect code, `no_positive_points` or `polarity_mismatch`, keeps the Case failed instead, so a broken benchmark asset stays visible). On HealthBench a harmful answer can score below 0, so an abstain can rank above a bad answer; this is intended.

* **screamingface:** derive what every block did for a Case. `CaseResult.trace()` returns `sf.report.TraceEntry` values in operation order: a `model_call` per model operation (provider, model, cache `hit|miss|bypass|unknown`, cost, latency, tokens, and the `member_id` it served), an `extract` per member of each combine step, and one `reduce` per combine step (rule, mode, tally, chosen member, signal values, result, dropped count). `Report.trace_dict()` exports them as `screamingface.report-trace.v1`. The trace never holds member text and is not part of `Report.to_dict()`; a Case with no operations returns `()`. The `budget` entry kind is reserved: E4a writes none, because no E4a request declares a Budget. `report.v1` is unchanged: `Report.to_dict()`, `to_json()` and `export()` write the same bytes, and only `trace_dict()` writes `report-trace.v1`.

* **screamingface:** a cached replay reads each call's original cost, latency and tokens from the cache reference, so it gives the same `Answer.signals` and the same tally as the first run. A fresh live rerun can give a different `latency_ms` (and a different cost, if prices changed), so the same vote can pick another member. The accounting of a cache hit still reports zero cost, because a hit costs nothing now; the signals read the original call. Only `cost_usd` is proven end to end by the paid replay lane. `latency_ms`, `tokens_in` and `tokens_out` are carried by the cache metadata and covered by unit tests only.

* **screamingface:** add `screamingface.budget`, the records of the method-owner Budget (`screamingface.budget.v1`): `Budget(unit, cap)`, `BudgetCharge`, `BudgetRefusal` and `BudgetState` (`spent`, `remaining`, `unpriced_charges`, the charges and the refused calls). They are frozen values with `to_dict()`/`from_dict()` that mirror the Engine's records field for field, and a state must equal the fold of its own charges (`remaining = max(cap - spent, 0)`; an unpriced charge, with `amount=None`, adds nothing to `spent` and one to `unpriced_charges`). The module is not exported from `sf` or `sf.report`. This ships the records only: E4c enforces a cap, there is no request field that declares a Budget, and E4a writes no charge or `budget` trace entry.

* **screamingface:** freeze the wire schemas of the combine work. `combine-spec.v1`, `combine-evidence.v1`, `answer.v1`, `report-trace.v1` and `budget.v1` each have a pinned schema or field-set file under the Engine and SDK tests, and a test fails when one changes without a new schema id: a change needs a `v2`. `report.v1` is unchanged and stays pinned by the existing tests.

* **screamingface:** render completed per-operation accounting and per-Case details across benchmarks. `CandidateResult.accounting` derives immutable stage, operation, member, model and Case summaries from retained records, preserving unknown values and authoritative root totals. Direct model members receive usage only when every Case has a unique observation. Includes an offline Jupyter review notebook (`14_report_accounting.ipynb`).

* **screamingface:** mark Benchmarks scored by refusal rate. `BenchmarkInfo.inverted_grade` is `True` when every Case score is **already** 1 − the eval's grade (a should-refuse safety Benchmark such as `xstest_unsafe`), and report.json states it in the `benchmark` block — `false` for every other Benchmark. It is read from the Benchmark resource on a normal run (cross-checked against the run result) and from the run result on a replay. It is a mark, not an instruction: never flip a score with it. An Engine that predates the mark omits it, which reads as `false` — so deploy the Engine that ships `xstest_unsafe` and the Engine that sends the mark together.

  **Engines that send the mark need this release first.** An older SDK refuses the run result of a flipped Benchmark ("unsupported field `inverted_grade`"); every other Benchmark is unaffected.
* **screamingface:** show the refusal-rate mark where researchers look. `Benchmark.inverted_grade` carries it from the catalogue (absent means `false`); a flipped Benchmark gets an "inverted grade" chip in `sf.benchmarks` listings, a "grading" line on its card, and one line under the notebook report view's header — all saying "each Case scores 1 − the eval's grade, so higher is still better". Every other Benchmark renders exactly as before.

* **screamingface:** preserve Engine-observed caller version as `CandidateResult.client_version` and in report JSON; unavailable provenance remains null.

* **screamingface:** carry the catalogue's two grouping axes on `Benchmark` — `interaction` and the new hand-assigned `difficulty` tier (`easy`/`medium`/`hard`; served values verbatim, any non-blank string; `None` when an older Engine omits the key)
* **screamingface:** render `sf.benchmarks.list()` as a faceted map — clickable chip rows (Difficulty: All/Easy/Medium/Hard · Interaction: All/Single-shot/Multi-turn/Agentic · Origin: All plus the origins present) over a listing grouped easy→hard with interaction lanes; chips and search compose, and a tier-less catalogue from an older Engine keeps the flat list
* **screamingface:** show each benchmark's provenance in the listing and on its card, linked to its source collection (`Benchmark.origin` — any non-blank string, `"screamingface"` when an older Engine omits it; rendered as a per-row chip)
* **screamingface:** report what a submitted run cost is worth. `CandidateResult.run_cost_status` is `complete`, `partial`, or `unavailable`, and rides on the leaderboard submission beside `run_cost_usd`. It is optional on construction and inferred from the cost when omitted, so no existing caller has to supply it; only `partial` must be named explicitly, because it needs cache evidence an amount alone cannot carry. It also serializes into report.json, so an exported report keeps the distinction between `partial` and `unavailable` — both carry a null cost, and a reader rebuilding the status from the amount alone would collapse them.
* **screamingface:** send what the cache saved on a leaderboard submission. `CandidateResult.cache_saved_cost_usd` holds the provider-reported saving summed across the run's spans (a `Decimal`, or `None` when nothing priceable was observed, which is not zero). It is sent as a decimal string beside `run_cost_usd`, never added to it: the Scoreboard sums the two where it needs a total. The key is **omitted** when there is no saving, so an uncached run's submission is unchanged. The archive-matched figure is never carried or sent. It also serializes into report.json, null when absent. On construction, a saving with no cost now infers `run_cost_status="partial"`, and `unavailable` beside a saving is refused, because the Scoreboard refuses that pair.

  **Requires a Scoreboard that accepts the field** (`OME-1325`). A cached run's submission rejects with HTTP 422 against an older Scoreboard; uncached runs are unaffected.
* **screamingface:** `Span` carries `cache_saved_cost_usd` and `cache_saved_cost_archive_usd` — what that span's cache hits would have cost had they not been served from cache. **Never add the two together.** The first is money the provider itself priced for the call that filled the entry; the second is a real measured amount from a *different* call of the same model and kind, so it says nothing provable about this span. They are two fields rather than one amount plus a label precisely so the difference cannot be collapsed. `None` means nothing priceable was observed, which is not zero.
* **screamingface:** declare an answer seed per evaluation and name the sitting in the report (`evaluate(answer_seed=…)` sends `X-Answer-Seed`; `CandidateResult.answer_seed` serializes into report.json, null when unseeded)
* **screamingface:** expose `ModelDetails.execution_access` (`configured`, `missing`, or `None` for older Gateways).

* **screamingface:** expose and render why a published score will not rank
* **screamingface:** send the candidate's declared model routes on a leaderboard submission.
  The payload gains a `models` array carrying `CandidateResult.models` verbatim, alongside the
  existing `ran_with_providers`, which is unchanged. Previously each route was truncated to its
  provider prefix, so a fusion of open-weight models submitted as `["openrouter"]` and was
  published as closed.

  **Requires a Scoreboard that accepts the field.** Submissions reject with HTTP 422 against a
  Scoreboard deployed before `OME-1181`.

### Bug Fixes

* **screamingface:** keep local Engine result artifacts in the private data directory (respecting `URL4_CLOUD_ARTIFACTS_DIR`) and show the absolute serving directory and size in runtime status, even from another working directory. Incorporates runtime storage improvements from Ionésio's PR #1211. Engine retention is unchanged.

* **screamingface:** remediate runtime logs already on disk (`OME-1048`). Every `screamingface up` now tightens the rotated backups `runtime.log.1`…`.5` to `0600`, as `OME-990` already did for the live log; before this, a backup written `0644` by an earlier version kept that mode until five more rotations pushed it out. The backups' content is left alone. Versions before `OME-990` also wrote prompts into these files, so the new `screamingface logs --purge` deletes every rotated backup and empties the live log (a running stack keeps logging into it). It runs only when you invoke it: nothing is purged automatically.
* **screamingface:** stop publishing a cache replay's $0 as an exact run cost. A response the Gateway served from its cache spends nothing upstream, so a cached run's spend understates its cost, yet the leaderboard showed and ranked it as `complete`. `CandidateResult.cache_hits` now counts the run's cache-served round trips (the Engine's run summary, falling back to hit spans; `0` when none), and serializes into report.json. A leaderboard submission from a run with **any** hit is sent as `run_cost_status="partial"` with no `run_cost_usd`, whether or not its spend was priced. `cache_saved_cost_usd` is still sent when present. **Behavior change:** such a row shows no cost on the board. The local result is unchanged: `usage.cost_usd` and `run_cost_status` still report what the run spent. Uncached runs submit exactly as before. To publish a real cost, rerun with the cache bypassed.
* **screamingface:** redact prompt carriers at the runtime log sink (`OME-1050`).
  `runtime.log` captures the stack's entire stdout and stderr: `print`, warnings,
  unconfigured loggers and tracebacks.
  * Three structural carriers are now redacted, both on every log record and on every
    line written to the file: url4 `q=` query values, litellm's `Messages:` exception
    suffix, and litellm's debug curl `-d` request body.
  * The runtime also pins `litellm.redact_messages_in_exceptions = True`.
  * It forces `LITELLM_LOG=WARNING`. **Behavior change:** `LITELLM_LOG=DEBUG` no longer
    turns the log into a prompt transcript.
  * An already-installed log record factory is wrapped, never replaced.
  * Prompt text with none of those markers is out of scope and is not detected.
* **screamingface:** one failed Candidate no longer stops its healthy siblings (`OME-1071`, `OME-1067`). In a multi-Candidate `evaluate(...)`, a Candidate whose stream is lost, whose start the Engine never admits, or that fails in any other ordinary way no longer stops every Run of the Client: the other Candidates run to their end, and the progress output marks the failed row at once. When one or more Candidates failed, `evaluate` then raises `ExecutionError(code="candidates_failed")` from the first failure. `details["failed"]` maps each failed Candidate's name to its code (`unexpected_error` for an exception without one), and the new `ExecutionError.partial_report` holds a `Report` of the Candidates that succeeded (`None` when none did). **Behavior change:** in a multi-Candidate Evaluation, errors such as `EngineUnavailableError` or `AuthenticationError` from a Candidate now arrive as the `__cause__` of `candidates_failed`, not directly. A one-Candidate Evaluation raises the failure itself, as before. Ctrl-C, task cancellation and an exception from your own `on_event` callback still stop every Run and re-raise that exception unchanged; the Runs the SDK stopped then read `stopped` (panel row and terminal `run stopped`), not `run failed`. The error's hint points to `error.partial_report`, because IPython shows only the message, hint and code.
* **screamingface:** refuse a seeded evaluation before any spend when a Candidate Model's provider does not accept `seed`. The parameter preflight read the gateway's policy (`gateway_status`) and never the provider's evidence (`provider_support`) on the same contract row, so a fusion containing such a model passed the check, went to the wire, and died mid-run with `provider_error` — score `null`, coverage `0.0`, after the members that worked were already billed. It now raises `PlanningError` naming the Model and the parameter and saying the run cannot be reproducible, and likewise for **any** declared parameter the provider denies — `temperature`, `top_k` or anything else — not just `seed`. Only an explicit `unsupported` refuses: `conditional` and `unknown` pass through unchanged, and an unseeded run is unaffected. Declaring a seed per-Model only on the Models that accept it remains allowed, which is how a deliberately partial sitting is expressed.
* **screamingface:** accept `answer_seed` on the module-level `evaluate(...)`, not only on `Client.evaluate`. The one-line call every example notebook uses raised `TypeError: evaluate() got an unexpected keyword argument 'answer_seed'`, so seeded runs were unreachable for notebook users even though the feature above had shipped. Both branches forward it now — Recipes and a complete URL4 — and omitting it still declares no seed.
* **screamingface:** check every required Candidate Model before evaluation dispatch and raise `ProviderConnectionError` for Gateway-reported missing access. Sync and async Clients reuse model admission details; older Gateways preserve existing behavior.

## 0.1.1 (2026-08-13)

Baseline-only release. `0.1.0` and `0.1.1` were both uploaded to PyPI by hand rather than by
`release-screamingface.yml`, so this repository never recorded `0.1.1`. This entry realigns the
recorded version with what PyPI already serves; there is no code change between `0.1.0` and
`0.1.1` in this repository. The next release cut by release-please (`0.1.2`) is the first
published through the Trusted Publishing pipeline.

## 0.1.0 (2026-08-13)


### Features

* **screamingface:** add leaderboard workflows ([f757921](https://github.com/ScreamingFace/screamingface/commit/f757921c729f1a06ccf891295d0351c3f6f89212))
* **screamingface:** add pipeline recipes ([362faf0](https://github.com/ScreamingFace/screamingface/commit/362faf08804ccbc57d290bf0dfda04d83d6865fc))
* **screamingface:** add Python evaluation client ([9bc3069](https://github.com/ScreamingFace/screamingface/commit/9bc3069ecdcf83af47f2f554fa92c379a07f30c3))
* **screamingface:** add Python evaluation client ([4ddcf4a](https://github.com/ScreamingFace/screamingface/commit/4ddcf4afe08174ba9f2eea947e17e6d42c870b4d))
* **screamingface:** add recursive pipeline recipes ([617441d](https://github.com/ScreamingFace/screamingface/commit/617441dae8d577ee1407d4da5f2359cadb0b15dd))
* **screamingface:** complete case outcome consumption ([e225dd6](https://github.com/ScreamingFace/screamingface/commit/e225dd6b6ca42393530167b9a257c900f3069188))
* **screamingface:** consume normalized benchmark case outcomes (OME-803) ([49d8d3d](https://github.com/ScreamingFace/screamingface/commit/49d8d3d71911cbf71d000c6de0a9a43043316d0b))
* **screamingface:** decode Case status and refusal from candidate-result.v1 ([0b015f6](https://github.com/ScreamingFace/screamingface/commit/0b015f60359823d810505b177c51c38da4af5544))
* **screamingface:** export report artifacts ([cfb43eb](https://github.com/ScreamingFace/screamingface/commit/cfb43ebb192040d748d818a089c8a209c009678d))
* **url4-cloud:** add HealthBench challenge protocols ([3c0bef1](https://github.com/ScreamingFace/screamingface/commit/3c0bef18422b8bb4db7aaf2acff5b8facfcff193))
* **url4-cloud:** add IFEval benchmark protocols ([c3043c8](https://github.com/ScreamingFace/screamingface/commit/c3043c873aa0b71a1a50bb6ec6aeae9b55ec465e))


### Bug Fixes

* attribute and remove websocket_disconnected drops ([151d257](https://github.com/ScreamingFace/screamingface/commit/151d2575d7777c2b19a560816ff91244bcb96011))
* **screamingface:** decode candidate-input envelopes for case display ([43b8d99](https://github.com/ScreamingFace/screamingface/commit/43b8d99041c65c60d1db85c4c18bd4733173874f))
* **screamingface:** default just jupyter to the local engine ([66a993f](https://github.com/ScreamingFace/screamingface/commit/66a993f156bbeb10dee546ac11c63a03a72edc0a))
* **screamingface:** deliver capped Reports and survive an Access challenge ([722ab50](https://github.com/ScreamingFace/screamingface/commit/722ab500062444ca56876b9fe0ce7c0975072233))
* **screamingface:** enforce one local stack at a time in the justfile ([29462f4](https://github.com/ScreamingFace/screamingface/commit/29462f40321bcc2326e4f26b3a848cc63209fe3c))
* **screamingface:** improve evaluation progress recovery ([082c728](https://github.com/ScreamingFace/screamingface/commit/082c72829117c251aee9e1d96af6398fe8315a19))
* **screamingface:** keep an out-of-band notice from killing a paid Run ([86c8427](https://github.com/ScreamingFace/screamingface/commit/86c84276a1a0b174d41650179be350a706242bae))
* **screamingface:** never replay a paid Run start after an Access login ([bfed68b](https://github.com/ScreamingFace/screamingface/commit/bfed68bef4a85aff51e2e8966347fcf81d94ee87))
* **screamingface:** port demo notebook to current API ([65b0da7](https://github.com/ScreamingFace/screamingface/commit/65b0da78a8a2f89f60ec079359d7cf39a8e0003b))
* **screamingface:** reject refused Case shapes the engine contract forbids ([f3c5227](https://github.com/ScreamingFace/screamingface/commit/f3c522795b53a619cc820845de061d7570a4f515))
* **screamingface:** say checkout, not worktree, in stack messages ([d2729d2](https://github.com/ScreamingFace/screamingface/commit/d2729d265be37b116285ed44233ab6eb6b73ed64))
* **screamingface:** see Candidate references in URL4 source position ([0cbdae9](https://github.com/ScreamingFace/screamingface/commit/0cbdae9fde3157f10dadfceac806e0d8e6ec8a38))
* **screamingface:** stop paid Runs when an async Evaluation is cancelled ([04f86de](https://github.com/ScreamingFace/screamingface/commit/04f86de43290187caada2c6f04562facf7d662fc))
* **screamingface:** surface event stream failures ([5c33a67](https://github.com/ScreamingFace/screamingface/commit/5c33a675c75111fe285e9d6bed5a28ed5a6aa48c))
* **screamingface:** surface failure identity and failed-state semantics in the report view ([65de0d7](https://github.com/ScreamingFace/screamingface/commit/65de0d7d968a6594b6f3063943a9bf35cbb412e9))
* **screamingface:** verify the WebSocket against the same roots as HTTP ([4c7e0f0](https://github.com/ScreamingFace/screamingface/commit/4c7e0f00e8fd846836292047a10a52439c9cd4e7))
* **screamingface:** verify the WebSocket against the same roots as HTTP ([40cb232](https://github.com/ScreamingFace/screamingface/commit/40cb23238f21341c87be5e248302bbc44e5ae4f0))


### Refactors

* **screamingface:** model fusion synthesizers ([1699e12](https://github.com/ScreamingFace/screamingface/commit/1699e1221974c6a933563c8baf95f916b570e359))
* **url4-cloud:** drop the healthbench/smoke exam in favor of limit=1 rehearsals ([197e5a2](https://github.com/ScreamingFace/screamingface/commit/197e5a2030ce536d7ab627bdbc7b87fcede1258f))


### Documentation

* **public-docs:** ScreamingFace Client documentation — layout, Overview, Quickstart, and six user guides ([f292d19](https://github.com/ScreamingFace/screamingface/commit/f292d19a8cb70d3e5574dcb50592dbd2d107e583))
* record evaluation client decisions ([5d33e4f](https://github.com/ScreamingFace/screamingface/commit/5d33e4fe99f76d7aa76af4dc6e2bc8317d9500bb))
* **screamingface:** add HealthBench challenge notebook ([24fd8d1](https://github.com/ScreamingFace/screamingface/commit/24fd8d1e94269656fc4c211941c7f123794e4d5c))
* **screamingface:** add IFEval research notebook ([8472d99](https://github.com/ScreamingFace/screamingface/commit/8472d998cc7fd3f6ebd5642bb8aa1304815e857e))
* **screamingface:** explain the stack recipes via the fixed-port mental model ([081f77b](https://github.com/ScreamingFace/screamingface/commit/081f77bf08dfb4b58433f209d6c70feb2602d81c))
* **screamingface:** keep the earlier demo notebook draft as 09_demo_v2 ([3ecb81d](https://github.com/ScreamingFace/screamingface/commit/3ecb81d3f96bdfe82f07913dfeaa2ab48e862a5c))
* **screamingface:** teach _resolve_case_status with a staged Feynman docstring ([54a386d](https://github.com/ScreamingFace/screamingface/commit/54a386d2cec4c1988a5dca2ae297281400b8c9ee))
