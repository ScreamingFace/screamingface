---
id: OME-2101
linear_url: https://linear.app/openmined/issue/OME-2101/write-versioned-router-results-in-the-engine
status: Done
labels: [screamingface-engine, agentic, autonomous]
parent: OME-1306
created: 2026-12-02
closed: 2026-12-02
---

# Write versioned Router results in the Engine

Write Router-bearing benchmark results as `candidate-result.v2`, retaining the Router decision
and selected operations. Keep Router-free v1 results byte-identical and preserve streamed delivery.
Capability advertisement and activation are outside this task.

The dormant writer merged in [#2210](https://github.com/ScreamingFace/screamingface/pull/2210) as
`5be8626dc`. Capability advertisement and activation remain on hold.

Ledger: `docs/work/2026-12-01-c15-engine-result-writer.md`.
Branch: `OME-2101-c15-engine-result-writer`.
