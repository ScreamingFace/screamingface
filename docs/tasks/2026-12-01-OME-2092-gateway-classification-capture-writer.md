---
id: OME-2092
linear_url: https://linear.app/openmined/issue/OME-2092/write-router-classification-capture-metadata-in-ai-gateway
status: In Progress
type: task
priority: high
labels: [aigateway, agentic, autonomous, task]
parent: OME-1306
created: 2026-12-01
closed:
---

# Write Router classification capture metadata in AI Gateway

For opted-in Router classification calls, AI Gateway stores the credential-free request and its
response under the exact call key, including Router binding and attempt. This lets a later Engine
seal distinguish missing, refused, failed and stored captures, including stored HTTP errors.

A call without a frozen-copy header performs no capture I/O. A client disconnect is not stored,
and stored errors preserve `Retry-After` when present. A capture failure leaves the live answer
unchanged.

Ledger: `docs/work/2026-11-30-gateway-classification-capture-writer.md`.
Branch: `OME-2092-gateway-classification-capture-writer`.
Linear branch suggestion: `dmitrystebukov/ome-2092-write-router-classification-capture`.
