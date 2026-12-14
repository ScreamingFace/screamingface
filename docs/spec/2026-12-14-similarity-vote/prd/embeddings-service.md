# PRD: embeddings service (`apps/embeddings`)

**Source:** ans:Q2, ans:Q3, ans:Q4, ans:Q5, ans:Q6, ans:Q16, ans:Q17, ans:Q18 · **Priority:** P1
**Lifecycle:** planned · **Owner:** the owner of OME-2183 (`[stated ans:Q18]`)

## 1. Summary

This is a component PRD. No user flow drives the component directly. It serves one flow: the similarity call
of the Engine (`prd/similarity-call.md`).

The component is a small HTTP service. It stands between the Engine runner and the embedding mechanism. Its
wire is the OpenAI embeddings wire, so the Engine sees the same shape for each mechanism. The mechanism is a
backend plugin that the operator selects in configuration.

## 2. Background and constraints

- "instead of building the embedding piece in the aigateway, i`d like to build it as a new component to act as
  a transparent interface between the runner and the actual embedding mechanism." `[stated ans:Q2]`
- "we need to design and make it so it becomes easy to replace whatever embedding choice we decide (either
  passing it forward to embedding platforms like openai embedding services or proxying it for a self hosted
  embedding server/plugin." `[stated ans:Q2]`
- The name is `apps/embeddings`. `[stated ans:Q3]`
- The component holds the platform key and returns a cost from a model price table. `[stated ans:Q4]`
- The first backend is an OpenAI pass-through, on dev. `[stated ans:Q5]`
- "no cache will be needed". `[stated ans:Q6]`
- The protection of the platform key is input caps only. There is no per-user rate limit and no daily ceiling.
  `[stated ans:Q16]`
- The release lane is a dev image only. `[stated ans:Q17]`
- The CODEOWNERS entry names the owner of OME-2183 only. `[stated ans:Q18]`
- Repository rules for a new component: its own toolchain and lockfile, a path-filtered CI workflow, a release
  lane or the statement "not released", a CODEOWNERS entry, a dependabot entry.
  `[existing .claude/skills/working-in-this-repo/SKILL.md:56]`
- Architecture rule: the core defines ports, adapters implement them, the core never imports an adapter, and a
  registry does the wiring. `[existing CLAUDE.md:93]`
- Template: `apps/analytics` (FastAPI, `settings.py` with `extra="forbid"`, `ports.py`, `adapters/`, an app
  factory, `/healthz`, `/readyz`, a Dockerfile, a Helm chart).
  `[existing apps/analytics/src/analytics_service/api.py:80]`
  `[existing apps/analytics/src/analytics_service/settings.py:11]`
  `[existing apps/analytics/src/analytics_service/ports.py:16]`

### 2.1 Structure `[proposed]`

```
apps/embeddings/
  pyproject.toml  uv.lock  Dockerfile  README.md  CLAUDE.md
  charts/embeddings/            Chart.yaml  values.yaml  templates/
  scripts/check_chart.py
  src/embeddings_service/
    settings.py                 Settings (env prefix SF_EMBEDDINGS_, extra="forbid")
    contract.py                 wire models: request, reply, error body, model row
    ports.py                    EmbeddingBackend (Protocol), BackendError family
    models.py                   the model table: load, check, look up
    registry.py                 backend discovery by entry point
    service.py                  the use case: caps, look up, call the port, check, price
    identity.py                 peer network check and the identity header
    api.py                      create_app(settings, table, registry)
    main.py                     build_app, main
    adapters/openai_compatible.py
    adapters/fake.py
  tests/
```

- The port: `[proposed]`

```python
class EmbeddingBackend(Protocol):
    async def embed(self, entry: ModelEntry, texts: Sequence[str]) -> BackendReply:
        """Return one vector for each text, in the same order, and the token count if the server gives one."""
```

- The registry reads the entry-point group `embeddings_service.backends`. Each entry point gives a factory
  `(settings) -> EmbeddingBackend`. The exemplar is the benchmark discovery of the Engine.
  `[existing apps/screamingface-engine/src/screamingface_engine/benchmarks/discovery.py:32]` `[proposed]`
- The two built-in backends (`openai_compatible`, `fake`) are registered through the same entry-point group in
  the component's own `pyproject.toml`. The core imports neither. `[proposed]`

## 3. Scenarios and acceptance criteria

### 3.1 Happy path

- **ES-S1 embed some texts.** `[stated ans:Q2]`
  Given the model table has the entry `openai/text-embedding-3-small` on the backend `openai_compatible`,
  when a permitted peer sends `POST /v1/embeddings` with that model and three texts,
  then the reply has status 200, three vectors in the request order, the `usage` object, and the `_sf` object
  with `backend`, `revision`, `dimensions` and `cost_usd`.
- **ES-S2 the cost comes from the price table.** `[stated ans:Q4]`
  Given the entry has the price `0.02` USD for each million tokens and the server reports 1,500 prompt tokens,
  when the component builds the reply, then `_sf.cost_usd` is `"0.00003"`.
- **ES-S3 replace the backend, keep the wire.** `[stated ans:Q2]`
  Given two deployments with the same model id, one on a hosted server and one on a self-hosted server with
  the same weights, when the same request goes to each, then the two replies have the same shape, the same
  `model`, `revision` and `dimensions`. Only `_sf.backend` and the cost can be different.
- **ES-S4 list the models.** `[implied]`
  When a permitted peer sends `GET /v1/models`, then the reply lists each entry with its id, backend,
  revision, dimensions, input cap and price. It shows no key and no base URL.

### 3.2 Error paths

- **ES-S5 a text is too long.** `[stated ans:Q16]`
  Given a text longer than the entry's `max_input_chars`, when the request arrives, then the reply is 400 with
  the code `input_too_long`, and the component sends nothing to the backend. The component does not cut the text.
- **ES-S6 too many texts.** `[stated ans:Q16]`
  Given more texts than `SF_EMBEDDINGS_MAX_INPUTS_PER_REQUEST`, then the reply is 400 with the code
  `too_many_inputs`, and nothing goes to the backend.
- **ES-S7 the request body is too large.** `[stated ans:Q16]`
  Given a body larger than `SF_EMBEDDINGS_MAX_REQUEST_BYTES`, then the reply is 413 with the code
  `request_too_large`. The component stops reading the body at the cap.

### 3.3 Derived scenarios (risk order)

- **ES-S8 the key never leaves the component.** `[implied]` H×M
  Given any request, reply, log line, error body or `/v1/models` row, then none of them contains a backend key
  or a part of it. The key fields are `SecretStr`.
- **ES-S9 a peer outside the permitted networks.** `[proposed — gap §security sweep]` H×M
  Given `auth_mode = "mesh"` and a TCP peer that is not in `SF_EMBEDDINGS_ALLOWED_NETWORKS`, then each `/v1/*`
  route replies 403 with the code `peer_not_allowed`. The component examines the peer before it reads a header. It does not read `X-Forwarded-For`. `/healthz` and `/readyz` are not behind this check, because the kubelet calls the Pod address. The
  exemplar is the mesh identity of report-intake.
  `[existing apps/report-intake/src/report_intake/identity/mesh_identity.py:49]`
- **ES-S10 no identity.** `[proposed — gap §security sweep]` M×M
  Given `auth_mode = "mesh"`, a permitted peer and no `X-User-Email` header, then the reply is 401 with the code
  `identity_required`. The component uses the identity only for its access log, as a SHA-256 text. It applies
  no limit for each user. `[stated ans:Q16]`
- **ES-S11 auth off is for loopback only.** `[proposed]` H×L
  Given `auth_mode = "disabled"`, when the bind host or the peer is not a loopback address, then the component
  does not start, or refuses the request with 403.
- **ES-S12 the model is not in the table.** `[implied]` M×M
  Then the reply is 404 with the code `model_not_found`.
- **ES-S13 a parameter that is not supported.** `[proposed]` M×M
  Given a request with `dimensions`, `user`, or `encoding_format` other than `"float"`, or an unknown key,
  then the reply is 400 with the code `unsupported_parameter`. A parameter that changes the vector space
  cannot pass silently.
- **ES-S14 an empty text or an empty list.** `[proposed — gap §boundary inputs]` M×M
  Then the reply is 400 with the code `empty_input`. The caller removes empty texts before the call
  (`prd/similarity-call.md` SC-S6).
- **ES-S15 the backend is down or slow.** `[proposed — gap §per-connection/sync]` M×H
  Given a connect error, a timeout, or a 5xx reply from the server, when one more attempt also fails, then the
  reply is 503 with the code `backend_unavailable` and `Retry-After: 1`.
- **ES-S16 the backend limits the rate.** `[proposed — gap §external]` M×M
  Given a 429 reply from the server, then the reply is 429 with the code `backend_rate_limited` and the
  server's `Retry-After` value (or 1). The component does not try again by itself.
- **ES-S17 the backend refuses the key.** `[proposed — gap §external]` H×L
  Given a 401 or 403 reply from the server, then the reply is 502 with the code `backend_auth_failed`. The log
  has one line at the error level with the model id and the backend name, and no key.
- **ES-S18 the backend returns bad data.** `[proposed — gap §external]` H×L
  Given a reply that is not JSON, or has a different number of vectors, a vector of a length that is not
  `dimensions`, or a number that is not finite, then the reply is 502 with the code `backend_bad_response`.
  A bad vector never reaches the Engine.
- **ES-S19 the server gives no token count.** `[proposed]` M×M
  Given a self-hosted server with no `usage` object, then `usage.prompt_tokens` is null. `_sf.cost_usd` is `"0"`
  when the price is `"0"`, and null for each other price.
- **ES-S20 the same request two times.** `[stated ans:Q6]` L×H
  Then the component sends two calls to the backend. It keeps nothing from the first call.
- **ES-S21 the caller closes the connection.** `[proposed — gap §per-flow/cancel]` L×M
  Then the component cancels the call to the backend and writes no reply.
- **ES-S22 a bad model table at start.** `[proposed]` H×L
  Given an entry with an unknown backend name, a `key_name` that is not in the secret, a URL that is not HTTPS
  (and not loopback), a duplicate id, or a price that is not a fixed-point decimal, then the process stops at
  start with one message that names the entry and the field. It prints no key.
- **ES-S23 no model is configured.** `[existing .github/workflows/analytics-tests.yml]` M×M
  Given an empty model table, then `/healthz` is 200, `/readyz` is 503, and `POST /v1/embeddings` is 503 with
  the code `not_ready`. The image smoke test of the CI uses this state, as the analytics image test does.
- **ES-S24 an environment name that is not a setting.** `[existing apps/analytics/src/analytics_service/settings.py:11]` M×L
  Given an `SF_EMBEDDINGS_*` variable that matches no field, then the process does not start.
- **Concurrent requests.** Not applicable as a scenario of state: the component has no shared state between
  requests. `[stated ans:Q6]` The limit is the connection pool to the backend (§4).

## 4. Non-functional requirements

- **Latency added by the component:** not more than 20 ms at p95 for a request of 16 texts, measured with the
  `fake` backend. `[proposed]`
- **Timeouts:** 30 s for one call to the backend; one more attempt on a connect error or a 5xx reply; no more
  attempts. `[proposed]`
- **Capacity:** each similarity call sends not more than 16 texts (`prd/similarity-call.md` §4). The defaults
  are `max_inputs_per_request = 64`, `max_chars_per_input = 32000` (an entry can lower it),
  `max_request_bytes = 4 MiB`, and 16 connections to one backend origin. `[proposed]`
- **State:** none. A replica can stop at any time. `[stated ans:Q6]`
- **Logs:** one line for each request with a request id, the SHA-256 of the identity, the model id, the
  backend name, the number of texts, the total number of characters, the status and the duration. The log
  never contains a text, a vector or a key. `[proposed]`
- **Trace:** the component reads `traceparent` and sends it to the backend call log line. `[proposed]`
- **Security:**
  - The base URL of a backend comes only from the model table. No request field can change it. `[proposed]`
  - The outbound client uses `trust_env=False`, as the analytics client does.
    `[existing apps/analytics/src/analytics_service/main.py]` `[proposed]`
  - The OpenAPI and docs routes are off. `[existing apps/analytics/src/analytics_service/api.py:80]`
- **Container:** a non-root user, a read-only root file system, port 9111. The chart sets
  `enableServiceLinks: false`, as the analytics chart does.
  `[existing apps/analytics/charts/analytics/templates/deployment.yaml:18]`
- **Settings prefix:** `SF_EMBEDDINGS_`, not `EMBEDDINGS_`. The Engine reads a variable with the name
  `EMBEDDINGS_BASE_URL`; a different prefix prevents a start failure of this component when the two processes
  share one shell on a developer machine. `[proposed]`

### 4.1 Repository wiring `[existing .claude/skills/working-in-this-repo/SKILL.md:56]`

1. `apps/embeddings/` with its own `pyproject.toml` (hatchling, ruff, pyright, pytest) and `uv.lock`.
2. A stack entry `embeddings` in `.claude/sdlc.local.md` with the same gates as `analytics`: `uv lock --check`,
   `ruff check`, `ruff format --check`, `pyright`, `pytest` with a branch-coverage floor of 95, `uv build`.
   `[existing .claude/sdlc.local.md:26]`
3. `.github/workflows/embeddings-tests.yml`: the gates on Python 3.12 and 3.13, an image job that starts the
   container read-only and checks `/healthz` = 200, `/readyz` = 503 and `POST /v1/embeddings` = 503, and a
   chart job (`helm lint` and `scripts/check_chart.py`). `[existing .github/workflows/analytics-tests.yml]`
4. `.github/workflows/dev-build-embeddings.yml`: an image `main-<sha>` on each merge to `main` that changes
   `apps/embeddings/**`. No release-please entry and no tagged release. `[stated ans:Q17]`
5. `.github/CODEOWNERS`: `/apps/embeddings/` with the login of the owner of OME-2183 only. `[stated ans:Q18]`
6. `.github/dependabot.yml`: a `uv` entry for `/apps/embeddings`. `[existing .github/dependabot.yml]`
7. `.github/workflows/charts.yml`: the path `apps/embeddings/charts/**`. `[existing .github/workflows/charts.yml]`
8. The routing table of the `working-in-this-repo` skill and the monorepo list in `CLAUDE.md` get one row each.
   `[implied]`
9. A Linear landing label for the component is an owner action in the Linear UI, with its registration in
   `.claude/task-board.local.md` in the same change. `[existing .claude/task-board.local.md:165]`

## 5. Out of scope

- A cache of vectors. `[stated ans:Q6]`
- A rate limit or a quota for each user, and a daily ceiling. `[stated ans:Q16]`
- A tagged release lane and a prod deployment. `[stated ans:Q17]`
- A backend that loads a model in the component process. The port permits it; version 1 does not build it.
  `[stated ans:Q5]`
- A key that belongs to the user (a Connection). The key is a platform key. `[stated ans:Q4]`
- Other OpenAI routes (chat, files). `[implied]`
- A change in `apps/aigateway`. `[stated ans:Q2]`

## 6. Open questions

1. **The prod backend.** The owner decides it after the calibration by Steven Kolawole (`[stated ans:Q5]`).
   My default: a self-hosted server with an open model, because it sends no answer text to a third party and
   its weights are fixed.
2. **The prices in the model table for dev.** They come from the provider's public price list at deployment
   time. I did not read the list for this spec.

## 7. TDD plan

The discipline for each test: write the test first and see it fail for the correct reason (RED). Make the
smallest change that passes (GREEN). Refactor only when the tests are green. One behavior for each test. The order is core-out: the wire and the caps first, then the port and the fake backend, then the HTTP
adapter, then the repository wiring. The reason: the trust and caps rules protect the platform key, so they
get the first tests.

| # | Test (RED) | Level | Source | Risk | GREEN note |
|---|-----------|-------|--------|------|-----------|
| ES-1 | a peer outside the allowed networks gets 403 and the backend is not called (ES-S9) | unit | [proposed] | H×M | `identity.py` peer check before the route body |
| ES-2 | no reply, log line or models row contains a configured key (ES-S8) | unit | [implied] | H×M | `SecretStr`; one log builder with an allow-list of fields |
| ES-3 | a text over `max_input_chars` gives 400 `input_too_long`, no backend call, no cut (ES-S5) | unit | [stated ans:Q16] | H×M | check the caps in `service.py` before the port call |
| ES-4 | more texts than the cap gives 400 `too_many_inputs` (ES-S6) | unit | [stated ans:Q16] | H×M | the same check |
| ES-5 | a body over the byte cap gives 413 and the read stops at the cap (ES-S7) | unit | [stated ans:Q16] | M×M | a bounded body reader |
| ES-6 | three texts give three vectors in order with `_sf` (ES-S1), with the `fake` backend | unit | [stated ans:Q2] | M×H | `service.embed` + reply builder |
| ES-7 | cost = tokens × price, as a fixed-point text; price `"0"` gives `"0"`; no token count gives null (ES-S2, ES-S19) | unit | [stated ans:Q4] | H×M | `Decimal` arithmetic, no float |
| ES-8 | a wrong vector count, a wrong length, or a non-finite number gives 502 `backend_bad_response` (ES-S18) | unit | [proposed] | H×L | one check function after the port call |
| ES-9 | `dimensions`, `user`, a base64 format or an unknown key gives 400 `unsupported_parameter` (ES-S13) | unit | [proposed] | M×M | a strict request model |
| ES-10 | an empty text or list gives 400 `empty_input` (ES-S14) | unit | [proposed] | M×M | the request model |
| ES-11 | an unknown model gives 404 `model_not_found` (ES-S12) | unit | [implied] | M×M | table look up |
| ES-12 | a bad model table stops the start with the entry and the field in the message, and no key (ES-S22) | unit | [proposed] | H×L | `models.py` check at load |
| ES-13 | an unknown `SF_EMBEDDINGS_*` name stops the start (ES-S24) | unit | [existing apps/analytics/src/analytics_service/settings.py:11] | M×L | `extra="forbid"` |
| ES-14 | a backend that is not registered cannot be named; a registered entry point is found by name; the core imports no adapter | unit | [existing CLAUDE.md:93] | M×M | `registry.py`; an import-graph test |
| ES-15 | `openai_compatible` sends `{model: upstream_model, input, encoding_format: "float"}` with the bearer key to `base_url + /v1/embeddings` (mock transport) | integration | [stated ans:Q5] | M×H | the adapter |
| ES-16 | `openai_compatible` with no key sends no `Authorization` header (self-hosted) | integration | [stated ans:Q2] | M×M | the adapter |
| ES-17 | a connect error or a 5xx gets one more attempt, then 503 `backend_unavailable` with `Retry-After` (ES-S15) | integration | [proposed] | M×H | a bounded retry in the adapter |
| ES-18 | a 429 passes as 429 `backend_rate_limited` with the server's `Retry-After`, with no retry (ES-S16) | integration | [proposed] | M×M | the error map |
| ES-19 | a 401 from the server gives 502 `backend_auth_failed` and one error log line with no key (ES-S17) | integration | [proposed] | H×L | the error map |
| ES-20 | two deployments (fake A, fake B) with one model id give replies that differ only in `_sf.backend` (ES-S3) | integration | [stated ans:Q2] | M×M | no backend-specific field in the reply builder |
| ES-21 | `GET /v1/models` lists the entries and shows no key and no base URL (ES-S4) | unit | [implied] | M×M | the models row model |
| ES-22 | the same request two times makes two backend calls (ES-S20) | unit | [stated ans:Q6] | L×H | no cache; the test pins the decision |
| ES-23 | a cancelled request cancels the backend call (ES-S21) | unit | [proposed] | L×M | propagate cancellation |
| ES-24 | an empty table gives `/healthz` 200, `/readyz` 503, embeddings 503 `not_ready` (ES-S23) | unit + image job | [existing .github/workflows/analytics-tests.yml] | M×M | `api.py` readiness |
| ES-25 | `auth_mode="disabled"` with a bind host that is not loopback stops the start (ES-S11) | unit | [proposed] | H×L | a settings validator |
| ES-27 | with `auth_mode="mesh"`, a permitted peer with no `X-User-Email` gets 401 `identity_required`; the access log has only the SHA-256 of an identity (ES-S10) | unit | [proposed] | M×M | `identity.py`, the one module that names the header |
| ES-26 | the chart renders each `SF_EMBEDDINGS_*` setting and takes the keys from one secret | chart script | [existing apps/analytics/scripts/check_chart.py] | M×L | `scripts/check_chart.py` |
