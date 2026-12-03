---
id: OME-2004
linear_url: https://linear.app/openmined/issue/OME-2004/the-production-ai-gateway-pod-is-oom-killed-again-and-again-16
status: Done
type: bug
priority: high
labels: [bug, aigateway, agentic]
parent: none
created: 2026-11-23
closed: 2026-11-30
---

# The production AI Gateway pod is OOM-killed again and again (16 restarts in 3.5 days, 512Mi limit)

The gateway kept every model call's encoded JSON request body in memory after the call ended.
httpx makes each `Response` and its bound stream point at each other, and the `Request` with its
body hangs off that loop, so only CPython's full cyclic GC could free it, and the gateway rarely
reaches one. On a $0 repro (stub upstream, LiteLLM's OpenRouter path, two 45.7 MB picture calls per
wave) memory grew 217 → 740 MiB in six waves.

The fix breaks the loop once a response is closed (`core/response_release.py`), at every gateway
send site that carries a model-call body: the shared LiteLLM handler (OpenRouter, Anthropic,
Ollama, Hugging Face), the local provider, remote endpoints, Codex, Gemini and Antigravity. The
same repro stays flat at 217 MiB. Not covered: the direct OpenAI provider (its SDK owns the
response) and streaming through LiteLLM.

Ledger: `docs/work/2026-11-30-gateway-httpx-body-leak.md`.
Branch: `OME-2004-gateway-httpx-body-leak`.

PR 2 (`OME-2004-pr2-gateway-malloc-mmap-threshold`): the second cause. glibc's malloc kept the
freed 10-32 MB request bodies in its heap, because it raises its mmap threshold after the first
big free; the gateway image now sets `MALLOC_MMAP_THRESHOLD_=1048576`, which pins a static 1 MiB
threshold, so large allocations that miss the free list use mmap and go back to the kernel on
free; it also turns off glibc's dynamic threshold and trim adjustment. Ledger:
`docs/work/2026-11-30-gateway-malloc-mmap-threshold.md`.

PR 3 (`OME-2004-pr3-gateway-self-sized-memory`, 2 Dec 2026, review fixes 3 Dec): the memory total
the Case-file pools share, and the dispatch budget, are derived at startup from the pod's cgroup v2
memory limit (`core/container_limits.py`), clamped to the node's physical memory, so a 2 Gi pod gets
1,711,551,462 / 222,279,410 without a hand-set value; a 512 Mi pod keeps 262,000,000 / 40,000,000,
an env value always wins, and a limit under 535,872,960 bytes refuses startup. Only the gateway's
own entry reads the limit; the Client SDK's local runtime keeps the defaults. Ledger:
`docs/work/2026-12-02-gateway-self-sized-memory.md`.
