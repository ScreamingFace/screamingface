# Similarity vote (OME-2183): overview

**Ticket:** OME-2183 "Add embedding-based voting for model response agreement" · **Date:** 2026-12-14
**Status:** draft, waits for the owner's approval · **Work ledger:** `docs/work/2026-12-14-similarity-vote.md`

## 1. Summary

`sf.Vote` counts only answers that are the same text. Thus a cascade of three cheap models cannot see that
the models agree when they give the same answer in different words. `[stated prompt]`

This feature adds a new step, `sf.SimilarityVote(embedding_model=..., threshold=...)`. For each Case, the
Engine asks an embedding service for one vector for each member answer, computes the cosine similarity of
each pair, and puts the answers in strict groups: an answer joins a group only if it is similar to each
answer in that group. The largest group wins, and `sf.agreement()` is the share of that group. A cascade or a
gate can then keep an answer that the members agree on and escalate the other Cases.

The embedding call does not go through aigateway. It goes to a new component, `apps/embeddings`, which is a
transparent interface between the Engine runner and the embedding mechanism. The mechanism (a hosted
platform, or a self-hosted server) is a backend plugin that the operator selects in configuration. The wire
between the Engine and the component does not change when the mechanism changes. `[stated ans:Q2]`

## 2. Subsystems and ownership

| Subsystem | What this feature adds | Landing |
|---|---|---|
| `packages/screamingface` (Client SDK) | the step `sf.SimilarityVote`, the compiler branch, the refusals before a Run, the url4 round trip, the Case view section | `pkg` (client) |
| `apps/screamingface-engine` (Engine) | the route `/ensemble/similarity/v1`, the pure operator `similarity_mode@1`, the evidence record, capture and replay through the frozen-copy tool lane, the model list route, the capability id, the runner environment name | `app` (Engine) |
| `apps/embeddings` (new component) | an OpenAI-compatible embeddings service with a backend port, a model table, a price table and input caps; CI, chart, dev image | a new landing label (an owner action in the Linear UI) |
| `apps/aigateway` | nothing. The frozen-copy tool lane is used as it is. | — |
| `packages/url4` | nothing. | — |
| Infrastructure repository | the deployment of the component on dev, and the network policy from the runner to the component. This is not a part of this repository. | handoff |

## 3. Documents and reading order

| # | Document | Content | Scenarios | TDD cases |
|---|---|---|---|---|
| 1 | `00-overview.md` | this document; the interview ledger | — | — |
| 2 | `prd/similarity-vote-step.md` | flow: the author writes the step, the SDK compiles and refuses | 17 | 20 |
| 3 | `prd/strict-group-operator.md` | component: the pure group rule and the combine contract additions | 19 | 21 |
| 4 | `prd/similarity-call.md` | flow: the Engine route, failures, capture and replay, accounting, local mode | 21 | 27 |
| 5 | `prd/embeddings-service.md` | component: `apps/embeddings` and its repository wiring | 24 | 27 |
| 6 | `prd/report-display.md` | flow: groups and similarity numbers in the Case view and in the export | 10 | 10 |
| 7 | `erd.md` | the records: model table, wire records, evidence | — | — |
| 8 | `contracts.md` | one contract for each connection (C1 to C11) | — | — |
| 9 | `test-plan.md` | strategy, risk register, pinned test files, exit criteria | — | — |

One path of a Case, with the document that owns each step:

```
recipe (sf.SimilarityVote)                         prd/similarity-vote-step.md
  └─ compile ──► url4: members → similarity_1 → combine          contracts.md C1
Engine runner, for each Case
  ├─ members answer (aigateway, no change)
  ├─ /ensemble/similarity/v1                       prd/similarity-call.md
  │     ├─ extract + normalize, remove duplicates
  │     ├─ replay?  frozen copy tool lane ───────► aigateway     contracts.md C5
  │     └─ live:    POST /v1/embeddings ─────────► apps/embeddings   contracts.md C2
  │                                                   └─ backend plugin ──► server   contracts.md C3
  │     returns the similarity matrix                             contracts.md C4
  └─ /ensemble/combine/v1  similarity_mode@1       prd/strict-group-operator.md
        returns the winner + the evidence                         contracts.md C8
SDK report: Case view, JSON export                 prd/report-display.md
```

## 4. Relation to earlier decisions

- The first combine spec put similarity out of scope: "Semantic or embedding similarity".
  `[existing docs/spec/2026-09-30-e4a-deterministic-combine/prd/answer-operators.md:142]`
  OME-2183 opens that item again. This spec replaces that line for the new step only. The rule "the vote
  makes no model call" stays true for `sf.Vote` and for the combine step: the embedding call is a different
  url4 source. `[stated ans:Q1]`
- The consistency spec keeps a semantic match for `sf.Consistency` as "not planned". This spec does not
  change that. `[existing docs/spec/2026-10-16-e4b-consistency/00-overview.md]`
- The failed-member rule of OME-2182 (a failed member is a vote against the winner) applies to the new
  operator with no change. `[existing apps/screamingface-engine/src/screamingface_engine/combine/operators/select.py:44]`

## 5. Interview ledger

Each `ans:Qn` tag in the documents refers to a row of this table. The answers are the owner's words. The
questions are in a short form.

| Q | Question (short form) | Answer |
|---|---|---|
| Q1 | The recommended design: a new step `sf.SimilarityVote`; the embedding call as a separate url4 source before the combine call, which returns only a matrix of pairwise similarity; a pure operator in the combine core that makes the groups. | "Great! I like this direction." |
| Q2 | Where is the embedding call built? | "But instead of building the embedding piece in the aigateway, i`d like to build it as a new component to act as a transparent interface between the runner and the actual embedding mechanism. Also we need to design and make it so it becomes easy to replace whatever embedding choice we decide (either passing it forward to embedding platforms like openai embedding services or proxying it for a self hosted embedding server/plugin." |
| Q3 | Decision 1: the component is `apps/embeddings`. | "1 - yeah" |
| Q4 | Decision 2: the platform key is in the component, and the component returns a cost from a model price table. | "2 - yeah" |
| Q5 | Decision 3: the first backend is an OpenAI pass-through on dev; the prod backend is selected after Steven Kolawole's calibration. | "3 - ok" |
| Q6 | Decision 4: there is no cache in version 1. | "4- yeah, no cache will be needed" |
| Q7 | Decision 5: a local Engine can point directly at an OpenAI-compatible URL; that call has no price. | "5 - yup" |
| Q8 | The public surface: a new step, or a parameter on `sf.Vote`? | "sf.SimilarityVote (Recommended)" |
| Q9 | The group rule. | "Strict groups (Recommended)" |
| Q10 | What happens when the embedding call fails, or an answer is too long for the embedding model? | "Step fails (Recommended)" |
| Q11 | Does version 1 support capture and replay (frozen copy)? | "Yes, capture + replay (Recommended)" |
| Q12 | The threshold. | "Required, no default (Recommended)" |
| Q13 | Does version 1 take `weights=`? | "No, unweighted only (Recommended)" |
| Q14 | Which text is embedded when the author writes no `over=`? | "The whole reply" (the recommended option was a different one) |
| Q15 | Where does the author see the groups and the similarity numbers? | "Case view + export (Recommended)" |
| Q16 | The protection of the platform key against too much use. | "Input caps only" (the recommended option was a different one) |
| Q17 | The release lane of the component. | "Dev image only (Recommended)" |
| Q18 | The CODEOWNERS entry of `apps/embeddings`. | "You (Recommended)" — the owner of OME-2183 only |
| Q19 | The Linear parent for the sub-issues. | "Decide at PR-open (Recommended)" |

Two answers are not the recommended option. The documents follow the owner's answer:

- **Q14, the whole reply.** Consequence: a long reply can be longer than the input cap of the model, and
  then the step fails (Q10). The author can set `over=` to select a shorter text. Risk R11 of `test-plan.md`.
- **Q16, input caps only.** Consequence: a permitted peer that sends many requests is not stopped by the
  component. Risk R3 of `test-plan.md`.

## 6. Global assumptions

1. The hosted platform and the self-hosted servers give the OpenAI embeddings reply shape. I did not make a
   live call for this spec. `[proposed]`
2. The frozen-copy tool lane accepts the similarity result (smaller than 8 KiB) under its entry size cap. I
   did not read the cap value. `[proposed]`
3. A panel has not more than 16 members. `[proposed]`
4. The deployment of `apps/embeddings`, its secret and the network policies are work in the infrastructure
   repository, after this repository gives a dev image. `[stated ans:Q17]`
5. The Engine and the component are on the fleet before the SDK release that has the step. `[proposed]`
6. No Linear issue, epic or label is made from this spec. The filing is at PR-open, with the owner's
   confirmation. `[stated ans:Q19]`

## 7. Deferred questions

| # | Question | Owner | Default if there is no answer |
|---|---|---|---|
| D1 | Which backend does prod use? (`[stated ans:Q5]`: after the calibration.) | owner, with Steven Kolawole | A self-hosted server with an open model: no answer text goes to a third party, and the weights are fixed. |
| D2 | Steven Kolawole's inputs: which text he compares, which benchmarks and embedding model he uses, how many members must agree. | owner | The spec does not depend on them. They select the first rows of the model table. |
| D3 | Which Linear epic is the parent of the sub-issues (Engine, SDK, component)? (`[stated ans:Q19]`) | owner, at PR-open | I propose a parent at PR-open; I make no epic without direct consent. |
| D4 | The landing label for `apps/embeddings`. | owner (Linear UI) | Until the label exists, the component sub-issue cannot be filed with a correct landing. |
| D5 | The accounting of a replayed similarity call. | plan phase | The stored token count, a cost of zero, a cache record with one hit. The plan must confirm this against the chat replay rule in the code. |
| D6 | The prices of the dev model table. | owner, at deployment | The provider's public price list on the deployment day. |

## 8. Out of scope for the full feature

A cache; a rate limit for each user; a tagged release and a prod deployment of the component; `weights=` on
the step; a default threshold; a judge-based similarity; a semantic match for `sf.Consistency`; the Studio
recipe builder; a change in `apps/aigateway` or in `packages/url4`. Each item has its source in the PRD
that owns it.
