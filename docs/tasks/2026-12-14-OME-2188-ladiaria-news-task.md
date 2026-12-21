---
id: OME-2188
linear_url: https://linear.app/openmined/issue/OME-2188
status: in-progress
type: feature
priority: high
labels: [screamingface-engine, agentic, autonomous]
parent: OME-2161
created: 2026-12-14
closed:
---

# Add the la diaria news benchmark as a local inspect Task with web search

The la diaria news benchmark (`alex-om/ladiaria-news-benchmark`, 69 questions in Spanish written from
la diaria articles) as the Benchmark `privatebench_news`. The Candidate sees the question and its
options, never the article. It may search the web, with `ladiaria.com.uy` and `huggingface.co`
excluded (owner decision 2026-12-16). The house Judge is shown the right outcome and marks the
reply correct, abstain or hallucinate. The headline is the share of Cases where the reply did
what its item expects.

- Spec: `docs/spec/2026-12-14-ladiaria-news-task.md`
- Plan: `docs/plan/2026-12-14-ladiaria-news-task.md`
- Ledger: `docs/work/2026-12-14-ladiaria-news-task.md`
