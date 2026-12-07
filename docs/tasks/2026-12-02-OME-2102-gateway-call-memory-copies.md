---
id: OME-2102
linear_url: https://linear.app/openmined/issue/OME-2102/free-a-model-calls-request-from-ai-gateway-memory-when-the-call-ends
status: Done
type: task
priority: high
labels: [aigateway, agentic, autonomous]
parent: OME-1330
created: 2026-12-02
closed: 2026-12-02
---

# Free a model call's request from AI Gateway memory when the call ends, and stop copying its Case files per call

A traced run of one 29,333,782-byte blob-reference call showed where the gateway's per-call
memory goes. While the call ran it held three copies of its request (the `data:` URI it built
from each stored file, LiteLLM's JSON string, httpx's bytes). After it ended, its httpx request
stayed alive: the usage-accounting collector kept a reference to it, and the collector outlives
the call. Four queued calls of that size peaked at 457.8 MiB of the pod's 512.

The collector now lets a request go once its send is resolved, and the file store holds each file
as its ready-made `data:` URI, which a call sends without copying. The same four calls peak at
352.7 MiB. `DISPATCH_MEMORY_FACTOR` stays 7.7 (owner decision, 2026-12-02).

Ledger: `docs/work/2026-12-02-gateway-call-memory-copies.md`.

- 2026-12-02: filed at PR-open, closed on merge. Owner-verify: watch `sf-aigw` memory under a
  reference run once the Engine's `blob_refs` flag is on.
