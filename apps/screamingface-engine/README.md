# screamingface-engine

> **Looking to use ScreamingFace in your work?** [Start here](https://docs.screamingface.ai). This file serves as a developer reference.

The ScreamingFace Engine: the runtime that turns a `url4` expression into a
graded benchmark result. The Client talks only to an Engine, never to providers
directly. It is a demand-driven, memoized DAG executor and streams usage as it
runs. It runs bundled, self-hosted, or hosted; the local default is
http://127.0.0.1:9108. Concept page: https://docs.screamingface.ai/learn/engine

The Engine is the trust boundary: it holds provider credentials (via the AI
gateway), the benchmark answer keys, and the grading. Prompts cross to the
models; answer keys and rubrics do not.

Adding a new benchmark? The author walk-through is
[`docs/adding-a-benchmark-manually.md`](docs/adding-a-benchmark-manually.md) (hand-authored benchmarks) or [`docs/adding-an-imported-benchmark.md`](docs/adding-an-imported-benchmark.md) (imported inspect_evals benchmarks).

REST + WebSocket url4 execution runner (k8s Jobs + NATS). Design: `docs/spec/2026-07-21-url4-cloud.md`
· epic OME-513.

One app, one image, two modes — `apps/screamingface-engine/`, package `screamingface_engine`, image
`ghcr.io/screamingface/screamingface-engine`. The mode is chosen by **argv**, never sniffed from
the environment:

- **`screamingface-engine serve`** — the control-plane App (REST + WebSocket). It is stateful only for Runs:
  with `URL4_CLOUD_DATABASE_URL` set it keeps the Run registry there (E5 P1). It is the **default** when
  no subcommand is given, which is what keeps the image's `CMD ["screamingface-engine"]` and the chart's
  Deployment command working.
- **`screamingface-engine run`** — the one-shot run mode (`screamingface_engine/runner/`) that executes one url4
  expression, publishes telemetry to NATS and exits. The worker pool's children enter it
  (`worker/exec_wrapper.py` execs `screamingface-engine run`).
- **`screamingface-engine worker`** — the fixed worker pool (OME-1089): claims runs from the durable
  queue and forks each as a supervised child process.
- **`screamingface-engine serve --local`** — both halves fused in one process, for development. Runs execute
  as `asyncio` tasks (`InProcessJobRunner`) and frames travel an in-memory log
  (`InMemoryEventStream`) instead of JetStream, so neither Kubernetes nor NATS is needed.
  **Only the two adapters change** — the 428 subscriber gate, sequencing, replay-from and the
  model catalog are the production code path, and auth is the same code with one deliberate
  exception: the prod boot REFUSES the insecure default JWT secret (`_require_prod_secret`),
  while local warns and starts anyway (`_warn_if_insecure`) so a dev server needs no setup.
  Token minting and verification are otherwise identical. See [Local mode](#local-mode).

**WHY one artifact rather than two.** The two halves already shared their whole wire vocabulary —
the Job env contract, the NATS subject naming, the JetStream binding — so the split's real cost was
three hand-synced duplicate modules plus contract tests whose only job was catching the copies
drift. The run mode's dependencies (httpx, nats-py, url4) were already a strict subset of the
serving mode's, so merging cost **zero** new dependencies; a Job now carries some serving-side
packages it never imports, which is the whole price paid.

The concepts both modes meet at — the CloudEvents + OTel wire protocol and the abstract classes
built on it — live in **`url4.streaming`** (`packages/url4`), alongside the url4 engine. Nothing
concrete lives there.

### Where code goes

`url4.streaming` holds concepts; the two modes hold implementations. Concretely:

| | lives in | examples |
|---|---|---|
| the wire protocol | `url4.streaming.protocol` | the CloudEvents frame models |
| abstract classes | `url4.streaming` | `EventPublisher`/`EventConsumer`, `Executor`, `JobRunner` |
| pure logic over them | `url4.streaming` | the run lifecycle, the frame codec, `job_name`, `parse_traceparent` |
| every implementation | the half that runs it | the queue-backed runner + the worker pool (serve) · `Url4Executor`, the aigateway connector (run) · the JetStream adapter (a shared leaf) |

The rule that decides it: **if it names a broker, a scheduler or a framework, it is not a concept** —
it belongs to whichever half runs it. `url4.streaming` therefore has no NATS client, no
FastAPI and no kubernetes client, and it imports nothing from the engine it ships beside.

One caveat that used to be a guarantee: because the contract ships inside the `url4` distribution,
the App's dependency closure contains the engine. `.claude/scripts/check_layering.py` still fails
the build if the two halves import each other, but it no longer proves the App is engine-free —
that property was given up when the contract moved here, and nothing enforces it.

> **INVARIANT — the import graph is the boundary now.** Two distributions used to prove the split
> structurally: a cross-import could not even be installed. One distribution, one venv and one
> image prove nothing, so `.claude/scripts/check_layering.py` proves it instead, as an
> intra-package rule with the same doctrine. `screamingface_engine.runner.*` must not import the control
> plane (`app`, `rest`, `ws`, `auth`, `catalog`, `config`, `metrics`, `ops`, `schemas`,
> `adapters.factory`), and the control plane must not import `screamingface_engine.runner.*`.
> They share exactly three leaves: **`job_env`, `subjects`, `adapters.jetstream`**. `cli.py` is
> exempt — dispatching to both is its entire job, and it imports each lazily inside the branch that
> runs it.
>
> What that buys, verified empirically: importing `screamingface_engine.runner.main` loads **none** of
> fastapi, uvicorn, starlette, kubernetes, jwt or prometheus_client. A run's cold start stays the
> engine plus httpx plus nats-py — the cost the separate slim image used to buy structurally.

In a **deployed** App the serving half is the control plane and executes nothing: it mints tokens,
bridges streams and schedules Jobs. Evaluating a url4 expression happens in a Job running the same
image in `run` mode.

`serve --local` is the single, declared exception, and `screamingface_engine/local.py` is the only module
that crosses the line — it is named in **both** `CONTROL_PLANE` and `_EXEMPT` in
`.claude/scripts/check_layering.py`, so being exempt is a visible decision rather than a module
that quietly evaded the rule. It imports the run mode lazily, inside `create_local_app`, so an
ordinary `serve` never reaches it; `tests/unit/test_local_app.py` pins that the edge points one
way only.

The App reads production runs over JetStream through its own `JetStreamConsumer`, never the run
mode's `JetStreamPublisher` — both live in `screamingface_engine/adapters/jetstream.py` as a shared leaf, and
the gate rejects any import across the line in either direction.

## Dev

```sh
uv sync
uv run pytest
uv run screamingface-engine   # serve on :9108 (`serve` is the default subcommand)
```

## Local mode

```sh
uv run screamingface-engine serve --local     # loopback only, :9108
uv run screamingface-engine serve --local --port 9111   # another loopback port (local only)
```

Local mode expects aigateway to run with authentication **disabled** (`AIGW_AUTH_MODE=disabled`),
where every caller is anonymous. Nothing needs a token: screamingface-engine carries no aigateway credential
in either mode.

No Kubernetes, no NATS: `InProcessJobRunner` spawns each run as an `asyncio` task and
`InMemoryEventStream` carries its frames, with real sequence numbers, replay-from and purge.
`tests/integration/test_local_spine.py` drives the whole protocol through it.

What differs from a deployed App — and nothing else does:

| Concern | Deployed | `--local` |
| --- | --- | --- |
| Run substrate | the durable queue + worker pool (OME-1092) | `InProcessJobRunner` (one `asyncio.Task`) |
| Event stream | JetStream | `InMemoryEventStream` |
| Caller identity | the verified `X-User-Email` Envoy injects | none — aigateway is anonymous |
| Admission | queue depth + per-caller in-flight cap (OME-1091) | `local_max_concurrent_runs`, else `503` + `Retry-After` |
| JWT secret | `_require_prod_secret` refuses the dev default | dev default allowed, so the bind is loopback-only |

Runs still require an attached WebSocket subscriber first — the `428` gate is protocol discipline
and local mode keeps it rather than relaxing it for `curl`.

The declared world (`url4.toml`) is baked into the image at `/etc/url4/url4.toml` and is **not**
installed by the wheel, so in a checkout local mode falls back to the checkout's `url4.toml`. Set
`URL4_RUNNER_CONFIG` to override. Tuning: `URL4_CLOUD_LOCAL_MAX_CONCURRENT_RUNS`,
`URL4_CLOUD_LOCAL_STREAM_MAX_FRAMES`, `URL4_CLOUD_LOCAL_MAX_RUN_HISTORY`.

## CORS

Both modes grant CORS on the REST surface to the Studio frontend's origins only:
`http://localhost:3000` (its dev server) and the Tauri 2 webview origins `tauri://localhost`,
`http://tauri.localhost` and `https://tauri.localhost`. Credentials are not allowed, because
the Engine authenticates with headers, not cookies. Set `URL4_CLOUD_CORS_ALLOWED_ORIGINS` to a
JSON list (for example `'["https://studio.example"]'`) to replace that list; `[]` grants no
origin. WebSocket upgrades are not subject to CORS.

## Sync surface — `GET /<mount>?q=(context)!intent`

The sync surface calls one handler one time. It does not mint a token, open a WebSocket, or wait
for a queued run. Use it for a fast single-model call. The ensemble path stays the path for heavy
work.

A caller sends a direct mount path with a `q` query:

```sh
curl -H 'X-User-Email: alice@example.com' --get \
  --data-urlencode 'q=(Hello)!Reply with exactly: PARIS' \
  'https://engine.example.com/anthropic/claude-haiku-4-5'
```

A mount call runs on the App itself: the route handler queues a `shape=direct` run on the SAME
worker queue and warm child pool that `GET /?q=` uses, holds the topic while it waits, and answers
from the run's terminal frame (`rest/mounts.py`, uniform executor PRD 04). Every mount call goes
through that one workflow — same queue, same child, same events and cost records — so
`/openapi.json` lists a real `GET` operation, with a `q` parameter and documented responses, for
every declared mount. `serve --local` registers the same mount routes, backed by
`InProcessJobRunner`; only the eval path (`/v1?q=<expression>`) is additionally served in-process
there, for development — production has no route for it (`404`).

### Rules that shape a sync call

- **Edge-verified identity only.** The App reads `X-User-Email` from the edge (Cloudflare Access
  or Envoy), the same source `GET /?q=` uses. No capability token is used (D4). A request with no
  verified identity gets `403` and is never queued.
- **`q` is a URL.** A path plus query over 16 KiB (16,384 bytes) gets `414` before anything is
  queued. An edge proxy in front of the Engine can have a lower limit of its own: many refuse a
  request URL above 8 KiB, and Cloudflare documents 16 KB. A large context cannot go on this
  surface. `url4` is GET-only, so there is no POST variant. Send large context on the ensemble path.
- **30 s budget.** The App stops a mount call after `min(the client's Prefer wait, 30 s)` and
  returns `504`; the run itself is stopped, not left running.
- **In-flight cap.** A mount call shares admission with the ensemble path — queue depth plus the
  per-caller in-flight cap (OME-1091). Over the cap, `503` with `Retry-After`.
- **Prefer `web_search = false`.** A web-tool mount usually uses the whole 30 s budget before it
  reaches its iteration count. Set `web_search = false` on the model routes that the sync surface
  serves (`[[aigateway.models]]` in `url4.toml`).
- **Large result.** A body over 1 MiB spills to the artifact store. With
  `URL4_CLOUD_ARTIFACT_SIGNING_KEY` set (chart: `artifactSigning.signingKey`), the caller gets
  `303` with a short-lived (10-minute) signed `Location`. With no key set, the body streams inline
  as `200` instead, and `screamingface_engine_mount_unsigned_spill_total` counts it.
- **Encoded route id.** A model id with a `:` is not addressable in a URL path. Write the encoded
  form with `~`: `/huggingface/model~provider`.

### Error dialects — the split in one place

One origin speaks two error dialects (OQ-3.1):

| Path | Envelope |
| --- | --- |
| Mount paths — `GET /<mount>?q=` | url4: `{"error": {"code": "...", "message": "..."}}` |
| Everything else — `/`, `/token`, `/v1/*`, `/artifacts/{id}` | RFC 9457 `application/problem+json` |

Both dialects stay. A mount call runs `url4.peer.dispatch_direct` inside the run child, and the App
re-emits url4's own error envelope byte for byte (`world/wire.py`), so a `url4` client gets the
same contract whether it points at the engine or at a bare `url4 serve` node — even though the call
is now a `shape=direct` run on the shared queue, not a call to a separate tier. The `Problem` schema
in this document defines the RFC 9457 shape. `contracts.md` C1 defines the url4 status mapping.

### Operator notes

- **The declared shelves are global (D8).** Every shelf in `[holdings]` and `[identities]` is
  readable by EVERY caller of the sync surface. v1 has no per-caller scoping. Put no secret in
  these shelves. The declared shelves are logged at startup, so you can see what is exposed.

  ```toml
  [holdings]
  default = { file = "/etc/url4/holdings.json" }

  [identities.alice]
  default = { file = "/etc/url4/alice.json" }
  ```

  Everything in the example above is readable by all sync callers.
- **The App signs and verifies its own mount artifact URLs.** It signs the `303` a mount call
  issues over 1 MiB and verifies that same URL back on `GET /artifacts/{id}`, so there is no second
  tier to keep a key in sync with. Set `URL4_CLOUD_ARTIFACT_SIGNING_KEY` (chart:
  `artifactSigning.signingKey`) to enable it; leaving it empty disables the signed `303` and mount
  results stream inline instead (see above). The signature TTL is 10 minutes. A bare
  `/artifacts/{id}` — no token, no signature — stays capability-token-only.
- **`config_digest` names the App's world.** `/healthz` reports it once mounts are registered —
  the SHA-256 of the `url4.toml` file the App built its mount table from. Compare it across App
  pods during a rolling deploy. The runner pool does not report a digest:

  ```json
  {"status": "ok", "config_digest": "<sha256>"}
  ```

  An App with no mounts registered keeps the plain `{"status": "ok"}` contract it always had. A
  path outside the declared mount set is a plain `404`.

## Model catalog — `GET /v1/models`

Discover which models an expression can address: aigateway's own `/v1/models` for this caller,
**intersected with the model routes this Engine declares** in `url4.toml`, served from a
per-caller cache. Every id it returns is a route the Runner can actually execute — a model
aigateway could serve directly but the Engine has not declared is omitted rather than advertised
and then failing at render time. Retained model documents are aigateway's, unchanged.
Design: `docs/spec/2026-07-26-url4-cloud-model-catalog-spec.md` · OME-625.

The caller is the verified `X-User-Email` the mesh gateway injects. Deployed, Envoy always supplies
it. Locally, aigateway runs with auth disabled and none is needed:

```sh
curl http://localhost:9108/v1/models
```

screamingface-engine verifies nothing and **stores no aigateway credential of its own** — it forwards the
caller's identity and aigateway decides, including whether an absent identity is acceptable. Consequences worth knowing:

- **The answer is per credential.** Two callers can legitimately get different catalogs, which is
  what keeps this correct under either aigateway credential mode (`byok` / `shared`). Responses are
  therefore `Cache-Control: private` and carry `Vary`.
- **Caching is per credential too** — 5 min TTL, single-flight per key, and a stale entry is served
  if a refresh fails (bounded to 1 h) rather than failing open into "no models".
- **Enabled by `URL4_CLOUD_AIGATEWAY_BASE_URL`** — the same value the chart already sets as
  `config.aigatewayBaseUrl`. Unset ⇒ the endpoint answers `503`; everything else is a code default
  (see the `models_cache_*` fields in `config.py`).
- **Also needs a readable declared world.** With a base URL set, the App reads `url4.toml` at boot
  (the same file the Runner uses — see above; baked into the image, `URL4_RUNNER_CONFIG` overrides
  the path). If it is missing or invalid, both catalog routes answer `503` and an `ERROR` is
  logged naming the cause; runs, streaming and health are unaffected. Discovery never guesses,
  and never advertises a route it cannot execute.
- **`GET /v1/model-parameters` is bounded by the same set** — an undeclared model answers `404`
  without contacting aigateway, so the listing and the detail cannot disagree.
- Cache behaviour is observable at `/metrics` (`screamingface_engine_catalog_*`).

## OpenAI-compatible chat — `POST /v1/chat/completions`

This route is compatible with the OpenAI chat-completions API. The Engine runs an ensemble as one
model. Tools that speak the OpenAI API (the OpenAI SDKs, opencode, pi) can call it. The route is
next to `GET /v1/models`, and that route does not change.
Tool calls are turned off for now: a request with `tools` or `functions`, a `tool` message or an
assistant message with `tool_calls` gets 400 `tools_not_available` before a run. The check is
fixed (`rest/chat_body.py::_tool_use`); the tool code behind it stays.
User guide: <https://docs.screamingface.ai/sf-client/guides/openai-api>.
Design: `docs/spec/2026-11-17-engine-openai-chat-endpoint/` (path from the repo root).

```sh
curl http://localhost:9108/v1/chat/completions -H 'Content-Type: application/json' \
  -d '{"model": "<model id from GET /v1/models>", "messages": [{"role": "user", "content": "Hi"}]}'
```

- **Two forms of `model`.** The route removes the white space at the start of the value. When
  the value then starts with `(`, it is a Candidate URL4, and the run evaluates it as built. The
  route checks the recipe first and refuses a form that it cannot run. Each other value is a
  gateway model id. The route checks the id through the model-parameters lookup. It keeps a
  positive answer for 60 s for each caller and id, and it never keeps a "not known" answer. The
  id runs as a one-model recipe on its model route (plan D4). An id in the route form with `~`
  (as `GET /v1/models` lists it) and an id with `:` are both accepted. The value has a limit of
  32,000 characters.
- **Identity is the same as for runs.** Deployed, the route uses the verified `X-User-Email`
  that the edge injects, and a request with no identity gets `401 identity_required`. Locally,
  no identity is necessary.
- **The CHAT_INPUT record.** Schema `screamingface.chat-input.v1`, media type
  `application/vnd.screamingface.chat-input+json`, canonical JSON in UTF-8 (sorted keys, no
  extra white space). It holds the validated `messages` and, when the request has some, the
  validated function `tools`. It holds no sampling field. The request body and the encoded
  record each have a limit of 8,000,000 bytes (`413 request_too_large`). The App writes the
  record to the **chat-input store** before it schedules the run. This store is a second
  `BlobStore` on the run blob objects. Its policy admits only the chat-input media type and
  parses each body against the schema. The App and the Runner build it with one shared function,
  `artifacts.chat_inputs.chat_input_store`. The App calls it on the objects of its blob store.
  The Runner calls it through `artifacts.wiring.chat_input_store_from_values`. The public
  `PUT /blob` route does not accept this media type. The App deletes the record when the request ends. The TTL sweep of the
  blob store removes a record that a delete did not remove. Logs show the digest and the size of
  a record, never its content.
- **The run.** A chat request schedules one run with `URL4_CLOUD_RUN_SHAPE=chat` and
  `URL4_CLOUD_CHAT_INPUT` (a blob ref, `blob:sha256/<hex>`). A chat run makes no Run registry
  row, and it has no capture and no replay. It shares the in-flight limit of each user with the
  evaluation runs (`429 overloaded` at the limit).
- **The CHAT_RESULT record.** Schema `screamingface.chat-result.v1`, media type
  `application/vnd.screamingface.chat-result+json`. The run ends with one record: `status`
  (`answered`, `abstained` or `refused`), `content`, `tool_calls`, `finish_reason`,
  `refusal`, `abstain_reason` and `final_step` (`binding`, `model`, `usage`, and `cached`
  on a gateway cache hit). The record holds
  no usage sum and no cost. The App reads them from the root cost-usage frame of the run, and it
  changes the record into the OpenAI response. A failed run has no record, and the App answers
  with an HTTP error.
- **A blob store is necessary.** With no blob store (`URL4_CLOUD_BLOB_STORE` unset), the route
  answers `503 chat_unavailable`. `serve --local` sets a filesystem blob store when none is
  configured (`blobs_dir`, else the default blobs directory), and it gives the same store to the
  runs.
- **`chat_max_wait_s`** (`URL4_CLOUD_CHAT_MAX_WAIT_S`, default `600`) is the time limit of one
  request. The run deadline is `int(chat_max_wait_s) + 5`. Past the limit, the App stops the
  run, and the client gets `504 timeout`.
- **`chat_keepalive_s`** (`URL4_CLOUD_CHAT_KEEPALIVE_S`, default `15`, must be more than 0) is
  the interval of the `: keep-alive` comment lines of a streamed answer (`"stream": true`). The
  stream is buffered: the answer comes after the run ends. The ScreamingFace SDK reads each
  byte with a 60 s limit, so a value above 60 is not supported with it.
- **Errors** use the OpenAI error envelope (`{"error": {"message", "type", "param", "code"}}`)
  with fixed messages. The header `x-should-retry` tells the client if a retry is safe. The full
  status table is in `prd/chat-completion.md` §3.2 of the spec directory.
- **App shutdown.** The CLI starts uvicorn through `cli._run_server`. On the stop signal, that
  server requests the chat drain before the normal shutdown of uvicorn. Each waiting chat request
  then stops its run, deletes its input record, and answers `503 server_restarting` (a stream
  gets the error event). uvicorn calls the shutdown hook of the App only after each open request
  has ended, so a hook is too late for this.
- **Ignored fields.** The reply names each top-level request field that the Engine ignored (its
  value is not null, and it is not one of `model`, `messages`, `tools`, `functions`,
  `stream`, `stream_options`, `n`, `logprobs`, `modalities`, `audio`) in
  `screamingface.ignored_parameters`: sorted, at most 32 names, and a name longer than 64
  characters is left out. The key is absent when no field was ignored. The JSON answer and the
  stream chunk with the `screamingface` object both have it. The names are request data: no log
  line, metric label, span attribute or `RequestFacts` field holds them
  (`rest/chat_ignored.py`).
- **`n`.** `n` below 1 gets `400 invalid_request` (param `n`). `n` above 1 stays
  `400 unsupported_parameter`.
- **A cache hit of the final step.** The counts of `final_step.usage` are 0 and
  `final_step.cached` is `true`, the same rule as the top-level `usage`. The key is absent on a
  miss. A client keeps its last known context size on a hit.
- **Result size.** A result above 8 MiB (8,388,608 bytes, `CHAT_RESULT_MAX_BYTES`) answers
  `502 result_too_large` with `x-should-retry: false`.
- **Input store outage.** A short outage of the input store answers `503 chat_input_unavailable`
  with `x-should-retry: true` and `Retry-After: 5` (no model call was made). An absent input
  record stays `500 chat_input_unavailable` with `x-should-retry: false`.
- **Body read time.** Each body must arrive in full within 30 s of its start, for each size
  (`BODY_READ_TIMEOUT_S`); else `408 request_timeout`. When a body above 1,000,000 bytes gets
  its parse place, the limit changes: the rest of the body must arrive within 30 s from that time.
- **Stream errors.** An error after a stream started is one event
  `data: {"error": {"message", "type", "code", "should_retry", "retry_after"?}}`; `should_retry` and
  `retry_after` are the values of the `x-should-retry` and `Retry-After` headers of a plain answer
  for the same failure.
- **Shared cache.** A chat run uses the shared cache as other runs do. `Cache-Control: no-store`
  on the request keeps it out (owner decision of 2026-11-18, spec ledger Q33). One exception: a
  chat request whose recipe names `/syfthub` does not use the model request cache at all (see
  "SyftHub sources", limits).
- **Deploy order: workers first, then the App.** An old worker refuses an unknown run shape,
  because `run_shape_from_env` raises. Thus the App must not schedule `chat` runs before each
  worker knows the shape (spec P19, erd §2.2).

## Fair scheduling of concurrent runs

The gateway admits only `AIGW_PROVIDER_MAX_CONCURRENCY` calls per provider at once (default 4,
FIFO), and one benchmark-scale run — a cold DRACO grading phase is ~20k judge calls against one
provider — keeps that queue continuously full for hours at URL4's default width (32 in flight).
A second concurrent run then waits behind the first's arrivals for as long as they last. The
design is `docs/spec/2026-08-26-OME-908-fair-run-scheduling.md`; the short version of what ships
here:

- **Deployed mode** — every Runner Job carries a static per-run budget,
  `URL4_CLOUD_IO_CONCURRENCY`, written by the App from `runner_io_concurrency` (chart:
  `config.runnerIoConcurrency`, default 4). URL4's own run-wide cap enforces it. 4 matches the
  gateway's per-provider admission ceiling, so a run saturates its provider but never piles a
  backlog behind it — a second run's calls interleave as soon as the first run's in-flight
  calls complete; 32 restores the previous behavior exactly.
- **Local mode** — `local_io_capacity` (default 32) is ONE shared fair-share gate every local
  run dispatches through (`runner/fair_share.py`): a solo run gets the whole capacity, concurrent
  runs split it near-evenly, and a finished run's share reverts instantly. The gate replaces
  (not stacks under) URL4's per-run cap, and `URL4_CLOUD_IO_CONCURRENCY` is never read locally.
- Both knobs are observable: `screamingface_engine_fair_share_*` gauges/counter at `/metrics`
  (local mode), and the per-Run env on every Job spec (deployed).

Operator notes that bound the design:

- The gateway-side companion (an identity-keyed fair provider queue) is a separate ticket; what
  ships here shapes arrivals, which already interleaves two equal runs near 50/50 at the queue.
- `AIGW_PROVIDER_MAX_CONCURRENCY_OVERRIDES` on the gateway can raise a specific provider's
  ceiling — bounded by the upstream account's real limits, which the cap exists to protect.
- `timeout_s` in `url4.toml` must stay comfortably above the worst fair-share queue wait: two
  16-wide runs against 4 slots at ~30 s/call means a call can wait ~4 minutes, so the deployed
  600 s default is right and a lower one converts fairness into timeouts.
- Runner Jobs must be able to co-schedule (see `runner.resources` in the chart): if the cluster
  fits only one benchmark Job at a time, the symptom looks identical but the fix is capacity,
  not scheduling.

## Per-run cache policy

A different cache from the one above: aigateway's **response** cache, which answers an identical
model call from a stored corpus instead of dispatching it to the provider again. Design:
`docs/spec/2026-08-05-url4-cache-policy-spec.md`.

**Caching is ON by default.** Only declining is explicit — the gateway participates unless told
not to, so a switch that "turns caching off" is the only switch there is. Two carriers, one
meaning, scoped to the **whole run** (every leaf, every fan-out branch — per-node intent would
need url4 grammar and is out of scope):

```sh
# HTTP — the standard RFC 9111 request field on GET /
curl -H 'URL4-Capability: <jwt>' -H 'Cache-Control: no-store' 'http://localhost:9108/?q=...'
```

```json
{"type": "ai.url4.attach", "data": {"from_sequence": 1, "cache": {"participate": false}}}
```

| directive | effect |
| --- | --- |
| *(absent)* | participate — the default |
| `no-store`, `no-cache` | do not participate |
| `max-age=<seconds>` | participate under a freshness bound (see **Known-inert** below) |
| `url4-use-cache` | participate, explicitly — the token that lets the header override a frame opt-out |

Conflicting directives resolve to **not** participating: the worst case of declining is a missed
hit, while the worst case of participating against a caller who refused is a shared answer they
explicitly declined. Unknown and malformed directives are **ignored, never 4xx** — a cache
directive is a hint about cost, not a term of the request.

**Precedence: the header wins**, and the overridden declaration is announced as a `warn`
`ai.url4.log` on the stream. **First attach wins** on the frame side: a re-attach with a different
policy leaves the run's policy alone (calls may already have run under it) and warns.

> **INVARIANT — a run's cache directive reaches the wire as `use-cache` only.** aigateway's cache
> grammar is CLOSED, and any key it does not know inside the request body's `cache` object makes
> the whole request **bypass** the cache — silently, with nothing raised anywhere, even alongside
> a valid `use-cache: true`. So every directive above collapses to participate/opt-out at url4's
> own edge (`rest/cache_header.py` → intent, `world/cache.py` → the wire), and a run that
> participates sends **no `cache` field at all**. `tests/unit/test_runner_cache_body_field.py`
> pins it as a property over every input. The one other key is the Engine's own, not the
> caller's: Attempt 2 and later of a Case (OME-1458) add `attempt` beside it, so the gateway keeps
> each Attempt's reply apart (`tests/unit/test_attempt_egress.py`).

**Observability.** Each span carries `cache_status` (`hit`/`miss`/`bypass`) and `cache_reason` —
the gateway's vocabulary verbatim, so `opted_out` stays distinct from `unsupported_control`. The
run publishes one summary `ai.url4.log` with its hit, miss and **bypass-by-reason** totals
(`runner/cache_counters.py`). Not Prometheus: a run is a one-shot Job with no scrape endpoint, and
the layering gate keeps `screamingface_engine.runner.*` out of `screamingface_engine.metrics` anyway. **No counter is
labelled by cache key, prompt or credential** — the gateway's entry key is parsed and stops at
`runner/cache_readback.py`.

**Known-inert: `max-age`.** The bound is parsed and preserved end to end, but the gateway today
neither accepts a freshness bound nor reports an entry's `Age`, so a bounded run cannot prove a
hit fresh and declines instead — observably, as `bypass` / `opted_out`. The honouring path is
written and dormant; when either upstream half lands, the change is a branch, not a redesign.

## Similarity vote — `/ensemble/similarity/v1`

The similarity vote route is a url4 route of each gateway world. It reads one `SIMILARITY_SPEC`
(schema `screamingface.similarity-spec.v1`). It calls `POST {EMBEDDINGS_BASE_URL}/v1/embeddings`
once for the distinct normalized texts, at most 16. It returns one `SIMILARITY_RESULT` (schema
`screamingface.similarity-result.v1`). The combine call reads that result from the context key
`similarity`.

Three runner environment names set the embedding server:

- `EMBEDDINGS_BASE_URL`: the origin of an OpenAI-compatible embedding server. Empty means the route
  refuses each call with `similarity_unsupported`.
- `EMBEDDINGS_API_KEY` (optional): the key is sent only as `Authorization: Bearer`. Put it in a
  Secret and load it by `envFrom`, never in the ConfigMap. With a key, the URL must be HTTPS, or a
  numeric loopback HTTP address such as `http://127.0.0.1:8080`. `http://localhost` with a key is
  refused.
- `EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS` (optional): a decimal text such as `0.02`. The Engine
  uses it only when the reply gives no `usage.cost`. A value that is not a valid non-negative
  decimal makes each call fail with `similarity_unsupported`.

The cost of one call is the first value that exists: `usage.cost` of the reply; else the prompt
tokens multiplied by the price; else `0`. When a price is set and the reply gives no cost and no
token count, the call fails with `embedding_bad_response`.

Hosted Engine values: `EMBEDDINGS_BASE_URL=https://openrouter.ai/api`, a platform OpenRouter key in
the runner Secret, and no price. OpenRouter gives the cost.

Local use: point `EMBEDDINGS_BASE_URL` at a self-hosted OpenAI-compatible server, for example
`http://127.0.0.1:8080`. The key is optional. With no price, the cost is `0`.

The Engine App gets the capability id `similarity-vote-v1` in `URL4_CLOUD_ADVERTISED_CAPABILITIES`
only when each runner has `EMBEDDINGS_BASE_URL`. For the chart values, see `deploy/helm/README.md`.

Capture and replay: the result is stored as a frozen-copy tool entry with the tool name
`embedding_similarity`. A replay reads that entry and makes no embedding call.

Failure codes of the route (contracts C2):

- `embedding_unavailable`: retried once. It is the only retryable code.
- `embedding_refused`
- `embedding_input_too_long`
- `embedding_model_unknown`
- `embedding_too_many_inputs`
- `embedding_bad_response`
- `similarity_unsupported`

The combine call also has one more code: `similarity_mismatch`. It means that the matrix does not
describe its voters, so the combine call refuses it.

## Capture and replay — `X-Capture`, `X-Replay-Frozen-Copy`

A run can **capture** a frozen copy of itself. A later run can **replay** that copy. A replay calls
no model provider and no Tavily, and it costs nothing. Epic: OME-1307. Design:
`02-frozen-copy-design.md` §5.

- **Select a mode.** `GET /` takes `X-Capture: true` (capture) or `X-Replay-Frozen-Copy: <uuid>`
  (replay). Send one, not both. A malformed value, or both headers, gives `400` with
  `code: malformed_header`, and the engine schedules nothing. The headers travel like
  `X-Answer-Seed`: the App writes `URL4_CLOUD_CAPTURE=1` or `URL4_CLOUD_REPLAY_FROZEN_COPY=<uuid>`
  onto the run env (or queue message), and the run mode binds them as `RequestScope.capture` and
  `RequestScope.replay_frozen_copy`. The start response (`202`, a finished sync result, and the
  sync `202` fallback) echoes the accepted header. An engine that ignores the headers never sends
  the echo. Only the run route honours the headers. A mount route and the local eval path answer
  `400` with `code: capture_unsupported` when either header is present, and run nothing.
- **Capture.** Before the first step, the run opens a copy (`POST /v1/frozen-copies`). Each chat
  call sends `X-AIGW-Frozen-Copy: <id>`. Each chat call and each web-tool result sends
  `X-AIGW-Call-Occurrence: <n>` and, for a call that belongs to a Case, `X-AIGW-Case-Key: <key>`. A
  web-tool result names its copy in the path. The case key names the Case and
  its Attempt. The occurrence counts the earlier calls of the same request in the same case key.
  The chat call records the `X-AIGW-Capture` answer of the gateway. Each web-tool result goes to
  the copy before the engine truncates it. After the last step, the run seals the copy and states
  the engine version. The run seals the copy also when it failed. The run never seals the copy when
  it was cancelled, and a replay refuses an open copy.
- **`capture.status`.** The run summary and the cache summary log line always carry
  `capture.frozen_copy_id`, `capture.status` (`complete` or `partial`) and `capture.partial.<reason>`
  counts (`failed`, `refused`, `missing`, `open`, `seal`, `error`, `ambiguous`, `local`).
  A failed run writes them too, as the only attributes of its summary (a failed run states no
  cache counts).
  The status is `complete` only when the copy opened and was sealed, and every chat call and tool
  result is `stored`. No outcome is forgiven. A cancelled or crashed call (`error`, chat or tool)
  leaves no entry at its key, so the run is `partial`. A call that the engine re-issued under a
  `max-age` bound, or whose transport attempt was retried, is `ambiguous`: it may have left a stored
  answer the model never used ahead of the one it used, so the run is `partial`. A gateway older
  than the frozen copy sends no `X-AIGW-Capture`, so each call is `missing` and the run is
  `partial`.
  A capture on the local runtime is `partial` with reason `local`: its copy lives only in the local
  gateway, so a hosted reproduction cannot replay it.
- **Replay.** Each chat call goes to `POST /v1/frozen-copies/{id}/chat/completions` with the same
  `X-AIGW-Case-Key` and `X-AIGW-Call-Occurrence` that its capture call sent. The engine takes the
  occurrence when it first sends the logical call, and never gives it back. So a replay reads the
  exact entry that its capture stored, also when identical calls of one Case run at the same time.
  The engine adds no cache field and makes no `max-age` re-issue. It accounts a found answer like
  a cache hit, at `$0`, and states no saved cost for it. Each web-tool call reads
  `…/tool-results/lookup`, so the run needs no Tavily key. The run path never asks the gateway
  to admit a model (`/v1/models/admit`).
- **Replay failures.** A captured error fails the case as it failed in the original run. A `404`
  `frozen_copy_miss` fails the case with `frozen_copy_miss`. A `404` `frozen_copy_unavailable` (an
  unknown or unsealed copy, or a gateway without the replay routes) fails it with
  `frozen_copy_unavailable`. A tool lookup that the copy cannot answer fails the case too. A failure
  that the copy did not serve is permanent, with no retry, because a retry would read the next
  occurrence: a chat call whose every transport attempt failed, a non-2xx answer without the
  `X-AIGW-Replay` header, and a tool lookup with a transport error. These fail with
  `frozen_copy_unavailable`.
- **Proof of replay.** A replay run always writes `capture.replay = <id>`. Only an engine that
  honoured the header can write it, so a client treats a replay summary without it as unsupported.

> **Deploy order — workers before the App.** For a change to the capture or replay env, roll out
> the **workers** (the `run` mode and the queue worker pool) first, and the App (`serve`) second.
> A worker that predates the env ignores it, and the run goes on as a normal, **paid** run. The
> start-response echo comes from the App and cannot show this. The `capture.replay` attribute can.

## SyftHub sources — `/syfthub`

One route queries one endpoint of a Syft Space. The route uses the SyftHub SDK in the run
process. Text goes in, and text comes out. Epic: OME-2134. Design:
`docs/spec/2026-12-03-syfthub-search-route.md` (repository root).

- **Call contract.** The context is one source id, `owner/slug`. Each part has only letters,
  digits, `.`, `_` and `-`. A part cannot be `.` or `..`. The intent is the query, and it
  cannot be empty. The only param is `;limit=N`, from 1 to 20. The default is 5. Each call queries
  one endpoint. To query more endpoints, make the fan-out in the expression. Write the source id
  without a `/` at the start.
- **Forms.** Each input is plain text. Thus each input can be literal text, a variable, or the
  output of a different step.
  - Query one source:

    ```url4
    /syfthub(nasa/news)!'what happened'
    ```

  - Get at most 3 documents:

    ```url4
    /syfthub(nasa/news)!'what happened';limit=3
    ```

  - Use the run input as the query:

    ```url4
    /syfthub(nasa/news)!'$input'
    ```

  - Query two sources, then send the two results to the default model:

    ```url4
    (/syfthub(nasa/news)!'$input', /syfthub(esa/news)!'$input')!'Summarize'
    ```

  - Query two sources, then send the two results to a model that you select:

    ```url4
    /anthropic/claude-haiku-4-5(/syfthub(nasa/news)!'$input', /syfthub(esa/news)!'$input')!'Summarize'
    ```

  - Do the same in a chat request. The chat endpoint accepts only this recipe form:

    ```url4
    (model_1:0.0:/anthropic/claude-haiku-4-5(/syfthub(nasa/news)!'$input', /syfthub(esa/news)!'$input')!'Answer from the documents: $input')!'$model_1'
    ```

  - Use the output of a different step as the query. The step `q` runs first:

    ```url4
    (q:0.0:/anthropic/claude-haiku-4-5('$input')!'Rewrite this text as a short search query', d:0.0:/syfthub(nasa/news)!'$q')!'$d'
    ```

  - Use the output of a different step as the source id:

    ```url4
    (s:0.0:/anthropic/claude-haiku-4-5('nasa/news, esa/news')!'Pick one source id', d:0.0:/syfthub($s)!'launch dates')!'$d'
    ```

  - Let one source fail, and try a different source again (rules 6 and 7 below):

    ```url4
    (/syfthub(nasa/news)!'launches';optional, /syfthub(esa/news)!'launches';retry=2)!'Summarize'
    ```

- **Result.** The result has one numbered block for each document. The best score is first. A
  block starts with `[n] (owner/slug) <title>`. Then `URL:` and `Published:` lines come when the
  metadata has them. Then the content comes. With no documents, the result is one line:
  `No documents found in owner/slug.` This is a success, not an error. The cap is 32768 bytes, and
  the route cuts the end. The same reply gives the same bytes.
- **url4 rules.** These rules are of url4 itself. They are not special to this route.
  1. Use only single quotes around an intent. With double quotes, the quote marks go into the
     query and into the instruction.
  2. A group with an instruction, `(x, y)!'instruction'`, calls the default model with the results
     of its sources. The sources need no names. In the Engine, the world configuration gives the
     default model.
  3. A source with weight `0.0` (`a:0.0:...`) makes the group a text template. Then no model is
     called. Use this form to pass a value to a later step.
  4. Only a chat request and a benchmark Candidate bind `$input`. On `GET /?q=` and in a plain
     `POST /runs` expression, write the query as literal text. If you do not, the route gets the
     literal text `$input`.
  5. The chat endpoint accepts an expression only in its recipe form. It refuses the other forms.
  6. A failed call fails the full expression. Add `;optional` to a source to stop this. Then the
     model gets only the results of the other sources.
  7. url4 does not try a call again by default. Add `;retry=N` to a source to get N more tries
     after a transient error.
- **Input envelope.** In a chat request, `$input` is the JSON candidate-input envelope of the
  conversation. In a benchmark Case with chat messages or pictures, `$input` is such an envelope
  too. An envelope is a JSON object whose `schema` starts with `screamingface.candidate-input.`.
  When the query of the route is an envelope, the route uses the text of the last user message as
  the query. The route removes the white space at the start and at the end of that text. A
  picture never goes to the Hub. An envelope with no user message, an envelope whose last user
  message has no text, and an envelope that the route cannot read get `syfthub_request_invalid`.
  Each other query goes as it is, also a text that starts with `{`.
- **Credential header.** Send your SyftHub token in a header, not in the expression:
  `URL4-Auth-Token: <hub host>:<base64url JSON payload>`. The payload has four keys:
  `target_identity` (the Hub host), `target_type` (`http_source`), `credential_type` (`Bearer`)
  and `credential_value` (the token). Send one header with one entry, at most 8192 bytes. The host
  must equal `target_identity`. Letter case is ignored. A bad header gets `400` with
  `code: malformed_header`, and nothing runs. The chat path gives the same code in its own error
  form. The header works on `GET /?q=`, on a mount call, on `POST /v1/chat/completions` and on
  `POST /runs`. `POST /runs` keeps the token in the Run row, for each Candidate of the Run, until
  the last Candidate ends. Then the Engine removes it from the row. A repeat with the same
  `client_key` does not change the token. The token is plain text in the Run
  row, in the queue message and in the run environment (owner decision). The Engine never logs
  the token, and never sends it to aigateway. The route sends the token only to the configured
  Hub host. A token for a different host gets `syfthub_credential_missing`. The `sf` Python
  client makes this header after `sf.connect("syfthub", api_key=...)`, for `client.chat`, `sf.chat`,
  `recipe.chat`, `Client.evaluate`, `AsyncClient.evaluate`, `sf.evaluate` and `DataSource.fetch`.
  `DataSource.fetch` is for tests only: it checks that a source answers.

  ```sh
  # Start the local Engine with URL4_CLOUD_SYFTHUB_SPACE_URL set (see Settings).
  # Run this as a script: an interactive shell can expand the '!' in double quotes.
  HUB_TOKEN='<your SyftHub personal access token>'
  HUB_HOST=syfthub.openmined.org
  PAYLOAD=$(printf '{"target_identity":"%s","target_type":"http_source","credential_type":"Bearer","credential_value":"%s"}' \
    "$HUB_HOST" "$HUB_TOKEN" | base64 | tr '+/' '-_' | tr -d '=\n')
  curl --get http://localhost:9108/v1 \
    --data-urlencode "q=/syfthub(nasa/news)!'what happened'" \
    -H "URL4-Auth-Token: $HUB_HOST:$PAYLOAD"
  ```

- **Capability.** The Engine capability id of this route is `syfthub-source-v1`. The `sf` client
  asks for it before it runs a recipe object with `sf.DataSource`. These calls ask for it:
  `sf.evaluate`, `Client.evaluate`, `AsyncClient.evaluate`, `recipe.chat`, `client.chat` and
  `sf.chat` with a recipe object, and `DataSource.fetch`. When `GET /v1/capabilities` does not list
  the id, the client refuses before it sends the recipe. A chat call with URL4 text that you write
  does not ask for the id. The Engine does not advertise the id by itself. The default advertises no
  id. The operator sets the App setting `URL4_CLOUD_ADVERTISED_CAPABILITIES` to a JSON array of ids,
  for example `URL4_CLOUD_ADVERTISED_CAPABILITIES='["syfthub-source-v1"]'`. With more ids, put all
  of them in one array, for example
  `URL4_CLOUD_ADVERTISED_CAPABILITIES='["router-v1","syfthub-source-v1"]'`. A duplicate id or an
  unknown id stops the startup. Advertise the id only on a deployment that also sets
  `URL4_CLOUD_SYFTHUB_SPACE_URL`. The Engine does not check this pair. The chart has no value for
  the id, so a deployment sets the environment variable. A local Engine from
  `screamingface[runtime]` gets the environment of `screamingface up`, and each run gets it too:

  ```sh
  URL4_CLOUD_ADVERTISED_CAPABILITIES='["syfthub-source-v1"]' \
    URL4_CLOUD_SYFTHUB_SPACE_URL='<https Space origin>' screamingface up
  ```

- **Benchmark Candidate.** A benchmark Candidate can read a source. The `sf` client writes each
  source of a recipe as one named call with weight `0.0`, in the canonical url4 spelling, for
  example `source_1:0.0:/syfthub?limit=5&q=(nasa/news)!'$input'`. This text is the same call as
  `/syfthub(nasa/news)!'$input';limit=5`. The cache rule of "Limits" applies: a model call whose
  input can come from the source does not use the model request cache. A model call whose input
  cannot come from the source keeps the cache policy of the run. The judge call that reads an answer
  made from source text does not use the cache either, also when the run asks for the cache. The
  route records no cost. Thus a run whose model calls all have a price keeps a priced total.
  - A source call that fails with a different code, for example `syfthub_source_unavailable`,
    makes an error row for its Case. The run goes on with the next Case.
  - `syfthub_credential_missing` or `syfthub_credential_refused` in a Case that fails stops the
    full run at the first Case that fails this way. The stop error keeps the code of the route.
    Its message says that each Case would fail the same way. WHY: the run has one token for all
    Cases. A Case that answers without the refused source does not stop the run. A Case that
    fails with a different code (a model timeout, for example) does not stop it also.
  - A detached `POST /runs` keeps the token in the Run row until the run ends. The token must
    stay valid until then.
- **Settings.** `URL4_CLOUD_SYFTHUB_URL` is the Hub origin. Its default is
  `https://syfthub.openmined.org`. `URL4_CLOUD_SYFTHUB_SPACE_URL` is the one permitted Space
  origin. It has no default. Without it, the route refuses each call. Each value must be an https
  origin. Plain http is accepted only for a loopback host or a local run. The chart values
  `config.syfthubUrl` and `config.syfthubSpaceUrl` go only into the runner pool env. The Engine
  never reads the SDK's own `SYFTHUB_URL` and `SYFTHUB_TOKEN`.
- **Failure codes.** The checks run in the order of this list. The first check that fails gives
  the result.

  - `syfthub_request_invalid` (permanent): a bad source id, an empty query, an unknown param, a
    `limit` out of range, or a query envelope with no user text or that cannot be read.
  - `syfthub_frozen_copy_unsupported` (permanent): a capture run or a replay run.
  - `syfthub_unconfigured` (permanent): `URL4_CLOUD_SYFTHUB_SPACE_URL` is not set.
  - `syfthub_credential_missing` (permanent): the request has no credential for the Hub host.
  - `syfthub_credential_refused` (permanent): the Hub refuses the token.
  - `syfthub_source_unavailable` (permanent): the source is not found, is on a different Space, is
    not accessible, or is not free. The error text gives the reason.
  - `syfthub_unavailable` (transient): a network failure, a rate limit, a server error, or the 45 s
    time limit.

- **Limits.**
  - No frozen copy. A capture run or a replay run refuses before any Hub call.
  - No shared cache for a call that can hold source text. The Engine turns the model request
    cache off for each model call whose input can come from `/syfthub`: a call that has the
    route in its context, a later call on the answer of such a call, and the reduce step of a
    fan-out that has such a branch. This is also the result when you ask for the cache. A call
    before the route (a step that rewrites the question), a call beside it, and a call in a
    different row of an iteration keep the cache policy of the run. WHY: all accounts share
    the model request cache, so a model answer made from a private source must not go there.
    The web search cache is not in the rule, because its key has your account.
  - Chat is stricter. In a chat request whose recipe names `/syfthub`, each model call skips
    the model request cache, also a call before the route or beside it. WHY: you send the
    history again on each turn, and an earlier answer in the history can repeat the documents.
    A data reference with a variable path (`/$x`) counts as the route, because the Engine
    cannot know which route it calls. The Engine reads only the recipe of the current request. If you send that history with a
    recipe that does not name `/syfthub`, or paste source text into a different run, that text
    is your own input and the calls use the cache.
  - No payment. The route refuses a source that is not free. It also refuses a Space that asks
    for a payment at the search: the client of the route sends no request to the pay route of
    the Hub.
  - One Space. The route queries only the configured Space.
  - The route does not read the benchmark web-search policy. Thus a benchmark Candidate can send
    Case text to the Space also when the benchmark forbids web search.
  - The returned text is not trusted input. A document can contain a prompt injection.
  - Hosted runners need egress to the Hub and to the Space. This change is not in place yet.

## Runs — `/runs`

A Run is the Engine's record of one evaluation: its Candidates, each one's state, cost and error
code, and the Run's state derived from them on every read (OME-1785). Since E5 P2 (OME-1837) the
Engine also starts and stops a Run's Candidates itself, so a Client can send a Run and leave.

```text
POST   /runs        {client_key, benchmark, case_count, candidates, client_version,
                     context, detach, deadline_s} → 201, or 200
GET    /runs        ?state=&since=&limit=50&cursor= → {runs, next_cursor}, newest first
GET    /runs/{id}   ?view=summary
GET    /runs/{id}/context
GET    /runs/{id}/candidates/{index}/result
GET    /runs/{id}/events                       (WebSocket)
DELETE /runs/{id}   → 202, or 204 when every Candidate is already terminal
```

- **Owner.** Hosted, the verified `X-User-Email` (401 without it); local mode, `local`. Another
  owner's id answers `404` with `code: run_not_found`, exactly as an unknown one. No answer
  carries the owner or the owner's email. The App keeps the email, to start the Candidates, only
  sealed (AES-256-GCM under `URL4_CLOUD_RUN_EMAIL_KEY`).
- **Starts.** Each Candidate is `{name, url4, answer_seed, capture, use_cache,
  replay_frozen_copy}`, checked as the start route checks its headers. The App's driver starts
  them, as many at once as the per-caller cap admits (`GET /v1/limits`, 24), under the owner's
  identity. A Candidate named without its start is `422 invalid_request`.
- **Detach and deadline.** `detach: true` keeps the Run going with nobody following, until its
  `deadline_s` (default 48 h, at most 7 days: `422 deadline_too_long`; without `detach`: `422
  deadline_needs_detach`). A detached Run's Candidates run until that deadline, not until the 16 h
  job deadline of every other run. A Candidate that loses its worker more than 16 h after its
  start was queued ends `failed` with the code `worker_lost`, and is not started again. An
  attached Run's `deadline_at` is `URL4_CLOUD_ORPHAN_GRACE_S` (120 s)
  after its creation, and a follower holds it that far ahead: it stops, `stopped_by:
  "orphaned"`, once nobody has followed it for that long.
- **Context.** `context` is a string the Engine keeps as sent, in the run-results store under
  the Run, with its `sha256` and size on the Run; at most `URL4_CLOUD_RUN_CONTEXT_MAX_BYTES`
  (4 MiB, `422 context_too_large`). A store that cannot take it answers `503
  result_store_unavailable`, and no Run is registered. A body over
  `URL4_CLOUD_RUN_REQUEST_MAX_BYTES` (8 MiB) answers `413 request_too_large`, and a stated
  `X-Profile` `400 x_profile_unsupported`, as on the start route.
- **Reads.** `GET /runs/{id}` adds `detached`, `deadline_at`, `stopped_by`, `context`, and each
  Candidate's `index`, `start` and `record` (the Candidate's usage, cache and capture facts, null
  until it ends). `?view=summary` and the list leave `start` and `record` out.
- **Objects.** `/context` serves the context byte for byte (`404 context_not_found`);
  `/candidates/{index}/result` serves the result its record names, with its media type (`404
  result_not_found` before it ends, without a result, or past retention).
- **Events.** One WebSocket for the whole Run: `candidate.state` (`pending`, `scheduled`, and
  `running` at a Candidate's first event), `candidate.event` (its CloudEvents, from the oldest the
  stream holds), `candidate.settled` (state, attempt, error code and record, once, after its
  terminal frame), `run.ended` (state and `stopped_by`, then a 1000 close), and `heartbeat`. A
  follower holds an attached Run on connect, every `URL4_CLOUD_RUN_FOLLOW_STAMP_S` (30 s) and on
  leave, on a timer of its own, so one that reads slowly still holds it; a registry failure does
  not close the socket. A foreign or unknown Run closes it with 1008.
- **Codes.** Every 404 and 422 on `/runs` carries a `code`: `runs_off`, `run_not_found`,
  `invalid_request`, and the ones above.
- **Raw starts.** `GET /?q=` never touches the Run registry. The `X-SF-Run` headers a Client
  from before P2 sends bind nothing: that start runs as any other.
- **Cancel** is sticky: it stops every live Candidate through the `DELETE /` path, records
  `stopped_by: "canceled"`, and the driver starts nothing more of the Run.
- **Sweeps.** At start and every `URL4_CLOUD_RUN_SWEEP_INTERVAL_S` (1 h), the App settles as
  `lost` a Candidate whose outcome can no longer arrive, and deletes Runs older than
  `URL4_CLOUD_RUN_RETENTION_S` (30 days), with their context and results.
- **Runs off.** A hosted App without `URL4_CLOUD_DATABASE_URL` answers `/runs` with `404
  runs_off`; raw starts run as ever. `DEPLOYMENT.md` has the runbook to turn Runs on.

## Provider connections — `/v1/connections`

The ScreamingFace Client connects provider credentials through the Engine:

```text
GET    /v1/connections
PUT    /v1/connections/{provider}
POST   /v1/connections/{provider}/oauth
DELETE /v1/connections/{provider}
```

The list is derived from AI Gateway's enabled provider plugins and advertises each provider's
supported authentication methods. `PUT` accepts `{"api_key": "..."}` for a provider that
supports API-key authentication; the Engine forwards the key and never persists or echoes it.
`POST .../oauth` starts OAuth only when the provider advertises that method and returns a
sanitized authorization URL and bounded lifetime. Provider-specific URLs, scopes, callback paths,
and token exchange remain owned by AI Gateway.

The label `screamingface` is the explicit inter-service designation for the row this Engine
manages. A row assigned that label through another Gateway surface is intentionally opted into
Engine management; creator identity is not inferred. Rows under every other label are never
adopted, replaced, reported, or deleted. API-key `PUT` creates the designated row when absent and
replaces its key only when it already uses API-key authentication. Changing authentication methods
requires an explicit disconnect, so setup never destroys a working connection as a side effect.

In a deployed App these routes return `503` when `URL4_CLOUD_AIGATEWAY_BASE_URL` is unset. Local
mode falls back to `URL4_CLOUD_LOCAL_AIGATEWAY_BASE_URL` (default `http://127.0.0.1:9105`) for
connection operations; an explicit `URL4_CLOUD_AIGATEWAY_BASE_URL` still outranks it and points
catalog and connections at one gateway. Neither changes the existing local model-catalog
configuration — the catalog stays off until the shared field is set.

Responses contain only the public provider name, supported methods, status, authentication method,
and optional account label. AI Gateway account identifiers, credential locators, OAuth state, and
upstream error bodies never cross this boundary. The Engine forwards only the verified
`X-User-Email` identity; it does not forward `Authorization`. OAuth state is returned only as part
of the provider-generated authorization URL, never as a separate response field. All successful
connection responses are private and non-cacheable and vary by the verified identity header.
