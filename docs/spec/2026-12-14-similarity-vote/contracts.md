# Contracts: similarity vote and the embeddings component

One section for each connection. Each shape is `[proposed]` unless a tag says a different thing. The
entities are in `erd.md`. The test numbers refer to the TDD tables of the PRDs.

## C1 — SDK → Engine, data, one url4 source in the compiled Candidate

- **Shape:** one more source in the Candidate url4, written before the combine source of the same step.
  The compiler writes it in the same way as a signal model source.
  `[existing packages/screamingface/src/screamingface/_evaluation/reducer_signals.py:246]`

  ```python
  src(
      RelExpr(
          path="/ensemble/similarity/v1",
          context=<a url4 struct with the entries `input` and `outputs` of the step's combine context>,
          intent=Text(<SIMILARITY_SPEC as canonical JSON>),
          params=(("binding", "similarity_1"),),
      ),
      name="similarity_1",
      weight=0.0,
  )
  ```

  SIMILARITY_SPEC:

  ```json
  {
    "schema": "screamingface.similarity-spec.v1",
    "model": "openai/text-embedding-3-small",
    "members": ["member_1", "member_2", "member_3"],
    "extract": {"op": "whole@1", "args": {}},
    "normalize": {"op": "<the pinned normalizer>", "args": {}}
  }
  ```

  - The binding prefix is `similarity`, and it has its own counter, as `synthesis`, `judge` and `writer` have.
    `[existing packages/screamingface/src/screamingface/_evaluation/candidate.py:1098]`
  - The operation is `{id: "op_similarity_1", kind: "similarity", depends_on: <the member operations>}`.
  - `members`, `extract` and `normalize` are the same values as in the combine spec of the step.
    `[existing packages/screamingface/src/screamingface/_evaluation/combine_spec.py:57]`
  - The combine source of the step gets one more context entry: `similarity` = the output of `similarity_1`.
  - The combine spec of the step:

  ```json
  {
    "schema": "screamingface.combine-spec.v1",
    "reducer": "similarity_vote",
    "members": ["member_1", "member_2", "member_3"],
    "extract": {"op": "whole@1", "args": {}},
    "normalize": {"op": "<the pinned normalizer>", "args": {}},
    "reduce": {"op": "similarity_mode@1", "args": {"threshold": 0.85}},
    "select": {"op": "first_holder@1", "args": {}},
    "weights": null
  }
  ```

- **Policies:** the bytes are a pure function of the recipe. Two compiles give the same bytes. The url4
  retry rule of the Candidate applies to the similarity source as to each other source.
- **Failure behavior:**
  - SDK side: a refusal before `POST /runs` (`prd/similarity-vote-step.md` ST-S5, S6, S7, S15).
  - Engine side: a spec that does not parse fails the source with the permanent code `combine_spec_invalid`.
    An Engine with no route fails the source with `similarity_unsupported`.
- **Contract tests:** similarity-vote-step ST-7, ST-8, ST-11, ST-12, ST-13; similarity-call SC-9.

## C2 — Engine runner → `apps/embeddings`, sync API, HTTP

- **Shape:** `POST {EMBEDDINGS_BASE_URL}/v1/embeddings`. The request and the reply are the OpenAI embeddings
  shapes, plus one reply object `_sf`. `[stated ans:Q2]`

  Request headers: `X-User-Email` (the forwarded identity), `traceparent`. No `Authorization` header.
  `[existing apps/screamingface-engine/src/screamingface_engine/world/gateway_transport.py:1658]`

  ```json
  {"model": "openai/text-embedding-3-small", "input": ["text a", "text b"], "encoding_format": "float"}
  ```

  Reply 200:

  ```json
  {
    "object": "list",
    "model": "openai/text-embedding-3-small",
    "data": [
      {"object": "embedding", "index": 0, "embedding": [0.0123, -0.0456]},
      {"object": "embedding", "index": 1, "embedding": [0.0789, 0.0012]}
    ],
    "usage": {"prompt_tokens": 1500, "total_tokens": 1500},
    "_sf": {"backend": "openai_compatible", "revision": "2024-01", "dimensions": 1536, "cost_usd": "0.00003"}
  }
  ```

  - `input` is always a list of texts. The component refuses a single text, a list of token ids, and each
    key that is not in the example.
  - `usage.prompt_tokens` and `_sf.cost_usd` can be null. A null cost is "not priced"; it is not zero.
  - `_sf` is optional for the Engine: a server with no `_sf` object is the local mode. `[stated ans:Q7]`

  Error body (each status that is not 200):

  ```json
  {"error": {"code": "input_too_long", "message": "<a fixed text for the code>"}}
  ```

  The message never contains a part of the request.

- **Policies:**
  - Timeout: 30 s for one attempt, and never more than the time that remains for the Run.
  - Retries: one more attempt on a transport failure or a 5xx reply; one more attempt after `Retry-After` on a
    429 reply, if the deadline permits. `[existing apps/screamingface-engine/src/screamingface_engine/world/gateway_transport.py:140]`
  - Idempotency: the call changes no state in the component, so a second attempt is safe. Its only effect is
    a second cost at the backend. `[stated ans:Q6]`
  - Size: not more than 16 texts from the Engine; the component caps are in `prd/embeddings-service.md` §4.
- **Failure behavior** (status and code of the component → failure code of the Engine source):

  | Component reply | Engine code | Permanent |
  |---|---|---|
  | 400 `input_too_long`, 413 `request_too_large` | `embedding_input_too_long` | yes |
  | 400 `too_many_inputs` | `embedding_too_many_inputs` | yes |
  | 400 `unsupported_parameter`, 400 `empty_input`, 401 `identity_required`, 403 `peer_not_allowed` | `embedding_refused` | yes |
  | 404 `model_not_found` | `embedding_model_unknown` | yes |
  | 429 `backend_rate_limited`, 502 `backend_auth_failed`, 502 `backend_bad_response`, 503 `backend_unavailable`, 503 `not_ready`, a transport failure, a timeout | `embedding_unavailable` | no |
  | 200 with data that fails the Engine checks (`prd/similarity-call.md` SC-S7) | `embedding_bad_response` | yes |

  Component side: the component writes one log line for each request and keeps nothing.
- **Contract tests:** embeddings-service ES-6, ES-7, ES-9; similarity-call SC-1, SC-2, SC-7, SC-14, SC-15,
  and SC-24 (the two real apps in one test).

## C3 — `apps/embeddings` → embedding server, external, HTTPS

- **Shape:** for the backend `openai_compatible`: `POST {base_url}/v1/embeddings` with
  `{"model": <upstream_model>, "input": [...], "encoding_format": "float"}`, and the header
  `Authorization: Bearer <key>` only when the entry has a `key_name`. `[stated ans:Q5]` The same adapter serves
  a hosted platform and a self-hosted server that has the OpenAI shape. `[stated ans:Q2]`
  A different mechanism is a different backend plugin behind the port `EmbeddingBackend`; this contract
  (C3) is then the contract of that plugin, and C2 does not change.
- **Policies:** timeout 30 s; one more attempt on a connect error or a 5xx reply; no retry on a 4xx reply;
  16 connections to one origin; `trust_env=False`; HTTPS only, or loopback HTTP.
- **Failure behavior:**

  | Server reply | Component reply |
  |---|---|
  | connect error, timeout, 5xx (two attempts) | 503 `backend_unavailable`, `Retry-After: 1` |
  | 429 | 429 `backend_rate_limited`, the server's `Retry-After` or 1 |
  | 401, 403 | 502 `backend_auth_failed` |
  | each other 4xx; a body that is not JSON; a wrong vector count or length; a number that is not finite | 502 `backend_bad_response` |

  The server is not trusted: the component checks each reply before it builds its own.
- **Contract tests:** embeddings-service ES-15, ES-16, ES-17, ES-18, ES-19, ES-8.

## C4 — similarity source → combine source, data, url4 context binding

- **Shape:** the output text of the similarity source is one SIMILARITY_RESULT. The combine call reads it
  from the context key `similarity`.

  ```json
  {
    "schema": "screamingface.similarity-result.v1",
    "model": "openai/text-embedding-3-small",
    "revision": "2024-01",
    "dimensions": 1536,
    "members": ["member_1", "member_2", "member_3"],
    "digests": ["<64 hex>", "<64 hex>", "<64 hex>"],
    "matrix": [[1.0, 0.93, 0.41], [0.93, 1.0, 0.38], [0.41, 0.38, 1.0]],
    "usage": {"input_tokens": 1500, "cost_usd": "0.00003"}
  }
  ```

  - A digest is the SHA-256 (lowercase hex) of the UTF-8 bytes of the normalized text of the voter.
  - A matrix number is written with the shortest text that reads back to the same float.
  - The invariants INV-S1..S4 of `erd.md` §3 apply.
- **Policies:** the combine call runs only after the similarity source succeeds. There is no fallback
  value. `[stated ans:Q10]`
- **Failure behavior:** the reader (the combine core) does not trust the writer. It checks the schema id,
  the members, the digests and the matrix; a difference fails the combine call with the permanent code
  `similarity_mismatch`. An absent key, or a key with a different reduce operator, fails with
  `combine_spec_invalid`.
- **Contract tests:** strict-group-operator OP-4, OP-5, OP-13; similarity-call SC-9.

## C5 — Engine runner → aigateway frozen copy, sync API, HTTP (existing, not changed)

- **Shape:** the tool-result routes of the frozen copy.
  `[existing apps/aigateway/src/aigateway/routes/frozen_copies.py:399]`

  ```json
  {
    "description": {
      "tool": "embedding_similarity",
      "arguments": {"model": "openai/text-embedding-3-small", "digests": ["<64 hex>", "<64 hex>"]}
    },
    "result": "<the SIMILARITY_RESULT text>"
  }
  ```

  The lookup sends the same `description` and no `result`. The Case key and the occurrence go in the call-key
  headers. `[existing apps/screamingface-engine/src/screamingface_engine/world/web_tools.py:118]`
- **Policies:** timeout 5 s (`_COPY_TIMEOUT`); the store is best effort and never fails the call; the
  occurrence comes from the capture tally with the lane `tool`.
  `[existing apps/screamingface-engine/src/screamingface_engine/world/web_tools.py:100]` `[existing apps/screamingface-engine/src/screamingface_engine/capture_outcomes.py:312]`
- **Failure behavior:** a failed store gives a failed capture outcome (the capture is partial). A lookup
  that the copy does not serve is a permanent `RunnerRequestError` with `frozen_copy_miss` or
  `frozen_copy_unavailable`. aigateway side: no change. `[stated ans:Q2]`
- **Contract tests:** similarity-call SC-3, SC-4, SC-5, SC-6, SC-17, and SC-25 (kind walkthrough).

## C6 — SDK → Engine App → `apps/embeddings`, sync API, HTTP (model list)

- **Shape:** `GET /v1/embedding-models` on the Engine. The exemplar is the classifier list.
  `[existing apps/screamingface-engine/src/screamingface_engine/rest/catalog.py:250]`

  ```json
  {"data": [{"id": "openai/text-embedding-3-small", "revision": "2024-01", "dimensions": 1536,
             "max_input_chars": 32000, "priced": true}]}
  ```

  The Engine reads `GET {embeddings_base_url}/v1/models` for each request and keeps no copy:

  ```json
  {"object": "list", "data": [{"id": "openai/text-embedding-3-small", "object": "model",
    "_sf": {"backend": "openai_compatible", "revision": "2024-01", "dimensions": 1536,
            "max_input_chars": 32000, "price_usd_per_million_tokens": "0.02"}}]}
  ```

  A row with no `_sf` object (local mode) gives `revision`, `dimensions` and `max_input_chars` null and
  `priced` false.
- **Policies:** timeout 10 s; no retry; no cache; the list is information for a preflight, not an
  authorization.
- **Failure behavior:** the Engine replies 503 when `embeddings_base_url` is not set, 502 for a reply that is
  not valid, and 504 for a timeout, with the problem body of the catalogue routes. The SDK treats each of
  these as "not checked" and does not refuse the run (`prd/similarity-vote-step.md` ST-S8).
- **Contract tests:** similarity-vote-step ST-2, ST-14; embeddings-service ES-21.

## C7 — SDK → Engine App, sync API, HTTP (capability)

- **Shape:** the id `similarity-vote-v1` in the list of `GET /v1/capabilities`. The id is added to the
  recognized ids and has no dependency on a different id. `[existing apps/screamingface-engine/src/screamingface_engine/config.py:63]`
- **Policies:** the operator advertises the id only when each App replica and each worker has the Engine
  release and `EMBEDDINGS_BASE_URL`. The App refuses to start when the id is advertised and
  `embeddings_base_url` is not set.
- **Failure behavior:** the SDK asks for the id when the Candidate has an operation of the kind
  `similarity`, and refuses the run when the Engine does not advertise it.
  `[existing packages/screamingface/src/screamingface/_evaluation/capability_requirements.py:38]`
- **Contract tests:** similarity-vote-step ST-1; one Engine settings test in the plan for the start refusal.

## C8 — Engine → SDK, data, the Candidate result

- **Shape:**
  - one operation of the kind `similarity` for each similarity source, with the existing accounting record
    (`erd.md` §6);
  - one new optional key in the combine evidence:

  ```json
  {
    "similarity": {
      "model": "openai/text-embedding-3-small",
      "revision": "2024-01",
      "dimensions": 1536,
      "threshold": 0.85,
      "members": ["member_1", "member_2", "member_3"],
      "matrix": [[1.0, 0.93, 0.41], [0.93, 1.0, 0.38], [0.41, 0.38, 1.0]],
      "groups": [["member_1", "member_2"], ["member_3"]]
    }
  }
  ```

  - the new failure codes in the declared set of the Engine and in the SDK copy:
    `embedding_unavailable`, `embedding_input_too_long`, `embedding_too_many_inputs`, `embedding_refused`,
    `embedding_model_unknown`, `embedding_bad_response`, `similarity_unsupported`, `similarity_mismatch`.
    `[existing apps/screamingface-engine/src/screamingface_engine/benchmarks/contract.py:67]`
- **Policies:** the schema ids `combine-evidence.v1` and the result schema do not change; the additions are
  optional. An older SDK cannot write the step, so it gets such a result only when it opens a Run that a newer
  SDK made. I did not confirm how the older decoder treats the new `reducer` value and the new key; the plan
  must confirm it against the code.
- **Failure behavior:** the SDK decoder refuses a record that is not valid (`prd/report-display.md` RD-S5).
- **Contract tests:** strict-group-operator OP-17, OP-18, OP-20; report-display RD-2, RD-3, RD-4;
  similarity-call SC-23.

## C9 — SDK → Engine App, sync API, HTTP (operator catalogue)

- **Shape:** one more row in `GET /v1/operators`: `similarity_mode@1`, stage `reduce`, with the argument schema

  ```json
  {"type": "object", "additionalProperties": false, "required": ["threshold"],
   "properties": {"threshold": {"type": "number", "exclusiveMinimum": 0, "maximum": 1}}}
  ```

- **Failure behavior:** the SDK refuses a recipe that needs an operator that the catalogue does not serve.
  `[existing packages/screamingface/src/screamingface/_evaluation/operators.py:34]`
- **Contract tests:** strict-group-operator OP-11, OP-19; similarity-vote-step ST-10.

## C10 — dependency rules

| Rule | Enforcement |
|---|---|
| The combine core imports no `world` module and no HTTP client. `[existing apps/screamingface-engine/src/screamingface_engine/world/combine.py:9]` | the layering check of the repository; strict-group-operator OP-21 |
| The similarity route reaches the embeddings service only through the port `EmbeddingClient`. | an import test in the Engine |
| The core of `apps/embeddings` imports no adapter; adapters are found by entry point. `[existing CLAUDE.md:93]` | embeddings-service ES-14 |
| The Engine and the SDK import no code of `apps/embeddings`. The contract is C2 and C6. `[existing .claude/skills/working-in-this-repo/SKILL.md:56]` | each component has its own lockfile; no path dependency |
| `apps/aigateway` does not change. `[stated ans:Q2]` | the pull request touches no file under `apps/aigateway` |

## C11 — configuration names

| Process | Name | Meaning |
|---|---|---|
| Engine runner | `EMBEDDINGS_BASE_URL` | the origin of the embeddings service, or of a local OpenAI-compatible server; deploy-time name |
| Engine App | `URL4_CLOUD_EMBEDDINGS_BASE_URL` | the same value, for C6 and C7 `[existing apps/screamingface-engine/src/screamingface_engine/config.py:103]` |
| Engine App | `URL4_CLOUD_ADVERTISED_CAPABILITIES` | gets `similarity-vote-v1` |
| embeddings | `SF_EMBEDDINGS_HOST`, `SF_EMBEDDINGS_PORT` | bind address; port 9111 |
| embeddings | `SF_EMBEDDINGS_AUTH_MODE` | `mesh` or `disabled` (loopback only) |
| embeddings | `SF_EMBEDDINGS_ALLOWED_NETWORKS` | the networks of the permitted peers |
| embeddings | `SF_EMBEDDINGS_MODELS_FILE` | the path of the model table (a mounted ConfigMap) |
| embeddings | `SF_EMBEDDINGS_KEYS_DIR` | a directory with one file for each `key_name` (a mounted Secret) |
| embeddings | `SF_EMBEDDINGS_MAX_INPUTS_PER_REQUEST`, `SF_EMBEDDINGS_MAX_CHARS_PER_INPUT`, `SF_EMBEDDINGS_MAX_REQUEST_BYTES` | the input caps `[stated ans:Q16]` |
| embeddings | `SF_EMBEDDINGS_BACKEND_TIMEOUT_S` | the timeout of one backend call |
