---
id: OME-2152
linear_url: https://linear.app/openmined/issue/OME-2152/send-the-callers-syfthub-token-from-the-chat-calls-of-the-sf-client
status: backlog
type: feature
priority: low
labels: [client-sf, agentic, autonomous]
parent: OME-2134
created: 2026-12-08
closed:
---

# Send the caller's SyftHub token from the chat calls of the sf client

The chat calls of the `sf` Python client get one new keyword, `source_tokens`. The client makes the `URL4-Auth-Token` header from it, so a recipe in url4 text that names `/syfthub` can run with the caller's SyftHub token.

**Why.** The Engine reads the token from a request header (`OME-2136`). The `sf` client has no way to send a header of the caller. Without this change, a chat call from the client with a `/syfthub` recipe fails with `syfthub_credential_missing`. The user must then use a different OpenAI client and make the header by hand.

**What it does**

* `client.chat.completions.create` (of `sf.Client` and `sf.AsyncClient`) and `sf.chat.completions.create` accept `source_tokens={host: token}`. The dict has one entry: the host of the Hub, and the caller's token for that host.
* The client makes the header value, `<host>:<base64url JSON>`, and sends it with each try of the call. The token is never in the request body or in the recipe text.
* A wrong value raises an error before a request: a value that is not a dict, more than one entry, a key that is not a host, a blank token. The error text has no part of the token.
* The client does not log the token and does not write it to disk.
* When the route refuses a call, the chat call raises `ExecutionError` with the code of the route. A header that the Engine refuses raises `PlanningError` (`malformed_header`).
* The `runtime` extra of the client gets the pin `syfthub-sdk==2.0.0rc1`. The wheel of the client bundles the Engine, and `pip` reads only this extra. Without the pin, a local Engine from `screamingface[runtime]` cannot start.
* Docs: the client README, the changelog, and the chat page of the public docs.

**Not in this item**

* `recipe.chat` and `sf.evaluate`. A recipe object has no step for a source. A benchmark run with a source from the client needs that step, and the token on `POST /runs`. This is a later item.

**Done when** the client tests prove each line above with a mock Engine, one test reads the header with the header parser of the Engine, and the client gates stay green.

Needs `OME-2135` (the route) and `OME-2136` (the header reader).

- Parent epic: `OME-2134` (proposed on 2026-12-07 with the owner's consent; product approval by Irina on 2026-12-07 for points 1 to 4; points 5 and 6 were added after that approval).
- Spec: `docs/spec/2026-12-03-syfthub-search-route.md` (D15)
- Plan: `docs/plan/2026-12-05-syfthub-search-route.md` (U7)
- Ledger: `docs/work/2026-12-03-syfthub-search-route.md`
