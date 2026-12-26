---
id: OME-2217
linear_url: https://linear.app/openmined/issue/OME-2217
status: backlog
type: feature
priority: medium
labels: [screamingface-engine, agentic, design-session]
parent: OME-2161
created: 2026-12-21
closed:
---

# Carry a reply's cited web sources to Benchmark scorers

When a Candidate answers with web search on, the provider returns the reply text and a
separate list of the pages its search found (OpenRouter's `url_citation` annotations). The
Engine keeps only the text, so a scorer never sees the cited pages.

PrivateBench News (`privatebench_news`, `OME-2188`) needs the list: its source harness shows
it to the judge of the control items and credits a reply those pages support
(`web_sourced`). Here the judge is always told no sources were cited, so such a reply scores
0 (3 of 69 Cases in the Kimi K3 run of 2026-12-16). Declared as a Named Deviation.

- Check first, on a live call, that the annotations reach the Gateway's caller. Read from
  code they do (`openrouter_provider/plugin.py`, `response.model_dump()`).
- The Engine keeps the list per reply and carries it to grading, along the path
  `finish_reason` takes. It is dropped today in `world/model_response.py` (`parse_choice`).
- A scorer receives it only when its Benchmark opts in.
- PrivateBench News fills its "Web sources the answer cited" list from it and retires the
  Named Deviation; its revision moves.
- Additive, optional fields only; no other Benchmark's revision and no public report shape
  changes. Links are not read out of the reply text.

Related: `OME-2192`, `OME-2193` (pinning the search engine and its limits).
