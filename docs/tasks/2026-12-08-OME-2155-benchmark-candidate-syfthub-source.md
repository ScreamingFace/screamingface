---
id: OME-2155
linear_url: https://linear.app/openmined/issue/OME-2155/run-a-benchmark-candidate-that-reads-a-syfthub-source
status: backlog
type: feature
priority: low
labels: [screamingface-engine, agentic, autonomous]
parent: OME-2134
created: 2026-12-08
closed:
---

# Run a benchmark Candidate that reads a SyftHub source

The Engine runs a benchmark Candidate whose recipe reads a SyftHub source, and tells the client that it can.

**Why.** `POST /runs` reads the token header (`OME-2136`), and the route works in any expression (`OME-2135`). But no test runs a benchmark Candidate with the route. Some parts of a benchmark run were made for recipes that have model calls only. The `sf` client needs a proven Engine path before it can compile a recipe with a source.

**What it does**

* Tests with a fake Hub run a benchmark Candidate with a source in each form that the client compiles: as a member of a block, as a stage of a pipeline, and as the context of a model.
* The Engine advertises a capability id for the route. The client reads it and refuses a run before a request when the Engine has no route.
* A model call that reads a source gets the Case input and the documents as separate parts. A Case with pictures or chat messages keeps them.
* When the query is the conversation of a chat call, or a Case with messages or pictures, the route uses the text of the last user message as the query.
* Each model call after a source skips the shared request cache, the judge call included. A test proves it.
* A source call that fails gives the Case a readable error with the code of the route. A credential error (no token, or a refused token) stops the run at the first Case.
* A source call has no model usage. The cost summary and the report of the run stay correct.
* The refusal of a capture run and of a replay run stays as it is in `OME-2135`.

**Not in this item**

* A source alone as a benchmark Candidate. A Candidate always has a model.
* A frozen copy of Syft results.

**Done when** the tests pass with the fake Hub and a small benchmark on a stub gateway, and the Engine gates stay green.

Needs `OME-2135` (the route), `OME-2136` (the header reader) and `OME-2139` (the list of routes for each call).

- Parent epic: `OME-2134` (the owner moved this part into the epic on 2026-12-08; approval point 7 of the epic covers it and waits for the product answer).
- Spec: `docs/spec/2026-12-03-syfthub-search-route.md` (D16.2, D16.6, revision 7, approved by the owner on 2026-12-08)
- Plan: `docs/plan/2026-12-05-syfthub-search-route.md` (U8)
- Ledger: `docs/work/2026-12-03-syfthub-search-route.md`
