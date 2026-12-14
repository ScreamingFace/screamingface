# ERD: similarity vote and the embeddings component

This feature adds no database and no table. `[stated ans:Q6]` (no cache) means the embeddings component keeps
no data between calls. The model below is a model of **records**: configuration records, wire records and
evidence records. Each record has one owner and one schema id.

```mermaid
erDiagram
    MODEL_ENTRY ||--o{ EMBEDDING_REPLY : "prices and labels"
    SIMILARITY_SPEC ||--|| SIMILARITY_RESULT : "one call gives one result"
    SIMILARITY_RESULT ||--o| FROZEN_TOOL_ENTRY : "stored when capture is on"
    SIMILARITY_RESULT ||--|| COMBINE_CONTEXT : "bound as context key similarity"
    COMBINE_SPEC ||--|| COMBINE_CONTEXT : "one combine call"
    COMBINE_CONTEXT ||--|| COMBINE_EVIDENCE : "one evidence record"
    COMBINE_EVIDENCE ||--o| SIMILARITY_RECORD : "optional key similarity"
    SIMILARITY_RESULT ||--|| OPERATION_ACCOUNTING : "one priced or unpriced call"

    MODEL_ENTRY {
        string id PK
        string backend
        string upstream_model
        string base_url
        string key_name
        string revision
        int dimensions
        int max_input_chars
        string price_usd_per_million_tokens
    }
    EMBEDDING_REPLY {
        string model
        float_array embedding
        int prompt_tokens
        string cost_usd
        string backend
        string revision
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
        string revision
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
        string revision
        int dimensions
        float threshold
        string_array members
        float_matrix matrix
        array groups
    }
    OPERATION_ACCOUNTING {
        string provider
        string request_model
        int input_tokens
        string cost_usd
    }
```

## 1. MODEL_ENTRY (configuration of `apps/embeddings`)

- **Purpose:** one public embedding model that the component serves. `[stated ans:Q2]`
- **Owner:** `apps/embeddings`. The table is a configuration file that the component reads at start. `[proposed]`
- **Key:** `id`, for example `openai/text-embedding-3-small`. The id is the name of a **vector space**. `[proposed]`
- **Attributes:**
  - `backend` — the name of a registered backend plugin, for example `openai_compatible` or `fake`. `[stated ans:Q2]`
  - `upstream_model` — the model name that the backend sends to its server. `[implied]`
  - `base_url` — the HTTPS origin of the server (hosted or self-hosted). `[stated ans:Q2]`
  - `key_name` — the name of a key in the component's secret, or null for a server with no key. `[stated ans:Q4]`
  - `revision` — a text that identifies the model weights, for example `2024-01`. `[proposed]`
  - `dimensions` — the length of each vector. The component refuses a reply of a different length. `[proposed]`
  - `max_input_chars` — the cap for one text. `[stated ans:Q16]`
  - `price_usd_per_million_tokens` — a fixed-point decimal text, or null. `"0"` is a price of zero. Null is "no price". `[stated ans:Q4]`
- **Invariants:**
  - INV-M1: two entries cannot have the same `id`. `[proposed]`
  - INV-M2: a change of `upstream_model`, `revision` or `dimensions` for an existing `id` is a change of the
    vector space. The operator must add a new `id` for it. The component cannot check this rule; the
    deployment review must. `[proposed]`
  - INV-M3: a change of `backend` or `base_url` for an existing `id` is permitted when the model weights are the
    same. This is the replace operation that `[stated ans:Q2]` asks for.
- **Size and retention:** fewer than 20 entries. No retention rule: the file is deployment configuration. `[proposed]`

## 2. EMBEDDING_REPLY (wire record, component to Engine)

- **Purpose:** the reply of `POST /v1/embeddings`. The shape is the OpenAI embeddings shape plus one object
  `_sf`. `[stated ans:Q2]` (transparent interface)
- **Attributes:** see `contracts.md` §C2. `cost_usd` is a fixed-point decimal text or null, with the same
  meaning as in the Engine accounting: null is "not priced", it is not zero.
  `[existing apps/screamingface-engine/src/screamingface_engine/operation_accounting.py:22]`
- **Retention:** none. The component stores no request and no reply. `[stated ans:Q6]`

## 3. SIMILARITY_SPEC and SIMILARITY_RESULT (wire records, inside one url4 run)

- **Purpose:** the intent and the output of one call of the Engine route `/ensemble/similarity/v1`.
- **Owner:** the Engine. The SDK writes the spec; the Engine writes the result. `[stated ans:Q1]`
- **SIMILARITY_SPEC** (schema `screamingface.similarity-spec.v1`): `model`, `members` (`member_1..member_n`,
  the same list as the combine spec), `extract` and `normalize` (the same step objects as the combine spec).
  `[proposed]`
- **SIMILARITY_RESULT** (schema `screamingface.similarity-result.v1`):
  - `members` — the voters, in author order. A failed member is not in the list. `[implied]`
  - `digests` — for each voter, the SHA-256 (hex) of its normalized text. `[proposed]`
  - `matrix` — a square list of lists of JSON numbers. `matrix[i][j]` is the cosine similarity of voter i and
    voter j. `[stated ans:Q1]`
  - `model`, `revision`, `dimensions` — from the component reply. `revision` is null when the server gives none
    (local mode). `[stated ans:Q7]`
  - `usage` — `input_tokens` (int or null) and `cost_usd` (text or null). `[stated ans:Q4]`
- **Invariants:**
  - INV-S1: `len(members) == len(digests) == len(matrix)`, and each row has the same length. `[proposed]`
  - INV-S2: the matrix is symmetric, each diagonal value is 1, and each value is a finite number from -1 to 1.
    `[proposed]`
  - INV-S3: two voters with the same digest have the similarity 1. `[proposed]`
  - INV-S4: the result contains no member text and no vector. `[proposed]`
- **Size:** for n voters, n × n numbers. For n = 16, the text is smaller than 8 KiB. `[proposed]`
- **Retention:** the result is the output of a url4 source. It has the same lifetime as each other operation
  output of the Candidate result. `[implied]`

## 4. FROZEN_TOOL_ENTRY (existing store in aigateway, not changed)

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

## 5. COMBINE_SPEC, COMBINE_CONTEXT, COMBINE_EVIDENCE (existing records, with additions)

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
- **SIMILARITY_RECORD:** `model`, `revision`, `dimensions`, `threshold`, `members`, `matrix`, `groups` (a list of
  lists of member ids, in the order of the tally). `[stated ans:Q15]`
  - INV-E1: each voter is in exactly one group. `[stated ans:Q9]`
  - INV-E2: `groups[k]` is equal to `tally[k].holders`. `[proposed]`

## 6. OPERATION_ACCOUNTING (existing record, one new producer)

- One record for each similarity call that reaches the component.
  `[existing apps/screamingface-engine/src/screamingface_engine/operation_accounting.py:55]`
- `provider` is the backend name from the reply (or `"embeddings"` when the server gives none).
  `request_model` is the model id. `usage.input_tokens` is `prompt_tokens`. `usage.cost_usd` is the
  component's cost text, or null. `cache` is `bypasses = 1` for a live call. `[proposed]`
- A null cost keeps the existing rule: the operation is not priced, and the Candidate cost becomes partial.
  `[existing apps/screamingface-engine/src/screamingface_engine/world/accounting.py:262]` This is the accepted result in local mode. `[stated ans:Q7]`

## 7. Migrations

- There is no stored schema to migrate. `[stated ans:Q6]`
- `combine-spec.v1` and `combine-evidence.v1` get additive values and keys under the same schema id. An Engine that does not know the new operator
  refuses the spec with `combine_operator_unknown`; the SDK refuses earlier, from the operator catalogue.
  `[existing packages/screamingface/src/screamingface/_evaluation/operators.py:34]`
- `similarity-spec.v1` and `similarity-result.v1` are new. A change of shape is a new schema id (`v2`) and a
  new route version (`/ensemble/similarity/v2`). `[proposed]`
- A frozen copy that was captured before this feature contains no similarity entry. A replay of a new recipe
  against such a copy fails with the existing code `frozen_copy_miss`. `[existing apps/screamingface-engine/src/screamingface_engine/benchmarks/contract.py:98]`
