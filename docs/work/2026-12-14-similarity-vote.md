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
