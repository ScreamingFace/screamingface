---
ticket: OME-2183   # filed by Irina on 2026-12-10; sub-issues per component are filed at PR-open
stack: repo
status: in_review
started: 2026-12-14
finished:
---

# similarity-vote — spec for an embedding-based vote and a new embeddings component

## Intent

`sf.Vote` counts only identical strings. A cascade of three models cannot see that two models gave the same
answer in different words (OME-2183, for Steven Kolawole's experiments). This unit writes the spec for a new
step `sf.SimilarityVote`, a new Engine route and pure operator, and a new component `apps/embeddings` that
stands between the runner and a replaceable embedding backend. This unit writes documents only. It writes no code.

## Owner decisions before the spec (2026-12-14)

- The embedding call is NOT built in aigateway. A new component is the interface to the embedding mechanism.
- D1: the component name is `apps/embeddings`.
- D2: the component holds a platform key and returns a cost from a model price table. The protection of the key
  is input caps only (interview answer Q16); there is no per-user limit.
- D3: the first backend is an OpenAI pass-through on dev. The prod backend is chosen after Steven's calibration.
- D4: no cache.
- D5: a local Engine can point directly at an OpenAI-compatible URL (for example Ollama). That call is unpriced.

## Interview answers (2026-12-14)

The full table, with the owner's words, is in `docs/spec/2026-12-14-similarity-vote/00-overview.md` §5 (Q1 to Q23).

- The step is `sf.SimilarityVote`; `sf.Vote` does not change.
- Strict groups: an answer joins a group only if it is similar to each answer in that group.
- A failed embedding call, or an answer that is too long, fails the step. There is no fallback and no cut.
- Version 1 supports capture and replay through the frozen-copy tool lane. aigateway does not change.
- The threshold is necessary and has no default. Version 1 is unweighted.
- The default embedded text is the whole reply (not the recommended option).
- The Case view and the JSON export show the groups and the similarity numbers.
- Key protection is input caps only (not the recommended option).
- The component has a dev image only. Its CODEOWNERS entry names the owner of OME-2183 only.
- The Linear parent of the sub-issues is decided at PR-open.

## Revision after the approval (2026-12-15)

- The owner asked why the Engine does not call the embedding server directly. Answers Q20 to Q23 of the
  overview record the discussion.
- Final decision (Q22): the component `apps/embeddings` is removed from the spec. The similarity route of the
  Engine calls an OpenAI-compatible server directly (`EMBEDDINGS_BASE_URL`).
- Q21: the key comes as an environment variable (`EMBEDDINGS_API_KEY`), from a Secret, in the hosted deployment
  and in a self-hosted one. Fact from the code: `TAVILY_API_KEY` already reaches the runner pool in this way.
- Q23: the embedding call has no price (not the recommended option). The cost of a Candidate with a similarity
  vote is partial.
- Removed with the component: the model table, the price table, the model list route, the input caps, the
  `revision` field, the CI lane, the chart and the dev image. The owner decisions D1 to D4 above (the
  component, its key and price table, its first backend) and the answers Q3, Q4, Q16, Q17, Q18 and Q20 do not
  apply any more.
- Files: `prd/embeddings-service.md` is deleted; each other spec document is changed.
- Counts after the revision: 68 scenarios and 79 TDD cases (before: 91 and 105).
- The revision is in the worktree. It is committed only on the owner's word.

## Plan (2026-12-15)

- Plan: `docs/plan/2026-12-15-similarity-vote.md`. Eight build units. The first plan had two build pull
  requests: PR A (Engine, units 1 to 4), then PR B (Client SDK, units 5 to 8). Since 2026-12-21 the build is
  in pull request #2389 with the spec (see "One pull request" below).
- Seven read-only scouts gave the code anchors on `origin/main` 8d1b739c0. I read 44 of the cited lines again.
- Findings that change the spec text (the plan lists them as F1 to F11):
  - F1: a call with no price makes the full cost of the Candidate null. The report and the leaderboard show
    "—", not a partial number. The owner decision "no price" (Q23) was made before this fact was known.
  - F2: a replayed chat call costs 0 with a cache hit; a replayed tool result has no accounting.
  - F3: the frozen copy entry cap is 14 MiB by default. F4: an older SDK decoder refuses the new evidence.
  - F5: the Engine chart renders no NetworkPolicy; the runner egress is in the infrastructure repository.
- Owner answer Q24 (2026-12-15), after F1: each call has a cost. The cost is an optional price value
  (`EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS`) multiplied by the token count, or zero with no price. The cost is
  never null. This replaces Q23 ("no price"). The spec and the plan are changed for it (not committed): 71
  scenarios and 82 TDD cases.
- The plan waits for the owner's approval. No code is written.

## Feedback and decisions (2026-12-17)

- The owner relayed feedback on the design from the researcher who will use the step: the Gemini embedding
  model as the default, with OpenAI and Voyage models through OpenRouter for a comparison; the matrix, the
  member ids and the model name in the run record; missing answers and a failed embedding call as
  disagreement; the minimum pairwise similarity for the Gate, with the mean.
- Checked against the code and the spec. Already covered: the model parameter, the record of each Case, and
  missing or unparsed answers (failed members). Not covered: a default model, a failed embedding call as
  disagreement, and a similarity number for the Gate (a Gate reads a closed set of names).
- New fact, from the OpenRouter documentation (no live call): the embeddings reply has an optional
  `usage.cost`, and the models have different prices. One price value for the deployment is then not correct.
- Owner answer to five questions (Q25 to Q29): "Great! let`s go with the recommended option in all".
  - Q25: the cost of the reply first, then the price value, then 0.
  - Q26: the hosted Engine uses OpenRouter, with its own key in the runner Secret.
  - Q27: no default model in version 1; the examples use the Gemini name.
  - Q28: a failed embedding call fails the step in version 1 (Q10 stays); a follow-up.
  - Q29: version 1 writes `min` and `mean` in the similarity record; the Gate reads them in a follow-up.
- The spec, the plan and the workflow page are changed for these answers (not committed): 77 scenarios and 88
  TDD cases. The follow-up items F1 to F5 are in the overview §9. No issue is filed.
- Owner, 2026-12-17: "yeah, let`s do it", in reply to four requests (the commit and the push; the approval of
  the plan; a key for one live call; the Linear parent). The commit and the push are made on that word, and the
  plan is approved. No key and no parent were given.
- Open: one live call to the OpenRouter embeddings endpoint before the build of the route (unit 3); the Linear
  parent (D3), at the first build PR.
- 2026-12-17, later: the live call was made (plan §12). The build of the Engine part found that a Router
  accepts only `sf.Vote` by name (plan §11, C13). Owner decision Q30: "ok, let`s go with B now and the Router PR after". Version 1 refuses
  the step as a Router synthesizer (ST-S18, ST-21). The Router support is follow-up F6, a separate pull request
  after the SDK pull request. The spec has 79 scenarios and 90 TDD cases.

## Planned changes

- `docs/spec/2026-12-14-similarity-vote/` — `00-overview.md`, `prd/*.md`, `erd.md`, `contracts.md`, `test-plan.md`
- `docs/work/2026-12-14-similarity-vote.md` — this ledger

## Test plan

- Not applicable to this unit (documents only). The spec contains the TDD plan for the build units.

## Acceptance

- The owner approves the spec in plain words.
- Each product decision in the spec has a source tag that points to the ticket, an owner answer, or the code.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** `docs/spec/2026-12-14-similarity-vote/` — `00-overview.md`, `erd.md`, `contracts.md`,
  `test-plan.md`, `prd/similarity-vote-step.md`, `prd/strict-group-operator.md`, `prd/similarity-call.md`,
  `prd/embeddings-service.md`, `prd/report-display.md`; this ledger; the mirror
  `docs/tasks/2026-12-14-OME-2183-similarity-vote.md`. 91 scenarios and 105 TDD cases.
- **Commits:** one commit on the branch `OME-2183-similarity-vote-spec` (owner approval of the spec in plain words,
  2026-12-14: "approved, commit it and open the spec PR"). The PR has the SHA.
- **Gates:** `uv run .claude/scripts/run_gates.py repo` (the repository stack; the mirror status gate is in it).
  Other checks done: each `[existing path:line]` tag was read in the
  worktree at `origin/main` 8d1b739c0; each source tag has one of the five permitted forms; each scenario has
  a TDD case.
- **Deviations:** no diagram was made for `docs/diagrams/`; the overview has a text diagram and the ERD has a
  Mermaid block. Six items are deferred (overview §7). No live call was made; three assumptions are not
  confirmed (overview §6, items 1 and 2; `contracts.md` C8).

## One pull request (2026-12-21)

- Owner decision Q31: "the whole feature must be in a single PR (the one that currently holds on the specs). we must have everything together there."
- Pull request #2389 (branch `OME-2183-similarity-vote-spec`) now has the spec, the plan, the Engine part
  (units 1 to 4), the SDK part (units 5 to 8), the stub embedding server and the walkthrough results. The
  ledgers of the two parts are `docs/work/2026-12-17-similarity-vote-engine.md` and
  `docs/work/2026-12-17-similarity-vote-sdk.md`.
- The branch is rebased on `origin/main` 25a5df4b7. The SDK ledger has the list of the merge conflicts and
  the gate results.
- The branches `similarity-vote-engine` and `similarity-vote-sdk` on the remote are not necessary any more.
  They are deleted only on the owner's word.
- Open for the owner: the repository rule asks for one Linear sub-issue for each changed package (Engine,
  Client SDK). This pull request refers to OME-2183 only.
