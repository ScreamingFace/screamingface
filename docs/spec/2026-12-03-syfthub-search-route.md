# SyftHub route: query a Syft Space from a url4 expression

Status: APPROVED by the owner on 2026-12-05 ("great, spec approved"), revision 3. The owner's
answers of 2026-12-05 are in section 2. All points are closed (section 10). Plan:
`docs/plan/2026-12-05-syfthub-search-route.md`.

Amended on 2026-12-07 (revision 4), on the owner's decision A10: a run that names the route does
not use the model request cache (D14, one new row in D4, R8).

Amended again on 2026-12-07 (revision 5), on the owner's decision of the same day: the rule of
D14 is for each call, not for each run. url4 gives each call a label of the routes that its
input can derive from, and the Engine turns the cache off only for a call that has the route in
its label. Revision 5 removes the D4 row of revision 4. New points in section 10: N7 is closed
(the chat rule of D14, owner decision A11), N8 is information, N9 is closed (the url4 sub-issue
is `OME-2139`).

Amended on 2026-12-08 (revision 6), on the owner's decision A12: the chat calls of the `sf`
Python client carry the token (D15). This adds a third landing, `packages/screamingface`. New
points in section 10: N10 (the sub-issue for the client, `OME-2152`), N11 and N12 (information).

Amended on 2026-12-08 (revision 7), on the owner's decisions A13 to A21: the recipes of the `sf`
Python client get a value for a source, and a benchmark run from `sf.evaluate` can read a source
(D16). D16 is APPROVED by the owner on 2026-12-08 ("do it", after the points N14 to N17 were
closed by A22). D16 was built on 2026-12-08 and 2026-12-09 (plan units U8 to U11).
Section 10 has the points from the build (N20 to N22). New points in
section 10: N13 to N19; N14 to N17 are closed (A22). Sub-issues: `OME-2155` (Engine) and `OME-2156` (client).

Amended on 2026-12-10 (revision 8), on the owner's decisions A23 to A26, after a review of the
epic report: the token goes in `sf.connect`, the value is `sf.DataSource` with the provider as
the first part of the id, the query can be a model, and the one marker is `sf.REQUEST` (D17).
D17 replaces parts of D15 and D16. The owner answered the open points of D17 on the same day
(A27 to A29). D17 is NOT built: the build of revision 7 has the names and the rules of D15 and
D16. Points in section 10: N23 to N27; N23 and N25 are closed, and part (b) of N22 is closed.

D17 was built on 2026-12-10 (plan units U12 to U15). The points from that build (N28 to N32)
are closed by the owner's decision A30 of the same day. The older points that were open after
the build of D16 (N13, N20, part (a) of N22) are closed by the owner's decision A31 of
2026-12-11. Section 10 has no open point.

Amended on 2026-12-15 (revision 9), on the owner's decision A32, after a code review of PR
`#2375`: the client of the route cannot pay, the run stop reads the failure code of the Case,
the token leaves the Run row when the Run ends, and five small corrections (D18). D18 is built.

## 1. Problem

A url4 expression can call models, combine steps and benchmark steps. It cannot query a data
source on SyftHub (for example a news endpoint of a Syft Space). The owner wants this: an
expression names an endpoint and a query, the run process makes the query with the SyftHub Python
SDK, and the result comes back as a string that the expression can give to a model.

The route is generic. It is one url4 endpoint with text in and text out, and it does not assume
a workflow. Users compose it in their own expressions. One example from the owner (the idea:
two endpoints give documents, and a model then gets them):

```
(/syft(endpoint-1)!"Query", /syft(endpoint-2)!"Query")!"Summarize"
```

This form works as the owner intended, with the route name `/syfthub` and single quotes (D2).

Out of scope (owner): payment policies. A source that is not free is not queried.

## 2. Owner decisions (2026-12-05)

| # | Decision | Effect on the design |
|---|---|---|
| A1 | The SDK runs in the runner, behind a new built-in route `/syfthub`. | D1, D5 |
| A2 | The caller supplies the SyftHub credential with the url4 request, as the url4 spec says (Spec H, section 31). Use only what this case needs. | D6, B2 |
| A3 | The Spaces are reachable by direct https. | The "tunnelled Space" blocker is closed. |
| A4 | Any endpoint is permitted, but only on one Syft Space. The operator configures the address of that Space. | D7, B1 |
| A5 | A Syft query is not web search. The two are independent. | D8 |
| A6 | Call form: the endpoint in the context, the query in the intent, one call for each endpoint, and url4 composition for the fan-out. | D2 |
| A7 | The result format is text. | D3 |
| A8 | No frozen copy support for now, possibly later (2026-12-05, after the exposure finding of the review round). | D9 |
| A9 | This work is a new epic. | Section 9 |
| A10 | A model call of aigateway that can hold text from the route is not cached, for the same reason as A8. The rule is for each call: only a call whose input can derive from the route. This replaces the first answer of the same day, "per run, by expression" ("in this epic now", 2026-12-07). | D14 |
| A11 | Chat history. In a chat run whose expression names the route, each model call is not cached ("let`s go with the wider/simple suggestion/solution", 2026-12-07). | D14, N7 |
| A12 | The chat calls of the `sf` Python client carry the token ("properly add the required changes for the chat workflow as well", 2026-12-08). `sf.evaluate` and a recipe object for a source stay later units. | D15 |
| A13 | A source in the `sf` client is a typed value, not a string address such as `syft://name` ("typed value", 2026-12-08). | D16.1 |
| A14 | A model takes sources with a `context=` keyword on `sf.Model` ("yeah, i like that", 2026-12-08). | D16.3 |
| A15 | The query belongs to the source. It is not the model input by default ("Most of the cases the syfthub is completely dettached and unrelated with LLM and models", 2026-12-08). | D16.1, D16.2 |
| A16 | The owner wants all uses, and the value must work with the other recipe pieces ("i want all the different uses"; "make it in a really modular way that can also be used with other modular pieces (like fanouts, synthetizer, etc)", 2026-12-08). | D16.3, D16.7 |
| A17 | A source alone is never a benchmark Candidate (2026-12-08). | D16.6 |
| A18 | Equal Hub calls for a fixed query are accepted. A benchmark that needs a different call for each Case uses the input as the query, or a recipe that makes the query (2026-12-08). | D16.2, D16.6 |
| A19 | A benchmark run with a source can be submitted to the leaderboard. It has no frozen copy for now (2026-12-08). | D16.6 |
| A20 | This work is in the epic `OME-2134` ("IT is in this epic", 2026-12-08). This replaces the last sentence of A12. The sub-issues were filed on the owner's word ("yeah, do it all"). | Section 9 |
| A21 | The call of a source alone (`fetch()`) is for tests only. A request to a source with no model is not a use of the product ("fetch is meant just for testing purposes, there`ll be no real use case where someone would use syfthub request only", 2026-12-08). | D16.7, N14 |
| A22 | For the open points N14 to N17, the owner takes the recommended version of each ("for all the 4 decisions, go with the recommented version", 2026-12-08): a recipe cannot end with a source, the route uses the last user message of an envelope as the query, a credential error stops a benchmark run at the first Case, and a block that has a source member takes `sf.Synthesize` and `sf.Concat` only. | D16.2, D16.3, D16.6 |
| A23 | The SyftHub token goes in `sf.connect("syfthub", api_key=...)`, as for a model provider. For now the client keeps it for the session and sends the header of D6 ("1 - yup", 2026-12-10). This replaces the keyword `source_tokens` of A12 and of D16. | D17.1 |
| A24 | The value of a source is one generic class, `sf.DataSource`. The provider is the first part of the id, as for a model ("2 - sf.DataSource", 2026-12-10). | D17.2 |
| A25 | The query of a source can be a model that writes it. No query templates for now ("3 - ok, accepts a model", 2026-12-10). | D17.3 |
| A26 | The query has one marker, and it always means the request of the run (the top-level request). It replaces `sf.INPUT` ("4 - her vision", 2026-12-10: the proposal of the reviewer). | D17.3 |
| A27 | A query model with no prompt gets the default prompt of the client ("for 1 and 3 points, go with the recommended version", 2026-12-10). | D17.3, N23 |
| A28 | The client refuses a stage before a source when the query of the source does not read it (same sentence, 2026-12-10). | D17.3, N22 |
| A29 | The client gets the Hub host with no Engine change: it has the default `syfthub.openmined.org` and a setting ("for point 2 - go with the alternative", 2026-12-10). | D17.1, N25 |
| A30 | The points from the build of D17 keep what the build does ("for all points, go with the recommended version", 2026-12-10): a `sf.Fanout` with a quorum, an optional member or a `sf.Gate` member makes one Hub call for each member; equal query models at one input share one call; the client keeps its copy of the URL4 walk, and one walk in the `url4` package is a follow-up item after this epic; the two rules for "a request that can read a source" stay; the small behaviors of N32 stay; hand-written URL4 text that calls the route is refused before a request when the Client has no connection. | N28 to N32 |
| A31 | The answer of A30 is also the answer for the older points that were open after the build of D16 ("yes, it covers them too", 2026-12-11). Each point keeps what the build does: the names `fetch` and `syfthub-source-v1` are final (N13); a `sf.Fanout` that has the same source value two times as a direct member is refused (N20); the forms of N22 part (a) stay permitted; the stop of a run names the credential when a credential refusal and a different failure occur together (U8, finding F5); the Engine does not check that a fleet that advertises `syfthub-source-v1` has the Space setting (U8, finding F12); the header module of the client stays in `_inference` (U10, finding F9); the Helm chart of the Engine gets no value for `URL4_CLOUD_ADVERTISED_CAPABILITIES` in this epic (U11, finding F10). | N13, N20, N22 |
| A32 | Each finding of the code review of PR `#2375` gets a fix ("yeah, do all of them", 2026-12-15). The finding about the web search cache needs no change: N8 has the reason. | D18 |

## 3. Goals and non-goals

Goals:

- One new world route that a url4 expression calls like any other route.
- The route uses `syfthub-sdk` 2.x (`AsyncHub`) in the run process.
- The caller's SyftHub token goes with the request, not in the expression text and not in a deploy
  Secret.
- The result is one text string for a model prompt.

Non-goals (later units):

- Payments, wallets, budgets above zero.
- Metadata filters (`F("published") >= ...`) and more than one endpoint in one call.
- Public-key encryption of the token, node identity, and the other parts of Spec H section 31
  (D6.3).
- A tool that a model calls by itself in the tool loop.
- Frozen copy (D9) and a result cache. A capability id was a non-goal until revision 7 (D12);
  D16.6 now needs one.

## 4. Facts that the design uses

Engine and url4 (checked in source, 2026-12-03 and 2026-12-05):

- F1. A world route is an exact-path handler: `Request(path, context, intent, params) -> str`
  (`packages/url4/src/url4/peer/_dispatch.py`). There is no prefix match. The handler gets
  resolved text, not an expression.
- F2. Engine routes are installed in code, not in `url4.toml`
  (`world/factory.py::_install_internal_routes_or_close(world, cfg)`, which has the world and
  its configuration). They are not public REST mounts. Existing names:
  `/ensemble/<feature>/v1/...` (versioned) and `/classify`, `/route-answer` (not versioned).
- F3. An unknown route fails inside the run with a permanent `endpoint_not_found`.
- F4. `ResolutionError` is transient by default. A refusal sets `permanent=True` and a code.
- F5. The world holds no caller state. Per-call state is in `RequestScope` (`request_scope.py`),
  read with `current_scope()`. For an expression run, `deadline` is `None`.
- F6. Grammar (parser run offline on 2026-12-05):
  - A bare token in the context of a route call (`endpoint-1`, `nasa/news`) is literal text. It
    is not fetched. With a slash at the start (`/nasa/news`) it is a relative URL, and url4
    fetches it.
  - Only single quotes delimit an intent. `!"Query"` parses, but the `"` marks stay in the text.
  - A one-word intent without quotes (`!Summarize`) is a job name, not a prompt.
  - Params: `/syfthub(x)!'q';limit=5`, or `/syfthub?limit=5&q=(x)!'q'`. The value can hold
    `/ , : . - _`.
  - Checked by run: a bound variable such as `$input` in a nested intent is replaced before
    the handler gets `Request.intent`. A variable that is not bound stays as literal text.
- F7. The Engine carries one thing about a caller: the verified header `X-User-Email`
  (`job_env.py::IDENTITY_HEADER_ENV`). It travels as plain text in the queue message and in the
  child environment, and `world/gateway_transport.py::_headers` forwards it to aigateway.
  `job_env.py` states an INVARIANT: "no bearer token is carried anywhere in this app".
- F8. `RunCreate` (`rest/runs_wire.py`, `extra="forbid"`) and `RunSpec` have no field for a
  header or a secret. The `sf` client sends only `User-Agent` (`_engine/identity.py`).
  Revision 6 changes this for the chat calls only (D15).
- F10. The url4 package reserves the header name `URL4-Auth-Token` for this function and defers
  it (`packages/url4/src/url4/peer/server.py` docstring;
  `docs/spec/2026-07-11-url4-package-v1-spec.md` section 13.5). No code reads it today.
- F11. Each route call takes one I/O slot of the run (`runner/fair_share.py`).
- F13. Benchmark retrieval policy (`retrieval_policy.current_retrieval_policy()`) controls web
  search for a benchmark Candidate.
- F13b. A run can be a frozen-copy capture or replay through the run route `GET /?q=` (headers
  `X-Capture` and `X-Replay-Frozen-Copy`, `rest/routes.py`) and through `POST /runs` (a flag
  for each Candidate in the body, `rest/runs_wire.py::StartBody`). Mounts refuse the headers,
  and the chat path does not use them.
- F13c. A chat request can give a url4 expression as its `model` value. The chat recipe checks
  accept it only when its last intent names a final binding such as `$model_1`
  (`chat/recipe.py::check_recipe`, checked by run). The chat message is bound to `$input`.
- F13d. `$input` is bound in a chat run and in a benchmark Candidate
  (`benchmarks/invocation.py`). For a plain expression on `GET /?q=` or `POST /runs`, no code
  was found that binds it.
- F13e. The node's default model is `[aigateway] default_route` in `url4.toml` (today
  `/anthropic/claude-haiku-4-5`), and `AIGATEWAY_MODEL` can replace it (`world/config.py`,
  `world/connector.py`).

url4 spec, Part H section 31 (design repo, branch `url4-refactor`, status "Under Active
Development"):

- F14. A credential goes in an HTTP header, outside the expression:
  `ABC-Auth-Token: <destination-node-id>:<base64-encrypted-payload>`.
- F15. The payload has `target_identity`, `target_type` (`abc_node` or `http_source`),
  `credential_type`, `credential_value`, `rid`, `timestamp`, `sender_identity`.
- F16. A node that can read an `http_source` token holds it and attaches it only when it resolves
  the source whose host is `target_identity`. It does not log the value, it does not use plain
  `http`, and it records only `credential_used` and `credential_type`.
- F17. The spec encrypts the payload to the public key of the destination node. Node identity and
  keys (section 33) are open questions in the spec.

SyftHub SDK (`/Users/junior/workspace/syfthub`, commit 1517ed3):

- F18. `syfthub-sdk` 2.0.0rc1 is a pre-release on PyPI. It needs Python >= 3.11, `httpx` and
  `pydantic`. The Engine already has both.
- F19. `AsyncHub(url, token=...)` takes a personal access token. Without a token, a search raises
  `AuthError`. There is no guest path.
- F20. The SDK reads the source from the Hub, gets a 60 s satellite token from the Hub, and then
  calls the Space directly (`POST {space}/api/v1/endpoints/{slug}/query`).
  `Source.space_url` is the Space origin that the Hub gives.
- F21. The SDK's own HTTP client follows redirects. `Options.http_client` lets the caller inject
  a client.
- F22. The SDK has no total time limit for a search. It reads wallet balances for a paid source
  even with `budget=0`.

Hosted fleets (OpenMined/infrastructure, read on 2026-12-03):

- F23. Namespace `sf-fusion` is default-deny for egress. Runner pods may reach only aigateway,
  NATS, the API server, Garage and OTLP. Tavily is off on dev, staging and prod, so no hosted
  runner has called an outside service.

## 5. Design

### D1. One route: `/syfthub`

One exact path (F1), installed with the other internal routes (F2). It is not a public REST mount.
It is reachable from each surface that runs an expression.

### D2. Call contract

The route is an ordinary url4 endpoint: text in, text out. It knows nothing about the steps
before or after it.

- `context`: one source id, `owner/slug`. The handler removes white space at the two ends and
  then accepts only `[A-Za-z0-9._-]+/[A-Za-z0-9._-]+`. Two sources in one call arrive as one
  text with a line break, so the same check refuses them. The owner part and the slug part
  cannot be `.` or `..` (added on 2026-12-06 from the build review: the HTTP client resolves
  such a part, and the request then goes to a different Hub path).
- `intent`: the query text. White space at the two ends is removed. An empty query is refused.
- `params`: `limit` only (1 to 20, default 5), as `;limit=5` after the intent. An unknown param
  is refused.
- One endpoint for each call. The expression makes the fan-out. url4 runs sibling calls at the
  same time, and each call takes one I/O slot (F11).

Because the two inputs are plain text, each of them can be literal text, a variable, or the
output of a different step. All these forms were run with the url4 package and a test handler
(2026-12-05):

| Use | Expression | Result |
|---|---|---|
| Alone | `/syfthub(nasa/news)!'what happened'` | the documents as text |
| With a limit | `/syfthub(nasa/news)!'what happened';limit=3` | the handler gets `limit` = `3` |
| Query from the run input | `/syfthub(nasa/news)!'$input'` | the input text is the query |
| The owner's example: gather, then the default model | `(/syfthub(nasa/news)!'$input', /syfthub(esa/news)!'$input')!'Summarize'` | url4 sends the two results and the instruction to the node's default model |
| Gather, then a selected model | `/m(/syfthub(nasa/news)!'$input', /syfthub(esa/news)!'$input')!'Summarize'` | `/m` gets the two results as its context |
| The same in a chat request | `(model_1:0.0:/m(/syfthub(nasa/news)!'$input', /syfthub(esa/news)!'$input')!'Answer from the documents: $input')!'$model_1'` | the form that the chat recipe checks accept (F13c) |
| Query from a different step | `(q:0.0:/m(...)!'rewrite', d:0.0:/syfthub(nasa/news)!'$q')!'$d'` | the output of `q` is the query; `q` runs first |
| Source from a different step | `(s:0.0:/m(...)!'pick', d:0.0:/syfthub($s)!'query')!'$d'` | the output of `s` is the source id |

A query can contain commas, parentheses, `?`, `$5` and an apostrophe written as `\'` (run).

How the owner's example runs (checked by run). url4 calls the two endpoints at the same time.
Then it calls the node's default model one time with this text. In the Engine, the default
model comes from the world configuration (F13e).

```
[Response 1]
<documents of nasa/news>

[Response 2]
<documents of esa/news>

[Instruction]
Summarize
```

Rules of url4 itself that the README section must show (all checked by run; they are not
special to this route):

1. Only single quotes delimit an intent. With double quotes, the quote marks go into the query
   and into the instruction.
2. A group with an instruction, `(x, y)!'instruction'`, calls the default model with the results
   of its sources. The sources need no names, and the instruction needs no `$a` or `$b`. A name
   in the instruction is replaced too, so the documents are then in the prompt two times.
3. A source with weight `0.0` (`a:0.0:...`) is different: the group is then only a text
   template, and no model is called. This form is for steps that pass a value to a later step
   (the last two rows of the table).
4. `$input` is replaced only when the entry point gives the run an input: a chat request and a
   benchmark Candidate do (F13d). On `GET /?q=` and on a plain expression in `POST /runs`, the
   query must be literal text, or the route gets the literal text `$input`.
5. The chat endpoint accepts an expression only in its recipe form (F13c, the chat row of the
   table). It refuses the plain forms of the other rows.
6. A failed call fails the full expression. With `;optional` on a source, the default model
   gets only the results of the other sources.
7. url4 does not try again by default. `;retry=N` on a source adds N tries for a transient
   error.

### D3. Result string

- Numbered blocks, one for each document, best score first: `[n] (owner/slug) <title>`, then
  `URL:` and `Published:` lines when the metadata has them, then the content.
- No documents is not an error. The result is one line: `No documents found in owner/slug.`
- `title`, `url` and `published` are common metadata keys, but the SDK defines no standard.
  The route prints each of them only when it is present and is text.
- Size cap: 32768 bytes, a constant. The existing helper
  `world/web_tools.py::truncate_tool_result` cuts the end of the text and adds its mark. The
  best documents are first, so the cut removes the weakest ones.
- The same Space reply gives the same bytes. The order is the SDK's order.

### D4. Failure rules

| Situation | Result |
|---|---|
| Source id not in the `owner/slug` form, empty query, unknown param, `limit` out of range | permanent `syfthub_request_invalid` |
| Capture run or replay run (D9) | permanent `syfthub_frozen_copy_unsupported` |
| The operator did not configure the Space address (D7) | permanent `syfthub_unconfigured` |
| The request has no credential for the Hub host (D6) | permanent `syfthub_credential_missing` |
| The Hub refuses the token (SDK `AuthError`) | permanent `syfthub_credential_refused` |
| Source not found, not on the configured Space, access denied, or not free | permanent `syfthub_source_unavailable`, with the reason |
| Hub or Space network failure, rate limit, server error, or the time limit passed | transient `syfthub_unavailable` |

- The checks run in the order of the table, and the first that fails gives the result.
- For a failed source row, the SDK already says if the failure is retryable. The route uses that
  and does not keep its own list.
- No documents is a success (D3), not an error.
- No error text, log line, span or frame contains the token.
- Known SDK gap: a Hub 403 for a private source and a Hub 5xx give the same exception type. The
  plan must find a safe way to tell them apart, or report the two as transient.

### D5. Code shape

- One module in `world/` imports `syfthub`. No new layering rule: one module is simple to keep
  in review.
- No Protocol port in v1. WHY: the port was for the aigateway alternative, which the owner
  refused (A1). The web-search code has the same shape (one module, no port).
- One `AsyncHub` for each call, opened and closed in the call. WHY: the token belongs to the
  caller, and the world holds no caller state (F5).
- The route is installed where the world and its configuration are in reach (F2), as the
  Router steps are.
- One HTTP client, owned by the world and closed in the world's `aclose`, is injected into each
  `AsyncHub` (the SDK does not close an injected client). Its timeouts apply, because the SDK
  ignores `Options.timeout` for an injected client.
- INVARIANT: the adapter always gives the SDK the Hub URL and a token that is not empty. WHY:
  with no token, the SDK reads `SYFTHUB_TOKEN` and `SYFTHUB_URL` from the process environment.
  That would be a silent service token.
- INVARIANT: the Engine never caches the result. The result depends on the caller's token, and
  the token is not in the expression. (url4 does not cache identical calls: checked by run.)
- Cost for each call: five HTTP calls (source read, identity read, a second source read by the
  SDK, satellite token, query).

### D6. Credential: a header beside the expression

D6.1 Where. The token goes in an HTTP header of the request that carries the expression. It does
not go in the expression text. WHY: the expression text is stored in the Run row, the run
environment, logs, frames and cache keys. The url4 spec says the same (F14).

D6.2 Header (the part of section 31 that this case needs):

```
URL4-Auth-Token: <target_identity>:<base64url(JSON payload)>
```

```json
{"target_identity": "syfthub.openmined.org", "target_type": "http_source",
 "credential_type": "Bearer", "credential_value": "<SyftHub personal access token>"}
```

The name `URL4-Auth-Token` is the one that the url4 package reserves (F10). Spec H calls it
`ABC-Auth-Token`. The owner accepted this form on 2026-12-05.

D6.3 Not in v1, and why:

- Public-key encryption of the payload: no node has a key pair today (F17). TLS protects the
  request, and the Engine is the only node in this flow.
- `rid` binding: the Engine gives the run id after it gets the request.
- The 300 s time window: a queued run can start later than that.
- Forwarding to child nodes, `abc_node` tokens, `sender_identity`: this flow has no child node.

The header shape stays the same when encryption comes: the payload becomes ciphertext.

D6.4 Engine rules (F16):

- v1 accepts one `URL4-Auth-Token` header with one entry. A request with the header two times
  is refused.
- The host before the `:` and `target_identity` in the payload must be the same (letter case
  is ignored). v1 accepts only `target_type: "http_source"` and `credential_type: "Bearer"`.
- A header that breaks these rules, or is larger than 8 KiB, is refused at the REST boundary
  with 400 `malformed_header` (the existing code for a bad header). The chat path gives the
  same refusal in its own error form.
- The Engine carries the header whenever it is present. It does not look in the expression for
  a `/syfthub` call.
- The `/syfthub` route uses the credential only when its host is the host of the configured
  Hub URL, and sends it only to that host. If the host is different, the route reports
  `syfthub_credential_missing`.
- The Engine never forwards it to aigateway and never logs it.
- A test proves that the token is not in a log, a frame, a span, or a response of the run API.

D6.5 The path in the Engine. One reader at the REST boundary parses the header. A new field
`RequestScope.source_credentials` (host to credential), separate from `identity_headers` (F7),
carries it to the handler. In the run child, the scope is built from the run environment, as
for the email (`job_env.py`, `runner/main.py::request_scope_from_env`).
Revision 9: the token is in the Run row only until the Run ends (D18.3).

- Why the control plane has a part: it is the HTTP server. The runner pulls work from the queue
  and never sees the HTTP request. Today the control plane drops each header except
  `X-User-Email`. So it must read the new header and put it in the queue message.
- Each entry point that starts a run reads the header (owner decisions P2, P3):

  | Entry point | Handler | Run row |
  |---|---|---|
  | The run route, `GET /?q=` | `rest/routes.py` | no |
  | A direct route call (a mount) | `rest/mounts.py` | no |
  | The chat path, `/v1/chat/completions` | `rest/chat_completions.py` | no |
  | `POST /runs` (benchmark evals, the `sf` client) | `rest/runs.py` | yes |

- The first three put the run in the queue themselves, through the same schedule call. There is
  no database change for them.
- `POST /runs` writes only a Run row. A RunDriver starts each Candidate later from that row,
  possibly after a restart or on a different replica. So the token must be in the row: one new
  nullable column with a migration. The column holds the value as plain text. One value serves
  all Candidates of the Run. The value is written when the Run is made: a second `POST /runs`
  with the same client key does not change it. It stays until the Run row expires.
- The value is plain text in each place: the Run row, the queue message and the child
  environment (owner decision, 2026-12-05, N5). There is no seal, no key and no new Secret.
  Accepted cost: the token is readable in the database and its backups, in the queue storage
  until the ack, and in the environment of the run child.
- Local mode uses the same handlers with an in-process runner, so the same rules apply.
- The hosted Engine has one job runner (the queue). The plan must confirm that a per-run value
  does not stay in a warm child or in the worker environment after the run
  (`worker/warm_pool.py`).

This changes the INVARIANT of F7 ("no bearer token is carried anywhere in this app"). The owner's
decision A2 is the reason, and the `job_env.py` text must say so.

### D7. One permitted Space

- Two settings: the Hub URL (default: the public Hub) and the one permitted Space origin.
  Without the Space origin, the route refuses with `syfthub_unconfigured`. The two must be
  https, except in local mode. The plan selects the setting names in the Engine's own style, so
  that they are not the SDK's environment names (D5).
- The rule is in the HTTP client: it refuses each request that does not go to the Hub origin or
  to the configured Space origin, and it does not follow redirects (F21). WHY in the client: the
  SDK reads the source from the Hub two times, and the publisher controls the Space address. A
  check on the first read only can be passed and then changed. The client rule covers each call.
- The Space origin setting is the only switch of the route. The route does not read the world's
  `allow_outbound` setting, which controls the fetch of URL sources by url4.
- Before the search, the adapter reads the source one time. It refuses a source on a different
  Space or a source that is not free, with a clear reason (D4, D11).

### D8. Benchmarks

The route does not read the web-search retrieval policy (A5, F13). Result: in a benchmark
Candidate, the route runs also when the benchmark forbids web search, and Case text can go to the
Space. A benchmark that needs a rule for Syft sources gets its own policy field in a later unit.

### D9. Frozen copy: not in v1

- The route refuses in a capture run and in a replay run, with a permanent
  `syfthub_frozen_copy_unsupported`, before any call to the Hub. A replay never calls the live
  service.
- WHY (owner decision A8): aigateway lets any signed-in account replay a sealed copy if it has
  the copy id (frozen copy design, Q16). A captured result would make the documents of a
  private source readable with no SyftHub token.
- F13b gives the two ways in which a run can be a capture or a replay.

### D10. Time, slots and cancel

- One I/O slot for each call (F11).
- Total time limit 45 s, a constant, with `asyncio.timeout`, because the SDK has none (F22) and an expression
  run has no deadline (F5). SDK retry: 2 attempts. The SDK starts no background task, so a
  cancel leaves nothing behind (read in the SDK).
- `CancelledError` is not caught.

### D11. No payment

The adapter refuses a source that is not free before the search (`Source.free`). For a free
source, the SDK makes no wallet call (checked by run with `FakeHub`). WHY the check is
necessary: for a paid source, the SDK can pay from the caller's wallet with the caller's token.
The route records no cost, and the run cost stays exact, as for the combine route.
Revision 9: the check of `Source.free` is not sufficient, and the client of the route refuses
the pay route of the Hub (D18.1).

### D12. Configuration

- Two environment settings: the Hub URL and the Space origin (D7). The time limit and the size
  cap are constants. No `url4.toml` table.
- No other list needs an entry for the route: submit-time admission ignores a route that is not
  a model id (read in `scheduling.py` and `catalog/admission.py`).
- No capability id in v1. WHY: nothing reads it until the `sf` client has a node for the route.

### D13. Dependency

`syfthub-sdk==2.0.0rc1`, exact pin (F18). Tests use the SDK's in-memory `FakeHub`. No test calls
a live Hub.

### D14. No shared cache for a call that can hold text of the route

- Rule. A model call whose input can derive from `/syfthub` goes to aigateway with
  `cache: {"use-cache": false}`. aigateway then does not read the cache and does not write to
  it. This is also the result when the caller asked for the cache
  (`Cache-Control: url4-use-cache`, or `use_cache: true` on `POST /runs`). Each other model
  call of the run keeps the cache policy of the run.
- WHY (owner decision A10): the cache key of aigateway has no caller in it, the rows do not
  expire, and each signed-in account can list the stored answers (`GET /v1/cache/entries`, the
  community cache). A stored model answer that was made from the documents of a private source
  would be readable with no SyftHub token. This is the exposure of D9, and here no id is
  necessary.
- Which calls. The input of a call can derive from the route when one of these is true:
  1. A value that the call receives (its context, its intent, a named value) is the result of
     the route, or the result of a step that received such a value. This continues for each
     later step, because the answer of a model that read the documents can repeat them. The
     reduce step of a fan-out receives each branch, so the rule applies to it when it applies
     to one branch.
  2. The code that started the run of the call had the route in its own label at that time.
     Example: a handler that evaluates one expression, and then a second expression that it
     makes from the first result (the benchmark Candidate route is such a handler).
  3. The call is made by the code of a handler, after a run under that handler called the
     route.
- Which calls are not in the rule: a call before the route in the data flow (a step that
  rewrites the question), a call in a branch that does not read the documents, and a call in
  a different row of an iteration. This is the same at the top level of an expression and in
  a run that a handler starts.
- How, in url4 (`packages/url4`, module `url4.dag.upstream`). The graph of an expression has
  the inputs of each step as explicit edges. The executor keeps, for each step, the set of
  endpoint paths that its result can derive from: the sets of its inputs, plus the paths that
  were called while it resolved. While a step resolves, its set is bound for the handler, and
  `url4.current_upstream_routes()` reads it. A node records the path of an endpoint
  immediately before it calls the handler, in the two places that call a handler
  (`peer/_inprocess.py`, `peer/_dispatch.py`).
  - A run that a step starts (a row, a fragment, an expression that a handler evaluates) reads
    the label of that step one time, when the run starts. WHY one time: two rows, or two
    branches of a nested run, give no text to each other. A read at each call would give one
    branch the routes of a different branch that called first, and the result would depend on
    timing.
  - A handler that is called with no step around it (a direct mount call, the chat turn route)
    gets a label of its own for the time of the call.
  - url4 fetches some lists before the run starts (a list whose row body has an image source
    or a PDF source) and gives the kept text to a later step. url4 keeps the routes of that
    fetch with the text, and the step that takes the text gets them.
  - INVARIANT: for text that stays in one process, the set can be too wide, and it is never
    too narrow. A route call that fails also labels its step.
  - Where the set is too wide: a handler that evaluates expressions one after the other. A
    later expression gets the routes of the earlier ones, because the handler's code can move
    text between them.
  - INVARIANT: no label goes to a different node or comes back from one. v1 refuses a call to
    a remote node from a node run, so this case does not occur in the Engine.
  - The label is general: it holds each endpoint path, not only `/syfthub`. url4 knows nothing
    about SyftHub.
- How, in the Engine. `world/source_flow.follows_private_source()` is the one function that
  reads the label, and the one place that names the route for this rule. One place calls it:
  `world/gateway_transport._post_completion`, the one function that sends each chat call. It
  adds the opt-out only for the path `/v1/chat/completions`.
- What does not change:
  - The web search cache (the Tavily retrieval cache of aigateway). Its key has the caller's
    account (aigateway decision Q30), and the community cache list does not show its rows.
    Thus one account cannot read the search result of a different account, and the rule does
    not include it (N8).
  - A replay call. It asks a frozen copy and not the cache, and its body must stay the same.
    D9 refuses the route in a capture run and in a replay run.
  - A classification call. aigateway does not cache that route, and it refuses a `cache`
    field there.
  - A direct mount call of a model. Its text comes from the caller, and `/syfthub` is not a
    mount.
- The chat rule (owner decision A11). The label is for one run. A chat caller sends the
  history again on each turn, and an earlier answer in the history can repeat the documents.
  That text comes in as the text of the caller, so it has no label. Thus, in a chat turn whose
  recipe names the route, EACH model call skips the cache, also a call before the route or
  beside it.
  - Where: the handler of the chat turn route (`world/chat_turn.py`) opens
    `source_flow.private_source_turn(recipe)` around the evaluation.
    `follows_private_source()` is true inside it.
  - How the recipe is read: with the walker of `benchmarks/expression_routes.py`
    (`relative_references`). It finds a literal route name at any depth: in a context, in an
    iteration body, and in an expression that is carried as text.
  - A data reference whose path has a `$` (`/$x`, for example) counts as the route. url4 fills
    in that path at run time, so it can call the route, and the text does not say which route
    it is (design review, proven by a run). The cost: a chat recipe with such a reference
    has the cache off for each call, also when it never calls the route.
  - A recipe that the walker cannot read gets the wide answer: each call is off.
  - The rule is for the route of this Engine. A call to a remote node (`url4://host/...`) has
    no label and is not in the rule.
  - A run that is not a chat turn does not change.
- Limit: the chat rule reads the recipe of the current turn only. If a caller uses the route
  in one turn and then sends the same history with a recipe that does not name the route, the
  calls of the second turn use the cache. The Engine cannot know where the text of a caller
  came from. The same is true for text that a caller pastes into a run that is not a chat run.
- Cost: only the calls of the rule miss the cache. Outside a chat turn, a step before the route
  or beside it can still get a cache hit.
- The stored value does not change: a Candidate row keeps the `use_cache` value of the caller.
  The cache result of each call shows the bypass.
- No aigateway change. No new error code.
- History: revision 4 of this spec had the rule for each run (the scheduling step turned the
  cache off when the expression named the route, and the route refused a run with the cache
  on, code `syfthub_request_cache_unsupported`). Revision 5 removes that rule and that code.

### D15. The chat calls of the `sf` client carry the token

Revision 8: D17.1 replaces the keyword `source_tokens` of this section with `sf.connect`. The
wire, the errors and the dependency mirror of this section stay.

Owner decision A12 (2026-12-08). Before this revision, a user of the `sf` client could send a
recipe that names `/syfthub`, but the client had no way to send the header of D6. The call then
failed with `syfthub_credential_missing`.

- **Interface.** `client.chat.completions.create` (of `sf.Client` and `sf.AsyncClient`) and
  `sf.chat.completions.create` accept one new keyword, `source_tokens`. Its value is a dict with
  one entry, `{host: token}`: the host of the Hub and the caller's token for it. `None` (the
  default) and an empty dict send no header.
- **Wire.** The client makes the header of D6 from the entry:
  `URL4-Auth-Token: <host>:<base64url JSON>`, with the four payload keys of D6.2 and no padding.
  The header goes with each try of the call, because each try is a new request. The token is
  never in the request body and never in the recipe text.
- **Checks in the client.** The client checks only what it needs to make a well-formed value:
  the value is a dict, it has one entry, the key is a host (no scheme, no path, no space), and
  the token is text that is not blank. A wrong value raises `TypeError` or `ValueError` before a
  request, and the error text has no part of the token. The Engine stays the authority for the
  header (D6): the client has no copy of its other rules, for example the size limit.
- **Where the token is in the client.** In the call object for the time of the call, and out of
  its text form. The client does not log it, does not write it to disk and sends no analytics
  event for a chat call. These are the rules that the chat calls already have for the sign-in
  token.
- **Errors.** No change in the Engine. The chat path already keeps the code of a failed route
  call: status 502, the `syfthub_*` code and `x-should-retry: false` (SC-35 pins this). The
  client turns it into `ExecutionError` with that code. A header that the Engine refuses gives
  `400 malformed_header`, and the client raises `PlanningError`.
- **Not in D15.**
  - `recipe.chat` does not take the keyword. A recipe object has no step for a source, so the
    token has no use there. The recipe is URL4 text until a source step exists.
  - `sf.evaluate` does not take the keyword. A benchmark run with a source needs a recipe
    object for the source and the token on `POST /runs` from the client. This is a later unit.
  - `chat.endpoint()` does not change. A caller that uses a different OpenAI client adds the
    header by hand, as before. Revision 9: D18.6 replaces this rule.
  - Revision 7: D16 designs the two parts above (`recipe.chat` and `sf.evaluate`).
  - The client does not refuse a plain `http` Engine address for a call with a token. The owner
    rule "no unasked hardening" applies. The token is plain text on each hop of D6 by decision.
- **Dependency mirror.** The wheel of the client bundles the Engine, and `pip` reads only the
  `[runtime]` extra of the client. Thus the extra has a copy of the pin `syfthub-sdk==2.0.0rc1`
  (D13). Without it, a local Engine from `screamingface[runtime]` cannot start. The dev group
  of the client has the same pin, because five client tests run Engine code. This gap was in
  revisions 3 to 5; the gates of the client found it.

### D16. A source in the recipes of the `sf` client, and a benchmark run with a source

Revision 8: D17 replaces the name `sf.SyftHub` (D17.2), the marker `sf.INPUT` (D17.3) and the
keyword `source_tokens` (D17.1). The positions of D16.3, the metadata, the benchmark rules of
D16.6 and the compiled forms stay.

Owner decisions A13 to A22 (2026-12-08). APPROVED by the owner on 2026-12-08 ("do it").
The names `sf.SyftHub`, `sf.INPUT`, `fetch` and the capability id are working names (N13).

Before this revision, a user of the `sf` client could use a source only in a chat call, and only
with a recipe in URL4 text (D15). A recipe object had no piece for a source, and `sf.evaluate`
sent no token (R4). A benchmark could not measure a recipe that reads a source.

**Facts for D16** (read or run on 2026-12-08, all offline):

- F24. Client compiler. A recipe has model leaves only: the compiler refuses each other leaf
  (`_evaluation/candidate.py`). Each occurrence of a value gets its own binding (`model_1`,
  `model_2`); the compiler has no memo. The emitted forms (run): a member is
  `model_1:0.0:/route($input)!'prompt'`, a pipeline stage reads `($model_1)`, and the writer of
  a block gets `{input: '$input', outputs: {member_1: '$model_1', member_2: '$model_2'}}`. A
  `Pipeline` that is a `Fanout` member is made flat, and the member slot reads its last stage.
- F25. Engine and recipe structure. The Engine does not read the `_sf_recipe` block and has
  no rule that a member is a model call (search of the Engine source). Each model call goes
  through one reader (`world/connector.py::_native_messages`): a context that is a Fusion object
  (`input` and `outputs`) is not tied to a binding name. For a text Case, the model gets the
  context text as written. For a Case with pictures, the model gets the messages of the Case
  (read, not run).
- F26. url4 (run with test handlers). A named source with weight `0.0` that two calls read
  runs one time. The label of D14 follows a `$name` reference: a model that reads `$source_1`
  has `/syfthub` in its label, and a model beside it does not. A chain
  `q -> /syfthub(...)!'$q' -> model` runs in that order, and the last model has the label.
- F27. Chat. The chat recipe checks accept a recipe whose source is a named binding at the
  root (run of `check_recipe`), and the chat rule of D14 finds the route in that form (run of
  `_names_the_route`).
- F28. `$input` is not always plain text. In a chat run it is the candidate-input envelope
  of the full conversation, as JSON (`chat/views.py::text_view`, bound in
  `world/chat_turn.py`). In a benchmark, a Case with chat messages or pictures is an envelope
  also. Thus the chat form of D2, `/syfthub(nasa/news)!'$input'`, sends that JSON to the Hub as
  the query (read, not run). F13c says "The chat message is bound to `$input`"; that sentence
  is not exact.
- F29. `POST /runs` from the client. The request has a JSON body and no header of the caller
  (`_engine/runs.py`). A header for one `sf.evaluate` call must go through
  `Client.evaluate` -> `evaluate_sync` / `evaluate_async` -> `register_run` -> `RunClient.register`
  -> `runs.create_sync` / `create_async`. The follow calls (WebSocket, `GET /runs/{id}`) need
  no header, because the Engine has the token in the Run row (D6.5).
- F30. Leaderboard. A submission sends the Candidate URL4 text as it is, the score, the
  model list and counts. It sends no answers and no documents. A capture is not necessary for
  a submission. The client refuses one type of run before a request (a run on selected Cases,
  `_scoreboard/leaderboards.py`); this is the pattern for a refusal.
- F31. Capabilities. The Engine has a closed set of ids (`config.py`,
  `RECOGNIZED_CAPABILITY_IDS`), and the operator advertises ids with a setting. The client
  reads `GET /v1/capabilities` and asks for an id only for a Router today
  (`_evaluation/capability_requirements.py`).
- F32. A plain expression from the client. The client has no call that sends a free
  expression. It has a helper for the run route `GET /?q=` (`_engine/root_get.py`), which only
  the inline Router uses. The Engine test `test_a_local_run_answers_the_documents_with_the_header`
  shows that `GET /?q=/syfthub(...)!'...'` with the token header gives the documents.
- F33. NOT verified: what a failed source call does to a Case and to the run (the error
  goes up as `CandidateExecutionError` with its code; the next step was not read). NOT
  verified: that the model call of a judge has the label of D14 when the Candidate answer was
  made from source text. A reading of `url4/dag/upstream.py` says that a grading run that
  starts outside the step of the Candidate has no label.

#### D16.1 The source value

- `sf.SyftHub(source, *, query, limit=5, name=None, optional=False)`. A frozen value, as each
  recipe piece is. It is a leaf recipe of the same type as `sf.Model`: where the client
  accepts "a route string or a recipe", it can accept a source (D16.3 gives the limits of v1).
- `source` is the source id, `owner/slug` (D2). The client checks only that the id is
  well-formed. The Engine stays the authority.
- `query` has no default (A15). It is one of two things: text of the user that is not blank,
  or the marker `sf.INPUT`.
- `limit` is 1 to 20, as in D2. `optional=True` is for a source that is a `Fanout` member, as
  for a model.
- The value holds no token and no Hub address. The Hub and the Space are settings of the
  Engine (D7).

#### D16.2 The query

- **Text of the user.** The call has the same query each time. In a benchmark run, each Case
  then makes an equal Hub call. The owner accepts this (A18). v1 has no result cache.
- **`sf.INPUT`.** It means "the text that this step gets", as for each other step. At the
  start of a recipe that is the request input: in a benchmark run, the Case input. After a
  stage of a `Pipeline`, it is the output of that stage. For a `Fanout` member, it is the input
  of the block. For a source in `context=`, it is the input of the model.
- **A query that a model writes** needs no new part: `sf.Model(...) >> sf.SyftHub(..., query=sf.INPUT)`.
- **Text of the user stays text.** A `$` in the query text of the user must not become a url4
  variable. The plan uses the rule that the client has for a prompt (section 11).
- **Envelope rule (new, in the route; N15, accepted by A22).** When the query text is a candidate-input envelope
  (F28), the route uses the text of the last user message as the query. An envelope with no
  user text is refused with `syfthub_request_invalid`. WHY: without this rule the Hub gets
  JSON, and for a Case with a picture it gets the picture as base64 text. The rule also
  repairs the chat form of D2.

#### D16.3 Where a source can be (v1)

One compiled form for each position: a named call with weight `0.0`,
`source_N:0.0:/syfthub(owner/slug)!'<query>';limit=L`. A later call reads `$source_N`. This is
rule 3 of D2, and F26 and F27 show that it runs and that the rules of D14 follow it.

| Position | v1 | Compiled form, and notes |
|---|---|---|
| Member of `sf.Fanout` | Yes | The slot of the member reads `$source_N`. `optional=True` works as for a model. |
| Block that has a source member, closed by `sf.Synthesize` | Yes | The writer gets `{input, outputs}` with the documents in the slot of the member (F24). No Engine change (F25). |
| The same block with `sf.Concat` before the writer | Yes | The writer gets the joined text. |
| The same block with each other step (`sf.Vote`, `sf.Median`, `sf.Mean`, `sf.Rank`, `sf.Filter`, `sf.First`, `sf.Merge`, `sf.Judge`) | Refused | These steps compare or score model answers, and the combine route was made for model members. `sf.Filter` with `sf.matches` is the first to open after a check (N17). |
| `signals=` on a `Fanout` that has a source member | Refused | A source has no log probabilities and no cost. |
| Stage of a `sf.Pipeline`, not the last | Yes | The next stage reads `$source_N`. A model stage after a source gets the documents as its input, and not the request input. |
| Last stage of a recipe | Refused | N14, closed by A22. The answer of a recipe comes from a model step or a block. |
| `context=[...]` of `sf.Model` | Yes | See below. |
| Writer of `sf.Synthesize`, model of `sf.Judge`, selector of a Gate, a Cascade or a Router | Refused | These places need a model. |
| Inside a Gate, a Cascade, a Router, a corrective loop | Refused | Later. Their compiled forms were not checked with a call that is not a model. |
| Alone, with no model | For tests only | `fetch()`, D16.7. Not a use of the product (A21), and not a benchmark Candidate (A17). |

- **`context=` on `sf.Model` (A14).** A list of one or more source values. The model call gets
  the Fusion object of F24 as its context: `{input: '<the input of the model>', outputs:
  {member_1: '$source_1', ...}}`. The model keeps its own prompt and its kind `model`. The
  Engine needs no change for this form (F25). v1 permits a model with `context=` as the full
  recipe, as a stage of a `Pipeline`, and as a `Fanout` member. v1 refuses it as a writer, a
  judge or a selector: put the source in the `Fanout` there.
- **One call for one value.** Two source values that are equal and that get the same input
  compile to one binding, so the Engine makes one Hub call for them in each run of the
  expression (F26). This is new in the compiler (F24), and only for a source.
  - Found in the build (2026-12-08). The same source value as a direct member of one
    `Fanout` and in the `context` of a model member of that `Fanout` is permitted and makes
    one call: the writer gets the documents and the answer of the model made from them.
  - Found in the build (2026-12-08), point N20. The same source value two times as a direct
    member of one `Fanout` is refused at compile time with a sentence that names the rule. The
    two members give one call, and one call cannot fill two member places of a block.
- **`sf.Fanout(prompt=...)`** keeps its rule: it refuses a member that is not a model.
- Each refusal of this table is an error of the client at build time or at compile time,
  before a request, with a sentence that names the piece and the position.

#### D16.4 Metadata, kinds and results

- The `_sf_recipe` block gets one new node kind, `source`, with the source id, the query (text
  or the marker) and the limit, and a model node can have a `context` list. The reader of the
  client stays closed: it must know the new kind to rebuild, render and check a recipe. The
  plan decides if the schema id changes.
- No new Candidate kind (A17). The model list of a Candidate has model routes only. The route
  is not in the model check before a run and not in the model list of a leaderboard entry.
- A source member has no model, no usage and no cost (D11). The results, the report and the
  cards show it as a source with its id, and not as a model with missing numbers.

#### D16.5 The token

- `sf.evaluate` (of `sf.Client`, `sf.AsyncClient` and the module), `recipe.chat` and `fetch()`
  accept `source_tokens`, with the value rules and the header function of D15.
- For `sf.evaluate`, the header goes on `POST /runs` only, on each try of that request
  (F29). The token is not in the request body, the Candidate, the run records of the
  client, or a file that the client saves. The follow calls send no token.
- A detached run needs nothing more: the Engine keeps the token in the Run row (D6.5). R3
  applies: the token must be valid for the full run.
- A recipe that has a source and a call with no `source_tokens`: the client raises
  `ValueError` before a request. WHY: each Case would fail with `syfthub_credential_missing`
  after the run has started.

#### D16.6 A benchmark run with a source

- **Capability id.** The Engine gets one new id in its closed set (working name
  `syfthub-source-v1`). The operator advertises it together with the Space setting of D7. The
  client asks for it when a recipe has a source, for `sf.evaluate`, `recipe.chat` and
  `fetch()`, and refuses before a request when the Engine does not advertise it. This replaces
  the line "No capability id in v1" of D12. A chat call with URL4 text (D15) has no check, as
  before.
- **Refused before a request:** a source alone as the Candidate (A17), `capture=True`, and a
  replay with a recipe that has a source (D9: the route refuses them for each call).
- **Not refused:** a benchmark that forbids web search (D8), and the default run with no
  capture.
- **Cache and cost.** D14 applies with no change for the calls of the Candidate: each model
  call after a source is not cached and is paid in full. Requirement for the judge: a judge
  call that reads an answer made from source text must not use the shared cache, for the
  reason of A10. F33 says that this is not verified. `OME-2155` starts with a test for it,
  and adds the Engine change if the test fails.
- **A failed source call.** Requirement: the Case is an error with the code of the route, and
  not a wrong answer. A credential error (`syfthub_credential_missing`,
  `syfthub_credential_refused`) stops the run at the first Case (N16, A22), because it is the
  same for each Case. F33: how the Engine does this today is not verified. The plan reads how
  the Engine stops a run for a refused provider key, and uses that way.
- **Leaderboard (A19).** The client does not refuse a submission. The entry has the Candidate
  URL4 text, which shows the source id and the query. It has no token, no documents and no
  frozen copy. Other accounts cannot replay it, and cannot run it again without access to the
  source.
- **Where the answers are.** The answers made from documents are in the results of the Run,
  which only the owner of the Run reads (`rest/runs_boundary.py::request_owner`), and in the
  result file that the client saves on the user's disk, as for each run.

#### D16.7 The source alone: `fetch()`, for tests only

- Owner decision A21. `fetch()` lets a user check a source id, a query and a token before a
  paid run. It is not a use of the product: no real workflow asks a source with no model. Thus
  v1 keeps it small: it gives text, the docs name it only as a check, and it gets no option
  that a recipe does not need.
- One call that gives the documents as text, with no model. The client sends one request to
  the run route, `GET /?q=/syfthub(owner/slug)!'<query>';limit=L`, with the token header
  (F32). It is one Run with no model cost. No retry.
- A source with `query=sf.INPUT` has no input here, so `fetch()` refuses it.
- A refusal of the route raises the error of the client with the code of the route. The plan
  maps the status of the run route to the error classes.
- The plan selects where the call is (on the value, in the pattern of `recipe.chat`, and on
  the client object).

#### D16.8 `recipe.chat`

- `recipe.chat.completions.create` accepts `source_tokens`. The compile is the same as for
  `sf.evaluate` (F24), and the Engine accepts the form (F27).
- The chat rule of D14 applies: each model call of the turn is not cached.
- `sf.INPUT` in a chat call is the conversation. With the envelope rule of D16.2, the query is
  the last user message.

#### Not in D16

- A source alone as a benchmark Candidate (A17).
- A query template with text around the input.
- A string address for a source (A13), and other types of source.
- One Hub call for a full run, and a result cache (A18).
- Frozen copy of Syft results (D9).
- The refused positions of the table in D16.3.

#### Landings

Two landings, each with its sub-issue under `OME-2134` (A20):

- Engine, `OME-2155`: the tests of a benchmark Candidate with a source in each compiled form,
  the capability id, the envelope rule of D16.2, the judge and failure requirements of D16.6.
- Client, `OME-2156`: the value, the positions of D16.3, the metadata of D16.4, the token of
  D16.5, the refusals, `fetch()`, `recipe.chat`, and the docs (client README, changelog,
  public docs).

The Engine tests come first, because they prove the forms that the client compiles.

### D17. Changes after the review of 2026-12-10

Owner decisions A23 to A29. NOT built.

A reviewer read the epic report and gave seven points. The owner accepted four changes. They
change what a user of the `sf` client writes. The Engine route (D1 to D14), the header (D6) and
the compiled forms of D16.3 do not change.

Facts, measured on the build of revision 7 on 2026-12-10 with an offline compile:

- F34. `rewrite >> source >> answer` compiles, and the answer model reads only `$source_1`. It
  does not get the request. The client gives no message.
- F35. Only one form gives the answer model the request together with the documents of a query
  that a model wrote: `sf.Fanout([rewrite >> source]) >> sf.Synthesize(model)`. A model in
  `query=` and a pipeline in `context=` are refused by a type check.
- F36. `sf.INPUT` is the local input. In `stage >> sf.Model(m, context=[source])`, the query is
  the output of the stage (`$model_1`). The reviewer read it as the top-level request.
- F37. `$input` is the request of the run at each depth of an expression: the writer of a block
  reads `{input: '$input', ...}` also after other calls. A marker for the request needs no
  Engine change.
- F38. `sf.connect(provider, api_key=...)` sends `PUT /v1/connections/{provider}`, and
  aigateway keeps the key. The route needs the token in the runner (F20), and aigateway gives no
  key out. A token that aigateway keeps is thus a design of its own.
- F39. With `source_tokens`, the caller writes the Hub host. The Hub host is a setting of the
  Engine (`URL4_CLOUD_SYFTHUB_URL`, D12), and a token for a different host gets
  `syfthub_credential_missing`. `GET /v1/capabilities` is a closed document that has only ids.

#### D17.1 The token: `sf.connect` (A23)

- **Interface.** `sf.connect("syfthub", api_key="<token>")`, and the same call on `sf.Client` and
  `sf.AsyncClient`. `sf.disconnect("syfthub")` removes the token. The call gives a `Connection`,
  as for a model provider. The only method is `api_key`.
- **Removed.** The keyword `source_tokens` on `client.chat.completions.create`,
  `sf.chat.completions.create`, `recipe.chat.completions.create`, `Client.evaluate`,
  `AsyncClient.evaluate`, `sf.evaluate` and `fetch()`. No release has the keyword, so there is
  no period with both.
- **Where the token is, for now.** In the Client object, in memory, as plain text (owner rule).
  The client does not write it to disk, does not log it and does not show it in a text form. A
  new Client and a new session have no token: the user connects again. This is different from
  a model key, which aigateway keeps (F38). The docs say so.
- **No request at connect time.** The client does not check the token when the user connects.
  A wrong token shows at the first run (`syfthub_credential_refused`), or at `fetch()`.
- **No `https` rule.** As in D15, the client does not refuse a plain `http` Engine address for
  this token.
- **Wire: no change.** The client makes the header of D6 itself. The token is never in the
  request body and never in the recipe text.
- **The Hub host (A29).** The header needs the Hub host (D6.2). The user does not write it in
  the call (F39). The client has the default `syfthub.openmined.org`, which is the default of
  the Engine (D12), and one setting for a different host. The Engine does not change. When
  the Engine has a different Hub and the user did not set it, the run fails with
  `syfthub_credential_missing`, and the docs say what to set.
- **When the header goes.** Only on a request that can read a source: a run in which a
  Candidate has a data source, a `recipe.chat` call of a recipe with a data source, `fetch()`,
  and a chat call with URL4 text that names the route `/syfthub`. Each other request has no
  header. This closes a point of the review of the build: a token went on `POST /runs` also
  when no Candidate had a source.
- **Refusal before a request.** A recipe with a data source and a Client with no SyftHub
  connection: the client refuses before each request, and the text names
  `sf.connect("syfthub", api_key=...)`.
- **No change.** `replay=` sends no header. `capture=True` with a data source is refused
  (D16.5). `chat.endpoint()` does not change: a caller that uses a different OpenAI client adds
  the header by hand. Revision 9: D18.6 replaces this rule.
- **Later, a design of its own.** aigateway keeps the token, as it keeps a model key. The code
  of the user does not change then.
- **Not in v1.** A row in the connection panel of a notebook, more than one Hub, a check of
  the token at connect time.

#### D17.2 The value: `sf.DataSource` (A24)

- `sf.DataSource(id, *, query, limit=5, name=None, optional=False)`. It replaces `sf.SyftHub`.
  The class names the role and the first part of the id names the provider, as in
  `sf.Model("openrouter/...")`.
- **The id.** `<provider>/<source id of that provider>`. v1 has one provider, `syfthub`, and
  its ids are `syfthub/owner/slug`. The part after the provider follows D2. An id with an
  unknown provider is refused with a text that lists the known providers and shows the form
  `syfthub/owner/slug`.
- **Arguments.** `query` and `limit` are typed arguments, and each provider has them. An option
  that only one provider has goes in `params={...}`, as for `sf.Model`. v1 has no such option,
  so v1 has no `params`. `name` defaults to the last part of the id.
- **Compiled form: no change.** The provider `syfthub` selects the route `/syfthub`, and the
  call is the one of D16.3 with `owner/slug`. The Engine and the capability id do not change.
- **Metadata (D16.4).** The node of a source holds the id with the provider, so the code that
  the client builds again from a result is `sf.DataSource('syfthub/nasa/news', ...)`.
- **Positions.** `context=` of `sf.Model` takes `sf.DataSource` values. The positions and the
  refusals of D16.3 do not change (A16). Each text of a refusal names `sf.DataSource`.
- **`fetch()`** stays on the value, for tests only (A21). It uses the connection of D17.1, and
  it works only for a text query.

#### D17.3 The query (A25, A26)

`query` has no default (A15). It is one of three things:

- **Text of the user.** No change (D16.2).
- **`sf.REQUEST`.** The request of the run, in each position of a recipe (`$input`, F37): in a
  benchmark run the Case input, in a chat call the conversation. The envelope rule of D16.2
  applies, so the Hub gets the last user message. `sf.REQUEST` replaces `sf.INPUT`. v1 has no
  marker for the local input.
  - Change from the build: for a source after a stage, and for a source in the `context=` of a
    model after a stage, the query is the request and not the output of the stage.
- **A model that writes the query.** `query=sf.Model(...)`. The model gets the input that the
  step of the source gets, and its answer is the query. That input is: at the start of a
  recipe the request, after a stage the output of the stage, for a `Fanout` member the input
  of the block, and for a source in `context=` the input of the model.
  - Compiled form: `model_k:0.0:/<route>(<that input>)!'<prompt>'`, and the source call has
    the query `$model_k`. Each of these forms compiles and runs today (F34, F35).
  - The value must be a `sf.Model`. A string is always the text of the query, never a route.
  - v1 refuses a query model that has `context=` or `optional=True`. Other recipes as a query
    come later.
  - A query model with no prompt gets a default prompt of the client (A27): "Write one short
    search query for the request. Reply with the query only."
  - It is one more model call for each Case, with its cost, and one operation of kind `model`
    in the results. The cache rule of D14 is for each call and needs no change.

```python
sf.connect("syfthub", api_key=token)

rewrite = sf.Model(
    "anthropic/claude-haiku-4-5",
    prompt="Write one short search query for this request. Reply with the query only.",
)
news = sf.DataSource("syfthub/nasa/news", query=rewrite, limit=5)
esa = sf.DataSource("syfthub/esa/news", query=sf.REQUEST)
answer = sf.Model("openrouter/c", context=[news, esa])
```

- **A stage that nothing reads is refused (A28).** A source is a stage of a pipeline, it is
  not the first stage, and its query is text or `sf.REQUEST`: nothing reads the stage before
  it. The client refuses the recipe before a request. The text says to use
  `query=sf.Model(...)` or to put the source in `context=`. A source with a query model is
  permitted there, because the query model reads that stage.
- **One call for one value (D16.3).** Two equal values with a text query or with `sf.REQUEST`
  make one Hub call in each run of the expression, in each position: the position does not
  change the query. With a query model, the rule of the build applies: one call when the two
  get the same input. Two different sources with equal query models at the same input share
  the call of the query model (N29). A panel with a quorum is the exception (N28).
- **No templates (A25).** A template in an f-string runs before a request exists, and a
  template in a plain string breaks on prompt text that has braces. The case of the reviewer
  needs none: a model gets its input together with its prompt.
- **`fetch()`** refuses `sf.REQUEST` and a query model, because there is no request.

#### D17.4 Docs

- The docs show `context=` first, as the main way to give documents to a model. The forms
  with a source as a `Fanout` member and as a pipeline stage stay (A16) in a later part. That
  part says plainly that a model stage after a source gets only the documents (F34).
- Texts to change: the client README, the changelog, the public docs pages and the sentence
  of the Engine README on `source_tokens`.

#### Not in D17

- A SyftHub endpoint as a model, `sf.Model("syfthub/...")` (the reviewer's point 5: later).
- Query templates (A25).
- A token that aigateway keeps (F38).
- A marker for the local input (A26).
- `context=` on the writer of `sf.Synthesize`, on a judge and on a selector (D16.3).
- A second provider, and `params=`.

#### Landings

- Client, `OME-2156` and `OME-2152`: the connection, the value, the query, the marker, the
  removal of `source_tokens`, and the docs.
- Engine, `OME-2155`: no change of production code (A29). One test of the form of D17.3, and
  the README text.

### D18. Changes after the code review of 2026-12-15

Owner decision A32. Built on 2026-12-15. The review read the full diff of PR `#2375`.

#### D18.1 The client of the route cannot pay (replaces a part of D11)

- **Fact.** The SDK answers each Space reply of 402 with a payment challenge: it calls
  `POST /wallet/pay` on the Hub with the caller's token. It does not read the listed price of
  the source. The SDK also reads the source two times, so the price can change after the
  check of `Source.free`.
- **Rule.** The transport of the route (`OriginGuardTransport`) refuses each request to the pay
  route of the Hub, with no request sent. The route answers `syfthub_source_unavailable` with
  the reason "not free", permanent.
- **WHY not a zero budget on the SDK session.** The SDK budget is one cap for each currency. A
  currency with no cap always pays.
- The check of `Source.free` stays: it refuses a paid source before the search.

#### D18.2 The run stop reads the failure code of the Case (changes D16.6, plan PD29)

- A benchmark run stops on a credential refusal only when the Case fails with one of the two
  credential codes of the route.
- **WHY.** A recipe can tolerate a failed source. The Case can then fail for a different
  reason (a model timeout, for example). Before this change the run stopped with the message
  of the token, and the real cause was hidden.
- A Case that answers after a tolerated refusal does not stop the run, as before.

#### D18.3 The token leaves the Run row when the Run ends (adds to D6.5)

- **Fact.** Only the start of a Candidate reads the column. Each Candidate is made with its
  Run, and a terminal Candidate never moves again.
- **Rule.** When the last live Candidate of a Run ends, the Engine sets the column to NULL: in
  the write of the outcome, and in a stop that ends each Candidate. The hourly sweep
  (`reconcile`) does the same for each Run with no live Candidate. This is for a Candidate that
  ended as `lost`, which gets no outcome.
- The token is plain text while it is in the row (N5). This rule changes only its lifetime.
- **Not in this rule.** The queue message and the run environment of a Candidate. They hold
  the token for the life of that Candidate.

#### D18.4 The Hub host with the default port

- The caller can write the Hub host with the default port of the Hub scheme
  (`hub.example.org:443`). The Engine reads it as the same Hub. Only the Engine knows the
  scheme, so the Engine removes the port when it looks for the token.

#### D18.5 The Hub URL and the Space URL are checked at load

- A port that is not a port number, and a host with a letter that is not ASCII, fail when the
  world configuration is read. Before, they failed at the first call of the route.

#### D18.6 `chat.endpoint()` gives the header (replaces the rule of D15 and D17.1)

- For a model that reads a SyftHub source, the `headers` of the endpoint have
  `URL4-Auth-Token` with the token of the connected client. The text form of the endpoint
  hides each header value, as before.
- With no connection, `endpoint()` raises the same error as a chat call, before a request.
- **WHY.** The other OpenAI client sends each call itself. Without the header each call fails
  at the Engine with `syfthub_credential_missing`, and `endpoint()` gave no warning.

#### D18.7 Small corrections

- The world closes its three HTTP clients also when one close fails.
- The D-c rule of the member labels (a member always owns its own producer operation) is only
  for a source operation. Each other operation keeps the rule of before D-c, so the Case view
  of a report with no source does not change. A recipe object cannot make the other form;
  URL4 text written by hand can.

#### Not in D18

- The web search cache (N8). Its key has the caller's account.

## 6. Blockers

Local mode and kind are not blocked.

- B1. **Hosted egress (accepted by the owner, 2026-12-05).** F23. Runner pods need egress to two
  fixed hosts: the Hub and the configured Space. The owner will change the Kubernetes
  configuration for this. It is a roadmap item with a possible infra ticket (section 9). Hosted use
  waits for it. A NetworkPolicy works on IP addresses, so the change is an egress proxy, a
  host-name policy, or IP ranges.
- B2. **Credential lane (accepted by the owner, 2026-12-05).** D6.5. The owner agrees to change
  the rule of F7. The lane is one new field from the REST boundary to the queue message, and one
  new Run row column with a migration for `POST /runs`. It needs no new Secret and no infra
  change. It is Engine work, not a blocker for hosted use.

Closed: the service account and its Secret (A2 replaces them), and tunnelled Spaces (A3).

## 7. Frictions (not blockers)

- R1. Spec H section 31 is not final, and v1 uses a part of it without encryption (D6.3). The
  header can change when the spec matures.
- R2. The edge (Cloudflare Access, Envoy) sees the header in plain text, as it sees each API key
  header. The plan must confirm that the edge passes an unknown header to the Engine.
- R3. The token must be valid for the full run. A long run uses it for hours. If the user
  revokes it, the remaining calls fail with a permanent error.
- R4. The `sf` Python client has no node for the route, and `sf.evaluate` cannot send the
  header (F8). Until that later unit, a benchmark run with a source is usable only from raw HTTP
  (`POST /runs`). Revision 6 closes the chat part: the chat calls of the client send the header
  (D15). The recipe is URL4 text. Revision 7 designs the remaining part (D16), built on 2026-12-09.
- R5. Traps for users (F6, D2): double quotes, a slash at the start of the source id, a one-word
  intent without quotes, weight `0.0` (no model call), a `$input` that is not bound, and a
  failed source that fails the full expression. The README section must show them.
- R6. The SDK is a release candidate, and the adapter must cover its gaps: no total time limit,
  redirects on by default, environment fallback for the token (D5), and one exception type for
  a Hub 403 and a Hub 5xx (D4).
- R7. Query text leaves the platform. The returned text is not trusted input for the model
  (prompt injection).
- R8. A model call that can hold text of the route does not use the model request cache (D14).
  Such a call is paid in full on each run. The label of url4 can be too wide: a handler that
  evaluates expressions one after the other gives the routes of the earlier ones to the later
  ones.
- R9. No benchmark guard (D8) in v1.
- R10. No frozen copy in v1 (D9). A run that calls the route cannot be captured or replayed.

## 8. Alternatives for the credential

- T1. **Header and a credential lane in the Engine (this spec).** Follows the url4 spec. Cost: B2.
- T2. **Token in the expression text** (a param). Refused: D6.1.
- T3. **A deploy Secret with one service token** (revision 1 of this spec). Refused by A2.
- T4. **The aigateway connection store** (as provider keys). The token stays in the credential
  boundary, but the runner then needs a way to read it, and it is not the url4 mechanism.
- T5. **Full section 31 with public-key encryption.** Later. The header shape of D6.2 permits it.

## 9. Phases and work items

1. Engine unit 1: the SDK module, the route, the formatter, the two settings, the scope field,
   tests with `FakeHub`, and the README section. At the end, one
   live call with the owner's token, only on the owner's word.
2. Engine unit 2: the credential lane on the four entry points of D6.5 (header reader, queue
   message, run child, Run row column, migration, driver).
3. Chart values and a kind walkthrough.
4. Later, each on the owner's word: frozen copy, and `packages/screamingface` (a source node,
   the credential on `sf.evaluate`, a capability id).

Added on 2026-12-07: Engine unit 5 (the cache rule of D14) and url4 unit 6 (the label of
upstream routes that D14 uses).

Added on 2026-12-08: client unit 7 (D15, the token on the chat calls of the `sf` client).

Added on 2026-12-08 (revision 7): Engine unit 8 (`OME-2155`) and client unit 9 (`OME-2156`), for
D16. This is the part of phase 4 that names `packages/screamingface`. Frozen copy stays later.
The plan has them as U8 to U11 (fifth amendment of the plan). They were built on 2026-12-08
and 2026-12-09 (ledger, Outcome).

Roadmap item, not in these phases: the owner changes the Kubernetes configuration so that runner
pods can reach the Hub and the configured Space (B1). The owner may create an infra ticket for
it. Hosted use waits for this change.

Epic (A9): proposed name "SyftHub sources in url4 expressions", classification
`product-feature`. The agent cannot create an epic for the owner. On the owner's direct consent,
at PR-open, the agent creates it in Triage with Irina and Kevin tagged, and files the Engine
leaf under it. v1 has three landings: the Engine, `packages/url4` for the label of D14
(revision 5), and `packages/screamingface` for D15 (revision 6). By the cross-cutting rule,
each landing has its own sub-issue under the epic.

## 10. Points for the owner

Closed on 2026-12-05:

- N1. The route name is `/syfthub`.
- N2. No frozen copy support for now (A8, D9). This replaces the earlier answer.
- N3. D6 is accepted (header `URL4-Auth-Token`, base64 payload, no public-key encryption).
- N4. The source id is `owner/slug`.
- N5. The token is plain text in each place: the Run row, the queue message and the child
  environment. No seal.
- P1. Frozen copy exposure: closed by N2.
- P2. The chat path carries the token in v1 (D6.5).
- P3. The token on `POST /runs` is in v1, with the Run row column and the migration (D6.5).

Closed on 2026-12-07:

- N6. A model call that can hold text of the route does not use the model request cache (A10,
  D14). The owner first selected the rule "per run, by expression", and then, on the same day,
  the rule for each call ("in this epic now").

Open on 2026-12-07 (revision 5):

- N7. Chat history. CLOSED on 2026-12-07 (owner decision A11). The rule of D14 is for one run.
  A chat step that reads the history and is not after the route in the data flow had no label,
  also when the history has an earlier answer made from the documents. The owner chose the
  wide rule: in a chat run whose expression names the route, each model call is off (D14, the
  chat rule).
- N8. The web search cache is not in the rule (D14). The design review of revision 5 showed
  that its key has the caller's account, so it has no exposure between accounts. An earlier
  draft of revision 5 turned it off; that code is removed. This point is information for the
  owner, not a decision that blocks.
- N9. Work items. CLOSED on 2026-12-07. v1 has two landings (section 9). The sub-issue for
  `packages/url4` is `OME-2139` under `OME-2134`. The texts of `OME-2134` (point 5 for approval)
  and `OME-2136` have the cache rule, and so do the `docs/tasks/` mirrors. The epic report
  artifact has the rule also.

Open on 2026-12-08 (revision 6):

- N10. Work item for the client. CLOSED on 2026-12-08 ("yeah, do it"). The sub-issue for
  `packages/screamingface` is `OME-2152` under `OME-2134`. The text of `OME-2134` has the client
  part: one line in "How it works", one in "Done when", the changed line in "Not this epic",
  one sentence in approval point 3, and the new approval point 6 (the keyword). The owner
  accepted the name `source_tokens` and the status 502 of N11 ("that`s fine").
- N11. Information. On the chat path, each `syfthub_*` code has status 502, also a code that
  names an error of the caller (`syfthub_credential_missing`, `syfthub_request_invalid`). This
  is the general rule of the chat path for a failed run. The client thus raises
  `ExecutionError`, not `PlanningError`. A 4xx status for these codes is a possible later
  change of the Engine; revision 6 does not make it.
- N12. Information. The pin of the release candidate `syfthub-sdk==2.0.0rc1` is now also in
  the `[runtime]` extra of the client (D15). Approval point 3 of the epic named only the
  Engine.

Open on 2026-12-08 (revision 7, D16):

- N13. Names. `sf.SyftHub`, `sf.INPUT`, `fetch` and the capability id `syfthub-source-v1` are
  working names. The plan uses them until the owner gives other names.
- N14. CLOSED on 2026-12-08 (A22). A recipe that ends with a source is refused in v1 (D16.3):
  the answer would be documents, and the chat checks class the last step as a model step
  (section 11). `fetch()` gives the documents with no model, for tests (A21).
- N15. CLOSED on 2026-12-08 (A22): the owner accepts the envelope rule of D16.2. It changes
  the route of `OME-2135`: for a query that is an envelope, the route uses the last user
  message. Finding: without it, the chat form of D2 and of the READMEs,
  `/syfthub(nasa/news)!'$input'`, sends the JSON of the conversation as the query (F28).
- N16. CLOSED on 2026-12-08 (A22): a credential error stops a benchmark run at the first
  Case, as a refused provider key does. `syfthub_credential_missing` and
  `syfthub_credential_refused` are the same for each Case.
- N17. CLOSED on 2026-12-08 (A22): a block that has a source member takes only
  `sf.Synthesize` and `sf.Concat` in v1. `sf.Filter` with `sf.matches` can open later, after
  a check of the combine route.
- N18. Information. The text of `OME-2134` has the new scope, and a new approval point 7 that
  the agent added. The two sub-issues were filed with the Linear CLI, because the Linear MCP
  is not signed in. The epic report artifact has the new part.
- N19. Information. The judge call (D16.6) is the only place where text made from a private
  source could go to the shared cache, if the label of D14 does not reach it. The first test
  of `OME-2155` checks this. Result of the build (2026-12-08): the test passes with no change
  of production code. The judge call has the cache off.
- N20. CLOSED on 2026-12-11 (A31): the refusal stays. The point was: a `Fanout` that has the same source value two times as a
  direct member is refused (D16.3). The agent chose the refusal in the build, because the
  recipe gives the writer the same text two times and the compiler had an error that was not
  clear. The other possible rule: two direct members that are equal make two calls, as two
  equal models do. The change from one rule to the other is small.
- N21. Information, from the build. A source can be a member of `sf.Fusion`, because
  `sf.Fusion` is the short form of `sf.Fanout(...) >> sf.Synthesize(...)` (D16.3). The plan
  text of 2026-12-08 refused it; the plan now has the deviation.
- N22. Part (b) is CLOSED on 2026-12-10 (A28) and part (a) is CLOSED on 2026-12-11 (A31: the
  forms of part (a) stay permitted). The point was: two forms that D16.3 does not name are permitted in the
  build. (a) A block that has a member `sf.Model(..., context=[...])` and that closes with a
  step other than `sf.Concat` and `sf.Synthesize` (for example `sf.Vote` or a panel
  `sf.Gate`). (b) `sf.Model(...) >> sf.SyftHub(..., query='text') >> sf.Model(...)`: the
  source has a text query, so nothing reads the answer of the first model, and the client
  gives no message.

Open on 2026-12-10 (revision 8, D17):

- N13, change. `sf.DataSource` (A24) and `sf.REQUEST` (A26) are the owner's names. `fetch` and
  the capability id `syfthub-source-v1` stay working names. CLOSED on 2026-12-11 (A31): `fetch`
  and `syfthub-source-v1` are final.
- N22, change. With `sf.REQUEST`, form (b) has one more case:
  `sf.Model(...) >> sf.DataSource(..., query=sf.REQUEST) >> sf.Model(...)`. Nothing reads the
  answer of the first model. Part (b) is CLOSED on 2026-12-10 (A28): the client refuses a
  stage before a source when the query of the source does not read it (D17.3). Part (a)
  is CLOSED on 2026-12-11 (A31).
- N23. CLOSED on 2026-12-10 (A27): the default prompt is accepted. The point was: the default prompt of a query model that has no prompt. Proposed text:
  "Write one short search query for the request. Reply with the query only." The other
  possible rule: a query model must have a prompt. A default prompt is in line with the other
  roles of the client, but it changes results that a user did not write.
- N24. Information. v1 cannot use the output of an earlier stage, unchanged, as the query
  (the build could, with `sf.INPUT`). A query model after a stage reads that output.
- N25. CLOSED on 2026-12-10 (A29): the owner takes the rule with no Engine change (the client
  has the default and a setting). The point was: how the client gets the Hub host. Proposed: the Engine gives it in a
  read-only answer (a new, small part of its REST surface). The other possible rule: the
  client has the default `syfthub.openmined.org` and a setting, with no Engine change; then a
  different Hub on the Engine gives `syfthub_credential_missing` until the user sets it.
- N26. Information. `sf.connect("syfthub")` is different from the connect of a model
  provider in three ways: the token lasts for the session, nothing checks it at connect time,
  and there is no `https` rule (D17.1).
- N27. Information. The texts of `OME-2152` and `OME-2156` and the epic report have the names
  of revision 7. They change only on the owner's word.
- N28. CLOSED on 2026-12-10 (A30): the owner keeps the rule of the build (two calls). The point was, from the build of U12 (2026-12-10): "One call for one value" (D17.3)
  has one exception that the build of revision 7 already had: the same value in two slots of
  a panel with a quorum makes two calls, because each slot has its own scope (plan PD35).
  The docs of U15 say so. The other possible rule: one call there too. The build of U15 found
  the full condition (2026-12-10): a `sf.Fanout` with a number as `quorum`, with an optional
  member or with a `sf.Gate` member. Each member of such a block has its own scope, so each
  member makes its own Hub calls. A README test checks the three cases.
- N29. CLOSED on 2026-12-10 (A30): the owner keeps the rule of the build (one shared call). The point was, from the build of U13 (2026-12-10): Two different sources that have
  equal query models and get the same input share one call of the query model: the question
  is the same, so the request is paid one time for each Case, and the two sources get the
  same query. The agent chose this after the design review. The other possible rule: one
  call of the query model for each source, which costs more and can give each source a
  different query.
- N30. CLOSED on 2026-12-10 (A30): the owner keeps the copy with its test; one walk in the `url4` package is a follow-up item after this epic. The point was, from the build of U14 (2026-12-10): The client has a copy of the URL4
  walk of the Engine (`_inference/source_route.py`, from `benchmarks/expression_routes.py`),
  to know if chat text calls the route. A test fails when the two walks give different answers.
  One walk in the `url4` package, which the two sides import, is the better structure. It
  changes Engine code and the `url4` package, and the client then needs that `url4` release.
  Recommendation: a follow-up item after this epic.
- N31. CLOSED on 2026-12-10 (A30): the owner keeps the two rules. The point was, from the build of U14: The client has two rules for "a request that can
  read a source" (plan PD59): a benchmark run reads the operations of the Recipe metadata, and
  a chat call reads the URL4 text. URL4 text for a benchmark run that calls the route, with
  metadata that has no source operation (text changed by hand), gets no header, and the Engine
  refuses the run (`syfthub_credential_missing`). Recommendation: keep.
- N32. CLOSED on 2026-12-10 (A30): the owner keeps each behavior as built. The point was, from the build of U14: Small behaviors, each one kept as built:
  (a) a call with a route path that is made at run time (`/$x`) gets no header;
  (b) `close()` and `logout()` of a client do not remove the SyftHub token from that object;
  (c) `SCREAMINGFACE_SYFTHUB_HOST` set to an empty text raises at connect; it is not read as
  "not set"; (d) the host check accepts some texts that are not a host (for example `:`), and
  the Engine then refuses the header; (e) for an async chat call, the error "no SyftHub
  connection" comes at the `await`, not at the call; (f) the client keeps the finished header,
  so a change of the variable needs a new connect.

## 11. What the plan must still check

- That `$input` is not bound for a plain expression on `GET /?q=` and `POST /runs` (F13d was
  read, not run).
- How to tell a Hub 403 from a Hub 5xx (D4).
- That a per-run value does not stay in a warm child or the worker environment (D6.5).
- That the edge passes the new header to the Engine (R2).
- The chat path with `/syfthub` as the last step of the recipe. The recipe checks class each
  route that is not under `/ensemble/` as a model step (`chat/recipe.py`), and a request with
  tools then points it to a route that does not exist. The supported chat form has `/syfthub`
  in the context of a model step (D2).
- That no response of the run API, frame or span contains the new field (D6.4).
- For D16 (revision 7):
  - The judge call of a benchmark run: its label of D14 when the answer has source text
    (F33).
  - What a failed source call does to a Case and to the run (F33), and what
    `;optional` does for a source member with a quorum.
  - The Fusion object as the context of a model that is not a writer, for a text Case and
    for a Case with pictures, by run (F25).
  - The rule of the client for a `$` and a quote mark in prompt text, for the query text.
  - The cost summary and the report of a run that has a member with no model.
  - That the model check before a run and the leaderboard model list do not get the route.
  - The capability check on each of the three calls, and the stale comments in `config.py`
    and `rest/capabilities.py`.
  - If the schema id of the `_sf_recipe` block changes, and what an older client does with a
    saved recipe that has a source.
  - The status of the run route for each `syfthub_*` code, for `fetch()`.
- For D17 (revision 8):
  - How the client sees that hand-written URL4 text names the route `/syfthub`, for the
    header and for the refusal with no connection.
  - The name of the setting for the Hub host (A29).
  - What happens to the token when `sf.configure` makes a new default Client.
  - The key of the "one call for one value" rule for the three kinds of query.
  - The metadata key for the id with the provider, the node of a query model, and the code
    that the client builds again from them.
  - The report and the Case view of a run with a query model.
  - One Engine test of the form of D17.3: a source whose query is `$model_k`, in the context
    of a model that reads `$input`.
