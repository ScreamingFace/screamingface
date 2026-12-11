---
id: OME-2139
linear_url: https://linear.app/openmined/issue/OME-2139/give-each-url4-call-the-list-of-routes-that-its-input-came-from
status: backlog
type: feature
priority: low
labels: [url4-sdk, agentic, autonomous]
parent: OME-2134
created: 2026-12-07
closed:
---

# Give each url4 call the list of routes that its input came from

url4 gets one new function, `current_upstream_routes()`. Inside an endpoint handler, it returns the routes that the input of the call can come from, for example `/syfthub` and `/model`. A host can then treat one call differently, and only that call.

**Why.** The Engine must keep model answers that were made from a private Syft source out of the shared request cache of the AI gateway. A result in url4 is plain text, so the text cannot say where it came from. The graph of the expression can.

**What it does**

* The executor keeps one small set for each step: the routes behind its inputs, plus the routes called under it.
* The label follows the data. A call on the documents has the source in its list. So does a later call on that answer, and the reduce step of a fan-out.
* The label does not go where the data does not go. A step before the source, a step beside it, and a different row of an iteration do not have the source.
* A list that url4 fetches before the run starts keeps its routes.
* The list can be too wide and is never too narrow, for text that stays in one process. No label goes to a remote node.
* url4 knows nothing about SyftHub or caches. The grammar, the results of expressions and the existing public names do not change.

**Done when** the url4 tests prove each line above, and the url4 gates stay green.

Used by `OME-2136`: the Engine turns the request cache off for these calls.

- Parent epic: `OME-2134` (proposed on 2026-12-07 with the owner's consent; product approval by Irina on 2026-12-07; Kevin's answer is pending).
- Spec: `docs/spec/2026-12-03-syfthub-search-route.md` (D14)
- Plan: `docs/plan/2026-12-05-syfthub-search-route.md` (U6)
- Ledger: `docs/work/2026-12-03-syfthub-search-route.md`
