# PRD: similarity call (Engine route `/ensemble/similarity/v1`)

**Source:** ans:Q1, ans:Q7, ans:Q10, ans:Q11, ans:Q14, ans:Q21, ans:Q22, ans:Q24, ans:Q25, ans:Q26, ans:Q28 · **Priority:** P1
**Lifecycle:** planned · **Owner:** the owner of OME-2183

## 1. Summary and user story

As a Candidate that has a similarity vote, I want one call that turns the member answers into a matrix of
pairwise similarity numbers, so that the pure combine step can put the answers in vote groups.

The call is a url4 source. It runs in the runner child before the combine call of the same step. It is the
only place where this feature calls an embedding server. The Engine calls the server directly. There is no
component between them. `[stated ans:Q22]`

## 2. Background and constraints

- The vote cannot make a model call; an extra call is a separate url4 source, as the judge call and the
  consistency samples are. `[existing apps/screamingface-engine/src/screamingface_engine/world/combine.py:17]`
  `[existing packages/screamingface/src/screamingface/_evaluation/reducer_signals.py:246]`
- The embedding call does not go through aigateway. `[stated ans:Q2]`
- There is no embeddings component. The owner removed it: "that`s feels lots of complexity to handle/maintain.
  Why not remove the component entirely?" `[stated ans:Q22]`
- The Engine points directly at an OpenAI-compatible URL. `[stated ans:Q7]`
- A key comes from an environment variable: "it must be passed as a env var anyways, no matter if it`s in our
  prod mode (via helm charts, etc) or in a self-hosted mode (where the user sets a proper server that requires
  (or not) a key." `[stated ans:Q21]`
- Each call has a cost: "return to an actual price (if there`s one), and if it`s self hosted or there`s no
  price, then we return cost 0 (so sum/aggregation logic always compute something)". `[stated ans:Q24]`
- The cost of a call comes from the first source that is present: the cost in the server reply, then the
  price value of the deployment multiplied by the token count, then zero. `[stated ans:Q25]`
- The OpenAI embeddings reply has a token count and no cost. OpenRouter adds `usage.cost`, in USD. One live
  call on 2026-12-17 confirmed the field (§6). `[proposed — gap §external]`
- The price value is one value for the deployment, in USD for each million input tokens. It is for a server
  that has a price and gives no cost in the reply. `[implied]`
- The hosted Engine uses OpenRouter as the embedding server, with its own key in the runner Secret. Thus one
  server gives the Gemini, OpenAI and Voyage embedding models by name. `[stated ans:Q26]`
- A failed embedding call fails the step. The owner confirmed this after a request to count such a call as
  disagreement; that behavior is follow-up work (overview §9). `[stated ans:Q10]` `[stated ans:Q28]`
- One operation with a null cost makes the full cost of the Candidate null, and the report then shows no cost
  number. `[existing apps/screamingface-engine/src/screamingface_engine/operation_accounting.py:77]`
  `[existing packages/screamingface/src/screamingface/_ui/report_view.py:389]`
- "What happens when the embedding call fails, or an answer is too long for the embedding model?" —
  "Step fails". `[stated ans:Q10]`
- Version 1 supports capture and replay, through the existing frozen-copy tool lane, with no aigateway change.
  `[stated ans:Q11]`
- The embedded text is the result of the step's `over=` and `normalize=`; the default of `over=` is the whole
  reply. `[stated ans:Q14]`
- Component PRD that this flow uses: `prd/strict-group-operator.md` (the reader of the result).
- Exemplar for a world route that is not a chat call: the classification route. It is registered on the world
  node, and it turns a `RunnerRequestError` into a url4 `ResolutionError`.
  `[existing apps/screamingface-engine/src/screamingface_engine/world/classification.py:83]` `[existing apps/screamingface-engine/src/screamingface_engine/world/gateway_endpoints.py:195]`
  `[existing apps/screamingface-engine/src/screamingface_engine/world/gateway_endpoints.py:411]`
- Exemplar for capture and replay of a result that is not a chat reply: the frozen tool results of the web
  tools. `[existing apps/screamingface-engine/src/screamingface_engine/world/web_tools.py:118]` `[existing apps/screamingface-engine/src/screamingface_engine/world/web_tools.py:299]`
- Exemplar for a key in the runner: `TAVILY_API_KEY` reaches the runner pool as an environment variable, from
  a Secret that the pool reads with `envFrom`. `[existing apps/screamingface-engine/src/screamingface_engine/job_env.py:609]`
  `[existing apps/screamingface-engine/deploy/helm/templates/deployment-runner.yaml:342]`
- The runner child gets the environment of the worker, and benchmark plugins are loaded in that process.
  `[existing apps/screamingface-engine/src/screamingface_engine/worker/supervisor.py:262]` `[existing apps/screamingface-engine/src/screamingface_engine/benchmarks/discovery.py:66]`

### 2.1 Steps of one call `[proposed]`

1. Parse the intent as a SIMILARITY_SPEC (`erd.md` §2) and the context with the combine core's own context
   parser. Run the same extract and normalize operators that the combine call will run. The result is the
   list of voters and one normalized text for each.
2. Make the list of **distinct, non-empty** texts, in first-appearance order.
3. If the list has fewer than two texts, make no call (SC-S5, SC-S6).
4. Else, in replay mode, read the stored result (SC-S9). In each other mode, send one
   `POST /v1/embeddings` to the server (§2.2).
5. Check the reply. Compute the cosine similarity of each pair. Build the matrix for all voters.
6. In capture mode, store the result in the frozen copy (SC-S8).
7. Report the usage of the call, and return the SIMILARITY_RESULT text.

### 2.2 The call to the server `[stated ans:Q22]`

- The URL is `{EMBEDDINGS_BASE_URL}/v1/embeddings`. The server is a hosted platform or a self-hosted server
  that has the OpenAI embeddings wire. `[stated ans:Q7]`
- The body is `{"model": <the model id of the step>, "input": [<the distinct texts>], "encoding_format": "float"}`.
  The model id is the model name of the server. `[proposed]`
- When `EMBEDDINGS_API_KEY` is set, the request has the header `Authorization: Bearer <key>`. When it is not
  set, the request has no `Authorization` header. `[stated ans:Q21]`
- The request has no `X-User-Email` header and no `traceparent` header, because the server can be a third
  party. `[proposed]`
- To replace the mechanism, the operator changes the URL and the key. A server with a different wire needs a
  new adapter of the port `EmbeddingClient` and an Engine release. `[proposed]`

## 3. Scenarios and acceptance criteria

### 3.1 Happy path

- **SC-S1 three different answers.** `[stated ans:Q1]`
  Given three voters with three different texts, when the route runs, then it sends one request with three
  texts, and it returns a 3×3 matrix with `members`, `digests`, `model` and `dimensions`.
- **SC-S2 the usage and the cost reach the report.** `[stated ans:Q24]`
  Given the reply has `usage.prompt_tokens = 1500` and no cost, and the price is `0.02` USD for each million
  tokens, when the call ends, then the operation has one accounting record with the provider `"embeddings"`,
  the model id, 1500 input tokens and the cost `"0.00003"`. The cost of the Candidate is complete and includes
  this cost.
- **SC-S3 the step default embeds the whole reply.** `[stated ans:Q14]`
  Given a spec with the extract step `whole@1`, then the embedded text of each voter is its whole reply after
  the normalize step.

### 3.2 Error paths

- **SC-S4 the embedding call fails.** `[stated ans:Q10]`
  Given the server is down, slow, or replies 5xx or 429, when one more attempt also fails or the Run deadline
  is too near, then the route fails with the code `embedding_unavailable`. The failure is not permanent, so
  the url4 retry rule of the source applies. The combine call does not run. The route never falls back to an
  exact vote.
- **SC-S4b an answer is too long.** `[stated ans:Q10]`
  Given the server replies 413, then the route fails with the permanent code `embedding_input_too_long`. The
  route does not cut the answer. A server that replies 400 for a text that is too long gives
  `embedding_refused` (SC-S15): the route cannot tell that 400 reply from a different one.

### 3.3 Derived scenarios (risk order)

- **SC-S5 all answers are the same text.** `[proposed — gap §per-flow/empty variant]` M×H
  Given three voters with the same normalized text, then the route makes no call, returns a matrix of ones,
  `dimensions` null and a usage of zero tokens and cost `"0"`. Exact agreement stays free.
- **SC-S6 an empty answer.** `[proposed — gap §boundary inputs]` M×M
  Given a voter whose normalized text is empty, then the route does not send it. Its similarity is 1 to each
  other empty text and 0 to each text that is not empty.
- **SC-S7 the reply is not valid.** `[proposed — gap §external]` H×L
  Given a reply that is not JSON, or has a wrong number of vectors, vectors of different lengths, a vector of
  length zero or with norm zero, or a number that is not finite, then the route fails with the permanent code
  `embedding_bad_response`. The server is not trusted.
- **SC-S8 capture.** `[stated ans:Q11]` H×M
  Given a Run with capture on, when the live call succeeds, then the route stores the result text in the
  frozen copy through the tool lane, with a description that has the tool name `embedding_similarity`, the
  model id and the list of digests. It takes the occurrence from the capture tally with the lane `tool`.
  A failed store makes the capture partial, as it does for a web tool. The answer of the route is not changed.
  `[existing apps/screamingface-engine/src/screamingface_engine/capture_outcomes.py:312]` `[existing apps/screamingface-engine/src/screamingface_engine/world/web_tools.py:299]`
- **SC-S9 replay.** `[stated ans:Q11]` H×M
  Given a Run that replays a frozen copy, then the route makes no call to the server. It looks up the stored
  result with the same description and occurrence, checks it against INV-S1..S3, and returns it.
  A miss fails with `frozen_copy_miss`; a copy that is not available fails with `frozen_copy_unavailable`.
  Nothing is invented. `[existing apps/screamingface-engine/src/screamingface_engine/benchmarks/contract.py:98]`
  The replay reports the stored token count, the cost `"0"` and one cache hit, as a replayed chat call does: a
  replay spends nothing. `[stated ans:Q24]` `[existing apps/screamingface-engine/src/screamingface_engine/world/gateway_transport.py:129]`
- **SC-S10 capture when no call was necessary.** `[proposed]` M×M
  Given SC-S5 with capture on, then the route stores nothing and takes no occurrence. A replay of the same
  Case computes the same matrix of ones with no lookup.
- **SC-S11 the model id is not known.** `[implied]` M×M
  Given the server replies 404, then the route fails with the permanent code `embedding_model_unknown`. The
  SDK cannot find this before the Run, because version 1 has no model list.
- **SC-S12 too many texts.** `[proposed — gap §capacity]` M×L
  Given more than 16 distinct texts, then the route fails with the permanent code
  `embedding_too_many_inputs`, before a call.
- **SC-S13 the Engine has no embeddings URL.** `[proposed]` M×L
  Given `EMBEDDINGS_BASE_URL` is not set, then the route is not registered, and a Candidate that names it fails
  with the permanent code `similarity_unsupported`. The capability check of the SDK normally stops the run
  earlier (`prd/similarity-vote-step.md` ST-S6).
- **SC-S14 a server with no key.** `[stated ans:Q7]` M×M
  Given `EMBEDDINGS_API_KEY` is not set, then the request has no `Authorization` header, and the route accepts
  the reply as in SC-S1. `dimensions` is the vector length.
- **SC-S15 the server refuses the request.** `[stated ans:Q21]` H×L
  Given the server replies 401 or 403, or a 4xx reply other than 404, 413 and 429, then the route fails with
  the permanent code `embedding_refused`, and the log has one error line with the status and no key. A key that
  is not correct gives this code.
- **SC-S16 the Run is cancelled or its deadline ends during the call.** `[proposed — gap §per-flow/cancel]` M×M
  Then the HTTP call is cancelled and nothing is stored. The timeout of each attempt is never longer than the
  time that remains for the Run.
- **SC-S17 a retry of the source after a transient failure.** `[proposed — gap §per-flow/repeat]` M×M
  Then the route sends the request again. The call changes no state in the Engine, so a second call has no
  side effect other than its cost at the server. With capture on, the second attempt takes the next
  occurrence, as a web tool does.
- **SC-S18 a budget on the Candidate.** `[stated ans:Q24]` M×M
  Given the Candidate has a Budget, then the similarity call makes one charge with its cost and its tokens, in
  the same way as a signal model call. A cost of zero is a charge of zero; it is never `unpriced`.
  `[existing apps/screamingface-engine/src/screamingface_engine/budget.py:199]`
- **SC-S19 the result is the same for the same vectors.** `[proposed]` M×M
  Given the same vectors two times, then the two matrices are the same bytes.
- **SC-S20 no answer text and no vector in the logs or in the result.** `[proposed — gap §security sweep]` H×L
  Then the route log line has the model id, the number of voters, the number of distinct texts, the total
  number of characters and the duration. The result has digests, not texts.
- **SC-S21 a server with a key.** `[stated ans:Q21]` H×M
  Given `EMBEDDINGS_API_KEY` is set, then the request has the header `Authorization: Bearer <key>`, and it has
  no `X-User-Email` header and no `traceparent` header.
- **SC-S22 the key stays in the request header.** `[proposed — gap §security sweep]` H×M
  Then no log line, error text, SIMILARITY_RESULT, accounting record, frozen copy entry or Case result
  contains the key or a part of it. The key is a secret value in the client.
- **SC-S23 a key needs a safe URL.** `[proposed — gap §security sweep]` H×L
  Given a key and a URL that is not HTTPS and not loopback HTTP, then the route is not registered, the runner
  writes one error line, and a Candidate that names the route fails with `similarity_unsupported`. Loopback
  HTTP means a numeric loopback address, for example `http://127.0.0.1:8080`. The name `localhost` is not
  accepted with a key. `[existing apps/screamingface-engine/src/screamingface_engine/network_policy.py:9]`
- **SC-S24 no reply cost and no price.** `[stated ans:Q24]` M×H
  Given the reply has no cost and `EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS` is not set (for example a self-hosted
  server), then the cost of each call is `"0"`. The cost is never null, so each sum of costs gives a number.
- **SC-S25 a price, no reply cost and no token count.** `[proposed — gap §external]` H×L
  Given a price is set and the reply has no cost and no `usage.prompt_tokens`, then the route fails with the
  permanent code `embedding_bad_response`. The Engine cannot compute the cost, and it does not report a cost of
  zero for a call that has a price. With no price, such a reply is accepted: the token count is null and the
  cost is `"0"`.
- **SC-S26 a price value that is not valid.** `[proposed — gap §boundary inputs]` M×L
  Given the price is not a decimal number, is negative or is not finite, then the route refuses each call with
  `similarity_unsupported`, and the runner writes one error line that names the setting. The price `0` is valid.
- **SC-S27 the reply gives the cost.** `[stated ans:Q25]` M×H
  Given the reply has `usage.cost = 0.000225` (as OpenRouter gives), then the cost of the call is `"0.000225"`.
  The price value is not used, with or without a token count. Thus three models with three prices on one server
  each get their own cost.
- **SC-S28 a reply cost that is not valid.** `[proposed — gap §external]` M×L
  Given `usage.cost` is present and is not a JSON number, is a boolean, is negative or is not finite, then the
  route fails with the permanent code `embedding_bad_response`. The Engine does not replace a bad cost with a
  different number.
- **Concurrent variant.** Not applicable to one call: each call has its own data. Cases run one at a time in a
  Candidate. `[existing apps/screamingface-engine/src/screamingface_engine/benchmarks/protocol.py:322]`

## 4. Non-functional requirements

- **Calls:** not more than one embeddings request for each similarity call (plus one retry). `[proposed]`
- **Caps:** not more than 16 distinct texts in one call. The Engine has no cap for the length of one text; the
  server applies its own limit. `[proposed]`
- **Timeouts:** 30 s for one attempt, and never more than the time that remains for the Run; one retry on a
  transport failure or a 5xx reply, as the gateway transport does.
  `[existing apps/screamingface-engine/src/screamingface_engine/world/gateway_transport.py:140]` A 429 reply with `Retry-After` gets one retry after that
  delay if the deadline permits. `[proposed]`
- **Arithmetic:** the cosine uses `math.fsum` for the dot product and the norms, and the result is clamped to
  the range -1 to 1. The matrix is made symmetric by computing each pair one time. `[proposed]`
- **Configuration:**
  - `EMBEDDINGS_BASE_URL` and `EMBEDDINGS_API_KEY` are deploy-time names of the runner environment, beside
    `AIGATEWAY_BASE_URL`. `[existing apps/screamingface-engine/src/screamingface_engine/job_env.py:599]` `[existing apps/screamingface-engine/src/screamingface_engine/job_env.py:861]`
  - The runner chart writes the URL from a new value `config.embeddingsBaseUrl`.
    `[existing apps/screamingface-engine/deploy/helm/templates/configmap-runner-env.yaml:41]`
  - The key comes from a Secret that the runner pool reads with `envFrom`, as `TAVILY_API_KEY` does. The key is
    never in the ConfigMap. `[stated ans:Q21]`
    `[existing apps/screamingface-engine/deploy/helm/templates/secret-tavily.yaml:34]`
  - `EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS` is an optional deploy-time name of the runner environment: a
    decimal number, zero or more. The chart writes it in the ConfigMap from `config.embeddingsPriceUsdPerMillionTokens`.
    When the reply has no cost, the cost of one call is `prompt_tokens × price / 1 000 000`, computed with exact
    decimal arithmetic and written as a fixed-point text. With no value, that cost is `"0"`. `[stated ans:Q24]`
  - When the reply has a cost (`usage.cost`), that cost is used and the price value is not. The Engine writes it
    as the shortest fixed-point decimal text that reads back to the same float. `[stated ans:Q25]`
  - The hosted Engine: `EMBEDDINGS_BASE_URL` is `https://openrouter.ai/api`, the key is an OpenRouter key of
    the platform in the runner Secret, and no price value is necessary. The platform key pays for the
    embedding calls. `[stated ans:Q26]`
  - The deployment has one price value. It applies to each model name of the server. `[proposed]`
  - The Engine App has no embeddings setting and holds no key. `[proposed]`
- **Trust:** the route sends only the key, if there is one. It sends no identity of the caller. The URL is
  HTTPS, or loopback HTTP, when a key is set (SC-S23). `[proposed]`
- **Key exposure:** the runner child gets the environment of the worker, and benchmark plugin code runs in
  that process. Thus that code can read `EMBEDDINGS_API_KEY`, as it can read `TAVILY_API_KEY` today. The owner
  accepts this. `[stated ans:Q21]` `[existing apps/screamingface-engine/src/screamingface_engine/worker/supervisor.py:262]`
- **Layering:** the client of the server is a world adapter behind a small port (`EmbeddingClient`). The
  combine core does not import it. `[existing apps/screamingface-engine/src/screamingface_engine/world/combine.py:9]`
- **Network:** the runner must reach the server. I did not check the network policy of the runner pods. The
  plan must check it before the first dev run. `[proposed]`
- **Observability:** one log line for each call (SC-S20); the failure codes of §3 are declared failure codes
  and reach the Case result. `[existing apps/screamingface-engine/src/screamingface_engine/benchmarks/contract.py:67]`

## 5. Out of scope

- An embeddings component between the Engine and the server. `[stated ans:Q22]`
- A price table with one price for each model. The deployment has one price value. `[stated ans:Q24]`
- A failed embedding call that counts as disagreement. This is follow-up work (overview §9).
  `[stated ans:Q28]`
- A model list, and a check of the model id before the Run. `[stated ans:Q22]`
- A registry of embedding adapters in the Engine (entry points). A new wire is a new built-in adapter.
  `[proposed]`
- A cache of vectors or of matrices in the Engine or in aigateway. `[stated ans:Q6]`
- A new entry kind in the frozen copy. The feature uses the kind `tool`.
  `[existing apps/aigateway/src/aigateway/core/frozen_copy/store.py:51]`
- A similarity from a judge model. `[stated ans:Q8]`

## 6. Open questions

1. **A live check of the server.** Closed on 2026-12-17. The owner gave a key, and one live call to the
   OpenRouter embeddings endpoint confirmed the reply shape, `usage.prompt_tokens` and `usage.cost`. The facts
   are in the plan (`docs/plan/2026-12-15-similarity-vote.md` §12). Two of them are rules for the route:
   - The reply can name the model without the vendor prefix (`gemini-embedding-001` for the request
     `google/gemini-embedding-001`). The route does not compare the two names. The model of the result is the
     model id of the step.
   - `usage.cost` can be a JSON number in exponent form (`7.5e-7`). The route reads it as an exact decimal and
     writes it as plain decimal text (`"0.00000075"`).

## 7. TDD plan

The discipline for each test: write the test first and see it fail for the correct reason (RED). Make the
smallest change that passes (GREEN). Refactor only when the tests are green. One behavior for each test. The
order is outside-in for the route (a stub of the server first), then capture and replay. The reason: the
failure rules and the replay rule carry the largest risk.

| # | Test (RED) | Level | Source | Risk | GREEN note |
|---|-----------|-------|--------|------|-----------|
| SC-1 | a 5xx, a 429, a timeout or a connect error gives `embedding_unavailable` (not permanent) after one retry; no fallback matrix (SC-S4) | unit | [stated ans:Q10] | H×H | the error map of the client; one retry |
| SC-2 | a 413 reply gives the permanent code `embedding_input_too_long`; the request text is not cut (SC-S4b) | unit | [stated ans:Q10] | H×M | the error map |
| SC-3 | a replay makes no HTTP call to the server, returns the stored result, and reports the cost `"0"` with one cache hit (SC-S9) | unit | [stated ans:Q11] | H×M | `FrozenToolResults.lookup` with the similarity description |
| SC-4 | a replay miss gives `frozen_copy_miss`; nothing is computed (SC-S9) | unit | [existing apps/screamingface-engine/src/screamingface_engine/benchmarks/contract.py:98] | H×M | pass the lookup error through |
| SC-5 | capture stores one tool entry with the description and takes one occurrence on the lane `tool` (SC-S8) | unit | [stated ans:Q11] | H×M | `tally.next_occurrence` + `store` |
| SC-6 | a failed store records a failed capture outcome and still returns the matrix (SC-S8) | unit | [existing apps/screamingface-engine/src/screamingface_engine/world/web_tools.py:299] | H×L | a `CaptureOutcome` on the tally |
| SC-7 | a body that is not JSON, a wrong vector count, different lengths, a zero vector or a non-finite number gives `embedding_bad_response` (SC-S7) | unit | [proposed] | H×L | one check before the cosine |
| SC-28 | with a key: the request has `Authorization: Bearer`, no `X-User-Email` and no `traceparent` (SC-S21) | unit | [stated ans:Q21] | H×M | the client reads the key one time as a secret value |
| SC-29 | the key is in no log line, error text, result, accounting record or stored tool entry (SC-S22) | unit | [proposed] | H×M | a secret value in the client; the log builder with an allow-list |
| SC-30 | a key and an HTTP URL that is not loopback: the route is not registered (SC-S23) | unit | [proposed] | H×L | one check at registration |
| SC-8 | three different texts: one request with three texts, a symmetric 3×3 matrix with a diagonal of 1 (SC-S1) | unit | [stated ans:Q1] | M×H | the steps of §2.1 |
| SC-9 | the voters and the digests of the route are equal to the voters and the values of the combine call for the same context (contract with the operator) | integration | [proposed] | H×M | the route uses the combine core's parser and steps |
| SC-10 | same texts: no request, a matrix of ones, zero tokens and cost `"0"` (SC-S5) | unit | [proposed] | M×H | step 3 of §2.1 |
| SC-11 | duplicates are sent one time and share one row (SC-S1, SC-S5) | unit | [proposed] | M×M | step 2 of §2.1 |
| SC-12 | an empty text is not sent; it is 1 to empty and 0 to the others (SC-S6) | unit | [proposed] | M×M | step 2 of §2.1 |
| SC-13 | with no reply cost, the price 0.02 and 1500 tokens, the usage sink and the operation record get the provider `"embeddings"`, the model, the tokens and the cost `"0.00003"` (SC-S2) | unit | [stated ans:Q24] | M×H | exact decimal arithmetic; `record_operation_call` with `OperationAccounting` |
| SC-31 | with no reply cost and no price, the cost of a call is `"0"` and never null; the cost of the Candidate is a number (SC-S24) | unit | [stated ans:Q24] | M×H | the default price is zero |
| SC-32 | a price, and a reply with no cost and no token count, give `embedding_bad_response`; with no price the same reply is accepted (SC-S25) | unit | [proposed] | H×L | one check after the reply check |
| SC-33 | a price that is not a decimal number, is negative or is not finite: each call fails with `similarity_unsupported` and one error line names the setting; `0` is valid (SC-S26) | unit | [proposed] | M×L | the same check as for the key and the URL |
| SC-34 | a reply with `usage.cost = 0.000225` gives the cost `"0.000225"`; the price value is not used (SC-S27) | unit | [stated ans:Q25] | M×H | read the reply cost before the price |
| SC-35 | a reply cost that is not a number, is a boolean, is negative or is not finite gives `embedding_bad_response` (SC-S28) | unit | [proposed] | M×L | one check in the reply check |
| SC-14 | with no key the request has no `Authorization` header; `dimensions` is the vector length (SC-S14) | unit | [stated ans:Q7] | M×M | the header is added only when the key is set |
| SC-15 | 404 gives `embedding_model_unknown`; 401, 403 or 400 gives `embedding_refused` and one error line with no key; 17 texts give `embedding_too_many_inputs` with no request (SC-S11, S12, S15) | unit | [implied] | M×M | the error map reads the status; the cap check |
| SC-16 | the attempt timeout is not longer than the time that remains for the Run; a cancel stops the call and stores nothing (SC-S16) | unit | [proposed] | M×M | read the scope deadline |
| SC-17 | with capture on and no call necessary, nothing is stored and no occurrence is taken (SC-S10) | unit | [proposed] | M×M | step 3 before step 6 |
| SC-18 | a Budget gets one charge with the cost and the tokens of the call; a cost of zero is not `unpriced` (SC-S18) | unit | [existing apps/screamingface-engine/src/screamingface_engine/budget.py:199] | M×M | pass a `SignalAccounting` with the numbers |
| SC-19 | the same vectors give the same matrix bytes (SC-S19) | unit | [proposed] | M×M | `math.fsum`; one computation for each pair |
| SC-20 | the log line and the result have no answer text and no vector (SC-S20) | unit | [proposed] | H×L | a log builder with an allow-list |
| SC-26 | with the extract step `whole@1`, the text that goes to the server is the whole reply after the normalize step (SC-S3) | unit | [stated ans:Q14] | M×M | no extra code: the route runs the spec steps |
| SC-27 | a second attempt of the source after a transient failure sends the request again and, with capture on, takes the next occurrence (SC-S17) | unit | [proposed] | M×M | no state between attempts; the tally counts each attempt |
| SC-21 | with no `EMBEDDINGS_BASE_URL` the route is not registered and the call fails with `similarity_unsupported` (SC-S13) | unit | [proposed] | M×L | register only when the URL is set |
| SC-22 | `EMBEDDINGS_BASE_URL`, `EMBEDDINGS_API_KEY` and `EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS` are in `DEPLOY_TIME`; the chart writes the URL and the price in the ConfigMap and takes the key only from a Secret | unit + chart test | [existing apps/screamingface-engine/src/screamingface_engine/job_env.py:861] | M×M | `job_env.py`, the ConfigMap template, the runner Deployment template |
| SC-23 | each new failure code is in the declared set of the Engine and in the SDK copy | unit | [existing apps/screamingface-engine/src/screamingface_engine/benchmarks/contract.py:67] | M×M | add the codes to both sets |
| SC-24 | Engine + a stub server with the OpenAI wire: one Case with a similarity vote gives the same matrix two times | integration | [stated ans:Q22] | M×M | an ASGI transport between the route and the stub in the test |
| SC-25 | capture then replay of one Case gives the same Case result, and the replay makes no call (kind walkthrough) | E2E | [stated ans:Q11] | H×M | the two paths above together |
