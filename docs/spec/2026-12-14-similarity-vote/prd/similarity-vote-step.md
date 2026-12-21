# PRD: similarity vote step (`sf.SimilarityVote`)

**Source:** prompt, ans:Q1, ans:Q8, ans:Q12, ans:Q13, ans:Q14, ans:Q27, ans:Q29 · **Priority:** P1
**Lifecycle:** planned · **Owner:** the owner of OME-2183

## 1. Summary and user story

As a recipe author, I want a vote that puts answers with the same meaning in one group, so that my cascade
keeps an answer that the cheap models agree on and escalates only when they do not agree.

```python
panel = sf.Fanout([A, B, C]) >> sf.SimilarityVote(
    embedding_model="text-embedding-3-small",
    threshold=0.85,
)
recipe = sf.Cascade(panel, sf.escalate_if(sf.agreement() < 1.0), LARGE)
report = sf.evaluate(recipe, benchmark="...", limit=20)
```

## 2. Background and constraints

- "Add `sf.SimilarityVote(embedding_model=...)` or `sf.EmbeddingVote(embedding_model=...)` to measure semantic
  agreement using an embedding API". `[stated prompt]`
- "The cascade should keep an agreed answer and escalate disagreements to a stronger model or fusion."
  `[stated prompt]`
- "This should unblock Steven Kolawole’s early experiments." `[stated prompt]`
- The step is `sf.SimilarityVote`; `sf.Vote` does not change. `[stated ans:Q8]`
- `threshold=` is necessary and has no default. `[stated ans:Q12]`
- `embedding_model=` is necessary and has no default in version 1. The name is the name that the embedding
  server uses, so a default would depend on the server. The examples use the Gemini embedding model on
  OpenRouter, `google/gemini-embedding-001`. A default can come after the comparison of the models on real
  data. `[stated ans:Q27]`
- With strict groups, `sf.agreement() >= 1` is true only when each pair of members is at or above the
  threshold and no member failed. This is the minimum rule at the threshold of the step. `[implied]`
- Version 1 is unweighted; the SDK refuses `weights=` on this step. `[stated ans:Q13]`
- When the author writes no `over=`, the embedded text is the whole reply. `[stated ans:Q14]`
- Component PRD that this flow uses: `prd/strict-group-operator.md`. Flow that runs inside the Engine:
  `prd/similarity-call.md`.

### 2.1 Current behavior and the delta

- `sf.Vote(*, over="last_line", normalize=..., weights=None, verify=None)` is a reduce step.
  `[existing packages/screamingface/src/screamingface/_surface/steps.py:37]`
- A Gate that reads `sf.agreement()` accepts only a `sf.Vote` as its reducer step.
  `[existing packages/screamingface/src/screamingface/_surface/gate.py:328]`
- A cascade tier before an `sf.escalate_if` line must end in a reducer step.
  `[existing packages/screamingface/src/screamingface/_surface/cascade.py:99]`
- The compiler writes one combine source for a reducer, with the spec as the intent.
  `[existing packages/screamingface/src/screamingface/_evaluation/candidate.py:1098]`
- A signal model call is a separate source with its own operation.
  `[existing packages/screamingface/src/screamingface/_evaluation/reducer_signals.py:246]`
- The SDK refuses a reducer operator that the Engine catalogue does not serve, before the Run is registered.
  `[existing packages/screamingface/src/screamingface/_evaluation/operators.py:34]`
- The SDK asks for an Engine capability only for a Router today.
  `[existing packages/screamingface/src/screamingface/_evaluation/capability_requirements.py:38]`
- The operation kinds come from one rule. `[existing packages/screamingface/src/screamingface/_evaluation/topology.py:169]`
- The Studio compiler mirror has no reducer steps. `[existing apps/screamingface-studio/frontend/src/lib/recipe.ts]`

**The delta:** a new public step, a new internal reducer node, one new source and one new operation kind
(`similarity`) in the compiled Candidate, one new context key in the combine call, a new capability
requirement, and the rebuild of the step from a url4 text.

### 2.2 The step `[stated ans:Q8]`

```python
sf.SimilarityVote(
    *,
    embedding_model: str,              # necessary; the model name of the embedding server
    threshold: float,                  # necessary; 0 < threshold <= 1            [stated ans:Q12]
    over: str | sf.Extract = "whole",  # the text to embed                         [stated ans:Q14]
    normalize: str | None = <the default normalizer of sf.Vote>,                 # [proposed]
)
```

- The step has no `weights=` and no `verify=` parameter. `[stated ans:Q13]`
- The step is not a subclass of `sf.Vote`. The checks that accept "a vote" accept both steps through one
  shared definition. `[proposed]`

## 3. Scenarios and acceptance criteria

### 3.1 Happy path

- **ST-S1 write the step.** `[stated ans:Q8]`
  Given an embedding model id and a threshold of 0.85, when the author builds the step, then the step holds
  `embedding_model`, `threshold`, `over = "whole"` and the default normalizer.
- **ST-S2 compile.** `[stated ans:Q1]`
  Given `sf.Fanout([A, B, C]) >> sf.SimilarityVote(...)`, when the SDK compiles the Candidate, then the url4
  has, after the member sources, one source on `/ensemble/similarity/v1` and then one source on
  `/ensemble/combine/v1`. The combine spec has `reducer = "similarity_vote"`, the reduce step
  `similarity_mode@1` with the threshold, the select step `first_holder@1`, and `weights = null`. The combine
  context has the key `similarity`, bound to the output of the similarity source.
- **ST-S3 a cascade keeps or escalates.** `[stated prompt]`
  Given the cascade of §1 and a Case where the three cheap models agree in different words, when the Case
  runs, then the answer is the answer of the first member of the group and the large model is not called.
  Given a Case where they do not all agree, then the large model gives the answer.
- **ST-S4 the report has the operation.** `[stated ans:Q15]`
  When the Run ends, then each Case has one operation of the kind `similarity` with its accounting, and the
  combine evidence has the `similarity` record (`prd/report-display.md`).

### 3.2 Error paths

- **ST-S5 a bad argument.** `[stated ans:Q12]` `[stated ans:Q13]`
  Given no `threshold`, a threshold that is not a real number, is a bool, is not more than 0 or is more than 1;
  or no `embedding_model`, an empty one, or one with a control character; or a `weights=` argument;
  when the author builds the step, then the SDK raises a `TypeError` or `ValueError` that names the argument
  and the rule. The message for `weights=` says that this step is unweighted and names `sf.Vote`.

### 3.3 Derived scenarios (risk order)

- **ST-S6 the Engine does not support the step.** `[proposed — gap §dependency]` H×M
  Given an Engine that does not advertise the capability `similarity-vote-v1`, or whose operator catalogue has
  no `similarity_mode@1`, when the author calls `sf.evaluate`, then the SDK refuses before it registers a Run
  and before a paid call, with the existing capability or catalogue message.
  `[existing packages/screamingface/src/screamingface/_engine/capabilities.py:121]`
- **ST-S9 no chat probe for the embedding model.** `[implied]` H×M
  Given a Candidate with a similarity vote, then `Candidate.models` does not contain the embedding model id,
  the model preflight sends no chat request to it, and the Candidate has the id in a separate field
  `embedding_models`. `[existing packages/screamingface/src/screamingface/_evaluation/runner.py:954]`
- **ST-S10 a Gate and a Cascade accept the step.** `[stated prompt]` H×H
  Given `sf.Gate(when=sf.agreement() >= 0.67, then=sf.SimilarityVote(...), otherwise=LARGE)`, or the step at
  the end of a cascade tier, then the SDK accepts it in each of these places, as it accepts `sf.Vote`.
- **ST-S18 a Router refuses the step in version 1.** `[stated ans:Q30]` M×M
  Given `sf.Router(..., synthesizer=sf.SimilarityVote(...))`, when the author makes the Router, then the SDK
  raises a `TypeError` before it registers a Run and before a paid call. The message names
  `sf.SimilarityVote` and says that a Router does not accept it in this version. A Router with `sf.Vote`
  does not change. The Engine refuses a hand-written url4 that puts the reducer `similarity_vote` in a
  Router block, with its existing check.
  `[existing apps/screamingface-engine/src/screamingface_engine/world/router_vote.py:118]`
- **ST-S11 the url4 round trip.** `[implied]` M×M
  Given the compiled url4 of ST-S2, when the SDK rebuilds the recipe from it, then the result is the same
  `sf.SimilarityVote` step with its operator pins (`over='whole@1'`, `normalize='text@1'`, as a rebuilt
  `sf.Vote`), and a second compile gives the same bytes.
  `[existing packages/screamingface/src/screamingface/_surface/rebuild.py:427]`
- **ST-S12 two compiles give the same bytes.** `[existing packages/screamingface/src/screamingface/_evaluation/candidate.py:137]` M×M
  The compiler can run two times for one Candidate; the two url4 texts are the same.
- **ST-S13 the operation order.** `[existing packages/screamingface/src/screamingface/_evaluation/candidate.py:857]` M×M
  The operations of the step are in the order members, samples, signals, similarity, combine. The first
  dependencies of the combine operation are still the members, because the Case view reads them by position.
- **ST-S14 capture and replay flags.** `[stated ans:Q11]` M×M
  Given `capture=True` or a frozen copy to replay, then the SDK sends the same flags as for each other
  Candidate; it adds no capability requirement for the frozen copy.
- **ST-S15 a step that the similarity vote cannot have.** `[proposed]` M×L
  Given `over="benchmark"`, then the SDK refuses the step: the benchmark rule reads an answer for grading, and
  the route has no access to it in version 1.
- **ST-S16 the public surface.** `[existing packages/screamingface/tests/public_surface_snapshot.json:1]` M×H
  `sf.SimilarityVote` is in `screamingface.__all__` and in the public surface snapshot.
- **ST-S17 the documentation.** `[stated prompt]` M×H
  The README has one section with the cascade of §1, the meaning of the threshold, the statement that a
  correct threshold depends on the model and on the answer shape, and how to read the similarity numbers in
  the Case view to choose it. The CHANGELOG has one line.
- **The model id is not checked before the Run.** `[stated ans:Q22]` Version 1 has no model list. A model id
  that the server does not have fails the first Case with `embedding_model_unknown`
  (`prd/similarity-call.md` SC-S11). The ids ST-S7 and ST-S8 were the model list checks; they are not used.
- **Cancel, resume, concurrent variants.** No new behavior: the step is one more reducer in a Candidate, and a
  Run has the same cancel and resume rules as before. `[existing packages/screamingface/src/screamingface/runs.py:66]`

## 4. Non-functional requirements

- **Cost for the author:** one embeddings request for each Case that reaches the step, and none when all
  answers are the same text. `[proposed]`
- **Refusal before cost:** each refusal of §3 that the SDK can decide happens before `POST /runs`.
  `[existing packages/screamingface/src/screamingface/_evaluation/operators.py:34]`
- **Compatibility:** a recipe with no similarity vote compiles to the same bytes as before this feature.
  `[implied]`
- **Engine release first:** the Engine release, with the URL of the embedding server in each runner, is on
  the fleet before the SDK release that has the step. `[proposed]`
- **Engine routes that the SDK reads:** `GET /v1/capabilities` and `GET /v1/operators`. The SDK reads no model
  list. The Engine checks the model id at the first call (`prd/similarity-call.md` SC-S11). `[stated ans:Q22]`

## 5. Out of scope

- `sf.EmbeddingVote` as a second name. `[stated ans:Q8]`
- A `similarity=` parameter on `sf.Vote`. `[stated ans:Q8]`
- `weights=` on the step. `[stated ans:Q13]`
- A default threshold. `[stated ans:Q12]`
- A Gate that reads the minimum or the mean of the pairwise similarity. Version 1 writes the two values in
  the evidence; the Gate reads only `sf.agreement()`. This is follow-up work (overview §9). `[stated ans:Q29]`
- A default embedding model. `[stated ans:Q27]`
- The step as the synthesizer of a Router. Version 1 refuses it (ST-S18). The Router support is follow-up F6
  (overview §9): a separate pull request after the SDK pull request. `[stated ans:Q30]`
- The Studio recipe builder. It has no reducer steps today.
  `[existing apps/screamingface-studio/frontend/src/lib/recipe.ts]`
- A chat call (`recipe.chat`) with this step is permitted in the same way as each other reducer; this PRD adds
  no chat-specific behavior. The capability rule of ST-S6 applies to a chat call too: the SDK refuses before
  it sends the chat call. `[implied]`

## 6. Open questions

1. **Steven Kolawole's answers.** The ticket says "Consult Steven as the design takes shape". The owner has
   not yet sent him the three questions: which text he compares, which benchmarks and embedding model he uses,
   and how many members must agree. The spec does not depend on the answers (each is a parameter of the
   recipe), but they select the server and the model name.

## 7. TDD plan

The discipline for each test: write the test first and see it fail for the correct reason (RED). Make the
smallest change that passes (GREEN). Refactor only when the tests are green. One behavior for each test. The order is outside-in: the public step and its refusals first, then the compiled bytes, then the
round trip and the display hooks. The reason: a refusal that comes too late costs the author money.

| # | Test (RED) | Level | Source | Risk | GREEN note |
|---|-----------|-------|--------|------|-----------|
| ST-1 | an Engine with no `similarity-vote-v1` capability is refused before `POST /runs` and before a chat call (ST-S6) | unit | [proposed] | H×M | `capabilities_for` returns the id for the kind `similarity` |
| ST-3 | the embedding model is not in `Candidate.models` and gets no chat probe (ST-S9) | unit | [implied] | H×M | a separate `embedding_models` field |
| ST-4 | no threshold, a bool, 0, 1.5, NaN are refused; 1 and 0.01 are accepted (ST-S5) | unit | [stated ans:Q12] | H×H | validation in `__init__` |
| ST-5 | `weights=` is refused with the message that names `sf.Vote` (ST-S5) | unit | [stated ans:Q13] | M×H | an explicit keyword trap |
| ST-6 | the default `over` is `"whole"` and the compiled extract step is `whole@1` (ST-S1) | unit | [stated ans:Q14] | H×M | the default argument |
| ST-7 | the compiled url4 has the similarity source before the combine source, and the pinned spec JSON (ST-S2) | unit | [stated ans:Q1] | H×H | `SimilarityVoteNode` + the compiler branch |
| ST-8 | the combine context has `similarity` bound to the similarity source (ST-S2) | unit | [stated ans:Q1] | H×M | the context builder |
| ST-9 | a Gate on `sf.agreement()` and a cascade tier accept the step (ST-S10) | unit | [stated prompt] | H×H | one shared "vote steps" definition |
| ST-10 | an operator catalogue with no `similarity_mode@1` is refused with the catalogue message (ST-S6) | unit | [existing packages/screamingface/src/screamingface/_evaluation/operators.py:34] | M×M | no new code if the pin rule covers it |
| ST-11 | url4 → recipe → url4 gives the same bytes (ST-S11) | unit | [implied] | M×M | `rebuild.py` + the topology node |
| ST-12 | two compiles give the same bytes (ST-S12) | unit | [existing packages/screamingface/src/screamingface/_evaluation/candidate.py:137] | M×M | no counter that survives a compile |
| ST-13 | the operations are in the order members, similarity, combine, with the kind `similarity`, and the compiled operation list has it (ST-S13, ST-S4) | unit | [existing packages/screamingface/src/screamingface/_evaluation/topology.py:169] | M×M | a new role in `_operation_shape` |
| ST-20 | with `capture=True`, the Run request has the same capture fields as for a recipe with `sf.Vote`, and the required capabilities do not get a frozen-copy id (ST-S14) | unit | [stated ans:Q11] | M×M | no new branch in the capability rule |
| ST-15 | `over="benchmark"` is refused (ST-S15) | unit | [proposed] | M×L | validation in `__init__` |
| ST-16 | a recipe with only `sf.Vote` compiles to the same bytes as before (CHAR) | unit | [implied] | M×M | characterization: passes today |
| ST-17 | `sf.SimilarityVote` is in `__all__` and in the public surface snapshot (ST-S16) | unit | [existing packages/screamingface/tests/public_surface_snapshot.json:1] | M×H | export + snapshot update (pinned file) |
| ST-18 | the README example compiles (ST-S17) | unit | [stated prompt] | M×M | the documentation test of the SDK |
| ST-19 | kind cluster: the cascade of §1 on a few Cases keeps on agreement and escalates on no agreement (ST-S3) | E2E | [stated prompt] | H×M | the full path with a stub embedding server |
| ST-21 | a Router refuses the step as its synthesizer with a message that names it; a Router with `sf.Vote` does not change (ST-S18) | unit | [stated ans:Q30] | M×M | one branch in the synthesizer check of the Router |
