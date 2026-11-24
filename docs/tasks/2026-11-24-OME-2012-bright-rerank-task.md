---
id: OME-2012
linear_url: https://linear.app/openmined/issue/OME-2012
status: in-progress
type: feature
priority: medium
labels: [screamingface-engine, agentic, autonomous]
parent: OME-1299
created: 2026-11-24
closed:
---

# Add BRIGHT reranking as a local inspect Task scored by nDCG@10

BRIGHT's reranking experiment as the Benchmark `bright_rerank`: the paper's BM25 picks each
question's documents once, offline (published as `shubham3121/bright-bm25-top100`); the
Candidate reorders the first 30; a deterministic scorer computes nDCG@10, and the Headline
Score is the mean of the 12 subject means.

- Spec and plan: `docs/spec/2026-11-20-bright-rerank-task.md` and
  `docs/plan/2026-11-20-bright-rerank-task.md`
- Ledger: `docs/work/2026-11-20-bright-rerank-task.md`
