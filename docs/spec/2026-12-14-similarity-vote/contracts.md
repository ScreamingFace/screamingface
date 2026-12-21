# Contracts: similarity vote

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
    "model": "text-embedding-3-small",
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
  - SDK side: a refusal before `POST /runs` (`prd/similarity-vote-step.md` ST-S5, S6, S15).
  - Engine side: a spec that does not parse fails the source with the permanent code `combine_spec_invalid`.
    An Engine with no route fails the source with `similarity_unsupported`.
- **Contract tests:** similarity-vote-step ST-7, ST-8, ST-11, ST-12, ST-13; similarity-call SC-9.

## C2 — Engine runner → embedding server, external, HTTP

- **Shape:** `POST {EMBEDDINGS_BASE_URL}/v1/embeddings`. The request and the reply are the OpenAI embeddings
  shapes. The server is a hosted platform or a self-hosted server. `[stated ans:Q7]` `[stated ans:Q22]`

  Request headers: `Authorization: Bearer <EMBEDDINGS_API_KEY>`, only when the key is set. `[stated ans:Q21]`
  No `X-User-Email` and no `traceparent`: the server can be a third party. `[proposed]`

  ```json
  {"model": "text-embedding-3-small", "input": ["text a", "text b"], "encoding_format": "float"}
  ```

  Reply 200:

  ```json
  {
    "object": "list",
    "model": "text-embedding-3-small",
    "data": [
      {"object": "embedding", "index": 0, "embedding": [0.0123, -0.0456]},
      {"object": "embedding", "index": 1, "embedding": [0.0789, 0.0012]}
    ],
    "usage": {"prompt_tokens": 1500, "total_tokens": 1500, "cost": 0.000225}
  }
  ```

  - `input` is always a list of texts. `model` is the model name of the server.
  - `usage` can be absent. The Engine then reports a null token count.
  - `usage.cost` is optional. It is not a part of the OpenAI wire; OpenRouter gives it, in USD.
    `[stated ans:Q25]`
  - The Engine reads no other key of the reply.

- **Policies:**
  - Timeout: 30 s for one attempt, and never more than the time that remains for the Run.
  - Retries: one more attempt on a transport failure or a 5xx reply; one more attempt after `Retry-After` on a
    429 reply, if the deadline permits. `[existing apps/screamingface-engine/src/screamingface_engine/world/gateway_transport.py:140]`
  - Idempotency: the call changes no state in the Engine, so a second attempt is safe. Its only effect is a
    second cost at the server. `[stated ans:Q6]`
  - Size: not more than 16 texts. The Engine has no cap for the length of one text.
  - Cost: the first source that is present. (1) `usage.cost` of the reply. (2) `prompt_tokens × price /
    1 000 000`, with the price from `EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS`. (3) `"0"`.
    `[stated ans:Q24]` `[stated ans:Q25]`
  - Key: when a key is set, the URL is HTTPS or loopback HTTP. The key is a secret value: it is in no log line,
    result, record or stored entry.
- **Failure behavior:** the Engine maps a reply by its status:

  | Server reply | Engine code | Permanent |
  |---|---|---|
  | 404 | `embedding_model_unknown` | yes |
  | 413 | `embedding_input_too_long` | yes |
  | 401, 403, each other 4xx (429 excepted) | `embedding_refused` | yes |
  | 429, 5xx, a transport failure, a timeout | `embedding_unavailable` | no |
  | 200 with data that fails the Engine checks (`prd/similarity-call.md` SC-S7) | `embedding_bad_response` | yes |
  | more than 16 distinct texts (no request is sent) | `embedding_too_many_inputs` | yes |

  The Engine cannot tell a text that is too long from a different 400 reply. The server is not trusted: the
  Engine checks each reply before it computes a number.
- **Contract tests:** similarity-call SC-1, SC-2, SC-7, SC-14, SC-15, SC-28, SC-29, SC-30, and SC-24 (the
  route with a stub server in one test).

## C3 — removed

This contract was the wire between the embeddings component and its backend. The owner removed the component
on 2026-12-15. `[stated ans:Q22]` The id is kept so that the other ids do not change.

## C4 — similarity source → combine source, data, url4 context binding

- **Shape:** the output text of the similarity source is one SIMILARITY_RESULT. The combine call reads it
  from the context key `similarity`.

  ```json
  {
    "schema": "screamingface.similarity-result.v1",
    "model": "text-embedding-3-small",
    "dimensions": 1536,
    "members": ["member_1", "member_2", "member_3"],
    "digests": ["<64 hex>", "<64 hex>", "<64 hex>"],
    "matrix": [[1.0, 0.93, 0.41], [0.93, 1.0, 0.38], [0.41, 0.38, 1.0]],
    "usage": {"input_tokens": 1500, "cost_usd": "0.00003"}
  }
  ```

  - A digest is the SHA-256 (lowercase hex) of the UTF-8 bytes of the normalized text of the voter.
  - A matrix number is written with the shortest text that reads back to the same float.
  - The invariants INV-S1..S4 of `erd.md` §2 apply.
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
      "arguments": {"model": "text-embedding-3-small", "digests": ["<64 hex>", "<64 hex>"]}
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

## C6 — removed

This contract was the list of embedding models. Version 1 has no model list: the Engine App holds no key and
there is no component. `[stated ans:Q22]` The Engine checks the model id at the first call
(`prd/similarity-call.md` SC-S11).

## C7 — SDK → Engine App, sync API, HTTP (capability)

- **Shape:** the id `similarity-vote-v1` in the list of `GET /v1/capabilities`. The id is added to the
  recognized ids and has no dependency on a different id. `[existing apps/screamingface-engine/src/screamingface_engine/config.py:63]`
- **Policies:** the operator advertises the id only when each App replica and each worker has the Engine
  release, and each runner has `EMBEDDINGS_BASE_URL`. The App has no embeddings setting, so it cannot check
  the second condition. `[proposed]`
- **Failure behavior:** the SDK asks for the id when the Candidate has an operation of the kind
  `similarity`, and refuses the run when the Engine does not advertise it.
  `[existing packages/screamingface/src/screamingface/_evaluation/capability_requirements.py:38]`
  A capability that is advertised with no URL in a runner gives `similarity_unsupported` at the first Case.
- **Contract tests:** similarity-vote-step ST-1; similarity-call SC-21.

## C8 — Engine → SDK, data, the Candidate result

- **Shape:**
  - one operation of the kind `similarity` for each similarity source, with the existing accounting record
    (`erd.md` §5);
  - one new optional key in the combine evidence:

  ```json
  {
    "similarity": {
      "model": "text-embedding-3-small",
      "dimensions": 1536,
      "threshold": 0.85,
      "members": ["member_1", "member_2", "member_3"],
      "matrix": [[1.0, 0.93, 0.41], [0.93, 1.0, 0.38], [0.41, 0.38, 1.0]],
      "groups": [["member_1", "member_2"], ["member_3"]],
      "min": 0.38,
      "mean": 0.5733333333333334
    }
  }
  ```

  - the new failure codes in the declared set of the Engine and in the SDK copy:
    `embedding_unavailable`, `embedding_input_too_long`, `embedding_too_many_inputs`, `embedding_refused`,
    `embedding_model_unknown`, `embedding_bad_response`, `similarity_unsupported`, `similarity_mismatch`.
    `[existing apps/screamingface-engine/src/screamingface_engine/benchmarks/contract.py:67]`
- **Policies:** `min` and `mean` are the minimum and the mean of the pairwise similarity over the members
  that the step asked and did not skip. A pair with a failed member has the value 0. With fewer than two such
  members the two values are null (`erd.md` §4). `[stated ans:Q29]`
  The schema ids `combine-evidence.v1` and the result schema do not change; the additions are
  optional. An older SDK cannot write the step, so it gets such a result only when it opens a Run that a newer
  SDK made. I did not confirm how the older decoder treats the new `reducer` value and the new key; the plan
  must confirm it against the code.
- **Failure behavior:** the SDK decoder refuses a record that is not valid (`prd/report-display.md` RD-S5).
- **Contract tests:** strict-group-operator OP-17, OP-18, OP-20, OP-22; report-display RD-2, RD-3, RD-4;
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
| The similarity route reaches the embedding server only through the port `EmbeddingClient`. | an import test in the Engine |
| `apps/aigateway` does not change. `[stated ans:Q2]` | the pull request touches no file under `apps/aigateway` |

## C11 — configuration names

| Process | Name | Meaning |
|---|---|---|
| Engine runner | `EMBEDDINGS_BASE_URL` | the origin of an OpenAI-compatible embedding server; deploy-time name; the chart writes it from `config.embeddingsBaseUrl`; the hosted Engine uses `https://openrouter.ai/api` `[stated ans:Q26]` |
| Engine runner | `EMBEDDINGS_API_KEY` | the optional key of the server; deploy-time name; from a Secret by `envFrom`, never from the ConfigMap `[stated ans:Q21]` |
| Engine runner | `EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS` | the optional price of the server, in USD for each million input tokens; deploy-time name; the chart writes it from `config.embeddingsPriceUsdPerMillionTokens`; used only when the reply gives no cost; absent means a cost of zero in that case `[stated ans:Q24]` `[stated ans:Q25]` |
| Engine App | `URL4_CLOUD_ADVERTISED_CAPABILITIES` | gets `similarity-vote-v1` `[existing apps/screamingface-engine/src/screamingface_engine/config.py:103]` |

The Engine App has no embeddings setting. There is no other new name. `[stated ans:Q22]`
