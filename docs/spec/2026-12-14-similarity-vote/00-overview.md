# Similarity vote (OME-2183): overview

**Ticket:** OME-2183 "Add embedding-based voting for model response agreement" · **Date:** 2026-12-14
**Status:** approved by the owner on 2026-12-14; revised on 2026-12-15 (Q20 to Q24: no embeddings component, a cost for
each call) and on 2026-12-17 (Q25 to Q29: feedback on the design, §9; Q30: the Router) and on 2026-12-21 (Q31: one pull request) · **Work ledger:** `docs/work/2026-12-14-similarity-vote.md`

## 1. Summary

`sf.Vote` counts only answers that are the same text. Thus a cascade of three cheap models cannot see that
the models agree when they give the same answer in different words. `[stated prompt]`

This feature adds a new step, `sf.SimilarityVote(embedding_model=..., threshold=...)`. For each Case, the
Engine asks an embedding server for one vector for each member answer, computes the cosine similarity of
each pair, and puts the answers in strict groups: an answer joins a group only if it is similar to each
answer in that group. The largest group wins, and `sf.agreement()` is the share of that group. A cascade or a
gate can then keep an answer that the members agree on and escalate the other Cases.

The embedding call does not go through aigateway. `[stated ans:Q2]` The Engine calls an OpenAI-compatible
server directly: a hosted platform or a self-hosted server. The operator gives the URL and an optional key
in environment variables. To replace the mechanism, the operator changes those two values. Each call has a
cost: the cost in the server reply, or an optional price value multiplied by the token count, or zero. The
hosted Engine uses OpenRouter, so one server gives the Gemini, OpenAI and Voyage embedding models.
`[stated ans:Q21]` `[stated ans:Q22]` `[stated ans:Q24]` `[stated ans:Q25]` `[stated ans:Q26]`

The first version of this spec had a separate component, `apps/embeddings`, between the Engine and the
server. The owner removed it on 2026-12-15, because it was too much to maintain. `[stated ans:Q22]` The port
`EmbeddingClient` in the Engine stays, so that a component can come back later with no change in the SDK,
in the url4 or in the vote.

## 2. Subsystems and ownership

| Subsystem | What this feature adds | Landing |
|---|---|---|
| `packages/screamingface` (Client SDK) | the step `sf.SimilarityVote`, the compiler branch, the refusals before a Run, the url4 round trip, the Case view section | `pkg` (client) |
| `apps/screamingface-engine` (Engine) | the route `/ensemble/similarity/v1` with its client of the embedding server, the pure operator `similarity_mode@1`, the evidence record, capture and replay through the frozen-copy tool lane, the capability id, three runner environment names | `app` (Engine) |
| `apps/aigateway` | nothing. The frozen-copy tool lane is used as it is. | — |
| `packages/url4` | nothing. | — |
| Infrastructure repository | the URL and the Secret with the key for the runner pool, and the network path from the runner to the server. This is not a part of this repository. | handoff |

## 3. Documents and reading order

| # | Document | Content | Scenarios | TDD cases |
|---|---|---|---|---|
| 1 | `00-overview.md` | this document; the interview ledger | — | — |
| 2 | `prd/similarity-vote-step.md` | flow: the author writes the step, the SDK compiles and refuses | 16 | 19 |
| 3 | `prd/strict-group-operator.md` | component: the pure group rule and the combine contract additions | 23 | 25 |
| 4 | `prd/similarity-call.md` | flow: the Engine route, the call to the server, failures, capture and replay, accounting | 29 | 35 |
| 5 | `prd/report-display.md` | flow: groups and similarity numbers in the Case view and in the export | 11 | 11 |
| 6 | `erd.md` | the records: wire records, evidence | — | — |
| 7 | `contracts.md` | one contract for each connection (C1 to C11; C3 and C6 are removed) | — | — |
| 8 | `test-plan.md` | strategy, risk register, pinned test files, exit criteria | — | — |

The totals are 79 scenarios and 90 TDD cases.

One path of a Case, with the document that owns each step:

```
recipe (sf.SimilarityVote)                         prd/similarity-vote-step.md
  └─ compile ──► url4: members → similarity_1 → combine          contracts.md C1
Engine runner, for each Case
  ├─ members answer (aigateway, no change)
  ├─ /ensemble/similarity/v1                       prd/similarity-call.md
  │     ├─ extract + normalize, remove duplicates
  │     ├─ replay?  frozen copy tool lane ───────► aigateway                 contracts.md C5
  │     └─ live:    POST /v1/embeddings ─────────► OpenAI-compatible server  contracts.md C2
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
- A key of a third party already reaches the runner pool as an environment variable (`TAVILY_API_KEY`).
  The key of the embedding server uses the same path. `[existing apps/screamingface-engine/src/screamingface_engine/job_env.py:609]`

## 5. Interview ledger

Each `ans:Qn` tag in the documents refers to a row of this table. The answers are the owner's words. The
questions are in a short form. Q1 to Q19 are from 2026-12-14. Q20 to Q24 are from 2026-12-15, after the
first approval. Q25 to Q29 are from 2026-12-17: one answer of the owner to five questions, after feedback on
the design (§9). Q30 is from 2026-12-17, after the build of the Engine part. Q31 is from 2026-12-21, after the
kind walkthroughs.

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
| Q20 | Can the flexible mechanism be in the similarity route of the Engine, and not in a separate component? | "I still want both." |
| Q21 | Where does a key for the embedding server come from? | "Regarding the key, it must be passed as a env var anyways, no matter if it`s in our prod mode (via helm charts, etc) or in a self-hosted mode (where the user sets a proper server that requires (or not) a key." |
| Q22 | Do I remove `apps/embeddings` from the spec, so that the Engine route calls the embedding server directly? | "nah, that`s feels lots of complexity to handle/maintain. Why not remove the component entirely?" and then "Yes, remove it (Recommended)" |
| Q23 | With no component there is no price table. How does the similarity call get a cost? | "No price" (the recommended option was a different one) |
| Q24 | A call with no price makes the full cost of the Candidate null, and the report shows no cost number. Keep "no price", or add one price value for the runner? | "ok, so let`s return to an actual price (if there`s one), and if it`s self hosted or there`s no price, then we return cost 0 (so sum/aggregation logic always compute something)" |
| Q25 | The hosted server gives the cost of each call in the reply, and its models have different prices. Which cost does the Engine use? | "Great! let`s go with the recommended option in all" — the recommended option: the cost of the reply first, then the price value, then 0 |
| Q26 | Which server does the hosted Engine use? | "Great! let`s go with the recommended option in all" — the recommended option: OpenRouter, with its own key in the runner Secret |
| Q27 | Does `embedding_model=` get a default? The feedback proposes the Gemini model. | "Great! let`s go with the recommended option in all" — the recommended option: no default in version 1; the examples use the Gemini name |
| Q28 | Does a failed embedding call count as disagreement (the feedback), or does the step fail (Q10)? | "Great! let`s go with the recommended option in all" — the recommended option: the step fails in version 1; a follow-up issue |
| Q29 | The feedback asks that the Gate reads the minimum pairwise similarity, with the mean. What is in version 1? | "Great! let`s go with the recommended option in all" — the recommended option: version 1 writes `min` and `mean` in the similarity record, with a failed member as 0; the Gate reads them in a follow-up |
| Q30 | Does a Router accept the step as its synthesizer in version 1? The Router code accepts only `sf.Vote` by name, in fixed checks of the Engine and the SDK. | "ok, let`s go with B now and the Router PR after" — option B: version 1 refuses the step in a Router; the Router support is a separate pull request after the SDK pull request |
| Q31 | How many pull requests has the feature? The plan had three: the spec and the plan (#2389), the Engine, and the Client SDK. | "the whole feature must be in a single PR (the one that currently holds on the specs). we must have everything together there." — one pull request, #2389, has the spec, the plan, the Engine part and the SDK part. The Router support (F6) stays a later pull request |

Answers that a later answer replaced:

- **Q2**, the part "a new component": replaced by Q22. The part "not in aigateway" stays.
- **Q3, Q4, Q16, Q17, Q18** (the name, the key and the price table, the input caps, the release lane and the
  CODEOWNERS entry of the component): not applicable after Q22. No document uses these tags.
- **Q20** (the component and a direct mode together): replaced by Q22.
- **Q23** (no price): replaced by Q24. The reason is a fact from the code that the plan found: one operation
  with a null cost makes the full cost of the Candidate null.
- **Q7**, the part "that call has no price": replaced by Q24.
- **Q7** is now the only path: each Engine, not only a local one, points directly at an OpenAI-compatible URL.
- **Q24:** Q25 adds the cost of the server reply as the first source. The price value stays for a server that
  gives no cost.
- **Q10** stays. Q28 confirms it against the feedback.

These answers have a consequence that a reader must know. The documents follow the owner's answer:

- **Q14, the whole reply.** Consequence: a long reply can be longer than the limit of the server, and then
  the step fails (Q10). The author can set `over=` to select a shorter text. Risk R11 of `test-plan.md`.
- **Q24 and Q25, a cost of zero with no reply cost and no price.** Consequence: if the server gives no cost in
  the reply and the operator sets no price, the cost of each Candidate does not include the embedding calls.
  Risk R6 of `test-plan.md`.
- **Q26, a platform key.** Consequence: the platform pays for the embedding calls of each user.
- **Q28, the step fails.** Consequence: a Case with a failed embedding call is a failed Case. The cascade does
  not escalate it.
- **Q21, a key in the runner environment.** This was not a question with a recommendation; I name it here
  because of its consequence: benchmark plugin code in the runner child can read the key. Risk R14 of
  `test-plan.md`.

## 6. Global assumptions

1. The server gives the OpenAI embeddings reply shape and accepts a bearer key. By its documentation,
   OpenRouter adds `usage.cost` and has the Gemini, OpenAI and Voyage embedding models. I did not make a live
   call for this spec; one live call confirms these points before the build of the route. `[proposed]`
2. The frozen-copy tool lane accepts the similarity result (smaller than 8 KiB) under its entry size cap. I
   did not read the cap value. `[proposed]`
3. A panel has not more than 16 members. `[proposed]`
4. The runner pods can reach the server. I did not check the network policy. The URL, the Secret and the
   network path are work in the infrastructure repository. `[proposed]`
5. The Engine release, with the URL in each runner, is on the fleet before the SDK release that has the
   step. `[proposed]`
6. No Linear issue, epic or label is made from this spec. The filing is at PR-open, with the owner's
   confirmation. `[stated ans:Q19]`

## 7. Deferred questions

| # | Question | Owner | Default if there is no answer |
|---|---|---|---|
| D1 | Closed by `[stated ans:Q26]`: the hosted Engine uses OpenRouter. | — | — |
| D2 | Steven Kolawole's inputs: which text he compares, which benchmarks he uses, how many members must agree. The feedback of 2026-12-17 (§9) gave the embedding models to compare. | owner | The spec does not depend on them. |
| D3 | Which Linear epic is the parent of the sub-issues (Engine, SDK)? (`[stated ans:Q19]`) | owner, at PR-open | I propose a parent at PR-open; I make no epic without direct consent. |

## 8. Out of scope for the full feature

An embeddings component; a price table for each model; a model list and a check of the model id before the
Run; a registry of embedding adapters in the Engine; a cache; `weights=` on the step; a default threshold; a default
embedding model; a Gate that reads the minimum or the mean of the similarity; a failed embedding call that
counts as disagreement; a
judge-based similarity; a semantic match for `sf.Consistency`; the Studio recipe builder; a change in
`apps/aigateway` or in `packages/url4`. Each item has its source in the PRD that owns it.

## 9. Feedback of 2026-12-17 and follow-up work

The owner relayed feedback on the design from the researcher who will use the step. The table gives each point
and its result. Q25 to Q29 are the owner's decisions on it.

| Point of the feedback | Result in version 1 |
|---|---|
| The embedding model is a parameter. | Done: `embedding_model=`. `[stated prompt]` |
| The Gemini embedding model is the default. | No default. The examples use the Gemini name. `[stated ans:Q27]` |
| The call goes through the gateway; the OpenRouter embeddings endpoint also gives OpenAI and Voyage models. | The hosted Engine calls OpenRouter directly, so the three model families are available by name. aigateway does not change. `[stated ans:Q26]` `[stated ans:Q2]` |
| The full matrix, the member ids and the model name are in the run record, so that thresholds can be set offline from one run. | Done: the `similarity` record of each Case, in the evidence and in the JSON export. `[stated ans:Q15]` |
| A timeout or an output that cannot be parsed counts as disagreement, as in OME-2182. | Done by the existing rule: such a member is a failed member, and a failed member is a vote against the winner. `[existing apps/screamingface-engine/src/screamingface_engine/combine/ports.py:206]` `[existing apps/screamingface-engine/src/screamingface_engine/combine/operators/select.py:44]` |
| A failed embedding call counts as disagreement. | Not in version 1: the step fails. Follow-up F2. `[stated ans:Q28]` |
| The Gate reads the minimum pairwise similarity, with the mean. | Version 1 writes `min` and `mean` in the record. `sf.agreement() >= 1` is the minimum rule at the threshold of the step. A Gate reads a closed set of names today, and no similarity number is in it; follow-up F1 adds the two. `[stated ans:Q29]` `[existing apps/screamingface-engine/src/screamingface_engine/combine/ports.py:571]` |

Follow-up work. No issue exists for these items. Each one is filed only with the owner's confirmation (D3).

| # | Item | Proposed place |
|---|---|---|
| F1 | A Gate reads the minimum and the mean of the similarity. This adds two names to the closed set that a Gate reads, in the Engine and in the SDK. | two issues under the parent of this feature (Engine, SDK); the first work after version 1 |
| F2 | A failed embedding call counts as disagreement. This reverses Q10. A matrix of zeros from an outage must not look like real disagreement in the offline data. | one issue under the parent, with the label `design-session` |
| F3 | A default embedding model. | one issue under the parent, with the label `deferred`, until the comparison of the models on real data |
| F4 | An offline helper that votes again with a new threshold; a price for each model; `weights=`; a narrow step; a cache; a check of the model id before the Run. | `improvement-ideas` issues, each with no parent |
| F5 | The URL, the Secret with the OpenRouter key, and the network path from the runner pods to OpenRouter. | a pull request in the infrastructure repository |
| F6 | A Router accepts the step as its synthesizer: a third call in the Router block, the Router checks of the Engine, and the Router compiler of the SDK. A spec addition comes first. `[stated ans:Q30]` | one pull request (Engine and SDK) under the parent of this feature, directly after the pull request of this feature (#2389) |
