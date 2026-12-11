---
id: OME-2136
linear_url: https://linear.app/openmined/issue/OME-2136/carry-the-callers-syfthub-token-from-the-request-to-the-run
status: backlog
type: feature
priority: low
labels: [screamingface-engine, agentic, autonomous]
parent: OME-2134
created: 2026-12-07
closed:
---

# Carry the caller's SyftHub token from the request to the run

A caller sends their SyftHub token in the header `URL4-Auth-Token`. The Engine reads it once at the HTTP boundary and hands it to the run, so the `/syfthub` route can use it.

**What it does**

* Header form: `<hub host>:<base64url JSON>`, as in url4 spec Part H, section 31, without encryption.
* It works on the run route, a direct route call, the chat endpoint and `POST /runs`.
* `POST /runs` keeps the token in the Run row, because Candidates start later. This needs one new column and a migration.
* A malformed header gets a 400 and nothing runs.
* The token is plain text on its way to the run. It is never logged, never returned by the API, and never sent to the AI gateway.
* A model call that can hold text from a `/syfthub` source skips the shared request cache of the AI gateway, also when the caller asks for the cache. Every other call of the run keeps the cache policy of the run. The Engine learns which calls these are from url4 (the url4 issue of this epic).
* Chat is stricter. In a chat request whose expression names `/syfthub`, each model call skips that cache. The caller sends the chat history again on each turn, and an earlier answer in the history can repeat the documents.

**Done when** a request with the header runs `/syfthub` end to end on each of the four entry points, and a test proves that the token appears in no log and no response. A second test proves that a model call on the documents goes out with the cache off, and that a call before the source or beside it does not. A third test proves that, in a chat request that names the route, each model call goes out with the cache off.

**Deploy:** workers first, then the App.

- Parent epic: `OME-2134` (proposed on 2026-12-07 with the owner's consent; scope approval by Irina and Kevin is pending).
- Spec: `docs/spec/2026-12-03-syfthub-search-route.md`
- Plan: `docs/plan/2026-12-05-syfthub-search-route.md`
- Ledger: `docs/work/2026-12-03-syfthub-search-route.md`
