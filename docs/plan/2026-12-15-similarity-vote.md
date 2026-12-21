# Plan: similarity vote (OME-2183)

Spec: [docs/spec/2026-12-14-similarity-vote/](../spec/2026-12-14-similarity-vote/00-overview.md) (revision
of 2026-12-15: no embeddings component, commit `e82803fb6`; and the decisions ans:Q24 of 2026-12-15 and ans:Q25 to ans:Q29 of 2026-12-17).
Ledger: [docs/work/2026-12-14-similarity-vote.md](../work/2026-12-14-similarity-vote.md).

Short names in this plan: `E/` = `apps/screamingface-engine/src/screamingface_engine/`,
`ET/` = `apps/screamingface-engine/tests/unit/`, `S/` = `packages/screamingface/src/screamingface/`,
`ST/` = `packages/screamingface/tests/`, `H/` = `apps/screamingface-engine/deploy/helm/`.

## 1. Approach

- **One pull request (ans:Q31, 2026-12-21).** The spec, the plan and the eight units are in pull request
  #2389, on the branch `OME-2183-similarity-vote-spec`. The owner's words: "the whole feature must be in a single PR (the one that currently holds on the specs). we must have everything together there."
  The first text of this plan had two pull requests, the Engine first. In the text below, "PR A" means the
  Engine part (units 1 to 4) and "PR B" means the SDK part (units 5 to 8) of that one pull request. The order
  of the units did not change: the SDK contract tests read fixture files that the Engine part writes. The
  spec makes the Engine release a condition for the SDK release (overview §6, assumption 5).
- **One worktree and one branch for each PR**, from `origin/main`: `.claude/worktrees/similarity-vote-engine`
  (branch `similarity-vote-engine`) and `.claude/worktrees/similarity-vote-sdk` (branch
  `similarity-vote-sdk`). Each branch gets its `OME-N` name at PR-open.
- **One commit group for each unit**, in the order of §4. The units of one PR change the same files
  (`E/combine/endpoint.py`, `S/_evaluation/candidate.py`, the snapshots), so the order is linear.
- **Each unit:** a full unit spec (files, signatures, data shapes, exemplar, edge cases, what not to do,
  verification), then RED, then GREEN, then a design review with the PRD as the rubric, then one fix round. A
  structural finding means a new unit spec, not a second fix round. The build follows the `tiered-build` skill.
- **TDD in each unit** follows the order of the PRD §7 table: CHAR rows first, then RED → GREEN → REFACTOR.
- **The anchors in this plan** come from read-only scouts on `origin/main` `8d1b739c0`. I read some of them
  again myself (§2 says which). Each unit spec reads its anchors again before the build, because `main` moves.
- **No live call and no paid test.** Each automatic test uses a stub embedding server or
  `httpx.MockTransport`. No evaluation run. The two kind walkthroughs and the one live check on dev start only
  on the owner's word (§9).
- **PR A changes two files of the SDK package.** The SDK has a copy of the declared failure codes and of the
  Engine operator ids, and tests compare the copies with the Engine (§7). A new code or a new operator in the
  Engine makes the SDK gate red until the copies change. Thus PR A runs the two gates.

## 2. What the code says (answers to the open points of the spec)

| # | Point of the spec | Finding | Effect on the plan |
|---|---|---|---|
| F1 | "The cost of the Candidate is partial" (ans:Q23) | **Not correct as written.** One operation with a null cost makes the full cost of the Candidate null: `E/operation_accounting.py:77` ("absence is contagious") and `E/runner/executor.py` (the run latches "unpriced"). The SDK report then shows "—" with the title "cost not reported by this run" (`S/_ui/report_view.py:389`). The run cost status is `unavailable`, or `partial` when a cache saving exists (`S/report.py:1078`). The leaderboard stores no amount, and the row is not on the Pareto frontier (`apps/scoreboard/src/scoreboard/scores/reproduction_cost.py:40`, `routes/leaderboard.py:108`). There is no "no price" mark for one operation. | Closed by ans:Q24 on 2026-12-15: each call has a cost that is a number (P1). |
| F2 | The accounting of a replayed call (overview D4) | A replayed chat call has a cost of 0 and a cache hit (`E/world/gateway_transport.py:129`, `:1462`). A replayed tool result has no accounting. | P2, which follows from ans:Q24. |
| F3 | The entry size cap of the frozen copy (assumption 2) | The cap is for one entry, request plus reply: 14 MiB by default (`apps/aigateway/src/aigateway/config.py:301`). The similarity result is smaller than 8 KiB. | Closed. No change. |
| F4 | An older SDK and the new evidence (contracts C8) | The decoder is strict. It refuses an unknown key (`S/_evaluation/combine_evidence.py:104`) and an unknown reducer (`S/combine_evidence.py:520`, the closed set at `S/reducer.py:24`). An older SDK that opens a Run with a similarity vote stops with an `ExecutionError`. It shows no wrong data. | Closed. The README of unit 8 says it. |
| F5 | The network path from the runner to the server (assumption 4) | The Engine chart renders no NetworkPolicy (`H/README.md:438`). The egress rules of the runner pods are in the infrastructure repository. | I cannot check it here. It is a handoff (§9, action 6). |
| F6 | How the reduce operator gets the matrix | A reduce operator is `(combine_input: CombineInput, args: OpArgs) -> Reduction` (`E/combine/ports.py:58`, read again). `CombineInput` has no field for it (`:270`, read again). | Unit 1 adds one optional field to `CombineInput`. |
| F7 | How a route records its call | `record_operation_call(output, finish_reason, accounting, signal_accounting)` (`E/operation_calls.py:226`, read again). The operation id is `"op_" + binding`, and the binding must match a closed pattern in the Engine (`E/benchmarks/operation_outputs.py:71`, read again) and in the SDK (`S/_operation_bindings.py:8`, read again). | Units 3 and 6 add `similarity` to the two patterns. |
| F8 | The Budget charge (SC-S18) | The charge comes from `call.signal_accounting` through `call_charge` (`E/benchmarks/operation_outputs.py:311`, `E/budget.py:227`). A record with no numbers gives `unpriced`. | Unit 3 reports a `SignalAccounting` with the cost and the tokens (ans:Q24). |
| F9 | The key in the runner | `TAVILY_API_KEY` is a plain text from `env.get` (`E/world/factory.py:345`). `E/runner/main.py:420` and `:472` log its state and treat it as a secret. | Unit 2 does the same for `EMBEDDINGS_API_KEY`. |
| F10 | The model preflight (ST-S9) | The probe reads `Evaluation.required_models`, which is made from `Candidate.models` (`S/_evaluation/compilation.py:80`). `Candidate` is at `S/_evaluation/model.py:44`. | Unit 6 keeps the embedding model out of `models`. |
| F11 | `sf.Consistency` as an exemplar | It is a signal source, not a reducer step (`S/signal_sources.py:262`). The exemplar for an extra url4 source is `_model_signal_source` (`S/_evaluation/reducer_signals.py:246`). | The exemplar of unit 6. |
| F12 | The cost of a call at the hosted server | OpenRouter documents an optional `usage.cost` in the embeddings reply, and lists Gemini, OpenAI and Voyage embedding models with different prices. One live call on 2026-12-17 confirmed `usage.cost` (§12). | P1. Closed by the live call. |
| F13 | What a Gate can read | A closed set: `agreement`, `chosen:<name>`, `mean:<name>` (`E/combine/ports.py:571`, `E/combine/gate.py:40`). The names are declared signals; no similarity number is in the set. | Version 1 writes `min` and `mean` in the evidence (P14). The Gate reads them in a follow-up (§10). |
| F14 | A member with an empty output, or an output that cannot be parsed | It is a failed member (`E/combine/ports.py:206`), and a failed member is a vote against the winner. | No change. The feedback point is covered. |

## 3. Decisions of this plan (proposed; they need the owner's approval in §9)

| # | Decision | Reason |
|---|---|---|
| P1 | Each call has a cost (ans:Q24, ans:Q25). The cost is the first source that is present: `usage.cost` of the reply; then `prompt_tokens × price / 1 000 000` with the optional value `EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS`, in exact decimal arithmetic; then `"0"`. The cost is never null. | The owner's words: "return to an actual price (if there`s one), and if it`s self hosted or there`s no price, then we return cost 0". OpenRouter gives the cost of each call in the reply, and its models have different prices (F12). This closes F1. |
| P2 | A replayed similarity call reports the stored token count, the cost `"0"` and one cache hit. | The rule of a replayed chat call (F2), and the rule of ans:Q24: a cost is never null. |
| P3 | When the runner has no `EMBEDDINGS_BASE_URL`, or a key with a URL that is not safe, the Engine registers the route with a handler that always fails with `similarity_unsupported`. | The spec says "not registered" and also names the code `similarity_unsupported` (SC-S13, SC-S23). I did not find the code that url4 gives for a route with no handler. A handler that refuses gives the declared code in each case. |
| P4 | The contract cases of the similarity evidence go into a new file, `ET/data/combine_contract/similarity_evidence_cases.json`. | `evidence_cases.json` is a pinned file. The consistency feature made the same choice. One existing test must then read the new file (§7). |
| P5 | The operation kind `similarity` is accounted in the stage `synthesis`. | The call is reducer work, as a judge call is (`S/accounting.py:41`). |
| P6 | The chart follows the Tavily form: `config.embeddingsBaseUrl` for the URL, and a block `embeddings: {enabled, existingSecret, apiKey}` with a template `secret-embeddings.yaml` for the key. | One pattern for each third-party key in the chart (`H/templates/secret-tavily.yaml`). |
| P7 | In the combine context, the key `similarity` comes after `samples` and before `signals`. It is written only for this step. | The context bytes of each other recipe do not change (ST-16). |
| P8 | `sf.SimilarityVote` has no narrow step in version 1. The Engine refuses a spec with the reducer `similarity_vote` and a narrow step. | The spec defines no narrow step for this vote. A narrow step makes the voter list different from the list of the matrix. |
| P9 | `Candidate.embedding_models` is written to the stored result only when it is not empty. An absent key is read as empty. | The stored bytes of each other Candidate do not change. |
| P10 | The matrix check (members, digests, shape) is in the combine core, before the reduce operator runs. The operator reads a checked matrix from `CombineInput.similarity` and finds each row by member id. | The operator plugin stays pure and small; the check has one home. |
| P11 | The pre-run refusal messages that name `sf.Vote` (for example the `sf.agreement()` message in `S/_surface/gate.py`) get the text "a vote step (sf.Vote or sf.SimilarityVote)". | The message must be true for the two steps. A test can pin the old text (§7). |
| P12 | A price is set, and the reply has no cost and no token count: the call fails with `embedding_bad_response`. A reply cost that is not valid fails with the same code. With no price, a reply with no cost and no token count is accepted with a cost of `"0"`. | The Engine must not report a cost of zero for a call that has a price, and it does not replace a bad cost with a different number. The other choice for the first case is a cost of zero and one warning line. |
| P13 | A price value that is not valid (not a decimal number, negative, not finite) makes each call fail with `similarity_unsupported`, with one error line. | The same pattern as a key with a URL that is not safe (P3). |
| P14 | `min` and `mean` of the similarity record are computed in the combine core, where the evidence is written, from the checked matrix and the failed members (ans:Q29). The route result does not have them. | The combine core knows the failed and the skipped members; the two values are pure functions of data that it has. |
| P15 | The examples and the tests use the model name `google/gemini-embedding-001` (ans:Q27). No code has this name as a default. | The feedback of 2026-12-17. |

## 4. Units

| # | Unit | PRD rows | Main files | Stacks | Pinned files (§7) |
|---|---|---|---|---|---|
| 0 | docs | — | this plan, the ledger | repo | none |
| 1 | similarity-operator | OP-1 to OP-25 (with the corrections of §11) | `E/combine/ports.py` (`Reducer` + `"similarity_vote"`, new `SimilarityMatrix`, `CombineInput.similarity`, new `SimilarityMismatch(CombineError)` with the code `similarity_mismatch`); new `E/combine/similarity.py` (core, standard library only: `SIMILARITY_RESULT_SCHEMA`, `parse_similarity_result`, `text_digest`, `check_similarity(result, voters) -> SimilarityMatrix`); `E/combine/operators/reduce.py` (`similarity_mode`, its `args_schema` and `check_args`, one more row in `OPERATORS`); `E/combine/spec.py` (`_CONTEXT_KEYS`, one `REDUCER_RULES` row, one `REDUCE_SELECT_RULES` row, `parse_context(similarity_expected=)`, `CombineContext.similarity`, the rule "reducer `similarity_vote` if and only if the reduce operator is `similarity_mode`", P8); `E/combine/evidence.py` (`SimilarityRecord`, the optional `CombineEvidence.similarity`); `E/combine/endpoint.py` (`_combine`: the expected flag and the matrix after `_read_members`; `_evidence`: the record); `E/benchmarks/contract.py` and `S/_report_primitives.py` (the code `similarity_mismatch`); new `ET/test_combine_similarity_mode.py`, `ET/test_combine_similarity_context.py`, `ET/test_combine_similarity_evidence.py`, `ET/fixtures/combine/similarity_mode@1.json`, `ET/data/combine_contract/similarity_evidence_cases.json` | screamingface-engine, screamingface, repo | combine schema snapshots (2), the evidence contract test, SDK operator id copies |
| 2 | similarity-config (with the corrections of §11) | SC-21 (the settings part), SC-22, SC-30 and SC-33 (the check functions) | `E/job_env.py` (`EMBEDDINGS_BASE_URL`, `EMBEDDINGS_API_KEY`, `EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS`, `DEPLOY_TIME`, `__all__`); `E/world/config.py` (new section `EmbeddingsConfig(base_url, api_key, price_usd_per_million_tokens)`, `_apply_env`, the check "a key needs HTTPS or loopback HTTP", the price check of P13); `E/world/factory.py` (pass the section to the world); `E/runner/main.py` (the key state in the start log, the key as a secret); `E/config.py` (`SIMILARITY_VOTE_CAPABILITY_ID`, `RECOGNIZED_CAPABILITY_IDS`); `H/values.yaml` (also `config.embeddingsPriceUsdPerMillionTokens`), `H/templates/configmap-runner-env.yaml`, new `H/templates/secret-embeddings.yaml`, `H/templates/_helpers.tpl`, `H/templates/deployment-runner.yaml` (`envFrom` and a checksum annotation), `H/README.md`; new `ET/test_embeddings_config.py`, `ET/test_chart_render_embeddings.py` | screamingface-engine, repo | `ET/test_deploy_time_chart_contract.py`, capability id tests |
| 3 | similarity-route | SC-1, SC-2, SC-7 to SC-16, SC-18 to SC-21, SC-23, SC-24, SC-26, SC-28, SC-29, SC-31, SC-32, SC-34, SC-35 | new `E/world/embedding_client.py` (the port `EmbeddingClient`, `EmbeddingReply(vectors, prompt_tokens, cost)`, the adapter `OpenAIEmbeddingClient`, the status map of contracts C2, one retry, the deadline); new `E/world/similarity.py` (`SIMILARITY_ROUTE`, `SimilarityEndpoint.__call__(context, intent, params) -> str`, the steps of the PRD §2.1, the cosine with `math.fsum`, the cost of P1 with `Decimal`, the log line with an allow-list); `E/combine/similarity.py` (`SIMILARITY_SPEC_SCHEMA`, `parse_similarity_spec`); `E/combine/endpoint.py` (one public function that gives the voters and their normalized values for a spec and a context, made from `_plan` and `_read_members`, so that the route and the combine call use one code path); `E/world/gateway_endpoints.py` (`_install_similarity`, P3); `E/benchmarks/operation_outputs.py` (`_BINDING` + `similarity`, the kind `similarity`); `E/world/gateway_transport.py` (a usage report for a call that is not a chat call, with a token count and a cost); `E/benchmarks/contract.py` and `S/_report_primitives.py` (seven codes); new `ET/test_embedding_client.py`, `ET/test_similarity_route.py`, `ET/test_similarity_route_contract.py`, `ET/similarity_stub_server.py` | screamingface-engine, screamingface, repo | operation binding tests, if a test pins the pattern |
| 4 | similarity-capture-replay | SC-3 to SC-6, SC-17, SC-27 | `E/world/similarity.py` (capture: the tally with the lane `tool`, `FrozenToolResults.store`, a `CaptureOutcome`; replay: `lookup`, the check of INV-S1 to INV-S3, the accounting of P2); `E/world/connector.py` (`_frozen_tool_results` gets a public name, or moves to `E/world/web_tools.py`, so that two modules use it); new `ET/test_similarity_capture_replay.py` | screamingface-engine, repo | none expected |
| 5 | similarity-step | ST-3 (the field), ST-4, ST-5, ST-6, ST-9, ST-15, ST-17, ST-21 | `S/_surface/steps.py` (`SimilarityVote`: `__init__(self, *, embedding_model, threshold, over="whole", normalize=<the Vote default>)`, the traps for `weights=` and `verify=`); `S/reducer.py` (`_ReducerName` + `"similarity_vote"`, new `SimilarityVoteNode`, `_REDUCER_CLASSES`, its combine plan); `S/_surface/lowering.py` (`_similarity_vote_node`, `_NODES`, the gated path); `S/_surface/gate.py` (one tuple `_VOTE_STEPS = (Vote, SimilarityVote)` for `_REDUCE_STEPS`, the `sf.agreement()` check and `_check_e4b_fallback`, P11; not for `_CHOOSING_STEPS`, because the Engine refuses a `chosen` gate on this reducer, C4); `S/_surface/router.py` (`_synthesizer` refuses the step with a message that names it, ans:Q30; no other Router file changes); `S/__init__.py`; new `ST/test_similarity_vote_step.py` | screamingface, repo | `ST/public_surface_snapshot.json` |
| 6 | similarity-compile | ST-1, ST-3, ST-7, ST-8, ST-10 to ST-13, ST-16, ST-20 | `S/_evaluation/candidate.py` (`_reducer_synthesizer`: the similarity source before the combine source; `_next_binding` + `"similarity"`; `_fusion_context(similarity=)`, P7; `_CompiledCandidate.embedding_models`); `S/_evaluation/combine_spec.py` (`similarity_spec_text`; the combine spec of the node); `S/_operation_bindings.py` (`_BODY`); `S/_evaluation/topology.py` (the role `similarity`, `_operation_shape`); `S/_evaluation/url4.py` (the replay of the operation); `S/_surface/rebuild.py` (`SimilarityVoteNode` → `SimilarityVote`); `S/_evaluation/capability_requirements.py` (`SIMILARITY_VOTE`, the kind `similarity`; a chat call asks for the same id); `S/_evaluation/model.py` and `S/_results/codec.py` (`embedding_models`, P9); `S/accounting.py` (P5); new `ST/test_similarity_vote_compile.py`, `ST/test_similarity_vote_round_trip.py` | screamingface, repo | `ST/public_surface_snapshot.json`, SDK operator id copies |
| 7 | similarity-display | RD-1 to RD-11 | `S/combine_evidence.py` (`CombineSimilarity`, `CombineEvidence.similarity`, `to_dict`); `S/_evaluation/combine_evidence.py` (`_OPTIONAL_EVIDENCE_KEYS`, `_similarity`); `S/_ui/combine_view.py` (the group column in `_member_row` and `_section`, a new similarity table, `_chips`); `S/_case_views.py` (the `similarity` operation in the operation list); new `ST/test_similarity_evidence.py`, `ST/test_similarity_evidence_contract.py`, `ST/test_similarity_case_pane.py` | screamingface, repo | `ST/public_surface_snapshot.json` |
| 8 | docs and walkthroughs | ST-18, ST-19, SC-25 | `packages/screamingface/README.md` (a section after "Deterministic synthesizers", line 484) and its README test; `apps/screamingface-engine/README.md` (the three environment names, the OpenRouter values of the hosted Engine, local use with a self-hosted server); a stub embedding server manifest for the kind cluster; the ledger | screamingface, screamingface-engine, repo | none |

### 4.1 Notes for the unit specs

- **Unit 1.** Exemplars: `mode` and `_tally` (`E/combine/operators/reduce.py:48`, `:67`) for the operator, and the
  `samples` key (`parse_context(samples_n=)`, `E/combine/spec.py:629`) for a context key that one feature owns.
  The optional evidence key follows `mean`, `cut` and `narrow` (`Field(default=None, exclude_if=...)`,
  `E/combine/evidence.py:317`). `failed_score` is `Decimal(len(combine_input.failed))`, as `mode` sets it. Do
  not: import `hashlib` in the operator plugin (the check is in the core, P10); iterate a set; do arithmetic
  on a matrix number; add a second select operator.
- **Unit 1, `min` and `mean` (P14).** The evidence builder (`_evidence` in `E/combine/endpoint.py`) computes the
  two values with `math.fsum`, from the checked matrix and the failed members that are not skipped. A pair with
  a failed member is 0. `SimilarityRecord` gets the fields `min` and `mean`, each a float or null. The operator
  does not compute them.
- **Unit 2.** Exemplars: `AIGATEWAY_BASE_URL` (`E/job_env.py:599`, `E/world/config.py:659`) and
  `TAVILY_API_KEY` (`E/job_env.py:609`, `E/world/factory.py:345`, `H/templates/secret-tavily.yaml`). The two
  names join `DEPLOY_TIME` in the same commit as the chart change, because
  `ET/test_deploy_time_chart_contract.py:71` refuses a `DEPLOY_TIME` name that the chart does not render. The
  Engine App gets no setting. Do not: put the key in the ConfigMap; add a setting with the `URL4_CLOUD_`
  prefix; log the key or its length.
- **Unit 3.** Exemplar: `ClassificationEndpoint` (`E/world/classification.py:83`) and its registration
  (`E/world/gateway_endpoints.py:195`, `_register` at `:412`). The embedding server gets its own
  `httpx.AsyncClient`; the aigateway client is not used for it. The request has no `X-User-Email` and no
  `traceparent`. The accounting record is `OperationAccounting(provider="embeddings", request_model=<model>,
  usage=OperationUsage(input_tokens=<prompt_tokens or None>, cost_usd=<the cost text of P1>), cache=<one bypass>)`.
  The cost text has the same fixed-point form as each other cost of the Engine. Do not:
  import a world module from `E/combine/`; read the error body of the server; cut a text; fall back to an exact
  vote; add an adapter registry.
- **Unit 4.** Exemplar: the tool loop of the web tools (`E/world/web_tools.py:307` for the occurrence and the
  lookup, `:359` for the store and the outcome). The description is `{"tool": "embedding_similarity",
  "arguments": {"model": ..., "digests": [...]}}`. When no call is necessary, the route takes no occurrence.
- **Unit 5.** Exemplar: `Vote` (`S/_surface/steps.py:37`) and `_vote_node` (`S/_surface/lowering.py:192`). The
  default of `over` is `"whole"`, not the `"last_line"` of `Vote` (ans:Q14). `over="benchmark"` is refused.
- **Unit 6.** Exemplar: `_model_signal_source` (`S/_evaluation/reducer_signals.py:246`) for a source that runs
  before the combine source, and `_append_combine` (`S/_evaluation/candidate.py:1098`). The similarity source
  gets only the keys that the route accepts (contracts C1): the input, the outputs or the panel, the selection
  and the floor. It gets no samples, no sources, no signals and no `similarity` key. ST-2 and ST-14 do not exist any
  more: the SDK reads no model list.
- **Unit 7.** Exemplar: the `consistency` record (`S/_evaluation/combine_evidence.py:74`) and `_section`
  (`S/_ui/combine_view.py:185`). RD-S9 and RD-10 follow ans:Q24: the operation row shows its tokens and its cost, and a cost of
  zero shows as zero. Each text from data goes through `html.escape`.

## 5. Order and dependencies

```mermaid
flowchart LR
    U0[0 plan] --> U1[1 operator] --> U2[2 config] --> U3[3 route] --> U4[4 capture and replay] --> PRA([Engine part])
    PRA --> U5[5 step] --> U6[6 compile] --> U7[7 display] --> U8[8 docs and walkthroughs] --> PRB([SDK part]) --> PR([PR 2389])
```

- Unit 1 is first: each other unit uses its words (the reducer name, the context key, the schema ids, the
  digest function) and its contract cases.
- Unit 2 is before unit 3: the route reads the settings section, and the names must be in the chart when
  they join `DEPLOY_TIME`.
- Unit 3 is before unit 4: capture and replay wrap the live path.
- The Engine part is built before unit 5 starts. Units 5 to 7 read the fixture files of unit 1 from the Engine tree,
  and the kind walkthrough of unit 8 needs an Engine image with the route.
- Unit 5 is before unit 6: the compile reads the step and its node. Unit 7 is after unit 6 to keep one
  linear order; it depends only on unit 1.

## 6. Gates for each unit

Run one stack at a time, from the root of the worktree. Never run two gate stacks at the same time.

- `uv run .claude/scripts/run_gates.py screamingface-engine` (units 1 to 4, and unit 8)
- `uv run .claude/scripts/run_gates.py screamingface` (units 1 and 3, because of the copies; units 5 to 8)
- `uv run .claude/scripts/run_gates.py repo` (each unit)
- After each SDK gate run, and before each push: `cd apps/screamingface-engine && uv sync --dev --locked`.
  The SDK gate installs an extra into the Engine environment, and the Engine type check is then red.
- The push hook comes from the main checkout (`core.hooksPath` is absolute). Run the gates by hand before
  each push.
- Append-only check: if it is the only red result, list each file, then run the stack again with
  `--skip-append-only` to show that the rest is green. The build never writes
  `.claude/test-change-approvals/`. The owner approves the list (§9, action 3).
- CI lanes: `screamingface-engine-tests.yml`, `screamingface-tests.yml`, `charts.yml` (unit 2 changes the
  chart). I start no CI watch; I give the run URL and wait.

## 7. Pinned test files that will change

The exact list comes from a run of the append-only check after each unit. This is the list that the code
shows today. Each change is the smallest possible.

| Unit | File | Change |
|---|---|---|
| 1 | `ET/data/combine_contract/schemas/screamingface.combine-spec.v1.json` | generated again: the new reducer value |
| 1 | `ET/data/combine_contract/schemas/screamingface.combine-evidence.v1.json` | generated again: the optional `similarity` property and `SimilarityRecord` |
| 1 | `ET/test_combine_evidence_contract_fixture.py` (`:484`) | the test compares the reducers of its cases with the full reducer set, so it must read one case with the new reducer: the test reads the new case file of P4 too (one edit of the test) |
| 1 | `ST/_combine_contract.py` (`:25`), `ST/_combine_flow_fixtures.py` (`:17`) | one more Engine operator id in each written list (the second list has 40 ids today) |
| 2 | `ET/test_deploy_time_chart_contract.py` (`:36`) | three names in `_CONDITIONALLY_RENDERED`, each with its reason |
| 2 | `ET/test_router_capabilities_config.py`, `ET/test_rest_capabilities.py` | one more recognized id, if a test pins the full set |
| 5, 6, 7 | `ST/public_surface_snapshot.json` | generated again: `SimilarityVote`, `CombineSimilarity`, `CombineEvidence.similarity` |
| 5 | the test that pins the `sf.agreement()` message | the new message text (P11), if a test pins it |

Not a written list, by reading, so no edit is expected: the failure code sets (the SDK test compares the two
copies), `ET/test_combine_signal_reducers.py:29` and `ET/test_rest_operators.py:192` (each compares two sets
from the code), the golden fixture test (it reads the fixture directory), and
`ET/test_combine_exclusion_never_chosen.py:165` (it runs for each `REDUCE_SELECT_RULES` row, so the new pair
must pass it).

How to generate a snapshot again: for a schema snapshot, delete the file, run its freeze test one time with
`UPDATE_SCHEMA_SNAPSHOT=1`, then run it plainly. For the public surface: `UPDATE_SURFACE_SNAPSHOT=1 uv run
pytest tests/test_public_surface.py`, then run it plainly.

## 8. Exit criteria

| Criterion | Closed by |
|---|---|
| Answers with the same meaning are in one group; a chain is not a group (ans:Q9) | OP-1, OP-2, OP-7 |
| The vote never uses a matrix for other texts | OP-4, OP-5, SC-9 |
| A failed embedding call fails the step; no fallback, no cut (ans:Q10) | SC-1, SC-2, SC-7 |
| The Engine calls the server directly; the key is only in the request header (ans:Q21, ans:Q22) | SC-24, SC-28, SC-29, SC-30 |
| Each call has a cost that is a number: the reply cost, or the price multiplied by the tokens, or zero (ans:Q24, ans:Q25) | SC-13, SC-18, SC-31, SC-32, SC-34, SC-35, RD-10 |
| The record has the minimum and the mean of the similarity, with a failed member as 0 (ans:Q29) | OP-22, OP-23, OP-24, RD-11 |
| Capture then replay gives the same Case result, and the replay makes no call (ans:Q11) | SC-3, SC-5, SC-25 |
| The threshold is necessary; `weights=` is refused; the default text is the whole reply (ans:Q12, Q13, Q14) | ST-4, ST-5, ST-6 |
| A Gate and a Cascade tier accept the step; a Router refuses it in version 1 (ans:Q30) | ST-9, ST-19, ST-21 |
| The Case view and the export show the groups and the numbers (ans:Q15) | RD-2, RD-5, RD-6, RD-8 |
| No byte change for a recipe, a spec, evidence, a url4 or a report with no similarity vote | ST-16, RD-1, OP-18 |
| Only the files of §7 change among the pinned files | the append-only gate, §9 |
| No file under `apps/aigateway` or `packages/url4` changes | the diff of each PR |
| The gates of the stacks are green; the two kind walkthroughs pass | §6, unit 8 |

## 9. User actions

1. **Approve this plan in plain words.** The build starts only after that. These items need an explicit
   decision:
   - **P12**, a price is set and the reply has no cost and no token count: the call fails (proposed), or the
     cost is zero with one warning line.
   - **P3**, a handler that refuses when the URL is not set.
   - **P8**, no narrow step for this vote in version 1.
   - P1 and P2 follow your answers Q24 and Q25. P4 to P7, P9 to P11 and P13 to P15 are engineering choices. Tell me if you want a different one.
2. **Decide where this plan lands.** I propose one more commit on PR #2389, so that the spec and the plan
   merge together. The other choice is a separate documents PR.
3. **Approve the edits to pinned files** after each PR is built. I give you the exact list from the
   append-only check. I write the approval record only after your approval in plain words.
4. **Linear issues (first text: at PR-open of PR A and PR B; now one pull request, ans:Q31):** confirm the Linear issues. I propose one sub-issue for the Engine and one
   for the Client SDK. Their parent is not decided: OME-1290 is Done. I am not allowed to create an epic on
   your behalf; I propose a parent at PR-open, and I create it only with your direct consent.
5. **One live call to the OpenRouter embeddings endpoint, before unit 3.** It confirms the reply shape, the
   `usage.cost` field and the model names (F12). You give the key and start it; I make no paid call without
   your word. After unit 8, **start the two kind walkthroughs**.
6. **Infrastructure handoff (ans:Q26):** `EMBEDDINGS_BASE_URL = https://openrouter.ai/api`, a Secret with an
   OpenRouter key of the platform for the runner pool, the egress from the runner pods to OpenRouter, and the
   capability id `similarity-vote-v1` on the Engine App. This is a pull request in the infrastructure
   repository, then the promotion from dev to staging to prod.
7. **Approve two corrections of the spec** that this plan found. I change the spec only after your word:
   - "the route is not registered" → "the route refuses" (P3) in SC-S13 and SC-S23;
   - the closed points F3 and F4 in `00-overview.md` §6 and `contracts.md` C8.

   The cost wording (F1) and the replay accounting (P2) are already changed in the spec, from your answer
   Q24.
8. **A paid server that gives no cost in the reply needs a price value.** OpenRouter gives the cost, so the
   hosted Engine needs none. With no reply cost and no value, each embedding call shows a cost of zero (risk
   R6 of the test plan).
9. **Follow-up work** (spec overview §9, F1 to F5). Confirm the issues when you want them filed. I file no
   issue and no epic without your word.

## 10. Not in this plan

- A price table with one price for each model.
- The follow-up work of the spec overview §9: a Gate that reads the minimum or the mean of the similarity, a
  failed embedding call that counts as disagreement, a default embedding model.
- An embeddings component, a model list, a cache, an adapter registry (spec, out of scope).
- The deployment in the infrastructure repository, and a prod rollout.
- A calibration run on real benchmarks (ans:Q5).
- A diagram for `docs/diagrams/`. Tell me if you want one.

## 11. Corrections from the build planner (2026-12-17)

The planner of the build read the code at `origin/main` `26566b555` and found points where §4 and §7 do not
agree with the code. These corrections replace the text of §4 and §7 where they differ.

| # | Point | Correction |
|---|---|---|
| C1 | Two pinned test files are not in §7. | `ET/test_e4b_catalog_pins.py`: the count of declared failure codes goes from 70 to 71 in unit 1 (and to 78 in unit 3). `ET/test_combine_exclusion_never_chosen.py`: one more row in `_ARGS` for `similarity_mode@1`. The two files join the list that the owner approves before a push. |
| C2 | A `REDUCE_SELECT_RULES` row for `similarity_mode@1` makes `test_the_guard_runs_see_excluded_members` fail: the test needs a run with an excluded member for each row. | No row. A parse-time rule in `E/combine/spec.py`, in the pattern of `_MEAN_OPS`: the reducer `similarity_vote` needs `similarity_mode` and `first_holder`, and `similarity_mode` under each other reducer is refused. The result of OP-12 is the same code. |
| C3 | Each operator of `E/combine/operators/reduce.py` needs a top-level golden fixture, and the pinned fixture runner builds an input with no matrix. | The operator is a new plugin module, `E/combine/operators/similarity.py`, registered in `E/combine/builtins.py`. Its fixture is `ET/fixtures/combine/similarity/similarity_mode@1.json`, and a new test file runs it. |
| C4 | The Engine accepts an agreement gate only on the reducer `vote` (`E/combine/spec.py:446`). Unit 1 did not list this. | Unit 1 adds `similarity_vote` to the gated reducers and permits an agreement gate on it (spec OP-S23, OP-25). A `chosen:<name>` gate on this reducer stays refused. |
| C5 | `E/world/config.py` has 881 lines. | The settings are in a new module, `E/world/embeddings_config.py`. |
| C6 | The runner start line is pinned byte for byte. | The embeddings state is a new, separate log line, with no URL and no key. |
| C7 | "Loopback HTTP" was not defined. | A numeric loopback address, by the existing `is_numeric_loopback_url`. `http://localhost` with a key is refused. |
| C8 | Nothing reads the settings before the route exists. | The wiring in `E/world/factory.py` moves to unit 3. |
| C9 | `H/values.schema.json` refuses unknown values. | Unit 2 adds the schema entries for the new chart values. |
| C10 | `ST/_combine_contract.py` computes its list today. | Only `ST/_combine_flow_fixtures.py` gets the new operator id. |
| C11 | `ET/test_failure_classes.py` has a written copy of the declared failure codes. | One more member for `similarity_mismatch` (and seven more in unit 3). The file joins the list of the owner. General rule for the build: a written copy of a closed set that this plan extends gets the minimal addition, and each such file is reported. |
| C12 | The order of the evidence fields is pinned by existing tests. | The key `similarity` goes between `mean` and `presentation_order`. |
| C13 | `E/world/router_vote.py` (lines 118 and 214) refuses a Router synthesizer whose reducer is not `vote`. Two scouts read the path on 2026-12-17: the Router's Vote is a url4 call to the same route `/ensemble/combine/v1` and the same combine core (`E/world/combine.py:81-103`), with Router checks before and after the call. It is not a separate in-process path (an earlier text of this row said that; it was wrong). The Router accepts only the plain Vote by name: a context of exactly two keys (`input`, `panel`), the panel bytes checked against the FLOOR step, the SDK type check (`_surface/router.py:247-258`), `supports_vote` (the last-line rule only), the topology rules, the stored Router record and the Router accounting. No unit lists this work, but ST-9 and ST-19 say that a Router accepts the step. | **Closed by ans:Q30 (2026-12-17): option B.** The owner's words: "ok, let`s go with B now and the Router PR after". Unit 5 makes the SDK refuse the step as a Router synthesizer (ST-S18, ST-21). No Router file of the Engine changes. The Router support is follow-up F6: one pull request after PR B, with a spec addition first. The text before the decision: A Router with this step needs a third source in the Router block (FLOOR, then the similarity call, then the combine call), a third context key, a check that the matrix came from the similarity call of the same block, the embedding cost in the Router accounting, and `embedding_model` and `threshold` in the stored Router record. Estimate: two more units (one Engine, one SDK) and a short spec addition. Option A: build it in this epic, after units 3 and 4. Option B: the SDK refuses a Router with an `sf.SimilarityVote` synthesizer before the Run, and the Router support is follow-up work. The Gate and the Cascade, which the ticket names, do not depend on it. Units 1 to 4 do not depend on it. |

## 12. Live call to the embedding server (2026-12-17)

The owner gave a key and the word for one call. The call was `POST https://openrouter.ai/api/v1/embeddings`
with the model `google/gemini-embedding-001`, three short texts ("Paris", "It is Paris", "Lyon") and
`"encoding_format": "float"`. The key is in no file of the repository. This closes action 5 of §9 and F12.

| # | Fact | Effect on unit 3 |
|---|---|---|
| L1 | HTTP 200 in 2.4 s. The top keys are `object`, `data`, `model`, `usage`, `provider`, `id`. Each `data` row has `object`, `index` and `embedding` (a list of JSON numbers). The rows came in index order. | The reply shape of contracts C2 is correct. The parser ignores keys that it does not know (`provider`, `id`). It puts the rows in `index` order. |
| L2 | The reply has `"model": "gemini-embedding-001"`. The request had `google/gemini-embedding-001`. | The route does not compare the two names. The model of the SIMILARITY_RESULT is the model id of the step. |
| L3 | `usage` is `{"prompt_tokens": 5, "total_tokens": 5, "cost": 7.5e-7, "is_byok": false, "cost_details": {…}}`. The cost is 5 tokens × 0.15 USD for each million tokens. | `usage.cost` is a JSON number that can be in exponent form. Decode the reply with exact decimals (`parse_float=Decimal`) and write the cost with `canonical_decimal`: `"0.00000075"`. Never write exponent text. The parser ignores the other `usage` keys. |
| L4 | Each vector has 3072 numbers and a length of 1 (to 8 decimal places). | The cosine code of the spec stays (it divides by the norms, and it does not assume a length of 1). `dimensions` is 3072 for this model. |
| L5 | The reply body is 199 KB for three texts. Sixteen texts are near 1.1 MB. | Proposed P16: the route reads not more than 8 MiB of reply body; a larger body is `embedding_bad_response`. |
| L6 | The cosine values are 0.798 ("Paris" with "It is Paris"), 0.667 ("Paris" with "Lyon") and 0.617 ("It is Paris" with "Lyon"). | No effect on the code. With the threshold 0.85 of the spec examples, no group forms for these texts. The numbers of the examples (0.93, 0.41, 0.38) are examples only. The documentation of unit 8 must say that each model needs its own threshold. This supports ans:Q27 (no default threshold) and follow-up F1. |
| L7 | The reply has no rate-limit header. | No effect. |

A copy of the reply with each vector cut to four numbers is in the session scratchpad. It is not a part of
the repository; unit 3 writes its own stub replies from L1 to L3.
