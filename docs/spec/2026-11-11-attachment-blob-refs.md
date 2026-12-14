# Attachments by blob reference, engine to gateway

Status: draft, 2026-11-11. Owner: Sergey Bershadsky. Evidence: the research doc
"Attachment memory cost: proof and storage options"
(https://claude.ai/artifact/USXsTTKz3VuEdjpGoyZr6k), measured on 2026-11-11.

**Amended 2026-11-26 ([OME-1970](https://linear.app/openmined/issue/OME-1970/check-every-case-against-the-hosts-size-floor-when-it-is-sealed-and),
decisions 2, 3, 4 and 10).** The gateway cannot reach the engine App (8 below), so the grant and
the gateway's fetch (old 5.3 and 5.4) are replaced by an upload: the engine sends each file to
the gateway once per run, and the gateway keeps it in memory under the caller and the run's token.
Benchmark Case files now go by reference too, and the cache key stays today's (5.7). The amended
sections say so where they changed.

**Baseline.** This builds on the OME-1529 image-input stack, which is not on `main` yet: url4 run
attachments and caps (OME-1543, #1587), the engine's attachment parts (OME-1545, #1588) and run
file admission (OME-1809). File paths below are as they stand on that stack. No unit of this spec
starts before those merge.

## 1. Why

Today every model call that carries a url4 attachment rebuilds the file as inline base64 twice,
in the engine and again in the gateway. Nothing is shared between calls. Measured with one
7.9 MB picture:

| Where | Cost per in-flight call | 20 parallel calls | Limit it runs into |
| --- | --- | --- | --- |
| Engine | ~21 MB, plus ~30 ms of event-loop time | 443 MB peak, 0.6 s stall | 2,560 Mi per run slot |
| Gateway | ~24 MB (model of the chat route) | 495 MB Python, 730 MB RSS | 512 Mi pod, one replica |

A waiting gateway request already holds its whole body and its parsed JSON, so the gateway's
per-provider limit of 4 upstream calls does not bound memory.

The cost scales with fan-out, not with the run's cap, so the 8 MB cap cannot rise safely. A
separate small fix lowers the url4 cap to about 6,000,000 bytes so admitted runs fit the
gateway's 8 MiB body cap. This spec is what lets it rise again. (Superseded 2026-11-15: the
inline cap is 8,000,000 bytes (PR #1588) and the gateway's default body cap rose to 12 MiB to fit
it, per HupBaHa's review of 2026-11-13.)

## 2. Goals

- G1. Engine memory per model call does not depend on the attachment's size. The run holds each
  attachment's bytes at most once.
- G2. A gateway request waiting for an upstream slot holds no attachment bytes.
- G3. The gateway holds each attachment's base64 text once per process, shared by all its
  requests, plus one serialised provider body per upstream call in flight.
- G4. The per-run attachment cap rises to 20,000,000 decoded bytes. One file can be up to that
  size.
- G5. Same answers, same cache hits, same frozen-copy replays as the inline path for the same
  files.

## 3. Non-goals

- Provider file uploads (Anthropic Files API, OpenAI Files, Gemini Files). The 20 MB target fits
  every provider's inline request limit, so they are not needed yet.
- Zero-copy inside url4. url4 may keep holding each attachment once for the run (G1 allows it).
- Changing how SDK users or other callers send pictures to the gateway directly. Inline `data:`
  URIs stay supported, unchanged.
- Streaming the gateway's upstream request body. LiteLLM and the provider plugins build their
  bodies in memory; G3 accepts one body per upstream call.

## 4. Anti-goals: this fails even if it works when

- The gateway can be made to dial an address a caller chooses. `media_intake.py`'s invariant
  stands: a caller never picks what the gateway fetches.
- A log line or an error carries the run id (it is the run's bearer capability), the run token
  (5.4), the tenant's email, or file bytes.
- A digest alone authorizes a read. A digest is guessable whenever the content is.
- A file uploaded by one run is used by another run.
- The inline path regresses for callers that do not use references.

## 5. Design

### 5.1 Overview

1. Every url4 attachment of an engine run lands in the run blob store (OME-1540) before the
   first model call: blobs uploaded with `PUT /blob/sha256/{digest}` are already there, and
   `https://` attachment sources are written through as they are fetched (new).
2. The engine sends each attachment to the gateway as a blob reference part, never as base64,
   when the gateway is configured to accept references (5.6).
3. (Amended 2026-11-26.) Before the run's first model call, the engine uploads each file the run
   references to the gateway, once, with the run's token (5.3, 5.4). Every request of the run
   carries the same token.
4. The gateway checks the request shape and the token's scope, runs the cache lookup (5.7), and
   waits for its upstream slot holding only the small JSON.
5. Inside the slot, just before dispatch, the gateway resolves each reference from its own
   memory, fetching nothing, and builds the provider body as today. A file it no longer holds is
   answered "unknown file" before any upstream spend; the engine uploads it again and repeats
   the call.

### 5.2 The reference part (wire format, engine to gateway)

An attachment is one content part, in the same position F2 puts inline parts today:

```json
{"type": "image_url", "image_url": {"url": "blob:sha256/<64 hex>", "detail": "high"},
 "x_media_type": "image/png", "x_size": 7900000}
{"type": "file", "file": {"file_data": "blob:sha256/<64 hex>", "filename": "a.pdf"},
 "x_media_type": "application/pdf", "x_size": 1200000}
```

- `blob:sha256/<hex>` is url4's existing blob-ref spelling. It is not a URL; the gateway never
  treats it as one.
- `x_media_type` is required. The gateway's modality backstop (OME-1807) and per-type policy
  read it, since they can no longer read it off a `data:` header.
- `x_size` is the decoded size. The gateway uses it for admission (5.5) before resolving, and
  refuses the request if the stored file's size differs (amended 2026-11-26: the gateway reads
  the file from its own store, 5.4, not from a fetch).

(Built 2026-11-26, OME-1970 PR 5; this replaces "names prefixed `x_` are a placeholder".) The
shape above is the contract, field names included:

- A part is a reference when its `image_url.url` or `file.file_data` is a string starting
  `blob:`. Everything else about the part grammar is the inline part's, so every admission check
  that judges an inline part (the data:-only guard, each provider's role and file policy, the
  modality backstop by part type) judges a reference part the same way.
- The shape is closed: exactly 64 lowercase hex characters; `x_media_type` `image/*` on an
  `image_url` part and `application/pdf` on a `file` part, as an inline part's MIME must be;
  `x_size` a positive integer; no key beyond those shown (`image_url` holds only `url` and
  `detail`, `file` only `file_data` and `filename`). Anything else is the 422
  `unsupported_content_part`. WHY closed: any other key would ride to the provider beside the
  file, and change the cache key away from the inline request's (5.7).
- `x_media_type` must equal the type the upload read from the file's leading bytes, and
  `x_size` its decoded size; a difference is the 422 `unsupported_content_part`
  (`blob_reference_mismatch`). The cache key and the provider request use the stored type, so
  `data:image/png;base64,` in the key is the spelling the Engine's own seal writes inline (both
  sides name the type from the same leading-byte signatures).
- A streaming request with a reference is refused with the 422 `unsupported_content_part`
  (`blob_reference_streaming`): a stream has no cache entry or frozen copy to share.
- Inside the upstream slot, before the first attempt, each reference part becomes the inline
  part: the same part without `x_media_type` and `x_size`, with
  `data:<stored type>;base64,<stored base64>` where the reference stood. The provider and every
  adapter see exactly today's inline request; an adapter that meets a reference refuses it
  (`unresolved_blob_reference`).

### 5.3 The upload (engine to gateway)

(Amended 2026-11-26, replacing the grant. The gateway's namespace allows egress only to DNS, its
database, model providers and tracing, and the engine App accepts calls only from its own
platform callers, so the gateway can never read from the App. The engine already calls the
gateway on port 9105, so an upload needs no new network rule, no grant and no new secret.)

- `PUT /v1/blobs/sha256/<64 lowercase hex>` on the gateway, the body the file's raw bytes, with
  the run's token in `X-AIGW-Run-Token` (5.4). The path spells the file the way the reference
  does (`blob:sha256/<hex>`). The answer is 201 with the reference, the type and the size, which
  the engine copies into the reference part's `x_media_type` and `x_size` (5.2).
- The route is outside the gateway's 12 MiB body cap and has its own: 15,000,000 bytes per file,
  the PDF floor (Bedrock refuses a PDF over about 20,000,000 bytes of base64, measured on 24 and
  26 Nov 2026; OME-1970 decision 4). A declared length over it is refused before reading; a body
  that crosses it is refused on the crossing chunk, which is never kept.
- (Amended 2026-11-30, review of #2067.) An upload must declare its size in `Content-Length`
  (411 otherwise; the engine always knows the size), and reads at most that many bytes. Before
  reading, it reserves its peak memory, 2.7 × the declared size (measured: a 15,000,000-byte
  upload peaks at 40,122,888 bytes, the base64 bytes and their text alive together), against an
  in-flight budget `AIGW_BLOB_UPLOAD_INFLIGHT_MAX_BYTES` (60,000,000 by default: one largest
  upload beside smaller ones). An upload that finds no room within 10 s is answered a retryable
  503 `blob_upload_busy`. The body must keep arriving: no chunk for 10 s, or no end within 60 s,
  is a 408 `blob_upload_timeout`. Every refusal on this path closes the connection, so the
  gateway never keeps reading a refused body.
- The gateway reads the body as a stream, computing SHA-256 and size as it reads, and refuses a
  digest mismatch. It stores only png, jpeg, gif, webp and pdf, recognised by the file's leading
  bytes, with the same signatures as the engine's run blob store.
- Uploading a file the run already stored is accepted and replaces it, so the engine's retry
  after "unknown file" never fails on a file still held.
- The engine uploads each file once per run, keeping the set of digests it has sent, and hashes
  each file once when the Case is loaded, not per call.

### 5.4 The run token and the file store (gateway)

(Amended 2026-11-26, replacing the blob reads.)

- The gateway believes `X-User-Email` from every pod that can reach port 9105, and the Runner,
  which executes a Benchmark's scorer code, is one of them. So a caller identity is not enough:
  the engine mints a random **run token** per run (`secrets.token_urlsafe(32)`), sends it with
  each upload and each model call, and never logs it.
- The gateway stores each file under its **scope**, the caller's account id plus the SHA-256 of
  the token, and the file's digest. A lookup with another run's token, another caller's identity
  or no token finds nothing; the request then gets "unknown file", cached answer or not. The
  scope check runs before the cache lookup.
- The store holds each file's base64 text once per scope, in memory only, never on disk. It is
  bounded in bytes (`AIGW_BLOB_STORE_MAX_BYTES`, 40,100,000 by default: two of the largest files
  of one run with their bookkeeping; provisional until a Linux gateway pod's idle memory is
  measured) and drops the least recently used file first.
- A scope lives `AIGW_BLOB_SCOPE_TTL_SECONDS` after its first upload (58,800 s by default: the
  engine's 16 h run deadline plus 20 min, the same number as its run capability lifetime; an
  older text here said "plus the hour", a wrong sum), then every file under it is dropped. An
  expired scope is forgotten, so the run's next upload starts a new lifetime: a run longer than
  one lifetime (a detached Run's Candidate, up to 7 days) uploads a file again at each expiry and
  does not fail (amended 2026-12-14, `OME-2130`). One exception (amended 2026-11-30): a scope whose last file was
  dropped for room is forgotten, so the run's next upload starts a new lifetime. That gives a run
  nothing a fresh token would not, and keeps empty scope records out of memory.
- A restart, a file dropped for room, or a second gateway pod that never got the file all read
  as "unknown file"; the engine uploads again (one extra upload per pod).

### 5.5 Gateway memory model

- Resolution happens inside the provider's upstream slot (the per-provider limit, default 4),
  after the cache lookup misses. Waiting requests hold only their JSON (G2).
- (Amended 2026-11-30, replacing a per-process cache keyed by digest alone, which 5.4's scopes
  superseded.) The file store (5.4) holds each file's base64 text once per scope, shared by
  every model call of that run that references it (G3), and never writes it to disk. Its budget
  charges each file its base64 length plus 1,024 bytes of bookkeeping, and each live scope
  1,024 bytes, so a flood of tiny files or fresh tokens fills the budget instead of growing
  memory past it. One least-recently-used order spans every scope: making room drops the file
  used longest ago, whichever run it belongs to. A file in use by a call in flight can be
  dropped too, but the call still holds its text, so (amended 2026-12-01, review of #2164) the
  file keeps its charge in the memory total below until that call ends.
- Uploads in flight have their own budget (5.3): each reserves 2.7 × its declared size before
  its body is read and gives it back when it is stored or refused, so the upload path holds at
  most the store's budget plus the in-flight budget (about 100 MB by default), however many
  uploads arrive at once.
- A gateway-wide byte budget admits upstream dispatches by their resolved size: a request whose
  attachments would push in-flight bytes past the budget waits for room. It never fails for
  memory alone; a request larger than the whole budget is refused as permanent `request_too_large`.
  (Amended 2026-12-01, review of #2164, replacing a "4 providers × 4 slots" sizing that predated
  prod's 50 OpenRouter slots.) The budget is taken before the upstream slot, and a failed call
  keeps it until its failure has become the gateway's own error and the provider's exception,
  which holds the resolved body, is gone.
- (Amended 2026-12-01, review of #2164.) The store, the uploads in flight and the resolved calls
  draw from **one memory total**, `AIGW_BLOB_MEMORY_MAX_BYTES`, counted in estimated memory above
  the process at rest: a stored file its charge (about 1 × its base64), an upload its 2.7 ×
  reservation, a resolved call 7.7 × its resolved size (the worst measured, a call at the cap:
  213.5 MiB above rest for 29,333,782 resolved bytes). Each pool keeps its own cap as a ceiling.
  When the total is full, a call waits in its first-come-first-served line and the store drops
  its least recently used files for it (never the call's own, never one a call in flight holds);
  an upload waits behind a waiting call and is refused 503 `blob_upload_busy` after 10 s. The
  default, 262,000,000, is the least that holds one call at the 30,000,000 cap with its file
  stored (231,000,000 + 30,002,048), for the chart's 512 Mi pod; a total below that is refused at
  start-up. The total and the pod's memory limit are set together: a pod given more memory needs
  a larger total, or the extra memory goes unused. Recorded 2026-12-01 (container peaks, cgroup
  `memory.peak`, arm64 Docker, stub provider; the PR 6 ledger has every run): at 512 Mi, a call
  at the cap peaked at 451.5 MiB, one GDP.pdf call at a time 359.5 MiB, the store full plus the
  largest upload plus a call at the cap 433.2 MiB; the amd64 image under emulation, a call at the
  cap 485.1 MiB; at 2 Gi with a total of 1,700,000,000 (and a dispatch cap of 220,000,000), seven
  calls at the cap at once peaked at 924.3 MiB.
- `AIGW_MAX_REQUEST_BYTES` (12 MiB) applies to the body the caller sends. A reference request is a
  few KB, so it passes the body cap. (Amended 2026-11-30, review of #2069; owner, 2026-11-30.)
  Its **resolved size**, the body's own bytes plus, for every reference occurrence, its `data:`
  URI's length less the reference's own, is bounded by its own setting,
  `AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES`, 30,000,000 by default, because the cap follows the path
  (5.6): the reference path exists to carry Cases over the inline cap. 30,000,000 is Vertex's
  request limit (measured 27 Nov 2026 through OpenRouter: 29,998,330 bytes passed, 30,040,330
  refused), the smallest of any host OpenRouter can pick, so nothing bigger could be answered.
  Bedrock is not lower: whole requests passed at 32.0 MB and were refused at 32.08 MB ("Input is
  too long", 24 Nov 2026); its refusal of one PDF at 20.40 MB of base64 is the per-PDF limit
  above, not a request limit.
  So GDP.pdf (18,346,668 bytes of base64, ~18.35 MB resolved) is answered by reference, while 40
  references to one 1,000,008-byte PNG in a 7,035-byte request resolve to 53,338,635 bytes and
  get 413 `request_too_large`. The setting is refused below `AIGW_MAX_REQUEST_BYTES`, so a
  reference request carries at least what an inline one can. The chat route and the frozen-copy
  replay route both check it with the scope check, before any cache key, capture or frozen-copy
  digest, from the stored text's length (no `data:` URI is built). Counting the `x_` keys too
  keeps the total at or above the inline twin's size (about 50 bytes over per reference). This
  check bounds one call; memory across concurrent resolved calls is the gateway-wide dispatch
  budget above (OME-1970 PR 6), which has landed; the Engine's `blob_refs` flag is on by default
  since PR 9 (the chart) and PR 10 (the Engine's own world config), see 5.6.

### 5.6 Engine side

- Write-through: an `https://` attachment source is written to the run blob store as it is
  fetched, under its digest. Only the types the App's blob policy stores (png, jpeg, gif, webp,
  pdf, signature-checked) are written through; any other type is already refused by the gateway's
  per-type policy, so the run refuses it at admission instead (author's call). The blob store gets a chunked read and a chunked write (S3: ranged
  GET and multipart or single PUT; filesystem: file streams). `blob_max_bytes` rises with the cap.
- The connector builds reference parts from the run's `attachments[]` (digest, media type,
  size) and never reads attachment bytes for a model call. Memory per call is the small JSON
  (G1).
- Fallback: when the gateway does not accept references (config, or the gateway's typed 422) or
  the deployment has no blob store (local mode without one), the connector sends inline, with the
  bytes verified and encoded once per run and shared across calls, and the body streamed from
  that shared encoding. The research measured this at 19 MB for 20 calls against 438 MB today.
- The cap follows the path (owner, 2026-11-11). A run whose attachments go by reference is capped
  at 20,000,000 bytes; a run on the inline path keeps the lower cap (8,000,000 bytes, PR #1588)
  that fits the gateway's 12 MiB body cap (8,000,000 in base64 is 10,666,668 bytes). url4's run
  admission takes the cap from the engine, which knows its path from configuration before the run
  starts. The reference path does not change the gateway's body cap.
  (Amended 2026-12-01, OME-1970 decision 9, PR 9.) A Benchmark Case is capped at 28,000,000 bytes
  with its files inline (`MAX_CASE_BYTES`, checked at seal time): 2,000,000 under Vertex's
  30,000,000-byte request limit (above), left for the synthesizer's request, which carries the
  Case plus the members' answers. A run with blob references off refuses at admission any
  selected Case over the inline cap, the gateway's 12 MiB body cap less 256 KiB of request
  headroom (12,320,768 bytes, `INLINE_CASE_LIMIT_BYTES`, OME-1970 decision 8). A run with
  references on serves Cases unchecked; if its first upload finds no upload route, the run turns
  inline and each call whose files are over that same inline cap is refused by name
  (`intent_error`) before it is sent, instead of meeting the gateway's 413 (amended 2026-12-03,
  review of PR 9).
- Configuration is explicit: the engine sends references only when its gateway config says the
  gateway accepts them. No probing per request.
  (Amended 2026-12-02, owner, OME-1970 PR 9 and PR 10.) References are the default: the Engine
  chart renders `AIGATEWAY_BLOB_REFS=true` (PR 9) and the world config's `blob_refs` defaults to
  on (PR 10), so a pod and a local run take the same path. Off stays explicit, by
  `blob_refs = false` in `url4.toml` or `AIGATEWAY_BLOB_REFS=false`; an empty or unknown env
  value is a config error. The one probe is the run's first upload: no upload route turns the
  run inline, with the inline cap applied per call (above). A replay sends its files the same
  way as a live call, by reference with one upload anew on `blob_unknown` (amended 2026-12-03).

### 5.7 Cache and frozen copies

(Amended 2026-11-26, OME-1970 decision 2: the key stays today's.)

- Both stores key a request by the SHA-256 of its canonical JSON with the file's base64 inside:
  the gateway's response cache and the frozen copy a published run is replayed from. Changing
  what goes into that JSON would stop every stored picture entry from matching, so the response
  cache would pay again and a pinned replay would be refused.
- So the key stays today's. For a request carrying a reference, the gateway hashes the same bytes
  an inline request carries: the JSON before the file, then the stored file as its `data:` URI,
  then the JSON after, streamed into the hash without building the whole string. A reference
  request and the inline request for the same file share one key, and there is no `KEY_REVISION`
  bump; no stored entry or frozen copy is abandoned.
- The gateway hashes the whole file again on every call that references it, about 45 ms for an
  18 MB PDF (extrapolated from 18.7 ms for 8 MB, not measured), off the event loop. Accepted so
  that no cached answer is lost.
- A frozen-copy entry stores the request in reference form (each part as its inline shape with
  `blob:sha256/<hex>` where the file stood, no `x_` fields), with no token, so a row stays a few
  KB. Its digest is the inline request's. (Amended 2026-11-26, OME-1970 PR 5.) Replay of a
  reference request computes that digest from the file too, so the replaying run must hold each
  file under its own token, as a live call must; a missing one is `blob_unknown`, and the
  engine uploads it again. A replay never calls a provider.
- The scope check (5.4) runs before both lookups. The key is computed in a worker thread, which
  reads the file store under its lock.

### 5.8 Errors

| Code | Where | Permanent | When |
| --- | --- | --- | --- |
| `unsupported_content_part` (existing, 422) | gateway | yes | reference part malformed, its type or size differs from the stored file, or sent on a stream (5.2) |
| `invalid_request` (existing, 400) | gateway upload | yes | malformed digest in the path, or no usable run token |
| `blob_digest_mismatch` (new, 422) | gateway upload | yes | uploaded bytes do not hash to the digest in the path |
| `blob_too_large` (new, 413) | gateway upload | yes | file over 15,000,000 bytes |
| `blob_unsupported_media_type` (new, 415) | gateway upload | yes | leading bytes are none of png, jpeg, gif, webp, pdf |
| `invalid_request` (existing, 411) | gateway upload | yes | no `Content-Length` (amended 2026-11-30) |
| `blob_upload_busy` (new, 503, `Retry-After: 1`) | gateway upload | no | the in-flight budget stayed full for 10 s (amended 2026-11-30) |
| `blob_upload_timeout` (new, 408) | gateway upload | no | no chunk for 10 s, or the body not complete within 60 s (amended 2026-11-30) |
| `client_disconnected` (existing, 499) | gateway upload | no | the engine went away mid-upload; one INFO line, nothing stored (amended 2026-11-30) |
| `blob_unknown` (new, 503) | gateway chat and frozen-copy replay | no | the gateway does not hold the file for this run's scope (another run's token, no token, never uploaded, dropped, a restart); answered before the cache lookup, or inside the upstream slot, never after upstream spend; never captured into a frozen copy |
| `x.blob_unknown` (new, engine) | engine, from the gateway's `blob_unknown` | no | the engine uploads again and repeats the call once (OME-1970 PR 8) |
| `request_too_large` (existing, 413) | gateway chat and frozen-copy replay | yes | a reference request's resolved size is over `AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES` (30,000,000), before any cache key or digest (amended 2026-11-30); resolved attachments larger than the whole byte budget (PR 6) |

(Amended 2026-11-26.) The grant codes are gone with the grant. The gateway spells its codes as
plain identifiers, `blob_digest_mismatch` rather than url4's `x.blob_digest_mismatch`, because
every code it writes is declared in its code list, which admits only `[a-z][a-z0-9_]*` (gateway
code provenance, `docs/spec/2026-11-23-gateway-code-provenance.md`); the engine maps them.

No error or log carries file bytes, the run token, the run id or the tenant's email.

## 6. Decided

- Scope: engine and gateway (owner, 2026-11-11).
- Target: about 20 MB per run, inline to providers; no provider uploads (owner, 2026-11-11).
- The gateway gets bytes by an upload from the engine, once per run, stored under the caller
  and the run's token (owner, 2026-11-26, OME-1970 decisions 3 and 4; replaces the grant and the
  fetch of 2026-11-11, because the gateway cannot reach the App).
- The url4 cap first drops to about 6,000,000 bytes in a separate fix (owner, 2026-11-11;
  superseded 2026-11-15 — the gateway cap rose to 12 MiB instead and url4 stays at 8,000,000).
- Benchmark Case files go by reference too (owner, 2026-11-25, OME-1970; replaces "Case
  pictures stay inline").
- The cap follows the path: 20 MB by reference, 8,000,000 bytes inline. (Amended 2026-12-01,
  OME-1970 decision 9: a Benchmark Case takes 28,000,000 bytes by reference and 12,320,768
  inline, 5.6.)
- Inline and reference media share one cache key, and it is today's key: no `KEY_REVISION`
  bump, no stored entry or frozen copy lost (owner, 2026-11-26, OME-1970 decision 2).

## 7. Left to the builder

- The exact field names of the reference part (5.2).
- The byte budget's value with its pod limit, and the file store's final size, both from a Linux
  measurement of the gateway pod's idle memory (5.4, 5.5).
- How the S3 backend writes large blobs (single PUT or multipart).
- How the work splits into units. Suggested: (a) blob store chunked read/write and write-through;
  (b) the gateway upload route and file store (amended 2026-11-26); (c) gateway reference parts,
  resolution, byte budget and today's cache key over a reference; (d) engine uploads, reference
  parts, the run token and inline fallback;
  (e) the cap that follows the path. Each lands alone;
  (e) lands last.

## 8. Prerequisite to check

- Network: whether the hosted gateway can reach the engine App, and over which address. Today
  only the engine calls the gateway. The gateway unit (c) starts by checking the charts and the
  cluster layout; if the gateway cannot reach the App, that unit stops and comes back to the
  owner before any code (owner, 2026-11-11).
- Checked 2026-11-26 (OME-1970): it cannot. The gateway's network rules allow egress only to
  DNS, its database, model providers and tracing, and the App accepts calls only from its own
  platform callers. Hence the upload design in 5.3 and 5.4.

## 9. Acceptance

- The research benchmark re-run on the implementation, one 7.9 MB picture, 20 parallel calls:
  engine peak below 40 MB, longest event-loop stall below 50 ms.
- Gateway, same load: memory for waiting requests independent of file size; peak within the
  byte budget plus process baseline.
- A run with 20,000,000 bytes of attachments completes against a deployed gateway.
- Tests: another run's token, another caller or no token reads nothing; an expired scope reads
  nothing; a run token never appears in a stored cache entry, frozen copy or log line; a
  reference never makes the gateway dial anything; an uploaded file is never written to disk;
  the inline path is byte-identical to today for callers that send `data:` URIs.
