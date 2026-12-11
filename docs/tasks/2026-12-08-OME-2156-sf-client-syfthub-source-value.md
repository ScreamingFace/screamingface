---
id: OME-2156
linear_url: https://linear.app/openmined/issue/OME-2156/add-a-syfthub-source-value-to-the-recipes-and-the-benchmark-runs-of
status: backlog
type: feature
priority: low
labels: [client-sf, agentic, autonomous]
parent: OME-2134
created: 2026-12-08
closed:
---

# Add a SyftHub source value to the recipes and the benchmark runs of the sf client

The `sf` Python client gets a value for a SyftHub source. A recipe can hold it, and a chat call or a benchmark run with that recipe sends the caller's SyftHub token.

**Why.** Today the client can use a source only when the user writes the recipe as url4 text, and only in a chat call (`OME-2152`). A recipe object has no piece for a source, and `sf.evaluate` sends no token. So a benchmark cannot measure a recipe that reads a Syft source.

**What it does**

* A new value for a source (working name `sf.SyftHub`). It holds the source id (`owner/slug`), the query and the limit. The query belongs to the source and is the user's text. It does not come from a model.
* A marker (working name `sf.INPUT`) as the query asks for the text that the step gets. At the start of a recipe, that is the request input. In a benchmark run, it is the Case input.
* The value is a recipe piece of the same type as a model. It works as a member of a `Fanout`, as a stage of a `Pipeline`, and in a new `context` keyword of `sf.Model`.
* Limits of the first version: a recipe cannot end with a source, and a block that has a source member takes `sf.Synthesize` and `sf.Concat` only.
* For tests only: the value can be called alone, with no model, to check a source id, a query and a token. The result is the documents as text. This is not a use of the product.
* `sf.evaluate` and `recipe.chat` accept `source_tokens`, as the chat calls do. The token rules of `OME-2152` stay: the token is in the header only, never in the recipe text, a run record, a log or a file.
* The client refuses these before a request: a source alone as the benchmark Candidate, a capture or a replay with a source, a source in a place where it cannot work (for example as the writer of `sf.Synthesize`), and an Engine that does not have the route.
* A benchmark run with a source can be submitted to the leaderboard. The entry has no frozen copy.
* With a fixed query, each Case makes the same Hub call. This is accepted.
* Docs: the client README, the changelog, and the pages of the public docs.

**Not in this item**

* A source alone as a benchmark Candidate.
* A query template with text around the input.

**Done when** the client tests prove each line above with a mock Engine, the compiled text of each form runs on a local Engine with a fake Hub, and the client gates stay green.

Needs `OME-2135` (the route), `OME-2136` (the header reader), `OME-2152` (the token keyword) and `OME-2155` (the Engine side of a benchmark run with a source).

- Parent epic: `OME-2134` (the owner moved this part into the epic on 2026-12-08; approval point 7 of the epic covers it and waits for the product answer).
- Spec: `docs/spec/2026-12-03-syfthub-search-route.md` (D16, revision 7, approved by the owner on 2026-12-08)
- Plan: `docs/plan/2026-12-05-syfthub-search-route.md` (U9, U10, U11)
- Ledger: `docs/work/2026-12-03-syfthub-search-route.md`
