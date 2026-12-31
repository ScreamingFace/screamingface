---
id: OME-2193
linear_url: https://linear.app/openmined/issue/OME-2193
status: backlog
type: feature
priority: medium
labels: [screamingface-engine, agentic, deferred, blocked]
parent: OME-2161
blocked_by: OME-2192
created: 2026-12-16
closed:
---

# Let a Benchmark's retrieval policy name the search engine and its limits

A Benchmark's retrieval policy holds a name and excluded domains only. It cannot say which
search engine runs or how much it may search, so every Candidate gets whatever OpenRouter
picks for its model.

Wanted: the policy can optionally declare the engine and the limits (results per search,
searches per request); the Engine passes them to the Gateway on the Candidate's call and
they are part of the Benchmark Revision. A policy that declares none behaves as today.

- Deferred on `OME-2192` (the Gateway leaf)
- First user: the `privatebench_news` row (`OME-2188`), to retire its search-related Named Deviations
