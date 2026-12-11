---
id: OME-2135
linear_url: https://linear.app/openmined/issue/OME-2135/add-the-syfthub-route-query-one-syft-space-source-and-return-its
status: backlog
type: feature
priority: low
labels: [screamingface-engine, agentic, autonomous]
parent: OME-2134
created: 2026-12-07
closed:
---

# Add the /syfthub route: query one Syft Space source and return its documents as text

The Engine gets a built-in url4 route, `/syfthub`. It takes a source id and a query, asks the Syft Space through the SyftHub Python SDK, and returns the documents as one text.

**What it does**

* `/syfthub(owner/slug)!'query';limit=N`, with `limit` from 1 to 20 (default 5).
* The result is numbered blocks, best match first, with title, URL and date when the source gives them. No documents is a normal result, not an error.
* It queries only the Space that the operator configured, and only free sources.
* It stops after 45 seconds and never follows a redirect to another host.
* Each failure has its own error code, and the caller of the run route sees that code.
* The Engine README gets a section with examples and the common mistakes.

**Done when** the route passes its tests against the SDK's in-memory fake Hub, and one real query works on a local Engine.

Not here: how the token reaches the run. That is the next issue of this epic.

- Parent epic: `OME-2134` (proposed on 2026-12-07 with the owner's consent; scope approval by Irina and Kevin is pending).
- Spec: `docs/spec/2026-12-03-syfthub-search-route.md`
- Plan: `docs/plan/2026-12-05-syfthub-search-route.md`
- Ledger: `docs/work/2026-12-03-syfthub-search-route.md`
