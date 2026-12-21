# ERD: similarity vote

This feature adds no database and no table. `[stated ans:Q6]` (no cache) and `[stated ans:Q22]` (no
component) mean that no new process keeps data. The model below is a model of **records**: wire records and
evidence records. Each record has one owner and one schema id.

```mermaid
erDiagram
    EMBEDDING_REPLY ||--|| SIMILARITY_RESULT : "vectors become one matrix"
    SIMILARITY_SPEC ||--|| SIMILARITY_RESULT : "one call gives one result"
    SIMILARITY_RESULT ||--o| FROZEN_TOOL_ENTRY : "stored when capture is on"
    SIMILARITY_RESULT ||--|| COMBINE_CONTEXT : "bound as context key similarity"
    COMBINE_SPEC ||--|| COMBINE_CONTEXT : "one combine call"
    COMBINE_CONTEXT ||--|| COMBINE_EVIDENCE : "one evidence record"
    COMBINE_EVIDENCE ||--o| SIMILARITY_RECORD : "optional key similarity"
    SIMILARITY_RESULT ||--|| OPERATION_ACCOUNTING : "one call with a cost"

    EMBEDDING_REPLY {
        string model
        float_array embedding
        int prompt_tokens
    }
    SIMILARITY_SPEC {
        string schema
        string model
        string_array members
        object extract
        object normalize
    }
    SIMILARITY_RESULT {
        string schema
        string model
        int dimensions
        string_array members
        string_array digests
        float_matrix matrix
        object usage
    }
    FROZEN_TOOL_ENTRY {
        string copy_id
        string case_key
        int occurrence
        string request_digest
        string result
    }
    COMBINE_SPEC {
        string reducer
        object reduce
        object select
    }
    COMBINE_CONTEXT {
        object outputs
        string similarity
    }
    COMBINE_EVIDENCE {
        string reducer
        array tally
        float agreement
        bool tie
    }
    SIMILARITY_RECORD {
        string model
        int dimensions
        float threshold
        string_array members
        float_matrix matrix
        array groups
        float min
        float mean
    }
    OPERATION_ACCOUNTING {
        string provider
        string request_model
        int input_tokens
        string cost_usd
    }
```

## 1. EMBEDDING_REPLY (wire record, embedding server to Engine)

- **Purpose:** the reply of `POST /v1/embeddings` of the server. The shape is the OpenAI embeddings shape.
  `[stated ans:Q7]`
- **Owner:** the server. The Engine does not trust it: it checks each reply before use
  (`prd/similarity-call.md` SC-S7). `[proposed]`
- **Attributes:** see `contracts.md` §C2. `usage.prompt_tokens` is optional: a self-hosted server can give no
  token count. `[proposed]`
- **Retention:** none. The Engine keeps no vector. `[stated ans:Q6]`

There is no model table and no price table for each model. The deployment has one optional price value
(`contracts.md` C11). `[stated ans:Q22]` `[stated ans:Q24]`

## 2. SIMILARITY_SPEC and SIMILARITY_RESULT (wire records, inside one url4 run)

- **Purpose:** the intent and the output of one call of the Engine route `/ensemble/similarity/v1`.
- **Owner:** the Engine. The SDK writes the spec; the Engine writes the result. `[stated ans:Q1]`
- **SIMILARITY_SPEC** (schema `screamingface.similarity-spec.v1`): `model` (the model name of the server),
  `members` (`member_1..member_n`, the same list as the combine spec), `extract` and `normalize` (the same step
  objects as the combine spec). `[proposed]`
- **SIMILARITY_RESULT** (schema `screamingface.similarity-result.v1`):
  - `members` — the voters, in author order. A failed member is not in the list. `[implied]`
  - `digests` — for each voter, the SHA-256 (hex) of its normalized text. `[proposed]`
  - `matrix` — a square list of lists of JSON numbers. `matrix[i][j]` is the cosine similarity of voter i and
    voter j. `[stated ans:Q1]`
  - `model` — the model id of the spec. `dimensions` — the length of the vectors, or null when no call was
    necessary. `[proposed]`
  - `usage` — `input_tokens` (int or null) and `cost_usd` (a fixed-point decimal text). The cost is never null:
    it is the cost in the server reply, or the price multiplied by the tokens, or `"0"` when there is no reply
    cost and no price, or when no call was necessary. `[stated ans:Q25]`
    `[stated ans:Q24]`
- **Invariants:**
  - INV-S1: `len(members) == len(digests) == len(matrix)`, and each row has the same length. `[proposed]`
  - INV-S2: the matrix is symmetric, each diagonal value is 1, and each value is a finite number from -1 to 1.
    `[proposed]`
  - INV-S3: two voters with the same digest have the similarity 1. `[proposed]`
  - INV-S4: the result contains no member text, no vector and no key. `[proposed]`
- **Size:** for n voters, n × n numbers. For n = 16, the text is smaller than 8 KiB. `[proposed]`
- **Retention:** the result is the output of a url4 source. It has the same lifetime as each other operation
  output of the Candidate result. `[implied]`

## 3. FROZEN_TOOL_ENTRY (existing store in aigateway, not changed)

- **Purpose:** the stored copy of one SIMILARITY_RESULT, so that a replay makes no embedding call.
  `[stated ans:Q11]`
- **Owner:** aigateway. This feature changes no aigateway code. `[stated ans:Q2]`
- **Existing shape:** the route takes `{"description": <object>, "result": <text>}` and stores an entry of the
  kind `tool`. The route does not examine a tool name. `[existing apps/aigateway/src/aigateway/routes/frozen_copies.py:399]`
  `[existing apps/aigateway/src/aigateway/routes/frozen_copies.py:66]`
- **Key:** copy id + Case key + occurrence + the digest of the description.
  `[existing apps/screamingface-engine/src/screamingface_engine/capture_outcomes.py:312]`
- **Consistency with the live call:** the entry is the source of truth in a replay. The Engine does not compare
  it with a new call. `[implied]`
- **Retention:** the retention rules of the frozen copy apply. This feature adds no rule.
  `[existing docs/spec/2026-11-16-frozen-copy-retention/contracts.md:16]`

## 4. COMBINE_SPEC, COMBINE_CONTEXT, COMBINE_EVIDENCE (existing records, with additions)

- **COMBINE_SPEC** (schema `screamingface.combine-spec.v1`, unknown keys refused
  `[existing apps/screamingface-engine/src/screamingface_engine/combine/spec.py:186]`):
  - new value of `reducer`: `"similarity_vote"`. The set of reducers is closed today.
    `[existing apps/screamingface-engine/src/screamingface_engine/combine/ports.py:44]` `[proposed]`
  - `reduce`: `{"op": "similarity_mode@1", "args": {"threshold": <number>}}`. `[stated ans:Q9]` `[stated ans:Q12]`
  - `select`: `{"op": "first_holder@1", "args": {}}`. `[stated ans:Q13]` (unweighted)
  - `weights`: null. `[stated ans:Q13]`
- **COMBINE_CONTEXT:** one new key, `similarity`. The set of context keys is closed today.
  `[existing apps/screamingface-engine/src/screamingface_engine/combine/spec.py:66]` The key is necessary when, and only when, the reduce operator is
  `similarity_mode@1`. `[proposed]`
- **COMBINE_EVIDENCE** (schema `screamingface.combine-evidence.v1`, unknown keys refused
  `[existing apps/screamingface-engine/src/screamingface_engine/combine/evidence.py:297]`): one new optional key, `similarity` (the SIMILARITY_RECORD).
  It is written only for this reducer, as the optional keys `mean`, `cut` and `narrow` are. `[proposed]`
- **SIMILARITY_RECORD:** `model`, `dimensions`, `threshold`, `members`, `matrix`, `groups` (a list of
  lists of member ids, in the order of the tally), `min`, `mean`. `[stated ans:Q15]` `[stated ans:Q29]`
  - INV-E1: each voter is in exactly one group. `[stated ans:Q9]`
  - INV-E2: `groups[k]` is equal to `tally[k].holders`. `[proposed]`
  - `min` and `mean` — the minimum and the arithmetic mean of the pairwise similarity. The pairs are each
    pair of two different members that the step asked and did not skip. A pair of two voters has its matrix
    value. A pair with a failed member has the value 0, as a failed member is a vote against the winner.
    With fewer than two such members there is no pair, and the two values are null. `[stated ans:Q29]`
  - INV-E3: with no failed member, `min` is the smallest value of the matrix off the diagonal. With one or
    more failed members and two or more members, `min` is not more than 0. `[implied]`

## 5. OPERATION_ACCOUNTING (existing record, one new producer)

- One record for each similarity call that reaches the server.
  `[existing apps/screamingface-engine/src/screamingface_engine/operation_accounting.py:55]`
- `provider` is `"embeddings"`. `request_model` is the model id. `usage.input_tokens` is `prompt_tokens`, or
  null when the server gives none. `usage.cost_usd` is the cost text, never null. `cache` is `bypasses = 1` for a
  live call and `hits = 1` for a replayed call. `[stated ans:Q24]`
- Reason for "never null": null means "not priced", and one such record makes the full cost of the Candidate
  null. `[existing apps/screamingface-engine/src/screamingface_engine/operation_accounting.py:22]`
  `[existing apps/screamingface-engine/src/screamingface_engine/operation_accounting.py:77]`

## 6. Migrations

- There is no stored schema to migrate. `[stated ans:Q6]`
- `combine-spec.v1` and `combine-evidence.v1` get additive values and keys under the same schema id. An Engine
  that does not know the new operator refuses the spec with `combine_operator_unknown`; the SDK refuses
  earlier, from the operator catalogue.
  `[existing packages/screamingface/src/screamingface/_evaluation/operators.py:34]`
- `similarity-spec.v1` and `similarity-result.v1` are new. A change of shape is a new schema id (`v2`) and a
  new route version (`/ensemble/similarity/v2`). `[proposed]`
- A frozen copy that was captured before this feature contains no similarity entry. A replay of a new recipe
  against such a copy fails with the existing code `frozen_copy_miss`. `[existing apps/screamingface-engine/src/screamingface_engine/benchmarks/contract.py:98]`
