# Contracts: classification input, physical attempts and replay

Base `31c1158e8`. Path conventions, design citations and the strict-record rule are those of
[contracts.md](contracts.md).

## C7 — Gateway classification input, metadata and upstream attempts (Unit 5.1)

### Structured-choice input

`POST /v1/classifications` keeps exactly two body fields (`routes/classifications.py:35`):

```json
{"model": "<id>", "input": "text"}
{"model": "<id>", "input": {"contract": "classification-choice-input-v1", "text": "...",
  "instructions": "...", "options": [{"label": "general", "description": "..."}]}}
```

- A string `input` keeps today's scalar path, request and response body, byte for byte.
- An object `input` is valid only for a target whose declared contract is `systemone-choice-v1`.
  A scalar-only target refuses it, and a choice-only target refuses a string, with HTTP 400
  `unsupported_input`, before reading a key or any upstream I/O. Unknown keys are refused, never dropped.
- The SystemOne codec is a new module beside `plugins/remote_endpoint/classification.py`, selected by
  the target's contract in `plugin.classify` (`plugins/remote_endpoint/plugin.py:148-158`). It builds
  the native body with one `choice` question whose criteria follow `options` order, without
  `sort_keys`, and keeps the upstream model binding in the target, never in the request.
- It projects `answers.<question>.probabilities` to `classification-scores-v1` in returned order,
  without recalculation. Malformed, empty, duplicate, non-finite, boolean or out-of-range values, a
  wrong answer type or question identity fail as `provider_error`. A well-formed label outside the
  options is returned; coverage and unknown labels are Engine policy.
- Readiness uses the target's declared input with a bounded synthetic question; catalog, preflight
  and startup make no inference. Grants, request-local keys, fixed origins, no redirects or cookies,
  bounded I/O and no fallback stay as today.

#### Input rules and refusal order

An object `input` has exactly the keys `contract`, `text`, `instructions` and `options`. `contract` is
`classification-choice-input-v1`; `text` and `instructions` are strings, `instructions` nonempty;
`options` is a nonempty list of objects with exactly `label` and `description`, both strings,
`description` nonempty. A label is nonempty, has no control character and appears once in the list.
Every string is valid Unicode, as for the scalar input (`routes/classifications.py:120-129`). Any
other shape, an unknown key included, is HTTP 400 `invalid_request`, and the refusal names no caller
value.

The route keeps the Unit 3 order (`routes/classifications.py:5-8`): the body and input shape before
any provider lookup; then the provider, grant and classifier; then the target's input contract
(`unsupported_input`); then its limits, when the target declares them; then the credential and
dispatch. Every refusal uses the Gateway's `HTTPException` wire, the fields inside `detail`. A request
over a limit is HTTP 400:

```json
{"detail": {"code": "classifier_limit_exceeded", "limit": "max_text_chars", "message": "..."}}
```

`limit` names the first exceeded key in the order `max_text_chars`, `max_options`, `max_label_bytes`,
`max_description_chars`, `max_instructions_chars`, and the refusal names no caller value.

#### Native request

```json
{"model": "<upstream_model>", "state": {"body": "<text>"},
 "questions": {"choice": {"type": "choice", "instructions": "<instructions>",
                          "criteria": {"<label 1>": "<description 1>", "<label 2>": "<description 2>"}}}}
```

- The question ID is the fixed `choice`, and a request asks one question. Another ID is another
  contract version.
- `state` is the object `{"body": text}`, the shape of the design's example and of the pilot wrapper
  (`classification-capabilities.md:136-146`, `engine/model-routing.md:56-59`).
- `model` is sent only when the target configures `upstream_model`. Jev requires it; Laya 0.4.21 may
  omit it or name a Laya checkpoint (`classification-capabilities.md:132-133`, `:149-153`).
- Nothing else is sent: no Laya runtime control (`task`, `lang`, `lang_guess`, `max_len`,
  `head_max_len`, `min_confidence`), no Jev `assets` and no `TypeSafe-Danger-Zone-*` header. This
  common subset lets one codec serve both (`classification-capabilities.md:93-94`); a field only one
  of them takes needs another contract version.

#### Native response

- The transport bounds stay: HTTP 200, a JSON media type, identity encoding, at most 1,000,000 bytes
  and strict finite JSON (`plugins/remote_endpoint/transport.py:30`, `:148-154`, `:176-188`;
  `completion.py:42-54`). The codec also refuses a repeated key in any object, which `strict_json`
  alone would collapse to the last value.
- The body is an object whose `answers` is an object with the one key `choice`. That answer has `type`
  `"choice"` and `probabilities`, an object of 1 to `max_labels` entries. Each key is a label under the
  input's label rule and at most `max_label_bytes` UTF-8 bytes; each value is a number in `0..1`, not a
  boolean. Native answers key probabilities by label, so the projection keeps the object's key order
  (`classification-capabilities.md:155`). The sum is not checked: Laya rounds each value to four
  decimals without renormalizing.
- A non-null `error`, on the body or on the `choice` answer, fails the response even beside valid
  probabilities: a classifier that reports a failure gives no scores a Router may select by. An
  `error` of `null` is no error, as for a chat completion (`completion.py:90`, `:112`).
- `usage` is optional. When present it is an object, and the response fails when it reports lost
  input: `truncated` true, `state_tokens_dropped` above `0`, a nonempty `truncated_questions`, or an
  `options` key, Laya's report of colliding option spans (`classification-capabilities.md:170-173`).
  `truncated` that is not a boolean, `state_tokens_dropped` that is not a nonnegative integer and
  `truncated_questions` that is not a list fail as well.
- Other fields (`model`, `routing`, and the answer's `choice`, `confidence`, `answer_confidence` and
  `action`) are neither checked nor projected. Native usage reaches no evidence contract in this Unit
  (`classification-capabilities.md:181-182`).
- Every failure above, and every upstream refusal (Laya answers 413 over its own size limits and 422
  for a question it cannot take), is HTTP 502 `provider_error` with no upstream body
  (`transport.py:126-137`); only 429 and 503 keep their status for the overload retry.

### Catalog metadata

`ClassifierEntry` (`core/plugin_base/_ports.py:49-59`) and the `/v1/classifiers` and
`/v1/classifiers/details` rows gain `input_contracts` and `limits`:

```text
input_contracts = ["text"] | ["choice"] | ["text", "choice"]
limits          = TextLimits | ChoiceLimits | null
                  ChoiceLimits iff "choice" is in input_contracts; null only with ["text"]
TextLimits      = {"contract": "classifier-limits-v1", "max_labels": int, "max_label_bytes": int,
                   "max_text_chars": int}
ChoiceLimits    = {"contract": "classifier-limits-v1", "max_labels": int, "max_label_bytes": int,
                   "max_text_chars": int, "max_options": int, "max_description_chars": int,
                   "max_instructions_chars": int}
```

| Key | Unit | Meaning |
|---|---|---|
| `max_labels` | count | Labels a response may return; a longer response fails `provider_error` |
| `max_label_bytes` | UTF-8 bytes | Length of one returned label, and of one option label |
| `max_text_chars` | Unicode code points | Length of the question text, scalar or choice |
| `max_options` | count | Options in one choice input |
| `max_description_chars` | Unicode code points | Length of one option description |
| `max_instructions_chars` | Unicode code points | Length of the instructions |

Every value is a JSON integer in `1..2147483647`, never a boolean or a float. The values come from
the target config below, and the Gateway enforces exactly them: a request over a target limit is
refused with HTTP 400 `classifier_limit_exceeded` before upstream I/O, and a response over one fails
`provider_error`. `limits: null` means the target declares no limits. Direct scalar classification
then works as today, with no new check, while ADMIT and the SDK preflight refuse a Router that needs
that classifier (C17); for Router use, the operator qualifies the target and writes its limits.
`max_text_chars` is the target's own bound: Unit 6 makes a Router's effective question bound the
smaller of it and the measured Router question or carrier bound (C16). Trained vocabulary metadata
stays a Unit 8 option.

#### Target config

Schema version 1 gains these keys additively; a document without them parses as today.

```toml
[[endpoints.targets]]
alias = "router"
task = "text-classification"
contract = "systemone-choice-v1"
request_path = "/v1/systemone"
upstream_model = "<pinned provider model>"   # optional; sent as `model`

[endpoints.targets.limits]
max_labels = 32
max_label_bytes = 64
max_text_chars = 20000
max_options = 32
max_description_chars = 1024
max_instructions_chars = 4096
```

- A `systemone-choice-v1` target takes `alias`, `task`, `contract`, `request_path`, an optional
  `upstream_model` under the chat rule (1-256 printable ASCII characters without spaces,
  `plugins/remote_endpoint/definitions.py:49`, `:146-151`) and a required `limits` table of all six
  keys. It takes no `response_envelope` or `score_semantics`.
- An `hf-text-classification-v1` target gains an optional `limits` table of exactly the three text
  keys, each in `1..2147483647`. Without it the row's `limits` is `null`, and a string input keeps
  today's acceptance under the request body cap and the response byte cap.
- A `systemone-choice-v1` target's values hold these ranges:

  ```text
  1           <= max_options            <= 32
  max_options <= max_labels             <= 32
  1           <= max_label_bytes        <= 64
  1           <= max_description_chars  <= 1024
  1           <= max_instructions_chars <= 4096
  1           <= max_text_chars         <= 2147483647
  ```

  The first five follow the C16 rows for candidates, labels, descriptions and instructions.
- Every value is a TOML integer. A breach fails startup with the location and the rule, never the
  value (`definitions.py:7-8`).
- A catalog row copies the configured values and adds `"contract": "classifier-limits-v1"`.
  `input_contracts` is `["text"]` for an HF target and `["choice"]` for a SystemOne target; no target
  in this Unit declares both.

#### Token budgets

`classifier-limits-v1` has no token field, and no bound in C16 is a token count. The token-aware
bound is enforced inside the target, where the tokenizer is: the target refuses text whose token
count, special tokens included, exceeds its limit and never truncates it
(`classification-capabilities.md:70-72`), and that refusal reaches the Engine as a classifier failure
with a bounded code, never as a score vector. The fixed-label reference below pins its server rule. A
SystemOne target gets no token or length control from the Gateway, so its state and option budgets
are the server's own (Laya 0.4.21: `LAYA_MAX_TOKEN_BUDGET` and its `max_len` and `head_max_len`
defaults). Its size refusal and any reported truncation or colliding options reach the Engine as
`provider_error` (Native response, above). Jev documents no truncation report, so a Jev target relies
on `limits` the operator sets during qualification so that the largest admitted input fits its window
(`classification-capabilities.md:170-173`). If a target ever advertises token limits, they arrive as a
new `limits.contract` value: a strict C17 reader treats an unknown contract as an unusable row, so
the readers that accept it deploy before any Gateway writes it.

### Fixed-label reference (Unit 8A)

**Checkpoint.** Use `distilbert/distilbert-base-uncased-finetuned-sst-2-english`, Hub revision
`714eb0fa89d2f80546fda750413ed43d93601a13`, a ready-to-serve `DistilBertForSequenceClassification`
sentiment head. Record Apache-2.0 provenance from its pinned [model card][reference-card] and
[registry record][reference-registry]. The pinned [model config][reference-config] declares
`id2label` in index order: `0 = NEGATIVE`, `1 = POSITIVE`, and `max_position_embeddings = 512`.
Use the tokenizer from that same revision with its [pinned settings][reference-tokenizer], including
`do_lower_case = true` and `model_max_length = 512`. The HTTP adapter preserves input exactly;
normalization intrinsic to the pinned tokenizer remains part of model behavior.

**Native HTTP.** `POST /classify` takes one UTF-8 JSON object with exactly `{"inputs": <string>}`.
Reject duplicate or unknown keys, arrays (including batches), missing keys, non-strings and invalid
Unicode. Pass the decoded string to the tokenizer unchanged, including whitespace, case, and Unicode.
Encode one example with special tokens enabled and truncation disabled. Count the actual unpadded
IDs and pass that same encoding to the head. A length of 512 is allowed; a length above 512 is
refused before the head runs. Character counts and body limits do not substitute for that check.

A successful response is HTTP 200 `application/json`, a flat array of exactly two closed
`{label, score}` rows: `NEGATIVE` and then `POSITIVE`. Require exactly two finite logits from the
head, in index order. Apply numerically stable softmax across both logits in the reference adapter
and return both finite, non-Boolean scores in `[0, 1]`. Preserve ties and order. No threshold, top-one
projection, relabeling or Gateway-side transform. For example, equal logits produce:

```json
[{"label":"NEGATIVE","score":0.5},{"label":"POSITIVE","score":0.5}]
```

For a request reaching the reference handler, check header occurrences before reading its body.
Exactly one `Content-Type` is required: `application/json` alone or with the sole parameter
`charset=utf-8` (the value `"utf-8"` is also accepted). Header names and those ASCII tokens are
case-insensitive. Allow spaces and horizontal tabs around the field value and semicolon, not around
`=`. Reject missing or repeated `Content-Type`, comma lists, `+json` media types, and all other
parameters and charset values. `Content-Encoding` may be absent or one `identity` token (same case
and surrounding whitespace rules); reject empty values, duplicate fields, lists and any other coding.

Use the first applicable row in the table, in order. The size check counts actual message-body
bytes after HTTP transfer framing and before decoding JSON; stop on the chunk crossing the cap.
Header and size refusals never tokenize; invalid JSON or shape never tokenize; only a valid
in-bound encoding reaches the head. Both success and reference errors are uncompressed UTF-8
`application/json`, without `Content-Encoding`. The error body is exactly `{"error":{"code": <string>}}`;
expose no caller input, tokenizer output, credentials, model files or exception text. Failures at the
outer HTTP parser before the handler are outside this response contract.

| Condition | Status | Code |
|---|---|---|
| Refused `Content-Type` or `Content-Encoding` | 415 | `unsupported_media_type` |
| Body above 65,536 wire bytes (including fragmented delivery) | 413 | `request_too_large` |
| Invalid JSON, Unicode or request shape | 400 | `invalid_request` |
| Encoded text above 512 tokens, including specials | 422 | `input_token_limit_exceeded` |
| Local tokenizer/head failure or invalid head output | 500 | `classifier_failed` |

**Gateway and readiness.** Use the existing Remote Endpoint Provider and a non-secret target
descriptor: `task = "text-classification"`, `contract = "hf-text-classification-v1"`,
`request_path = "/classify"`, `response_envelope = "flat"` and `score_semantics = "bounded-score"`.
Grants, Connections, scalar listing and details remain the existing paths. Readiness uses the
scalar probe `{"inputs":"ping"}` and the same native route, tokenizer, head and score decoder as
dispatch; startup and catalog reads perform no inference. The Gateway returns the usual
`classification-scores-v1` with unchanged order and values; legacy top-k scalar results on other
targets remain valid. Native 422 maps to the existing sanitized 502 `provider_error` with no
upstream error body and no overload retry; the native code is not a new Gateway wire value.
An earlier C7 character-limit refusal remains distinct (`classifier_limit_exceeded`). The existing
direct encoded 8 KiB mount bound is unchanged. Optional vocabulary metadata is deferred; 8B proves
Router candidate-label parity under C2/C6/C17 and supplies valid C7 text limits for its target.
The local reference binds only to `127.0.0.1` in the isolated test environment. The Gateway is the
test's caller authority; the native handler does not treat the forwarded synthetic Bearer header
as authority and must not log or echo it. The fixture does not establish deployment authentication.

**Serving and provisioning.** The standalone `e2e/reference/bert-classifier/` project owns its
serving adapter, `pyproject.toml`, `uv.lock`, build configuration, README and non-secret descriptor,
artifact manifest and tests. The reference build and serving platform is Linux x86_64 CPU with
CPython 3.12. Pin and inspect the exact serving libraries, tokenizer implementation and wheel
hashes in that isolated lock before source implementation. Other development environments can run
fixture tests without qualifying the reference platform. Serving-only dependencies stay out of the
SDK base/runtime, Engine, Gateway, url4 and root manifests and locks. The reference adds no separate
Gateway plugin, public Recipe or credential path.

Provision the checkpoint only in a separately authorized step. Start with the pinned revision's
`model.safetensors`, `config.json`, `tokenizer_config.json` and `vocab.txt`; the isolated runtime
qualification must identify the complete consumed set. Do not load pickle weights, mutable
revision aliases, unlisted files or Hub-provided code.

**Artifact manifest.** The operator supplies an absolute artifact directory in
`SF_BERT_REFERENCE_ARTIFACT_ROOT`. The producer places `manifest.json` at that directory's root.
It is a single UTF-8 JSON object without a BOM. Reject duplicate keys, unknown or missing keys,
and non-JSON values. The exact top-level keys are:

| Key | Value |
|---|---|
| `schema` | `"screamingface.bert-reference-artifacts.v1"` |
| `model` | `"distilbert/distilbert-base-uncased-finetuned-sst-2-english"` |
| `revision` | `"714eb0fa89d2f80546fda750413ed43d93601a13"` |
| `license` | `"Apache-2.0"` |
| `files` | Nonempty array of closed `{path, size_bytes, sha256}` objects, in strictly increasing ASCII `path` order |

Each `path` is one case-sensitive relative filename matching `[a-z0-9][a-z0-9._-]{0,127}` in
full, other than the reserved `manifest.json`. There are no path separators, nested directories,
absolute names, `.` or `..` components, Unicode aliases, or normalized/decoded alternatives.
`size_bytes` is an integer in `0..9223372036854775807` (no Booleans, fractions or exponent form);
`sha256` is a string of exactly 64 lowercase ASCII hexadecimal digits. The manifest is inside the
root but does not list itself. The directory contains exactly the manifest and the listed files;
reject any other entry, including a hidden file or subdirectory. The root must be a real directory
reached without symlinks, and the manifest and each listed file must be regular files opened
without following symlinks, even links pointing back inside the root.

The release/operator configuration supplies `SF_BERT_REFERENCE_MANIFEST_SHA256` independently of
the artifact tree, as exactly 64 lowercase ASCII hexadecimal digits. Missing or invalid configuration
fails startup; there is no default, in-tree digest file or fallback. Before parsing the manifest,
compare the digest of its exact bytes (including whitespace and any final newline) to the supplied
value. Do not reserialize it for hashing. Validate the closed schema and complete directory inventory,
then verify each file's length and SHA-256 before any tokenizer/head load. Provision and load the same
immutable, read-only snapshot: verifying one tree and opening another later is not allowed. Failures
prevent readiness. Serving has no Internet egress or implicit download, including on cache miss. The
code/build artifact or release archive may contain the manifest and provenance; fetched checkpoint
and tokenizer files, Hub caches and weights stay out of Git, images, wheels and release archives.
Use fake local artifacts and deny external network in deterministic checks. Real endpoint,
Connection, checkpoint download and live qualification require separate authorization in Unit 9.

[reference-card]: https://huggingface.co/distilbert/distilbert-base-uncased-finetuned-sst-2-english/blob/714eb0fa89d2f80546fda750413ed43d93601a13/README.md
[reference-registry]: https://huggingface.co/api/models/distilbert/distilbert-base-uncased-finetuned-sst-2-english/revision/714eb0fa89d2f80546fda750413ed43d93601a13
[reference-config]: https://huggingface.co/distilbert/distilbert-base-uncased-finetuned-sst-2-english/blob/714eb0fa89d2f80546fda750413ed43d93601a13/config.json
[reference-tokenizer]: https://huggingface.co/distilbert/distilbert-base-uncased-finetuned-sst-2-english/blob/714eb0fa89d2f80546fda750413ed43d93601a13/tokenizer_config.json

### Upstream attempts

The Gateway answers every non-streaming `POST /v1/chat/completions` and `POST /v1/classifications`,
success or error, with `X-AIGW-Upstream-Attempts: <n>`. Their frozen-copy replays,
`POST /v1/frozen-copies/{id}/chat/completions` and the C9 `POST /v1/frozen-copies/{id}/classifications`,
carry it too and always say `0`: a replay sends nothing upstream, whatever count the captured call had,
and the evidence stored in the copy is unchanged. A pure-ASGI middleware registered immediately
inside the outer `CallIdMiddleware` strips a whole-segment `root_path` exactly as
`middleware/body_cap.py:54-71` does, then matches those routed paths before downstream routing. It
binds one request-scoped mutable counter object at `0`; transport hooks mutate that object rather than
rebinding a `ContextVar`, so auth-disabled `BaseHTTPMiddleware` task boundaries cannot lose increments.
It injects the final value into `http.response.start`. Handled auth, body-cap, validation and
`HTTPException` responses therefore carry the header; an unhandled ServerError response outside user
middleware does not, so the Engine records `null`. Any Starlette/server request-body cap outside user
middleware stays disabled for these paths; if enabled later, its pre-user-middleware 413 is explicitly
outside the header promise and triggers a contract review.

The counter increments at physical HTTP send admission, never at `with_overload_retry` or a codec.
Chat reuses the request event hook on the app-lifetime LiteLLM accounting handler, including every
replacement client LiteLLM creates for its hidden connection-error resend. The remote-endpoint client
installs the same request-scoped observer on its shared HTTPX client and keeps transport retries at
`0`; Gateway overload retry merely causes another observed send. The status and body of every response
are unchanged; the count travels only in the header, so the scalar classification body stays byte-identical
(`apps/aigateway/tests/unit/remote_endpoint/test_app_classification.py:76` pins it).
The send observer runs before the accounting hook's `active_collector()` early return: the attempt
header is mandatory even when taxonomy/accounting collection is disabled or partial.

A LiteLLM dispatch that is not accounted sends through a second app-lifetime handler that carries
only the send observer. Both app-lifetime handlers close with the app, each in its own task: a
shutdown cancelled during a close waits for that close to end through every further cancellation,
runs every later shutdown step, then raises the cancellation, and a failed close is logged.
Delivered shutdown cancellations are deferred until the close completes. Only external process
termination can stop an unfinished close: under Uvicorn, which serves the Gateway, a second Ctrl+C
only sets `force_exit`, which the server no longer reads once its lifespan shutdown has begun. So a
close is never left to a task the loop's own teardown would cancel, and a close that never ends
holds the shutdown until the process is killed. No timeout bounds the close; a bounded close would
be a new contract. The shutdown drops each handler before closing it, so no request reuses a
closing pool and no pool outlives the app because its shutdown was cancelled.

Unit 5.1 inventories every non-streaming inference transport at its fresh base, installs the observer
on each one and updates this list if it differs. The current minimum is: shared and default LiteLLM
handlers, remote endpoint, local provider, OpenAI's injected HTTPX client, and the Gemini, Codex and
Antigravity HTTP clients.
No provider may serve these two routes with an unobserved inference transport. OAuth, readiness and
catalog HTTP clients are outside this request counter because they are not the chat/classification
inference send. Unit 5.1 must prove an injection seam for the generic LiteLLM path used by
HuggingFace/Ollama. Exact source for both shipped LiteLLM locks passes the dispatched `client` to their
base HTTP handler; the Unit test must prove the real Gateway wiring preserves that handler and its
hooks. If the probe fails, the Unit stops and revises C7 rather than emitting a false `0`.

| Origin | Header |
|---|---|
| Auth or dependency refusal before the handler | `0` |
| Malformed body, unknown field, `unsupported_input`, a C7 limit | `0` |
| Unknown model or provider, missing Connection, grant refusal | `0` |
| The Gateway's own admission shedding | `0` |
| Chat cache hit | `0` |
| Frozen-copy replay hit, miss or unavailable | `0` |
| Upstream answered, success or error, after `n` requests | `n` |
| Provider or codec error on an upstream response, after `n` requests | `n` |
| Transport failure on a request that may have been sent | `n`, the uncertain request included |
| A response that never reaches the middleware (an unhandled error, a dropped connection) | absent: the Engine records `null` (C8) |

`n` counts physical send admissions, not Engine requests or outer dispatch attempts. On a chat
success with complete accounting and `omitted_attempts == 0`, it equals
`sum(1 + attempt.redirect_hop_count for attempt in _aigw.accounting.attempts)`. Redirect hops are
physical sends folded into one accounting attempt. When accounting is partial or attempts were
omitted to fit the metadata bound, the body cannot independently verify the header and no mismatch is
inferred from list length alone.
Streaming chat responses are unchanged in Unit 5.1; the Engine sends no streaming call.

## C8 — Engine classification port and physical attempts (Units 5.2 and 6)

- Accepts a scalar text input or the C7 choice input; the public `GET /classify` mount and
  `client.classify(model, input)` (`client.py:543`) stay scalar and unchanged.
- Records every classifier call with `record_operation_call` (`operation_calls.py:184`) as the
  occurrence's classify operation, so the E4c budget ledger counts it. Today the port only reports
  an unpriced call (`world/classification.py:133`). An unknown cost counts as $0 for budget decisions
  with the E4c BU-9 warning and stays unknown in evidence.
- Seeds, by source. ScoringClassifier: in a seeded run the Router classify step sends no seed and
  does not refuse. LLMClassifier: its call follows the ordinary chat seed, capture, replay and cache
  contract, as the E4c selector call does. RegexClassifier: no model call. The direct `/classify` mount
  and `client.classify` keep refusing seed, capture and replay (`world/classification.py:137-143`).
- For Router-originated calls only, capture and replay replace today's refusal (C9). The Router
  binding and the attempt travel as call-key metadata (C9), never in the classification body; the
  binding is attribution-only, as `world/request_parameters.py:6-10` states for `binding`.

### Attempt facts

"Every physical attempt is recorded" and "Logical calls and physical attempts are distinct"
(`engine/router-execution.md:248`, `:367`). Unit 5.2 adds one attempt fact per bound call: the chat
and classification ports publish, for every call carrying `binding=` (a C2 `Calls` binding, or
`router_N` for a scoring classify call), after its last Engine attempt and on success and failure
alike:

```text
{"binding": str, "status": "answered" | "failed", "code": str | null,
 "engine_attempts": int ≥ 1, "upstream_attempts": int ≥ 0 | null, "possibly_billed": bool}
```

The facts go to the active recorder scopes on their own channel beside the operation-call recorders,
so `OperationCall` and every existing projection stay unchanged. JOIN (C4) reads the latest fact per
binding, as `_recorded` reads the latest call (`world/branch.py:800-808`).

The direct `/route-answer` adapter opens a private attempt scope for one invocation. Its slots are
`classifier` and `branch`; each keeps only the latest bounded fact for that logical role. The scope
is available to nested model dispatch but not to concurrent invocations. Preflight reads are not
attempts; a refusal before dispatch leaves both slots empty. The adapter closes the scope on
success, failure and cancellation, with no late writes. Tests read the scoped facts through an
internal sink. The adapter does not create a Candidate recorder or a C5 record, add public fields,
change the fixed-profile revision or retry rules, or record request bodies, credentials or raw
response data. The direct `/classify` contract is unchanged.

Use one optional keyword-only attempt observer at the Engine HTTP transport seam. It is separate
from the capture probe and the existing `_post_completion` return remains
`tuple[httpx.Response, bool]` with the same meaning. Observe each initiated HTTP request (including
a connect failure), each returned attempt header and the existing classification of queue refusal,
definite no-send, or possibly sent without a reply. Record counters/status only, not a copy of every
response. Carry the same observer through the existing `_post_answered` retry loop for that logical
call. Calls without an observer keep the current behavior. Finalize once on a success or failure at
the call boundary, including when the last transport attempt raises. Deadline and cancellation
propagate; observation does not change whether a retry runs.

| Field | Definition |
|---|---|
| `engine_attempts` | Every attempt initiated at the HTTP boundary for the logical call, including the bounded transport/queue retries and any existing OME-1872 Candidate chat retry. Read the count from the optional observer; do not count local refusals or change the return shape. |
| `upstream_attempts` | The sum of the C7 header over the Engine attempts. `null` when any Engine attempt got no response or a response without the header: unknown, never zero. A replay or cache hit contributes `0`; a final zero header does not replace earlier counts or unknowns. On a chat success with complete accounting and no omitted attempts, disagreement with `sum(1 + redirect_hop_count)` is `null`; partial or bounded/omitted accounting supplies no independent mismatch check. |
| `possibly_billed` | `true` when `upstream_attempts` is above `0`, or is `null` while the connector's existing mark (`world/connector.py:1031`) says an Engine attempt may have been sent; `false` only when every Engine attempt is known to have reached no provider |

Retries below the policy stay as on main: the Engine transport retry shared by classify and chat,
the OME-1872 retry for Candidate chat calls only (never classify), and the Gateway overload retry.
They are recorded, never added.

## C9 — Classify frozen copy and run manifest (Unit 6)

### Per-call entry

| Side | Change |
|---|---|
| Gateway store | `EntryKind` adds `"classify"` (`core/frozen_copy/store.py:44`); `FrozenCopyEntry.kind` is `max_length=8` (`core/frozen_copy/models.py:81`), so no migration |
| Gateway digest | `canonical_digest({"kind": "classify", "request": {model, input}, "binding": b[, "attempt": a]})`; as for chat, Attempt 1 adds no `attempt` key (`request_digest`, `core/frozen_copy/store.py:65-75`) |
| Headers | Existing `X-AIGW-Frozen-Copy`, `X-AIGW-Case-Key`, `X-AIGW-Call-Occurrence`; new `X-AIGW-Call-Binding` (`router_N`) and `X-AIGW-Call-Attempt` (an integer from 2, absent for Attempt 1), accepted only on capture and replay classify calls |
| Capture | Same copy-write authority as chat. Stores the pre-credential `{model, input}`, recorded status and response JSON or error, and only Gateway-authored accounting when available. The capture run's attempt counts live in its C5, not the entry |
| Replay | `POST /v1/frozen-copies/{id}/classifications`, sealed copy only, same caller auth and resolver as chat replay; no plugin, Connection, credential or live fallback. Keep recorded status and body fields and use the replay-only `_aigw` sibling below. The existing C7 middleware supplies `X-AIGW-Upstream-Attempts: 0` |
| Engine lane | `Lane` adds `"classify"` (`capture_outcomes.py:24`); `digest` is the same canonical `{kind, request, binding[, attempt]}` preimage as the Gateway digest, and the occurrence key is `(case_key, "classify", digest)` |

The entry is keyed by kind, case key, Router binding, occurrence, attempt and request digest, exactly
as `engine/router-execution.md:371-378` lists. Neither the definition revision nor the policy is a
per-call field (`:383-385`). LLMClassifier and RegexClassifier evidence and every branch call replay
through their ordinary chat entries (`:371-372`); a call the copy does not hold misses as today
(`frozen_copy_miss` from `_miss`, `routes/frozen_copies.py:151-158`). Identical requests in different
occurrences or attempts stay distinct. Assign a zero-based slot at first send; resends of the same
logical call reuse it. Validate the call key at ingress before dispatch; build the digest before
credentials are injected. No revision, cost, media lookup or auth material enters the key.

On a replay hit or recorded error, retain the classification fields or error `detail` and add a
Gateway-authored top-level `_aigw` sibling using `_replay_metadata` (`routes/frozen_copies.py:180-200`). It marks
`frozen_copy_replay=true`, `usage_accounting.cache.status="hit"`,
`request_economics.direct_cost_status="not_applicable"`, `usage_accounting.observed_attempts=0`
and `request_economics.observed_new_attempts=0`, as in `render_aigw_metadata`
(`plugins/taxonomy/render.py:216-249`). The Engine's `_usd_from_direct_cost_status`
(`world/accounting.py:292-303`) reads the economics status with the cache hit and recognizes zero
direct spend.

Replay of a recorded error uses `_replay_metadata()` without captured metadata, as chat does
(`replay_chat_completions`, `routes/frozen_copies.py:231-244`):
`_aigw.usage_accounting.cache.reference` is explicitly `null`. Preserve supported recorded error
headers, such as `Retry-After`. Misses and availability, auth or key-validation refusals are not
recorded errors. For a successful recorded result, project any price only through
`cache_reference_from_captured_aigw` (`plugins/taxonomy/entry_metadata.py:362-379`), which takes
validated Gateway-authored accounting from a captured hit or a successful attempt. Neither provider
response fields nor a new estimate can supply it. An absent or malformed price is unknown (`null`
in Engine evidence), distinct from a measured zero. Current classification has no measured usage
or price, so its reference is `null` today. The Router transport reads metadata separately from
score/error projection. The public scalar response remains unchanged.

**Gateway integration hold:** before implementing capture/replay, reconcile the final shared
sealed-copy resolver with #1921 and store/digest changes with #2068/#2069 on one reviewed base.
Honor the final chat resolver's unavailability and expiry behavior for provenance and classify;
do not assume the open expiry PR's 410 is on main. C9 adds no retention clock, migration or cache
revision and has no independent sweep. Keep the compatible replay reader for the lifetime of
retained Router copies even after capability withdrawal. Deploy the classify lookup and replay
reader and strict Engine decoder before enabling capture insertion. Preserve chat/tool keys and
retention.

Classification capture reuses chat capture's lost-reply completeness rule: the same probe marks a
possibly sent request whose reply was lost as an `ambiguous` `CaptureOutcome` in lane `classify`.
`CaptureTally` therefore reports the capture `partial`; it is not a complete pinned replay source. A
connect-phase failure that sent nothing is not ambiguous. No second attempt schedule or frozen-copy
store is introduced.

Both sides pin this classify call key before code:

```text
classify_digest = canonical_digest({
    "kind": "classify",
    "request": {"model": model, "input": input},
    "binding": binding,
    ["attempt": attempt] when attempt >= 2
})
occurrence = tally.next_occurrence(case_key, "classify", classify_digest)
```

The Engine never uses chat's body-only digest for lane `classify`; sibling Router bindings therefore
cannot share an occurrence stream when their classifier bodies are equal.

### Run manifest

"Replay validates the Router definition revision once at the run boundary"
(`engine/router-execution.md:383`).

- **Definition-static occurrence.** A supported Router occurrence is statically declared by the
  submitted run expression. Before frozen-copy open/provenance access and before any URL4 or chat
  evaluation, without executing URL4 or reading any source other than an approved C14
  prepared-definition reference, the Engine can determine the literal Router ADMIT route, literal
  `binding=router_N`, definition carrier, Calls shell, revision scheme, and either the inline
  definition `D` or its prepared-definition reference. Runtime values may determine the
  question/context, reachability, selected branch and ordinary operation results. They do not
  determine the Router binding, definition carrier, `D`, revision scheme or Calls declaration. The C4
  compiled form conforms; no public SDK-authored Router exists yet.

  A definition-static `router-spec.v1` or `router-spec-ref.v1` ADMIT intent (C2), including one
  inside a nested carrier, contains no raw `$` byte. A literal dollar inside an inline `D` is written
  as the JSON escape `\u0024`, so URL4 performs no interpolation at any carrier level and strict JSON
  still decodes the intended `$` value. The rule governs only the literal intent text: it does not
  change the canonical C3 bytes of `D`, including those that C14 stores for a prepared definition.
  It does not apply to unrelated Router-free text or runtime non-Router values, whose existing URL4
  substitution behavior is unchanged.
- **Run declaration set.** The executor inspects the complete static execution closure before copy or
  execution I/O and resolves each definition-static Router site. The closure includes the root,
  iteration body/intent/reducer, executable local call contexts and deferred groups, linked Candidate,
  corrective member/role, chat recipe and C13 answer intent. It follows only text that the named
  Engine endpoint executes as URL4; inert/prose text is not a carrier. Remote-node expressions are
  another node's authority and this Engine refuses them independently. Direct runs hold a mount
  target, not URL4, and have an empty set.

  A site's identity is its position in the static carrier text, not the number of aliases or
  evaluator calls that reference that carrier. A linked Candidate used by several Candidate calls is
  scanned once and contributes each declared Router site once. Every site counts whether reachable or
  not: an empty iteration, unopened gate and mutually exclusive branch do not remove a declaration;
  iteration rows do not multiply it. A duplicate literal occurrence binding or site 257 fails the run
  permanent `router_definition_invalid` before any C14 definition read, frozen-copy open/provenance,
  URL4/chat evaluation, Gateway I/O or Router record publication. The identity is the occurrence
  binding, not a digest or eventual execution count.

  For an inline site, the set keeps the exact final intent bytes, canonical bytes of the original
  strict-decoded raw `D`, and the revision recomputed from that raw `D`; it never uses the declared
  revision or a typed-model re-dump as authority. Candidate/list order remains identity; object-key
  order does not. A statically declared site whose full C2 envelope is invalid still counts and keeps
  its exact intent so ADMIT remains the C2 authority if that site is reached. A literal ADMIT site
  whose binding or intent is runtime-derived is not definition-static and fails
  `router_definition_invalid` at the run boundary rather than being executed to discover it. A static
  Router site whose Router intent contains raw `$` therefore fails at that boundary; Router-free text
  and runtime non-Router values remain unchanged.

  A malformed root yields no declaration sites and follows today's lifecycle, including capture
  open/seal and the final permanent `malformed_source`; the declaration scan introduces no replacement
  code or pre-open refusal. A static nested carrier text that does not parse has no executable Router
  site and retains its existing error if runtime reaches it. It is not silently treated as a
  declaration and cannot execute a Router.

  The immutable declaration set is bound in one revocable run lease before copy/provenance I/O. It
  stays active through replay comparison, capture open, expression/chat evaluation and capture seal.
  Nested `node.evaluate` calls inherit the same lease. `_drive` is the only binder; binding while a
  live lease is already present in the current context is an internal error. On success, failure or
  cancellation `_drive` revokes the shared lease before resetting its ContextVar, so a late child
  cannot use it. Child-local rebinding is not an allowed operation: copied children retain the same
  shared lease and can only observe its revocation; they cannot replace it or alter seal output.
- **Membership.** While a run lease is active, ADMIT first requires the occurrence binding and the
  exact final submitted intent bytes, inline or prepared, to match one frozen declaration. This check
  occurs before `first_run`, the C4 input-failure branch, C2/C3 parsing, prepared `R`
  reconstruction, metadata preflight, `files()`, the occurrence-model file-admission port,
  classification/model I/O and C5 publication. It compares bytes, not decoded values or a rebuilt
  envelope: a `router-spec-ref.v1` intent with reordered keys, or an inline intent substituted for a
  declared prepared one, fails membership even when either would yield the same `R`. A missing,
  changed or revoked member is a terminal permanent `router_definition_invalid`, not an ADMIT refusal
  record. An exact inline member continues through the existing C2/C3 codec. For an exact prepared
  member, ADMIT rebuilds `R` from the `D` frozen for that binding, verifies the digest and revision
  and applies the same codec and the exact `R` limit (C16) without rereading the source (C2). Full
  C2 validation remains per occurrence at ADMIT. Outside an executor run lease, component-level
  readers and tests retain current behavior.
- **Dynamic carrier limit.** URL4 paths and `binding=` values are grammar-static; runtime data reaches
  Router only through an ADMIT intent/context or through an Engine evaluator executing runtime-produced
  text. Router-free work in those carriers runs as today, including MedXpertQA's runtime-produced
  commit recipe. If runtime execution reaches a Router, its binding and exact final intent must match
  a frozen static declaration or membership terminates it `router_definition_invalid` before Router
  metadata, Connection/credential, classifier or model I/O, both file-admission ports and C5
  publication. The Router block's input/context expressions and unrelated siblings may already have
  run. Pre-I/O duplicate/count/manifest guarantees cover the static closure; a dynamic carrier cannot
  add a manifest member.

  C14 extends this same set with prepared `D`. Its authorized reader reads, verifies and decodes the
  source once before URL4/chat evaluation; a failure refuses before copy open with the reader's C14
  code and publishes no Router record. The first C9 implementation supports inline `D` only and
  introduces no prepared reader, storage authority or reference carrier.
- **Manifest.** The binding-sorted projection
  `[{"binding": "router_N", "revision": "sha256:<64 hex>"}]` of each declaration with a decodable raw
  `D`; `router_10` sorts before `router_2`. Each revision is recomputed from the exact raw `D` bytes
  the run lease gives ADMIT, never copied from the declared revision. A static site without a
  decodable `D` has no manifest row and can only reach ADMIT's existing C2 refusal. Capture seal and
  replay comparison use the same immutable manifest object; execution never appends a member.
- **Capture.** Declaration-set resolution and lease binding happen before `open_frozen_copy`.
  Duplicate, overflow, non-static literal-site and C14 definition-read failures therefore open no
  copy. Capture sealing runs while the lease is active and sends its exact manifest. A non-empty
  decodable Router declaration set is never sealed without that manifest; a seal failure keeps the
  copy unavailable under the existing capture contract. `seal_frozen_copy`
  (`world/connector.py:477-500`) sends
  `{"provenance": {"engine_version": v, "routers": <manifest>}}`; `routers` only when the manifest is
  non-empty.
- **Gateway reader, deployed first.** `Provenance` (`routes/frozen_copies.py:79-91`, `extra="forbid"`)
  gains optional `routers`: 1-256 strict `{binding, revision}` entries, `binding` matching
  `router_[0-9]+`, `revision` matching `sha256:[0-9a-f]{64}`. `FrozenCopyStore.seal` widens its
  `provenance` type from `dict[str, str]` (`core/frozen_copy/store.py:129-152`); the column is a JSON
  field, so no migration (`core/frozen_copy/models.py:49-51`). A new read route
  `GET /v1/frozen-copies/{copy_id}/provenance` returns `{"engine_version": str | null, "routers": [...]}`
  (`[]` when the seal sent none), for a sealed copy only through `_sealed_copy`, with the chat replay
  route's caller auth. The route publishes that strict response schema as a closed record
  (`extra="forbid"`, `additionalProperties: false`, as for its entries) and reads the stored row
  field by field with the seal's own types: a stored value the seal would refuse today, from an
  older writer or a damaged row, reads `null` for `engine_version` and `[]` for `routers`, never a
  500 and never the stored JSON itself. An invalid stored manifest therefore reads as a copy sealed
  without `routers`, which the Check below refuses. An old Gateway rejects a seal with `routers`, so
  the writer waits for the reader (C12).
- **Check.** In a replay run, the executor resolves and binds the static declaration set before
  provenance or replay/live operations. With a non-empty manifest it reads sealed provenance and
  compares the lists exactly while the same lease remains active through evaluation. With an empty
  manifest it sends no provenance request, as today. Unequal
  lists, or a copy sealed without `routers`, fail the run `frozen_copy_miss` before any replayed or
  live operation; an unknown or open copy fails `frozen_copy_unavailable`. Both are
  existing Engine codes (`error_text.py:64`). A replay run with an empty manifest sends no extra
  request and behaves as today.

The manifest covers every decodable definition in the static declaration set. ADMIT membership
prevents runtime-produced evaluator text from adding or changing a Router occurrence: an exact frozen
member may run, while any other Router terminates before Router metadata/provider I/O and C5
publication under the disclosed sibling/input-context limit. Reachability does not change the set.
Replay still requires an authorized prepared source when C14 is used. Gateway and Engine readers
deploy before writers; chat and tool copies keep their existing behavior.
