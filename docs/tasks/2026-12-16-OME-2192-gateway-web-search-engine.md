---
id: OME-2192
linear_url: https://linear.app/openmined/issue/OME-2192
status: backlog
type: feature
priority: medium
labels: [aigateway, agentic, design-session]
parent: OME-2161
created: 2026-12-16
closed:
---

# Let a caller pin the web search engine and cap searches on OpenRouter calls

The AI Gateway accepts two search settings (`web_search`, `web_search_excluded_domains`) and
leaves OpenRouter's search engine unset, so OpenRouter picks it per model. A benchmark's
Candidates then search with different tools, the excluded domains are not applied by every
tool, and the reference setup (one Exa search of five results) cannot be reproduced.

Wanted: bounded Gateway settings for the engine (at least `auto` and `exa`), results per
search and searches per request, with today's behaviour when none is sent. This reopens the
`OME-800` rule against naming an engine, so the platform team decides first.

- Consumer: `OME-2193` (the Engine leaf, blocked by this one)
- Found while onboarding `OME-2188`
