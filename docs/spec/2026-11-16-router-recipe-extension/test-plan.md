# Test plan: Router Recipe extension

Base `31c1158e8`. Each Unit's ledger turns this into exact test names; this file fixes what every
Unit must prove, the first failing tests and the prior-test transitions that need owner approval.

## 1. Ground rules

1. TDD in every Unit: the first commit of a behavior is a failing test.
2. Prior tests are append-only. A modified, deleted, renamed or retyped prior test, snapshot or
   fixture under `tests/` needs an exact approval manifest `.claude/test-change-approvals/OME-N.json`
   (base and approved blob per path), checked by the append-only gate (`.claude/scripts/run_gates.py:382`).
   An approval for one base blob never carries to another.
3. Model-free: fake HTTP upstreams and fake Gateway responses only. No live key, paid call,
   download or production action in any Unit before Unit 9's owner-approved window.
4. Historical results are not evidence for new code: every Unit reruns its full gates on its own diff.
5. Local substitutes do not prove Linux/NATS/JetStream, hosted auth or intermediary URL limits.
   Hosted readiness stays unclaimed until Unit 9 passes on the hosted path.
6. Every scenario that names a public call uses the real public Client entry
   (`client.route_answer`, `client.evaluate`, `client.classify`), cold and warm worlds.

## 2. Expected prior-test transitions

| PR | Path | Reason | Base blob |
|---|---|---|---|
| Pilot landing | `apps/screamingface-engine/tests/unit/test_url4_executor.py` | Pilot allowlist entry for `world/gateway_endpoints.py` | `4a2ba578bf28` |
| Pilot landing | `packages/screamingface/tests/public_surface_snapshot.json` | `RoutedAnswer`, `route_answer(profile, input)` | `c6a68a3ccc4b` |
| 5.1 | `apps/aigateway/tests/unit/remote_endpoint/test_app_classifier_catalog.py` | Catalog rows gain `input_contracts` and `limits` (`null` for its HF targets) | `d71d7abcbe95` |
| 5.1 | `apps/aigateway/tests/fixtures/cache_hit_contract/openrouter_hit.json`, written by `tests/unit/test_cache_hit_contract_fixture.py` | The chat cache hit carries `x-aigw-upstream-attempts: 0` (C7) | `f935a58399c7` |
| 5.2 | `apps/screamingface-engine/tests/unit/test_url4_executor.py` | Allowlist for the Router runtime module | At 5.2 base |
| 5.2 | Engine tests pinning the exact `ENGINE_RESERVED_CODES` set, if any | `ROUTER_CODES` joins it | Listed in the Unit 5.2 ledger at its base |
| 5.2 | Engine tests pinning the Gateway world's exact runtime routes, if any | The Router runtime joins the existing branch and combine runtimes, including without benchmarks (C4) | Listed in the Unit 5.2 ledger at its base |
| 6, C10 readers | `apps/screamingface-engine/tests/unit/test_combine_pick_output.py` | Vocabulary gains `no_selection`; returned answers unchanged | `e8ecd83c4a8f334fad7b5325f77254767cbc9d92` |
| 6, C10 readers | `apps/screamingface-engine/tests/unit/test_combine_band.py` | Same vocabulary delta | `2a79e58a72c011b51efc6702da631448ce5dcd94` |
| 6, C10 readers | `apps/screamingface-engine/tests/unit/test_combine_gate_words.py` | Same vocabulary delta | `561939bc784df3d00466feb37d5d6189b7fc75ec` |
| 6, C10 readers | `apps/screamingface-engine/tests/unit/test_combine_evidence_words.py` | Same vocabulary delta | `059dc827432f5fde8f0ae8c7e1c864f7fe1909e1` |
| 6, C10 readers | `apps/screamingface-engine/tests/unit/test_combine_evidence_contract_fixture.py` | Exclude the new Router-only reason from prior writer samples | `d9df5ec0a67a119815ad597135b0b0d4c92f05b3` |
| 6, C10 readers | `apps/screamingface-engine/tests/unit/test_e4c_decision_cases.py` | Gate still does not write `no_selection` | `cfab822320ca0a140c79a93c80d12feb12af0a07` |
| 6, C10 readers | `packages/screamingface/tests/test_gate_words.py` | Reader/schema lists gain `no_selection` | `fe473507796a4ec18ce239f1a1fcd642d057cc97` |
| 6, C10 readers | `packages/screamingface/tests/test_band_words.py` | Same reader/schema delta | `e82b4fa46ffe9f62cfe4221532efb8a59b6074c5` |
| 6, C10 readers | `packages/screamingface/tests/test_evidence_words.py` | Same reader/schema delta | `01d9ea3400a7415e4747b3f8876d0fded2f1ffe7` |
| 6, C10 readers | `packages/screamingface/tests/test_pick_output.py` | Same reader/schema delta | `49408f2520950463f91a5823d0d942956e1087ec` |
| 6, C10 readers | `packages/screamingface/tests/data/schemas/screamingface.answer.v1.json` | Extend reason enums only | `f2275ecb6cb7a3174f14d7cb728d24f44ce31102` |
| 6, C10 readers | `apps/screamingface-engine/tests/unit/data/combine_contract/schemas/screamingface.combine-evidence.v1.json` | Extend reason enums only | `db067f2be462652c44a3d4212340fa0d21608158` |
| 6, C15 readers | `apps/screamingface-engine/tests/unit/data/combine_contract/binding_names.json` | Accept `router_7`, reject `router_7_admit`, `router_7_decide`, `router_7_block` | `226c5a61e17332f57a6c38fc182864e04e499fbd` |
| 6, Gateway | `apps/aigateway/tests/unit/test_frozen_copy_support.py` | Entry kind gains `"classify"` | `e297e0c3e1363c7c42c1284702f2f69f5343fb00` |
| 6, C15 readers or input snapshot | `packages/screamingface/tests/public_surface_snapshot.json` | `CandidateResult.router_definitions` and its constructor; approve when first exposed | `fd6ccf9f7f09e912842fe5a261144fdd35f7f2e4` |
| 6, result writer | `apps/screamingface-engine/tests/unit/test_router_result_reader.py` | Its Router-bearing `CandidateResult` values take the default `schema`, v1 today (C15 stored-result contract). Rerun unchanged if construction derives v2 from content; otherwise approve the exact delta | `943def59c51f6f5157ae378c229c2821222e38ea` |
| 6, SDK writers | `packages/screamingface/tests/public_surface_snapshot.json` | New Router types, errors, preparation and `route_answer` overloads; separately approve the writer delta | Snapshot blob above is the inventory baseline, not the writer's base |
| 6, SDK writers | `packages/screamingface/tests/data/surface_parity.json` | Only if the exact public diff changes parity | `6236801c8f7075182120e7c6d5c3d2068b4b35a5` |
| url4 leaf | url4 tests pinning the exact source-annotation key set or the builder's parameters, if any | `expand.at_most_one=true` uses the extensible execution-key form; the §8.1.3 exclusive source-key set stays unchanged (C19) | Enumerated in the url4 leaf ledger |
| 7, first Router-in-Fusion leaf | `packages/screamingface/tests/test_router_surface.py` | `test_a_router_below_the_root_is_refused_when_authored[fanout member]`: a `select="one"` Router written as a `sf.Fanout` member is accepted (C18 Placement refusals); the `pipeline stage` case is unchanged | `e08f01c685185cdce396a4e909c8043adacb2b61` |
| 7, first Router-in-Fusion leaf | `packages/screamingface/tests/test_router_gate_branch.py` | The Gate-branch refusal takes the C18 `{position}` message for `sf.Gate then=` and `sf.Gate otherwise=`; its `TypeError`, its timing before lowering and its I/O tripwires are unchanged | `3acdd897aac99de5acf86db135fadcf8df5b2e73` |
| 7, first Router-in-Fusion leaf | `packages/screamingface/tests/test_router_chat_placement.py` | `test_the_binding_check_says_a_complete_router_node_was_refused` (`:418-429`) pins `_RouterBelowRootError` from `_topology_from_expression` for every `METADATA` case (`:239-254`). Its `fusion-member` and `N22-fusion-member` cases are synthetic, edited metadata in the direct root Fusion member shape; once the reader accepts that node they may stop raising there. Every other case, the executable cases and the chat message stay | `c8cf90f13be298c6bedeb3ebbcf87ed6b0b19658` |
| 7, first Router-in-Fusion leaf | `packages/screamingface/tests/test_router_recipe_metadata.py` | `test_a_non_root_router_node_is_still_refused_by_the_binding_check` (`:206-217`) pins the site `_binding` on both decoders for `N20`, `N21` and `N22`. `N22`, a Router node as a Fusion member, is synthetic: it stays refused but may move from `_binding` to a later rule. `N20` and `N21` stay | `9d7fa718149a9ff5502776c6ce69c92632436173` |
| 7, first Router-in-Fusion leaf | `packages/screamingface/tests/data/router_recipe_metadata.json` | Only if the leaf adds a valid direct-member entry here rather than in a new fixture file | `08cf6eadb50635f1fd58320d6f71860d78c3f867` |
| 7, Pipeline stage leaf | `packages/screamingface/tests/test_router_member_surface.py` | The shared text `_RULE` (`:29`), used at `:103`, `:111`, `:123` and `:240`, takes the replacement message of C18 Placement refusals. No case becomes accepted: the `Pipeline stage` position (`:80`) has the Router last, and all six `_CHAINS` cases (`:228-235`) hold a Router member | `1a3ce3f360b9f632df8e49dbac5cd7393aeebac9` |
| 7, Pipeline stage leaf | `packages/screamingface/tests/test_router_gate_branch.py` | The same text at `:87-90`; error type, timing and tripwires unchanged | `e1f13b855db4fc06fb561d43128694c031f91a1e` |
| 7, last-stage leaf | `packages/screamingface/tests/test_router_member_surface.py` | `Pipeline stage` (`:80`) with the holder `router` is accepted; with the holder `fusion` it stays refused | The Pipeline stage leaf's result; `1a3ce3f360b9f632df8e49dbac5cd7393aeebac9` before it |
| 7, last-stage leaf | `packages/screamingface/tests/test_router_surface.py` | `test_a_router_pipeline_stage_is_refused_when_authored` (`:440-442`): a chain of one Router ends in a Router and is accepted | `048938ba3df0e3356d353ce87eb24123ccd0c8a0` |
| 7, last-stage leaf | `packages/screamingface/tests/test_router_recipe_metadata.py` | `N20` in `test_a_non_root_router_node_is_still_refused_by_the_binding_check` (`:206-216`) is a synthetic Pipeline of one Router: it stays refused but may move from `_binding` to a later rule. `N21`, a Router as a Gate `panel`, never changes | `023b51e5fb3ab15212255576dd94aabf4e9c3213` |
| 7, last-stage leaf | `packages/screamingface/tests/test_router_chat_placement.py` | `test_the_binding_check_says_a_complete_router_node_was_refused` (`:433-443`): the synthetic cases `N20-pipeline-sole-stage` (`:241`) and `pipeline-last-stage` (`:247`) may stop raising in the topology reader. Their chat refusal and its recognizing rule stay. `pipeline-ending-in-a-pipeline` (`:248`) keeps raising: rule 2d does not accept its inner `pipeline` | `b5aad5dc07628835a48c9c7c6da4403165cc1aba` |
| 7, Gate branch leaf | `packages/screamingface/tests/test_router_member_surface.py` | `sf.Gate then=` and `sf.Gate otherwise=` (`:86-87`) with the holder `router` are accepted; with `fusion` they stay refused | At the leaf's base; `1a3ce3f360b9f632df8e49dbac5cd7393aeebac9` before Unit 7's remaining leaves |
| 7, Gate branch leaf | `packages/screamingface/tests/test_router_gate_branch.py` | `test_a_router_in_a_gate_branch_is_refused_when_the_gate_is_written` (`:79-91`): both forms and both branches are accepted | At the leaf's base; `e1f13b855db4fc06fb561d43128694c031f91a1e` before Unit 7's remaining leaves |
| 7, Gate branch leaf | `packages/screamingface/tests/test_router_chat_placement.py` | The synthetic cases `gate-then` and `gate-otherwise` (`:244-245`) of the same test, as above | At the leaf's base; `b5aad5dc07628835a48c9c7c6da4403165cc1aba` before Unit 7's remaining leaves |
| 7, Cascade leaf | `packages/screamingface/tests/test_router_member_surface.py` | `sf.Cascade tier` (`:88`) with the holder `router`, and `test_a_later_cascade_tier_refuses_a_router` (`:115-124`), are accepted; with `fusion` the tier stays refused | At the leaf's base; `1a3ce3f360b9f632df8e49dbac5cd7393aeebac9` before Unit 7's remaining leaves |
| 7, Fusion synthesizer leaf | `packages/screamingface/tests/test_router_member_surface.py` | `sf.Synthesize model` (`:81`) with the holder `router` is accepted; with `fusion` it stays refused | At the leaf's base; `1a3ce3f360b9f632df8e49dbac5cd7393aeebac9` before Unit 7's remaining leaves |
| 7, Fusion synthesizer leaf | `packages/screamingface/tests/test_router_chat_placement.py` | The synthetic case `fusion-synthesizer` (`:251`) of the same test, as above | At the leaf's base; `b5aad5dc07628835a48c9c7c6da4403165cc1aba` before Unit 7's remaining leaves |
| 7, budget leaf | `packages/screamingface/tests/test_router_member_surface.py` | `sf.WithBudget recipe` (`:82`) is accepted with both holders, because the budget wraps the whole candidate | At the leaf's base; `1a3ce3f360b9f632df8e49dbac5cd7393aeebac9` before Unit 7's remaining leaves |
| 7, all remaining leaves | `packages/screamingface/tests/test_router_member_metadata.py` | None: every case of `test_a_router_node_anywhere_else_is_still_refused_by_the_binding_check` (`:121-130`) puts the Router node inside a member, or beside a Router member, and stays refused with the same message and site. Rerun unchanged | `673dabb5afb4abdf34f7b4c0638ff16a7fe81503` |

Unit 6 inventory blobs above are from `99072d273706f5ac673d49f5cd605a763e66c220`, except the
result-writer row, which is from `27b8d9b425f2df2b77e2ca0f0d2d230af41bc8a7`; none is an
approval. At each leaf's exact base, obtain the owner's approval of each old/new blob pair in
its own manifest before editing a prior test. If a changed base or newly discovered key-set test
requires a different transition, stop and obtain its own approval. One Engine/SDK owner integrates
the C10 ten prior tests and two schema fixtures, and C15's binding parity. Audit both workflow
path lists and the Engine foreign-fixture inventory for any new cross-stack fixture dependency.
`packages/screamingface/tests/test_frozen_record_fields.py`
derives its lists from `ABSTAIN_REASONS` and the schema (`:104`): it is rerun, not changed.
`apps/aigateway/tests/unit/test_frozen_copy_routes.py:188-198` keeps refusing an unknown provenance
field such as `build`: `routers` becomes a known field, so the test stays unchanged. The pilot's
existing manifests (`OME-1822.json`, `OME-1823.json`) were approved against `ffccfdce3c99` and
`b72408d416e7`; they are not relabeled or rewritten. Each Unit reruns the append-only check on
its real diff and lists every path it reports in its ledger, including any missing above.
`apps/screamingface-engine/tests/unit/test_classification_frozen_copy.py` keeps asserting that the
direct classification mount refuses capture and replay; Router capture is tested in new files.
Prior `_post_completion` tests keep their two-value unpacking and are rerun unchanged. The optional
observer has separate tests (C8).
The three pinned `report.v1` exports (`packages/screamingface/tests/data/report_v1_combine_report.json`,
`report_v1_gate_report.json`, `report_v1_vote_median_report.json`) stay byte-identical, because
`router_definitions` and `router` are written only when present (C15): their tests are rerun, not
changed. The C15 stored-result contract keeps every Router-free `candidate-result.v1` body, index
and receipt byte-identical, so prior result decoding, saved-run and storage tests are rerun, not
changed. `apps/screamingface-studio/frontend/src/lib/engine/run.test.ts:1039` already refuses a
v2 `schema` and stays unchanged. `packages/screamingface/tests/test_router_result_reader.py` reads
records and definition rows, not result bodies, and is rerun. The url4 leaf changes no other prior
test: unmarked and `;expand` sources keep their behavior and rendered bytes (C19).

Unit 7 inventory blobs above are from `63662ce3690cbb0527dcbf299eb6f7b3ea0c659d`; none is an
approval. The first leaf pins the direct root Fusion member form in C15 before its writer code, and
only then fixes each listed metadata case's new site and message and obtains its exact approval in
its own manifest, before it edits the file. A synthetic case keeps a refusal and is never relabelled
as the valid member. A genuinely valid direct-member Candidate, and its chat refusal on both entries
of C18 Placement refusals, are proved by new tests, not by an edited prior case.

The rows of the later Unit 7 leaves, from the Pipeline stage leaf on, take their blobs and lines from
`b3e0db6af01082b5817ccad4d4f3eff078b0c0ac`; none is an approval. Several leaves change the same file, so
each leaf pins the exact old and new blobs at its own base and obtains its own approval before the
edit. The names and input leaf and the readers leaf change no prior test. New behavior is proved in
new test files; a synthetic metadata case is never relabelled as a valid Candidate.

## 3. First failing tests

| Unit | First failing test |
|---|---|
| Pilot landing | The pilot's own routing tests on the integrated diff, unchanged, plus main's full suites |
| 5.1 | A choice target receives a native SystemOne body whose criteria follow `options` order, and the response projects to `classification-scores-v1` in returned order |
| 5.2 | The C3 golden vectors V1-V5 recomputed from their definitions, then the shared pure policy table (C6) as parametrized cases, with the named-profile adapter still mapping a tie to `routing_ambiguous` |
| 5.2 | A dynamic named profile sends choices in branch order and hashes its bound parameters. A mixed configuration fails at startup; metadata refusal, tie and a missing or extra label make no branch call. The fixed-profile TOML, digest, scalar body and distinct refusal codes stay unchanged. |
| 5.2 | Pure C6 `select="all"` yields the ordered selected indices and unknown evidence in the strict C5-compatible draft; include default and no-selection outcomes and malformed records. No subset execution or combine codec change. |
| 6, readers | `screamingface.answer.v1` decoders in SDK and Engine accept `no_selection`; nothing writes it yet |
| 6 | `sf.Router` construction: author order kept, `str` and `sf.Model` normalize to equal IR and the C3 vectors, input mutation cannot change it, every C1 matrix row |
| 6 | `client.evaluate(router, benchmark=...)` against fake upstreams calls the classifier once and exactly one selected Model per Case |
| 6 | `client.route_answer(router, question)` returns `RouterAnswer` decoded from a strict `router-answer.v1` envelope, with no benchmark and no outer Fusion |
| 6, subset | Approved canonical subset goldens drive the panel, FLOOR and inline subset execution; unselected calls are absent, no selected call is cancelled by another member's failure, FLOOR proves the whole panel before any synthesizer, FLOOR failure prevents synthesis, the admitted synthesizer consumes exactly FLOOR's verified input and JOIN publishes one C5 record |
| 6 | Capture then pinned replay of a Router run reproduces the decision and answer with zero live classifier or model I/O |
| 6 | A classify capture whose possibly sent first reply is lost records an `ambiguous` classify outcome and a `partial` capture, even when a later Engine attempt answers; a connect-phase failure that sent nothing is not ambiguous |
| 6, inputs | An oversize inline request is refused before capability mint, and the prepared carrier gives the same revision and selection |
| 6, result reader | A strict `candidate-result.v2` body with an inline and a prepared Router decodes to equal values on the inline and disk lanes and publishes a version 2 receipt; the same body relabelled v1 is refused on both lanes |
| 6, result writer | The held and parked builders emit identical `candidate-result.v2` bytes for a result whose only Router content is an operation `router`, and today's v1 bytes for a Router-free result |
| 6, Recipe metadata | Step 6a fixtures (C15): each compiled root Router decodes on both paths, replays to its pinned operations and models, rebuilds and recompiles byte for byte; each single-rule refusal is refused by its own rule; the Model, Gate and ungated-parameter controls and the binding-pattern tests are unchanged |
| url4 leaf | A text panel of two plain sources and one marked `;expand` source with an empty body packs two entries, counts two for `quorum` and records no failure; holding `["x"]`, the marked source packs `name: x` where the unmarked expansion packs bare `x` |
| 7 | A Fusion of three single-select Routers over nine candidates runs three classifications, three selected generations and one synthesis |
| 8 | The BERT reference fixture passes the scalar decoder and a two-label fixed Router; text one token over the reference server's token-aware bound, special tokens counted, is refused untruncated |

## 4. Unit 5.1 fake-HTTP acceptance (gate before Engine integration)

All against a fake HTTP upstream; it must pass before Unit 5.2 depends on the contract.

1. Native Jev fixture: required `model`, `state`, `questions`; Laya fixture: model omitted or a checkpoint
   pin, no Jev-only fields sent. One question with the ID `choice` and `state` `{"body": text}`; no
   other field is sent; its identity is checked on the response.
2. Three-, four- and five-option questions from different definitions reach one service; criteria
   order equals `options` order; labels such as `LABEL_0` stay exact.
3. A scalar-only target refuses an object `input`, and a choice-only target refuses a string, with
   400 `unsupported_input`, zero upstream requests and `X-AIGW-Upstream-Attempts: 0`.
4. Malformed, empty, duplicate, non-finite, boolean or out-of-range probabilities, a repeated JSON key,
   a wrong answer type, a wrong question identity, reported truncation or colliding options
   (`usage.truncated`, `state_tokens_dropped`, `truncated_questions`, `usage.options`), a non-null
   `error` on the body and a non-null `error` on the `choice` answer (each beside valid
   probabilities), an upstream 413 or 422 and oversize bodies fail as `provider_error`, and the same
   answers fail readiness; an `error` of `null` in either place decodes normally, and a well-formed
   label outside the options is returned unchanged.
5. Every declared `classifier-limits-v1` key refuses with 400
   `{"detail": {"code": "classifier_limit_exceeded", "limit": "<key>", ...}}` before the credential is
   read. Startup refuses a choice value outside its C7 range and an HF value outside
   `1..2147483647`. An HF target without `limits` shows `limits: null` and accepts what it accepts
   today.
6. Two concurrent requests with different option sets and different keys never mix bodies or headers.
7. `/v1/classifiers` and `/v1/classifiers/details` show `input_contracts` and strict `limits` (text
   and choice variants, and `null` for an HF target without limits); the scalar path, its response
   body bytes, grants, managed key attach/replace/readiness, denied callers and no-fallback tests stay
   green unchanged.
8. Header origin matrix, on both chat and classification and for every C7 row: status and body are
   unchanged, and the header is `0` before upstream I/O (auth or dependency refusal, malformed body,
   unknown model or provider, missing Connection, grant refusal, own shedding, chat cache hit,
   frozen-copy replay hit, miss and unavailable), `n` after `n` physical send admissions. Cover one
   LiteLLM dispatch with a hidden connection-error resend (`2`), an outer 529 retry (`2`), a codec
   refusal before send (`0`) and a transport failure (`1`) under both shipped LiteLLM locks. At the
   Unit base, inventory and fake-test one send through every chat/classification transport family:
   shared/default LiteLLM, remote endpoint, local, OpenAI, Gemini, Codex and Antigravity. The
   production remote-endpoint transport has retries `0`. Source for both locks shows HuggingFace/
   Ollama pass the dispatched client to their base handler; the real Gateway test must prove its hooks
   for both, with accounting enabled and disabled (one send `1`, a hidden resend `2`; Ollama through
   a fake model listing and the fake transport, never a live host), and inability to observe them is a
   C7 stop condition.
9. The pure-ASGI middleware sits immediately inside outer `CallIdMiddleware` and outside every other
   user middleware: handled auth/body-cap/validation/error responses carry the header, while an
   unhandled ServerError response does not. Test `root_path="/gw"`, `auth_mode=disabled`, accounting
   collector absent and two hook increments across the auth middleware task boundary. Any Starlette
   outer body limit stays disabled on these routes or its pre-user-middleware 413 is explicitly outside
   the header promise. On a complete chat success with no omitted attempts, the header equals
   `sum(1 + redirect_hop_count)` over accounting attempts; test a folded redirect and a size-bounded
   response with omitted attempts. Partial/omitted accounting does not invalidate an otherwise observed
   physical-send header. A chat replay hit, a replayed error, a miss and an unavailable copy carry `0`,
   including the replay of a call that sent twice; the matcher already counts the classification replay
   path, whose hit, miss and unavailable cases the Unit 6 C9 row in §5 adds with the route.
10. Seal provenance accepts `routers` (1-256 strict entries) and still refuses every case of
    `apps/aigateway/tests/unit/test_frozen_copy_routes.py:188-198`;
    `GET /v1/frozen-copies/{id}/provenance` returns the stored value for a sealed copy, `[]` without
    `routers`, and `frozen_copy_unavailable` for unknown, open and malformed ids alike; any
    authenticated caller holding a sealed copy's id reads its provenance, as it may replay that copy.
    A stored row the seal would refuse today, written straight to the database (a list, a string or
    a number; a non-string, empty or over-long `engine_version`; `routers` null, an object, empty,
    over 256 entries or with one invalid entry; an extra key), reads `200` with exactly
    `{engine_version, routers}`, `null` and `[]` for the invalid parts and no extra key; the OpenAPI
    schema of the route is that strict response, a closed record (`additionalProperties: false`
    for the read and its entries), and the read model refuses an unknown key.
11. `screamingface-e2e-replay.yml` runs the model-free runtime transport test on Python 3.12. Run the
    same frozen-lock command locally under Python 3.13 and retain its output in the Unit evidence.
12. Shutdown, through the real app for the accounting handler and the attempt handler alike: a
    shutdown cancelled while the handler closes lets that close end, still runs the later steps, then
    raises the cancellation. On its own, the close helper logs a failed close without raising,
    logs it too when one cancellation is waiting, keeps waiting through repeated cancellations and
    raises only after the close ends, and a close cancelled twice under `asyncio.run` has ended, not
    been cancelled, when the loop stops. The prior cancelled-step shutdown test stays unchanged.

## 5. Contract tests each Unit must include

| Unit | Contract | Test |
|---|---|---|
| 5.2 | C2, C3 | Strict IR per variant: a missing key, an unknown key, a wrong type; a `FixedScoring` with `instructions` present as a string, `null` or `""`; a `Plain` candidate under `ChoiceScoring`; a `Described` candidate under `FixedScoring`, even with `""`; a `unique-argmax-v1` policy inside `router-spec.v1`; a `router-policy` in a named profile; duplicate `Calls` bindings; a revision that does not recompute; each refused at ADMIT before any I/O |
| 5.2 | C3 | Golden vectors V1-V5 byte-exact in the Engine core; V5 equals the SDK's compiled call parameters |
| 5.2 | C4 | In the lower-level single-select/default fixture, each classifier source and the branch that runs receive the injected `Q`; unselected branches make no calls. |
| 6 | C4 | In the subset panel fixture, each selected Model receives `Q` with its role's ordinary SDK intent, the Model synthesizer receives exactly `{input: Q, outputs}` holding FLOOR's text panel, and `sf.Vote` votes over FLOOR's re-keyed rows (exactly `{input: Q, panel}`, no `selection` or `floor`). Unselected or failed candidate output never enters either panel. |
| 5.2 | C4 | ADMIT preflight per role: an invisible classifier, a missing input capability, `limits: null`, and for each of the LLMClassifier Model, a candidate, the default and a Model synthesizer an unknown route, a missing Connection, a refused parameter and a non-executable route, each refused at ADMIT with zero classifier and zero chat requests |
| 5.2 | C4 | File admission sees literal calls for the supported standalone single-select/default runtime. One blind route yields public `intent_error` and zero model/classify sends or C5 records; do not disclose a private route. |
| 5.2 | C4 | Keep the static C4 route-enumeration fixture including a literal Model-synthesizer route as plan §8 requires; this checks scanning, not a compiled or executed subset panel. |
| 6 | C4, C9, C14 | Extend the admission proof to literal calls in the inline and prepared carriers, including the subset Model synthesizer. No provider, sibling or synthesizer runs after a run-level file admission refusal; do not leak private routes. |
| 5.2 | C4, C5 | Input-failure document, ADMIT refusal, classifier refusal, invalid evidence, selected/default failure, answered/default/no-selection: check one record, bounded code/permanence and no raw message. Test the input document independently of the prepared-question transport. Preserve strict C2/C3/C5 and pure C6 subset decisions. |
| 6 | C4, C5, C13 | Subset OPEN and FLOOR check occurrence and indices, never execute an unselected member and keep classifier order in `selected`. Test `quorum="all"` member failure, numeric floor met with a failed member, `quorum_not_met`, synthesizer failure and success, through the panel and the inline entry. The panel emits one collected row, and JOIN publishes once. |
| 6 | C4 | FLOOR matrix: `quorum="all"` and numeric `q` over one to three selected members with each answered/failed mix; under `"all"` the lowest-index failed member's code and permanence for every completion order; `min(q, selected)` with `quorum_not_met` permanent; a pass records the proof (`{floor, selected, answered}` and the byte length and SHA-256 of the returned string) for the binding and returns the text panel unchanged or the broadcast rows at declared positions; a failure records nothing. Contract errors with no effect: a second FLOOR for the binding, a parameter other than `binding`, a wrong context key, a non-string `panel`, a context over the Router step bound, an unproven or disagreeing `admit` or `decision`, a draft that did not select a subset, a missing, cancelled or ambiguous outcome, an outcome for another Model, an answered outcome without an answered attempt fact, a failed outcome whose latest fact is not failed. FLOOR makes no model call and publishes no operation record; operation attribution is unchanged |
| 6 | C4 | Panel agreement: for both panel kinds, real url4 over a reply corpus (prose, empty, whitespace, embedded newlines, a reply holding a forged `member_K:` line, compact and spaced JSON objects and arrays, JSON with non-ASCII text, broken JSON, a JSON string, a leading space or trailing newline around JSON, duplicate keys, number forms, `NaN`, empty containers, a row-shaped reply) gives a panel equal to the one FLOOR rebuilds from the recorded outputs, on CPython 3.12 and 3.13. A missing, extra, reordered or renamed member, a wrong or not re-encoded reply, a trailing newline, other JSON separators, or rows already at declared positions are contract errors before any synthesizer call. A reply holding a forged `member_K:` line counts by its outcome, never by lines |
| 6 | C4, C5, C13 | Member failed before any Engine attempt: a selected member with a failed outcome, an explicitly `false` attempt witness and no attempt fact counts as failed with its recorded code and permanence; under `"all"` its failure is raised when it has the lowest failed index; under `q` it counts as not answered. JOIN's record has no `branches` entry and no `Attempts` for it, `quorum.selected` counts it, and C13 `may_have_billed` follows only the attempts that exist |
| 6 | C4, C5 | Completion order: two selected members fail with different codes and permanence; both completion orders give the same record (both branches with attempts, `quorum` with `answered` 0, `synthesis` null, the lower-index member's failure), no FLOOR proof and zero synthesizer calls |
| 6 | C4, C5 | Order pin: reply `"math, code"` keeps `selected` in reply order while the text panel, rows, FLOOR proof, `branches` and the writer request equal the `"code, math"` run; a 5-vs-4 Vote tie resolves to the first holder in candidate order |
| 6 | C4 | Body parity: a Router candidate, default and Model synthesizer render the same call as the same `sf.Model` in a quorum Fusion, apart from bindings, the input reference and the synthesizer's `router_floor` |
| 6 | C2 | A Vote synthesizer with `normalize` as a pinned step or `null` is admitted; a string `normalize` is refused at ADMIT with `router_definition_invalid` |
| 6 | C4, C5 | JOIN agreement, each a permanent contract error with no record, even with an unchanged output: a panel error row whose code or permanence differs from the recomputed verdict; an answer row when the verdict failed; a FLOOR proof when the verdict failed, or a missing or different one when it passed; a synthesizer outcome when the verdict failed; a dropped receipt, a receipt from a different scope, an injected distinct terminal outcome with the same fields, unrelated Vote evidence, an altered fingerprint, verdict, row or route, a missing or cancelled synthesizer outcome, or a Vote answer without combine evidence when it passed. The C10 empty Model answer and the Vote abstention stay separate positive cases |
| 6 | C4, C5 | Model synthesizer: an answer, also an empty one (C10), gives `synthesis` answered with `Attempts`; a failure after an attempt gives `synthesis` failed with its code and `Attempts`; a failure before any attempt with a met quorum (explicitly `false` witness) gives `synthesis` null and a `synthesize` failure with its code, and both lockstep readers accept that record |
| 6 | C4, C5 | `sf.Vote` synthesizer: the combine call's outcome and evidence give `synthesis` answered (also for an empty output, C10), abstained with the evidence reason (Router `abstained`, JOIN returns `""`), or failed with the combine error's code, permanent (never the Model-only `synthesis` null form; producer checks for Vote kind and refused-guard non-publication run against admitted outcomes and receipts rather than fabricated C5 rows) |
| 6 | C4 | Combine route adapter: a bound combine call records one `answered` outcome with its output (also `""` for an abstention) or one `failed` outcome with the combine error's code, permanent; an unbound call and the E4c deferred skip-member call record none and mint no Router receipt |
| 6 | C4, C5 | Subset with `default=`: a selected subset opens `panel` and keeps `default` closed; a draft that chose the default opens `default` only, and `no_selection` opens neither; those records keep `quorum` and `synthesis` `null` and no member runs; JOIN reads `d` beside `panel` |
| 6 | C4 | A panel that takes FLOOR's context over the Router step bound is a contract error: no synthesizer call and no record |
| 6 | C4, C5 | Checked consumption (GA+, GA-floor-met, GB+, GB-gap): capture the first Model Gateway body or the exact combine input. `Q` and the panel equal the verified values, with the same provider body and reader semantics as ordinary synthesis, and the receipt, the outcome and C5 agree. Two distinct members giving identical answer text are a positive multiplicity control. Declared order, gaps and the first-holder tie-break are kept |
| 6 | C4 | After-pass substitution, for the Model and the Vote synthesizer, keeping the dependency on the real successful FLOOR: change a reply, reorder, duplicate or drop an entry, alter a name or index, Unicode bytes or whitespace; separately change `Q`, duplicate a resolved JSON key or add a field. Zero Model POSTs or combines, attempts, synthesis outcomes or evidence, and no valid C5 or C13 completion. With only the content check removed, a changed input reaches the consumer. Each negative is asserted at the consumer boundary, not only on the returned url4 row |
| 6 | C4 | Refused or foreign dispatch: a marker without reservation or proof, a missing marker on a reservation, a wrong occurrence, binding, Model route or kind, Vote `phase=decide`, a proof copied from another or an ended scope: no dispatch. Two parallel guarded invocations: exactly one claims, and the second refuses with no second dispatch or receipt. Ordinary unreserved Model and Vote calls and the deferred E4c call keep their existing behavior |
| 6 | C4 | Late changes: after FLOOR and before the consumer, a dependent node replaces the resolved panel: zero calls. Pausing after a good match and replacing the caller's request cell or mutating its params: only the unchanged snapshot reaches the consumer. Ending the claim's scope during Model preparation: no dispatch. Native media lifting, continued tool prefixes and provider/receipt separation are captured. The guarded context cap holds at its limit with multibyte and escape-heavy panels and native media |
| 6 | C4, C5 | Exact ALL and low numeric: both mixed-failure completion orders under `quorum="all"` settle every member and give the lowest-index member's code and permanence with zero synthesis; a numeric floor that is not met gives Router `quorum_not_met`, permanent, zero synthesis and one agreed failure record. Native url4 `quorum_not_met` is characterized separately as retryable |
| 6 | C4, C5, C8 | Attempt evidence: a failed member seeded with `engine_entered_attempt=False` and no fact is that member's actual failure under exact ALL and counts as not answered under a number, with no invented branch or attempt; the same known local failure at a Model synthesizer after a met quorum gives the C5 `synthesis` `null` record. One MockTransport POST that fails with only fact publication suppressed: the observer saw the attempt, and the incoherent provenance is refused with no C5 and no `may_have_billed=false` |
| 5.2 | C4 | A Router outside a recorder scope is refused `router_unsupported` with zero model requests |
| 5.2 | C5 | The draft is never accepted by the stored-result, report or envelope readers |
| 5.2 | C4/C5 | The selected default's admitted Model and `Calls` supply the JOIN roles and attempt evidence. Malformed draft or mismatched occurrence/slots are contract errors. An input refusal takes precedence, performs no metadata or provider read and publishes exactly one `input` record with null definition fields; an `admit` refusal also has null fields. No valid binding means no invented record. |
| 5.2 | C5, C6 | Llm reply parser: classifier order, duplicates once, every distinct unknown kept in reply order and cut at 64 characters, 33 distinct unknowns give `unparsed`; E4c Gate parsing unchanged |
| 5.2 | C6 | Every table row, including regex `no_match` and llm `unparsed` giving `empty`, and llm `unrecognized` with and without a recognized label |
| 5.2 | C8 | Attempt facts for scoring classify, LLMClassifier, single-select candidate and default, on success and failure: an Engine transport retry gives `engine_attempts: 2`; OME-1872 retries count for chat; sum the headers across attempts; a missing header or lost reply makes the sum `null`; a cached attempt contributes `0`; `possibly_billed` follows its table. No policy retry or default run after classifier failure. |
| 6 | C8, C9 | Apply the same attempt assertions to the executed subset's selected members and Model synthesizer, for success and failure. Replay contributes zero upstream attempts without erasing earlier counts or unknowns. A selected member that completes after another member failed keeps its outcome and attempt facts under `quorum="all"`; C13 `may_have_billed` counts it. A selected member or Model synthesizer that failed before any Engine attempt (explicitly `false` witness) adds no `Attempts`. |
| 5.2 | C8 | Drive the direct named-profile entry through classifier and selected branch. Show internal role facts for success, refusal and failure, no fact for an unstarted role, no cross-invocation or late-cancellation write, no Candidate record, and identical public body and retry semantics. Test the optional observer through transport/queue and existing Candidate retries and on a final exception; no change to the two-value return. |
| 5.2 | C8 | Seeds by source in a seeded run: scoring sends no seed and does not refuse; an LLMClassifier call carries the seed as the E4c selector call does; regex makes no call; direct `GET /classify` still refuses |
| 5.2 | C11 | Spoof matrix: upstream branch or classifier responses carrying each Router code cannot emit Engine-authored Router codes in Case evidence or terminal HTTP. |
| 6 | C11, C13 | Repeat the spoof cases through the inline adapter; the envelope preserves the actual failure phase and a bounded code, never the spoofed Router code. |
| 5.2 | C17 | `GET /v1/classifiers` projects rows strictly with both `limits` variants and `null`, omits a row with an unknown limit key or contract, applies the caller identity of `/v1/models`, and makes no inference |
| 5.2 | C16/C17 | Fresh reads for two concurrent callers and a changed grant; no stale response on failure. Include a visible classifier outside the declared chat routes and profiles. Drop invalid or duplicate rows without changing valid order. Exercise inclusive byte bound, one byte more across chunks, unsupported encoding, malformed envelope and correctly empty list. Check private headers and zero inference. |
| 5.2 | C4 | A classifier-only world without benchmarks serves the Router, branch and combine routes, none as a direct mount; single-select/default/no-selection execution only. |
| 6 | C4, C13 | Execute the inline subset Router in that world after the panel goldens are approved and both lockstep C5 readers accept every subset record the goldens and FLOOR produce. |
| 6 | C1 | Every constructor matrix row with its exception class: `quorum=True` is `TypeError`; `quorum=0` and `quorum=len+1` are `ValueError`; a non-`str` classifier ID, an empty one; `instructions` of the wrong type, empty, over the bound; a non-mapping `candidates`; a non-`str` key; a wrong classifier or policy object; a wrong `match` or `select` value and type; a non-mapping record, an extra key, a non-`str` description, a Recipe model; `optional=True` and explicit `name=` on candidate, default and synthesizer Models; selector label set unequal to candidate keys; every cross-field rule |
| 6 | C1 | Closed synthesizer: `str`, `sf.Model` and `sf.Vote()` accepted; `sf.Vote(weights=...)`, `sf.Vote(over="benchmark")`, every other step, a Recipe, Pipeline and Fusion refused |
| 6 | C9 | Run manifest: the same function at capture and replay; a capture seals `routers`; replay after changing any part of any Router's `D` (each source, policy, default, quorum) fails `frozen_copy_miss` before any replayed or live request; a copy sealed without `routers` fails the same way; an unknown copy fails `frozen_copy_unavailable`; a replay run without a Router sends no provenance request. Capture and replay use the same immutable declaration object; execution adds no member. Manifest rows are exactly declarations with decodable raw `D`, ordered lexically by binding, including `router_10` before `router_2` |
| 6, inputs | C9, C14 | Prepared drift: capture with a prepared definition, change the source bytes behind a new reference while the expression still declares the captured revision, then replay the standalone Router: `frozen_copy_miss` before any request. A source changed after the run starts never reaches ADMIT, which reads the frozen `D` only. The definition reference is static. Concurrent source mutation cannot change frozen raw `D`, ADMIT input or manifest. The prepared-question failure remains phase `input` and is not shadowed by C9 when membership matches |
| 6, inputs | C4, C14 | A missing, denied, expired, malformed, partially published or digest-mismatched prepared question becomes the strict input failure document; scoring CLASSIFY receives only the whole failed ADMIT document, returns exactly `{"not_run": true}` and never sees an empty substituted input or calls its port; JOIN publishes exactly one C5 record at phase `input`, with zero classifier/chat calls. The same `not_run` document beside accepted ADMIT is `router_evidence_invalid`. Deadline and cancellation remain control-plane endings without a Router record. The worker/world reader passes the database-layer gate with no Tortoise/asyncpg/aiosqlite import |
| 6 | C9, C16 | Static declaration boundary: 256 unique literal Router sites reach execution; site 257 and a second use of one binding (same or different `D`) fail permanent `router_definition_invalid` before any prepared-source read, frozen-copy open/provenance, URL4/chat evaluation, Gateway I/O or Router record. Unreachable gates, empty iterations and mutually exclusive branches still count; iteration rows and repeated aliases to one carrier do not multiply the site count. The SDK refuses 257 Routers before submission |
| 6, inputs | C9, C14 | An unreadable, unauthorized, digest-mismatched or undecodable prepared definition fails with the reader's C14 code before copy open/URL4 and publishes no Router record. Duplicate/site-257 refusal precedes and makes zero prepared-source reads |
| 6, inputs | C2, C4, C14 | Prepared intent form: ADMIT accepts the exact six-key `router-spec-ref.v1` intent with the three-key `definition_ref`, rebuilds `R` from the frozen `D` and returns an accepted document whose `spec` equals the inline carrier's for the same `D`, `router` and `Calls` and holds no `definition_ref`. ADMIT refuses each of these with `router_definition_invalid` before any I/O of the occurrence, and the executor reads no source for it: a missing or seventh key; `definition` beside or instead of `definition_ref`; `definition_ref` under `schema` `router-spec.v1`; a `definition_ref` with a missing or fourth key, another `contract`, `kind` `question`, or a `sha256` that is uppercase, 63 or 65 digits long or lacks `sha256:`. No URL4 route or resource ref serves a definition, and a standalone prepared Router sends exactly one execution GET. The C3 vectors V1-V5 recompute to their pinned revisions unchanged. Inline Routers over V1, V2, V4 and V5 compile and admit with their base bytes, and an inline intent over V3, whose `unique-argmax-v1` policy is for named profiles only, is still refused `router_definition_invalid` even with its correct revision |
| 6, inputs | C2, C3, C14 | Two digests, each caught alone: for V1's `D`, `definition_ref.sha256` is the SHA-256 of its canonical C3 bytes and differs from its revision. With the frozen `D` fixed, ADMIT refuses `router_definition_invalid` for a correct digest with a declared revision that does not recompute, for a correct revision with a `definition_ref.sha256` that is not the digest of the frozen `D`, and for a `definition_ref.sha256` equal to the revision value. Each mutant fails one case: no digest check; no revision recompute; a reference digest taken over the revision preimage. `PUT` refuses, and the reader fails `router_input_invalid` for, definition bytes that are valid JSON but not their own canonical C3 encoding (reordered keys, added whitespace, unescaped non-ASCII) |
| 6, inputs | C2, C16 | Rebuilt-size boundary on the exact `R`: for an ASCII `D`, an `R` of 65,536 UTF-8 bytes is admitted and one of 65,537 is refused by the SDK before upload, with no mint or start, and, with the SDK check bypassed, by ADMIT with `router_definition_invalid` and zero Gateway calls. A canonical `D` of at most 65,536 bytes whose `R` is over the bound is preparable and still refused this way. The cases use the compiler's bindings for two candidates and for 32 candidates, whose wrappers differ, so a check of `D` plus any constant fails one of them. An `R` of 65,536 characters but 65,537 UTF-8 bytes (one `U+00E9` in a prompt), with a canonical `D` that fits, is refused, so counting characters fails. A non-ASCII `D` whose `R` fits but whose canonical C3 bytes exceed 65,536 is refused at `PUT`. Inline intents keep their 64 KiB check |
| 6 | C9 | Carrier closure: the same inline definition is found at root, iteration body/intent/reducer, executable local context/deferred group, linked Candidate, corrective member/role, chat recipe and C13 answer intent. Inert parenthesized prose is not found. Remote-node and direct-run controls keep existing behavior. Cross-carrier duplicates are refused |
| 6 | C9 | Dynamic membership: Router-free runtime evaluator text executes unchanged. Any Router it reaches must match a frozen binding and exact final intent or fail terminal `router_definition_invalid` before Router metadata, Connection/credential, classifier/model I/O, both file-admission ports and C5 publication. The Router input/context and unrelated sibling I/O limit is asserted explicitly |
| 6 | C2, C3, C9 | Static intent and raw identity: a static Router site's `router-spec.v1` or `router-spec-ref.v1` intent fails `router_definition_invalid` at the run boundary when it contains raw `$name`, unbound `$name`, `$$`, a bound reference or raw dollar at a nested carrier level. JSON `\u0024` decodes to the intended literal dollar and stays stable at every carrier level. Router-free text and runtime non-Router values keep existing behavior. The set keeps exact final intent and canonical raw `D`, recomputes revision, preserves candidate order and omitted-vs-explicit identity, ignores object-key order and never hashes a typed re-dump |
| 6 | C2, C9 | Malformed/C2 ownership: a malformed root yields no declaration sites and follows the existing capture open/seal lifecycle before permanent `malformed_source`. An unparseable nested carrier has no executable Router site and retains its runtime error if reached. A matching static site with decodable but C2-invalid `D` contributes its recomputed manifest row and reaches the existing ADMIT C2 refusal when executed. Membership precedes input failure and C2 only for absent/changed/revoked members |
| 6 | C9 | Scope order/lifetime: resolve → replay provenance or capture open → expression/chat evaluation → capture seal → revoke. Success, failure and cancellation revoke; a late copied child sees inactive. `_drive` is the only binder and refuses binding over a live lease. Concurrent runs isolate their sets; no Engine path nests `_drive` |
| 6 | C9 | Membership: an active run rejects absent, changed or revoked members before ADMIT preflight, input-failure projection, file admission and C5 publication; an exact member continues through existing C2/C3 validation. Component-level ADMIT without an executor lease is unchanged |
| 6 | C9 | MedXpertQA Router-free control: its runtime-produced commit recipe executes byte-equivalently and is not refused merely because Candidate Invocation receives runtime text |
| 6 | C9 | MedXpertQA root-Router control: the statically linked root Router is frozen once by carrier-text position. Turn 2 may return the unchanged Candidate or a lifted model-only call; the unchanged Router matches membership and repeated Candidate aliases do not create a duplicate |
| 6 | C9 | Chat tools control: the declaration set from static `request.intent` equals the set after `tools_expression(request.intent)`, which repoints only final model steps |
| 6 | C9 | Evaluator registry parity: every production endpoint that evaluates `request.intent` (Candidate, corrective member/role, chat, and C13 after its inline-entry route lands) is registered. A new evaluator without a registry entry and carrier test fails the parity gate |
| 6 | C9 | Classify entry key: binding, occurrence and attempt separate identical requests; no revision header exists. The replay result preserves the recorded fields and status and carries `X-AIGW-Upstream-Attempts: 0`, as do a miss and an unavailable copy. |
| 6 | C9 | Capture owner vs. replay caller authority; original fields/status, replay-only `_aigw`, `request_economics.direct_cost_status="not_applicable"`. Successful replay: missing/malformed, measured zero and positive price reference. Recorded error: `usage_accounting.cache.reference: null`, original `detail` and supported headers. No provider/credential lookup or replay direct spend. Recheck chat/tool copies at the coordinated Gateway base. |
| 6 | C12 | Dormant App replies `[]`; valid future IDs ignored by older readers; malformed or missing required claims refuse before mint or start. Legacy HTTP sequences stay fixed. Recheck withdrawal across replicas, including a stale-positive/racing start, and prove accepted work drains on compatible readers. |
| 6, inputs | C14, C16 | Same digest under two principals does not cross authority. Interrupted upload never becomes visible; accepted inputs survive queue delay and worker replacement or admission refuses. Exercise expiry/sweep, revoked access, corrupt bytes, mixed carriers and C15 read-back with input/Gateway unavailable. Verify `L−1/L/L+1`, post-auth-only 414 and pre-parser refusal on the qualified profile. |
| 6 | C13 | Overloads: pyright reveals `RoutedAnswer` for `str` and `RouterAnswer` for `sf.Router`; `profile=`/`input=` keywords work for both; `router=`/`question=` raise `TypeError` |
| 6 | C13 | Strict `RouterAnswer`: every status row of the envelope table, a missing or unknown key, a `status` unequal to `decision.status` and a broken invariant are decode errors with no rerun |
| 6 | C13 | Inline GET returns `run_id=None` in the typed answer and Router errors. After a lost execution acknowledgement, recover through the same event stream without sending another execution GET. When recovery cannot establish the outcome, assert permanent, non-retryable `router_outcome_unknown` and no second execution GET; cover the per-outage reconnect budget and an unconfirmed send with no run frame |
| 6 | C13, C16 | Validate mode arguments locally; an exactly empty question in any mode fails before discovery, catalog, mint or GET. Pass other literal questions unchanged, including whitespace-only text |
| 6 | C13 | Capture: a complete or partial summary provides the typed metadata. Missing or malformed metadata leaves the answer or Router failure intact with an advisory warning, including when warnings are treated as errors |
| 6 | C13 | Pinned replay: confirmed answer or Router failure echoes the requested copy only; a missing, wrong or malformed confirmation fails. Confirmed HTTP miss/unavailable refusals and unconfirmed event failures are distinct. One execution GET and zero live provider sends on checked replay paths |
| 6 | C13 | After the HTTP body, keep metadata read at 24.999 s but not at 25.0 s. Stop and join the reader, apply its in-flight frame and bound caller reads, one reattach and socket close by the same deadline. On the supported transport no SDK reader survives return |
| 6 | C5, C13 | `selected` and `selected_model` decode from the envelope alone, with no Router object in scope, for `selected`, `default`, subset and `no_selection` outcomes; a `selected` entry or a `branches` entry without `model` is a decode error |
| 6 | C13 | Failure mapping: each envelope phase gives the Router execution error with its phase and code; `may_have_billed` is false only when every `Attempts` record is unbilled or no call ran. An unconfirmed terminal frame gives the permanent `execution_failed` error with neither its code nor message |
| 6 | C15 | Stored results: a Router Case keeps the completed C5 under `router` on its operation; the Router record is not a provider call (`is_provider` false, so the accounting index and budget fold skip it); a result without a Router is a byte-identical `candidate-result.v1`, and one with a Router record is `candidate-result.v2`; the stored `url4` decodes the used definition |
| 6 | C15 | Attribution: the JOIN record and every Router model call that ran (classifier selector, selected candidate, default, synthesizer) appear as operations; an unselected candidate appears in none; Gate attribution unchanged |
| 6 | C10, C15 | Root outcome only: a standalone Router with `no_selection` stores the Case as abstained with the empty answer and `abstained` set; an answered Router stays answered; no Gate/Pipeline/Fusion/Cascade placement is admitted before Unit 7 |
| 6, inputs | C15 | Snapshot: `router_definitions` appears only with a prepared Router and holds its `D`; the saved-run rebuild and a Recipe rebuild read back after the source expired with zero source reads; a stored `D` whose recomputed revision differs from the stored one or from its C5 records is refused |
| 6, inputs | C15 | Persistence round trip: a prepared Router result saved through `sf.reports`, its source then unreadable behind a reader double that counts reads, comes back from `sf.reports.get` with an equal `router_definitions` and zero source reads; a copied saved run keeps it; its `report.v1` export carries the same list; a v1 result body and a saved run without the key decode as before |
| 6 | C15 | `report.v1` shape: an export without a prepared Router has no `router_definitions` key and the three pinned exports stay byte-identical; a Case Operation without a Router has no `router` key; with one, `router` passes the strict wire decoder and `CaseOperation.to_dict` unchanged |
| 6, result reader | C15 | Partition: on the inline and disk lanes, a v1 body with a top-level `router_definitions` or a `router` key on a Case or Attempt operation, `null` included, and a v2 body with neither are refused; a Router-free v1 body, its index and its version 1 receipt keep their bytes and decoding, and a repeated top-level `schema` in a Router-free v1 inline body keeps today's decoding |
| 6, result reader | C15 | Raw and value rules: each P1-P5 violation (byte order mark, invalid or overlong UTF-8, trailing data, a root that is not an object, truncation, a repeated name at any depth or after escape decoding, a lone surrogate escape, `NaN`, `-Infinity`, `1e400`) and each S1-S3 refusal is refused identically on both lanes; a 30-digit integer and an escaped surrogate pair are accepted with equal values |
| 6, result reader | C15 | Receipt and lanes: a version 2 receipt is published only after P1-P5 and S1-S4; reuse needs an exact receipt whose contract equals the index `schema`; read-only, copy, download and mixed Candidates follow C15; every row of [the C15 falsifiers](#c15-stored-result-falsifiers) marked for this leaf |
| 6, result writer | C15 | Engine: a separate v2 constant beside the unchanged v1 constant; held and parked builders derive the same contract and bytes; strict v2 encoding with `allow_nan=False`; the Engine `CandidateResult` enforces the same partition; no capability is advertised; every falsifier row marked for this leaf |
| 6, Recipe metadata | C15 | Closed node and envelope, each refused on both decoders by its own rule before the recompile: an extra, missing or misplaced node or `Calls` key, `optional` and a blank name; a node binding other than `router_N_block` with `N` one-based ASCII (`router_N`, `gate_N_block`, `router_0_block`, `router_01_block`, a non-ASCII digit); a `Calls` binding outside its pattern (`model_0`, `model_01`, a non-ASCII digit, a `model_N` classifier or synthesizer), no candidate, 33 candidates and a binding repeated across `Calls`; an intent for another block or the unwrapped `$router_N`; a second ADMIT, an ADMIT whose `binding` names another occurrence, and a `router-spec-ref.v1` ADMIT with no stored `router_definitions` (a bare `url4`); an envelope with another `schema` or `revision_scheme`, an extra key or a repeated name, `Calls` that differ from the node's in a value, order or `null`, a classifier binding for a scoring classifier, a `D` that fails `check_definition`, a `unique-argmax-v1` policy, a revision that does not recompute, and a `vote` synthesizer with a `default` or `quorum: "all"`, over a call off the combine route, or outside the golden's rules (`extract` or `normalize` `null`, another op name, non-empty `args`) |
| 6, Recipe metadata | C4, C15 | Model synthesizer hold for the two rows that follow: the fourth positive, the `LlmSelector` Router with `select: "all"` and a Model synthesizer, and the two mutants that only it catches (no gated marking for the Model synthesizer; the synthesizer without its candidate edges) wait until that Router's C4 panel golden bytes are approved (C4 panel hold), and then come as a separately gated case. Until then, in the first 6b slice, those rows use the three `select: "one"` positives: the `ChoiceScoring` Router, the `FixedScoring` Router with a default and the `LlmSelector` Router |
| 6, Recipe metadata | C15 | Validation through the actual `_validate_topology` of both decoders, first failing before 6b: the four positives and the `keywords_N` `RegexSelector` Router decode, and the same Router with its KEYWORDS call bound `selector_N` is refused by rule 5. Each mutant fails at least one case: no gated marking for the candidates, for the default or for the Model synthesizer; a Router JOIN checked as a Gate JOIN; a Gate JOIN route accepted under role `router`; every model binding gated, which lets the Model control's ungated `binding=` call through |
| 6, Recipe metadata | C15 | Replay through the actual `_replayed_url4`, first failing before 6b: each positive recovers kind `router`, the fixture's operations (ids, kinds, labels and `depends_on`) in leaf order and its models. Each mutant fails at least one case: no Router JOIN edges before the closure; the closure or `_result_binding` started at the block; the JOIN route kept in the models; the classifier left out by route (it drops a candidate on the same route) or kept (the distinct-route Router); the Model operation shape for the JOIN; the synthesizer without its candidate edges; the default before the candidates. The fixed-seed warning names a seeded candidate and not a seeded classifier |
| 6, Recipe metadata | C15 | Router-free identity: the Model and Gate control Candidates compile to their pinned bytes and decode and replay unchanged; a Model call that carries `binding=` outside a Gate or a Router is still refused; `test_only_a_router_join_is_an_operation_binding` and `tests/unit/test_binding_pattern_conformance.py` run unchanged; a Router node as a Pipeline stage, a Fusion member or a Gate panel is still refused by `_binding` on both decoders |
| 6, Recipe metadata | C14, C15 | Prepared rule 4, on the metadata decoder given stored `router_definitions` whose rows each pass the stored-row checks on their own (sorted, unique, revision recomputed from the row's `D`), so each refusal is rule 4's, before the recompile: a row whose `binding` names no ADMIT or an inline ADMIT; a prepared ADMIT without a row; a row for another `D`, whose `revision` differs from the intent's; a stale `definition_ref.sha256` that is not the canonical C3 SHA-256 of a row `D` carrying the intent's revision; a row `D` within the canonical bound whose rebuilt `R` exceeds 65,536 UTF-8 bytes. The same `url4` with no rows, a bare `url4`, is refused at rule 4 by both decoders, `_replayed_url4` included, while its source is still readable. An inline Router given no rows decodes and replays as before |
| 6, Recipe metadata | C14, C15 | Prepared rule 6, offline: with the source removed and a double that counts source, frozen-copy and network reads, a stored prepared Router decodes with its rows, rebuilds and recompiles to its original `router-spec-ref.v1` bytes with zero reads, and its inline twin recompiles to its own `router-spec.v1` bytes. A `url4` whose `definition_ref.sha256` is stale for a row `D` whose revision matches is refused by rule 4 and, with rule 4's digest check removed, still by rule 6. Each mutant fails at least one case: a recompile that writes the inline carrier for a prepared Router; one that copies `definition_ref.sha256` from the `url4` instead of deriving it from the row's `D`; any decoder or rebuild read of the source |
| 6, Recipe metadata | C1, C15 | An unnamed Router encodes the name `router`; replacing candidate Models leaves the name unchanged, and rebuilding and recompiling preserves the unnamed Candidate's exact bytes. For a route used only by `LlmSelector`, `Candidate.models` omits it but parameter preflight checks its details before run registration. A bare HTTP 404 gives `engine_contract_error` without the route name and registers no run. A candidate sharing the route remains in `Candidate.models`. |
| 7 | C18 | Gate branch: a taken Router terminal with a matching completed JOIN gives `answered` for `Paris` and `""`, or `abstain` with the exact `no_selection` or synthesis reason, with no other branch call. A failed JOIN fails the Gate with its original code. Missing, wrong-route, wrong-binding, ambiguous and wrong-Case/Attempt Router terminal records refuse with `benchmark_contract_error`; a missing ordinary Model record retains its existing behavior. SDK, Gate branch leaf: a Router as `then` and as `otherwise`, under an input Gate and a panel Gate, compiles, decodes and recompiles to the same bytes. |
| 7 | C18 | Cascade: optional marked Router tier with quorum 0 under `sf.escalate_if(sf.unanswered())` does not escalate after a non-blank answer, and advances exactly once after `no_selection`, synthesis abstention, Router failure or a blank answer (`""` is an answered C5 record but an `empty` Vote member, so the tier Vote abstains `no_votes` as for any blank tier answer). A final Router tier abstains with its own reason; a bare Router tier before another signal line is refused before submission. The pre-D7 optional missing-route control can silently drop an answered tier and opens the otherwise-eligible next tier; it is not an admission safety condition. SDK, Cascade leaf: cases F7.1-F7.8 below. |
| 7 | C18 | Pipeline: the `router_N_block` edge orders AFTER and DECIDE after JOIN; `then` reads the outer block value. Selected and default `Paris` and answered `""` run the next stage exactly once with those exact bytes; no-selection and synthesis abstention produce zero downstream calls and preserve their reasons; failed classify/admit produces zero downstream calls and keeps the JOIN code. Compare the Engine and SDK `gate-decision.v1` / `PanelLink` projections, including the unchanged combine handoff of `""` (AB-D2); reject a malformed Router panel or missing/mismatched C5. SDK, readers, Pipeline stage and last-stage leaves: cases V1-V9, D1-D17, N-A to N-D, F1.1-F1.6 and F4.1-F4.15 below. |
| url4 leaf | C19 | Text panel: zero elements give no position, no `$name` binding, no entry and no failure, under `;required` and under `;optional`; one element packs `name: element` and binds `$name` to the raw element, `""` included; `quorum` counts zero and one |
| url4 leaf | C19 | Broadcast panel: zero elements give no part; one element gives `source_name: name`, never `name[0]`; the quorum gate counts as the text panel does |
| url4 leaf | C19 | Code binding: one element binds as `name` with the declared weight, never `name[0]` with a divided weight; zero elements bind nothing |
| url4 leaf | C19 | Failures: two elements fail the source with `x.expansion_too_many`, and a non-collection value with `expansion_not_iterable`; each is guarded by `;required` and `;optional` as any failure |
| url4 leaf | C19 | Refusals: a mark without `;expand` is refused at parse and by `url4.src`; an unnamed source, a named `;expand;<mark>` source without `;required`/`;optional`, a source with both guards, a guard with a value and a marked source whose `;expand` carries a value (`;expand=false`, which an unmarked source still reads as `;expand`) are refused at parse, by `url4.src` and on the tree path (`run(tree)`), with no fetch and no call, and so is a marked tree source whose name is empty, `src` or not an identifier; the mark as an expression parameter is refused wherever params are read: a group or iteration envelope, the inner tail of a reduce over iteration, the canonical call form `/p?<mark>&q=(a)!'i'`, both render paths, a node's HTTP query (HTTP 400, like any invalid param) and the params of any expression, relative call or remote call in a tree, an inline collection's included; a refused tree fetches no file, as its text fetches none; a C19 form inside an iteration's body, intent or reducer (the reducer's own `;` chain included), a relative call's context, a deferred group or a Form-3 `processor=` expression is refused by `compile_expression` and `run` before any fetch or call, while a prose or quoted context still ships verbatim and a row that fails on another rule is still skipped; a C19 form in a structured intent (a group's, a row's, a relative one or a Form-3 processor's) is refused at parse or before any fetch or call, never sent to a model as prose or read as a code pointer, and the intent classifier raises it, while an intent that only looks like url4 stays prose; an `@` in quoted text, in a URL's user or in a nested sibling never makes a context with a broken mark the receiver's, while a real holdings ref still ships it verbatim; a context group the text path defers is read as lowering reads it, so one that fails on another rule hides no C19 error beside or inside it, and with none such a call still compiles; in a skipped or collected row a member, an intent call or an intent param that breaks another rule never hides a C19 error, in either order and in a nested group, and without one a group still reports its first error; a text too deep for the eager parser is refused when it names the mark, a well-formed mark, a Form-3 processor and a relative call's context included, and a node answers it with HTTP 400, not 500, and compiles as before when it does not; the public eager readers (`parse`, `parse_value`, `build`, `classify_intent`) and the client front door refuse it too, and so do the builders and the client helpers given it as an intent or a reducer, `is_named_job` (a named job `render` checks, a code name `Url4Node.code` mounts) and `render` reading a structured intent back, before any fetch, and keep their `RecursionError` when it names no mark, each reading a text from as deep a caller as at base; a remote call's context, a relative reducer's context and a holdings context are forwarded byte for byte, and a receiving node of this version refuses the mark in them at its entry with no fetch; on an expression-valued member the raw parser refuses `;<mark>;required` and `;<mark>` alone, and parses `;required;<mark>` with the mark as a source annotation; the renderer refuses a mark ahead of every source-level key |
| url4 leaf | C19 | Bytes: `url4.src(..., at_most_one=True)` writes exactly one `expand.at_most_one=true` after `;required` or `;optional`, and parse then render keeps its bytes; another value, a duplicate and placement before every source-level key are refused; unmarked and `;expand` sources keep theirs; every prior url4 test passes unchanged |
| url4 leaf | C19 | Cross-version: a url4 install from `455166b0d`, in its own environment, runs the leaf's final rendered bytes of a text and a broadcast panel with two plain members and one marked member, under quorum 3 and quorum 2, with a process double that counts calls and records its sources. Zero elements: no source from the marked member; quorum 3 ends in `quorum_not_met` with zero process calls, and quorum 2 makes one call whose sources hold only the two plain members. One element: one source, bare in the text panel and `name[0]` in the broadcast collection. Two elements: two sources. The new reader, on the same bytes, gives no source, `name: element` and `source_name: name`, and the pinned code |
| 6 | C12 | A Recipe with a Router anywhere but its root is refused before submission, with zero requests |
| 7 | C12, C19 | Without `router-placement-v1`, the same Recipe is refused before mint or submission with zero submission requests and no marked source written. With it, the guarded `member_i` contains the C4 block and member read, `;expand` and the mark. The parser mark and a later reader failure are not pre-I/O protection; exercise the actual C12 fence under Unit 9. |
| 7 | C18 | Fusion member: exact `Paris`, `x)y` and `""` are one named answer at the original weight in text, broadcast and code; `no_selection` and synthesis abstention produce no position, binding or failure. Test default, required and optional failure. Test wrong binding, missing/wrong-scope or wrong-route record, nonempty intent and a recorded `Paris` with context `Lyon`: required refuses, optional omits by source failure, neither returns successful `[]`. The shared fixture uses the real C4 block once available and catches a mutant that always emits `[""]` and a mutant that skips context equality. |
| 7 | C18 | Quorum with one abstained Router of three members: quorum `"all"` and `3` fail without synthesis, quorum `2` synthesizes only over the two answers; optional abstention under a numeric quorum is the same absence, not a tolerated failure. A required Router failure prevents synthesis; with skip members the floor counts the abstained Router as selected and unanswered. Include an all-required answered panel and an answered optional Router. |
| 7 | C18 | Synthesizer: a Router synthesizer's recorded terminal is the enclosing answer, abstention or failure; `no_selection` gives final root Case abstention with that reason and gives abstention for the same Fusion as a taken Gate branch. No additional synthesis call and no alternate branch. SDK, Fusion synthesizer leaf: cases F2.1-F2.7 and F8.1-F8.6 below. |
| 7 | C18 | Budget: a Router branch refused by `sf.WithBudget` records `budget_refused` with zero classifier/model calls; after a Router starts, its classifier/selected/default/synthesis charges reach later decisions; captured classifier price reaches replay through `cache.reference`, so live and replay make the same budget decisions. SDK, budget leaf: the DECIDE after a scoring Router folds its classify call with the recorded fingerprint, and a mutant without it fails; an unpriced classifier counts as zero with the existing warning; a budgeted Candidate with a Router, as the compiler writes it, becomes valid, and a budget source added by hand is still held to that form (D14 below) |
| 7, stored read-back | C15 | Prepared members of a root Fusion, on both decoders, offline: two prepared members with two rows, one prepared beside one inline member in each order, and more than nine members (rows sorted as strings, `router_10` before `router_2`) decode, replay and account as their inline twin, and the stored bytes stay as saved. Refused with `URL4 Candidate has an invalid Router definition`: a missing, extra, repeated, reordered or exchanged row, a row for an inline member, a row for another `D`, a stale `definition_ref.sha256`, and any row for a root Fusion with neither a Router member nor a Router synthesizer. Accounting then builds no plan and keeps every declared call. A reference in an `iterate` body counts for the binding set and for `router-input-ref-v1`. No rows: every prepared member stays refused. Authoring a prepared member stays refused |
| 7 | C9, C18 | Three sibling Routers with identical classifier request bodies retain distinct binding/occurrence evidence: capture then replay reproduces all three decisions and costs without exchanging entries or making live calls |

For the Unit 7 E7 fixture, record ordered effects, not sorted calls. In the delayed ADMIT control,
assert `ADMIT → JOIN → member` and `ADMIT → JOIN → AFTER → DECIDE → OPEN → downstream` for their
respective valid paths (parallel siblings need not be ordered). Use `$router_N` outside the named
block as a negative control: it can be passed literally and supplies no edge. Pin the real C4
render, both panels, code input and exact Gate intent/report projection after Unit 6 renders the
block. Run the composed positive/failure counterparts with the real E7 readers, not patched reader
doubles. The fixture lands with those tests, not with the contract amendment.

### C18 placement cases of the remaining Unit 7 leaves

The case IDs below are local to this subsection; they are not the C3 vectors or the C15 falsifiers with
similar names. `r`, `r1` and `r2` are Routers, `a`, `b`, `c` and `m` are Models, `s` is a source and `Q`
is the Case question. Every refusal has a control: the same bytes without the mutation. Every leaf
starts from a failing test, keeps the root and direct-member goldens byte-identical and makes no live
call.

**Names and input leaf.** Two subset Routers in one compile take distinct `panel_N`, `synthesis_N`,
`selector_N` and `keywords_N`. The range of a Router block equals each row of the C18 call range table;
the mutants "scoring counts as a model call" and "default added to the maximum" fail. The root and
direct-member goldens do not change.

**Valid Candidates.** Each compiles, decodes on both decoders and recompiles to the same bytes, and
`Candidate.models` and `Candidate.name` are equal on compile and on replay. For V2, `Candidate.name` is
`a->gate` unnamed and the authored name when named.

| ID | Recipe | Leaf |
|---|---|---|
| V1 | `r >> m` with `select="one"` | Pipeline stage |
| V2 | `a >> r >> b >> c`, named and unnamed | Pipeline stage |
| V3 | `r1 >> r2 >> m`, and `r` before a named Pipeline | Pipeline stage |
| V4 | `r >> sf.Fusion(...) >> m`, `r` with `select="all"` and a Model synthesizer: two `synthesis_N`, two panels | Pipeline stage |
| V5 | `r >> m`, `r` with `select="all"` and `sf.Vote`; two such Routers in one chain | Pipeline stage |
| V6 | A RegexClassifier, an LLMClassifier and a scoring Router, each before a stage | Pipeline stage |
| V7 | `r1 >> r2 >> sf.Gate(...)` with an LLMClassifier in the last Gate: its call is inside the `then` of the second generated Gate | Pipeline stage |
| V8 | `select="all"` with a default before a stage: the order of `Candidate.models` | Pipeline stage |
| V9 | `m >> r`, and `r1 >> r2`. An intent that names a foreign or an inner block is refused (rule 3f) | Last stage |

**Refused Candidates** (C15 rules 2d to 6d; Pipeline stage leaf).

| ID | Mutation | Refused by |
|---|---|---|
| D1 | A Router node under `panel` | The existing `_binding` refusal |
| D2 | `decision` is a Fusion, a Model or a reducer node | 2d |
| D3 | Each alone: `panel` beside `decision`; `optional`; a word as `then`; `otherwise` `fail_closed`; an empty `selectors`; `gate_0_block`; another name | 2d |
| D4 | The same Gate node as a Fusion member, a corrective member, an `otherwise` branch | 2d, position |
| D5 | Two nodes with one `router_N`; two blocks of one name in one scope | 4d |
| D6 | The block moved from the Candidate into `then`, and the reverse | 4d, and not only by rule 6. The mutant is a search of the whole Candidate |
| D7 | Spec `panel.binding` names another Router or `router_N_block`; DECIDE and JOIN specs differ | 4e |
| D8 | `r1` of AFTER is `$router_1`, or is missing | 4e |
| D9 | A stage outside `then` reads `$router_N_block` | 5. The mutant adds the name to the shared reference pattern |
| D10 | Two Vote Routers with their `router_floor` exchanged | 5d. The mutant keeps one JOIN name for all Routers |
| D11 | `D` in ADMIT edited with the node unchanged; the node name edited | 4; 6d |
| D12 | The Router JOIN on the combine route | 5 |
| D13 | The `gate` node hidden: a `pipeline` of the Router and the Model | 2a, in `_binding`, before rule 5: the Router-below-root refusal, `URL4 Candidate has invalid Recipe topology metadata` |
| D14 | A budget source added by hand | 6d. From the budget leaf too, unless the whole `url4` is the one that the compiler writes |
| D15 | Any later metadata error beside an accepted `decision`, sent to chat | 2e: the chat refusal, zero requests |
| D16 | A Python rebuild of each of V1-V9 | The C18 Rebuild row |
| D17 | Stored rows for a decision Router, under rule 4g. Valid: a prepared `decision` with its row, alone and beside an inline one. Refused: a missing, extra, repeated or exchanged row; a row for a binding that is no accepted position; two prepared ADMITs of one binding; a prepared ADMIT only in an `iterate` body that is no Router position; the last two for a root Fusion too. Authoring a prepared Router before a stage stays refused | 4g |

**Readers that fail open.** Each reader below gives a wrong result without an error when it does not
know `decision`. Each case has a mutant that removes `decision` from that one reader and must fail
there. The readers leaf proves them on hand-built values and hand-written url4 text, with D6, D8, D9 and
F4.2-F4.4, while decode and authoring still refuse the form; the Pipeline stage leaf repeats them end to
end.

| ID | Reader | Input | Must hold | Silent failure it catches |
|---|---|---|---|---|
| N-A | The placed-Router requirement, at compile, at url4 replay and in chat | V1 compiled, V1 as url4, V1 as chat text | `router-placement-v1` is required; a run is refused before mint with zero requests | A run sent to a fleet without placement |
| N-B | The classifier preflight of a url4 | V6 with a scoring Router, as url4 | The preflight runs before submission | An unchecked classifier route |
| N-C | The classifier preflight and the operator read of a Recipe | V6 with a scoring Router, and V5, as lowered Recipes | The preflight runs; the operator catalog is read once | No preflight; a Vote compiled without its catalog |
| N-D | The authored-Recipe walk of chat | V1 as a Recipe: sync, async, stream | `recipe_not_supported`, zero requests | Compiled Router text sent to chat |

The readers leaf also proves that the stored-row checks run in a direct `inline_router_url4` call
(`_evaluation/router_reference.py:39`), and that a prepared ADMIT in an `Iteration.collection` counts for
the binding set.

**Selectors after a Router** (Pipeline stage leaf; F1.4 last-stage leaf). In F1.1 `r1` answers the
text `T`.

| ID | Input | Must hold | Wrong change it catches |
|---|---|---|---|
| F1.1 | `r1 >> sf.Gate(...)` with an LLMClassifier | The selector call reads `{"input": Q}`; the branch call reads `T` | The selector reads the stage |
| F1.2 | The same with a RegexClassifier that matches `T` and not `Q` | The no-match branch runs | KEYWORDS reads the stage |
| F1.3 | F1.1 with `r1` abstaining | No selector call, no branch call, one KEYWORDS run, selector record `not_run` | The LLMClassifier call placed at the tree top |
| F1.4 | `r1 >> r2` with an LLMClassifier in `r2` | The classifier call of `r2` reads the raw text `T`, with no JSON object | ADMIT still reads `$input` |
| F1.5 | `r1 >> gate >> gate` with one LLMClassifier in both Gates | One selector call; the control with a Model in place of `r1` makes two | One Gate tree per stage |
| F1.6 | A Gate after a Router with only LLMClassifiers | `keywords_N` is present and DECIDE accepts | KEYWORDS dropped when no regex needs it |

**Router as the writer of a Fusion** (Fusion synthesizer leaf). F2.1 is
`sf.Fanout([a, b]) >> sf.Synthesize(r)`.

| ID | Input | Must hold | Wrong change it catches |
|---|---|---|---|
| F2.1 | As above | One `context_1` source; ADMIT reads `{input: '$context_1'}`; the classifier input parses as JSON with `input` and `outputs` | Raw struct text inside ADMIT, which ADMIT accepts |
| F2.2 | A root Router alone | Bytes unchanged, no `context_N` | Binding without a condition |
| F2.3 | F2.1 on a Case with a picture | The selected Model receives the picture part | A quoted context |
| F2.4 | Pattern `(?m)^yes`; the second line of an answer is `yes` | No match; the control pattern `yes` matches | The text un-escaped without a word |
| F2.5 | `max_text_chars` between the longest answer and the sum | Refused before any paid classifier call | The limit checked per answer |
| F2.6 | Eight nested blocks with a Router as the innermost writer | The nesting `ValueError` at the level that passes eight; one level less compiles | The Router's own layer not counted |
| F2.7 | The JOIN operation of F2.1 | `depends_on` has every member operation first, then every Router call | The member edges dropped |

**Tails inside a generated `then`** (Pipeline stage leaf).

| ID | Input | Must hold |
|---|---|---|
| F4.1 | `r >> sf.DataSource(query=m)` at the end | `ValueError` with the "is not an answer" text; the control `a >> sf.DataSource(query=m)` raises it today |
| F4.2 | `r >> sf.DataSource(query=m) >> b` | Compiles, and decode and recompile give the same bytes, without a budget: a budget hides the missing walk |
| F4.3 | `r >> sf.Model(..., context=[s])`, where `s` has a query model | As F4.2, for the `context` half of the walk |
| F4.4 | The same with a text query | Compiles and decodes; a source call never carries the binding parameter |
| F4.5 | F4.2 with `r` abstaining | No source call, no query call; the Case abstains |
| F4.6 | F4.4 | `calls.then` is `{min: 1, max: 1}` |
| F4.7 | One source as `context=` of the Models before and after `r` | One source call; compiles |
| F4.8 | `r >> sf.DataSource(...)` with a text query | `ValueError` `SOURCE_AFTER_STAGE`, unchanged |
| F4.9 | `r >> m >> sf.CorrectiveLoop(...)` | The existing `TypeError` text, unchanged |
| F4.10 | Metadata with a loop as a stage of the generated `then` | `ValueError` `URL4 Candidate does not match its Recipe metadata`, never a raw `TypeError` |
| F4.11 | `r >> sf.Fanout([skip members]) >> sf.Synthesize(m)`; `r` answers and one label is set | One selector call, one member call, one writer call |
| F4.12 | The same, `r` abstains | No call after `r` |
| F4.13 | The same, compile, decode, recompile | The same bytes; selectors on the generated Gate only |
| F4.14 | The same, `r` answers and no label matches | The status and reason that this Fusion gives today without `r` |
| F4.15 | A Gate nest at the depth limit with `r` put in front | `ValueError` `sf.Gate nests at most 8 deep`; one level less compiles |

**Router tiers** (Cascade leaf).

| ID | Input | Must hold |
|---|---|---|
| F7.1 | `sf.Cascade(r, sf.escalate_if(sf.unanswered()), m)`, `r` abstains | No selected call; `m` runs once; the Case is answered |
| F7.2 | The same, the classifier of `r` fails | `m` runs once. A required slot fails here and not in F7.1 |
| F7.3 | The same, `r` answers | No call of `m`; the answer is the Router's text, byte for byte |
| F7.4 | `sf.Cascade(r, sf.escalate_if(sf.agreement() < 0.5), m)` | `TypeError` with the existing tier-shape text |
| F7.5 | `sf.Cascade(m, sf.escalate_if(sf.unanswered()), r)`, `m` fails | `r` runs; when it abstains, the Case abstains with the Router's reason. Repeat with `r` as the third tier |
| F7.6 | A tier `r >> m` | Still refused: a tier that holds a Router is not a Router |
| F7.7 | An authored `sf.Fanout([r]) >> sf.Vote()` | Still the C18 block `ValueError` |
| F7.8 | A prepared Router, and one with `select="all"`, as the first tier | The two C18 member refusals, as member 1 |

**Fusion synthesizer outcome** (Fusion synthesizer leaf).

| ID | Input | Must hold |
|---|---|---|
| F8.1 | F2.1, `r` abstains | The Case abstains with the Router's reason; both member calls are charged |
| F8.2 | F2.1, compile, decode, recompile | The same bytes, on both decoders |
| F8.3 | `sf.Synthesize(r, prompt="x")` | The existing `ValueError` for `prompt=` with a recipe writer |
| F8.4 | `sf.Synthesize(r >> m)` | Still refused |
| F8.5 | `sf.Fanout([a, b]) >> sf.Concat() >> sf.Synthesize(r)` | Compiles as a last-stage Router; the classifier reads the combined text without the question |
| F8.6 | A Router node as the writer in metadata, before this leaf | `ValueError` `URL4 Candidate has invalid Recipe topology metadata` |

**Router site limit** (Pipeline stage leaf). 256 Router declarations that include decision Routers are
accepted and 257 are refused before submission (C16). A Router whose block is inside a `then` counts
once. One chain cannot reach the limit, because the Gate depth is eight, so the count comes from
several Candidates: a Router member beside another Router placement stays refused.

### C14 admission and cancellation

Unit 6, inputs. Use the real root handler and queue runner with an ordered queue double that pauses
after it records a publish and before the runner records a local schedule. Run two variants: raise
`PublishOutcomeUnknown`, or resume the paused publish with a late sequence. Record SQL commit,
publish, bound stop and any worker read or dispatch in order. The registered `POST /runs` and
ordinary root paths are controls. These rows prove order and error mapping only.

A2 loses the acknowledgment with no confirmed terminal outcome. For A6 and A11, also race
success and stop on the same `get` admission using separate database connections:

1. Pause the success writer before its terminal update. Deliver a result and a `succeeded`
   frame to the synchronous handler and verify that it has not sent `200`. Commit the stop,
   resume the writer and check that the GET returns `409 cancelled` and a separate reader
   still sees `stopped`.
2. Commit success first, then attempt the stop before releasing the HTTP response. The reader
   must still see `succeeded` and the GET must return the original result.

For both synchronous and `Prefer: respond-async` requests, hold the initial response until
the stop wins and check the `409` problem, detail and headers from C14. Repeat the race with a
failure frame: only the committed winner may determine the terminal answer.

Also check settlement **after the HTTP handler exits**. Pause the terminal writer and use a
fresh topic for each case: request `202` with an attached subscriber and then detach it,
reach the synchronous wait bound and get `202`, disconnect during the wait, or lose the publish
acknowledgment after admission and receive `503 start_unconfirmed`. In the timeout case, deliver
the worker frame before the bound and check that confirmation does not extend the wait.

For **each** of those four exits, run both a successful and a failed execution, each in both
commit orders. Use a fresh topic per race. No handler or subscriber waits for the outcome.
Read the admission through a separate database connection without reconnecting the client
or sending another execution GET:

1. Release the writer first. Verify `succeeded` for success and `failed` for failure. Attempt
   the stop, then read again and require the same outcome.
2. Commit the stop first and verify `stopped`. Release the writer and wait for its attempt to
   finish. The reader must still see `stopped` after either late success or late failure.

Repeat the requested `202` cases with the App restarted after the handler exits and before
the worker completes. These are database assertions. Delivery to attached and reconnecting
clients requires separate qualification before activation (C14, gate 7).

| # | Case | Required observation | Catches |
|---|---|---|---|
| A1 | Before enqueue | The committed admission, bindings and holds are visible to a separate reader at publish; the GET creates no public Run. A refused admission commits neither holds nor a queued job | Publish before commit; a partial hold; a new registered Run |
| A2 | Lost acknowledgment, `PublishOutcomeUnknown` variant | `503` with `code: start_unconfirmed` and no `Retry-After`. Holds survive, and a sweep removes zero held bytes before cleanup. The SDK sends exactly one execution GET and recovers from events, or reports `router_outcome_unknown` within the unconfirmed-send deadline. A late sequence alone is not uncertain and gets no `start_unconfirmed` | Early release; an invitation to resend; an SDK resend; the code on a confirmed publish |
| A3 | Other structured `503` | A database failure before the admission commit answers without `start_unconfirmed` and leaves zero admission rows, holds and publishes. Given any structured `503` without that code, the SDK raises the permanent error and starts no recovery | The code on a definite refusal; recovery without the code |
| A4 | Duplicate execution GET | Lose the first response, let the execution end, reclaim its stream, pass the broker deduplication window and restart the App, then repeat the same GET: `409`, one admission and one publish in total, the first execution unchanged | A duplicate check read from queue or stream state |
| A5 | Stop before admission | With a marker committed, a paused prepared GET gets `409` with `code: run_canceled` and leaves zero admission rows, holds and publishes. An ordinary root GET after the same stop starts as on the base, and `POST /runs` is unchanged | A prepared enqueue after the stop; an ordinary start changed by the marker |
| A6 | Stop with no local schedule, both variants | When stop wins after admission, terminal state commits before the bound stop. The queue double records the stop, a late acknowledgment creates no local schedule, a worker read after terminal gets zero bytes and reconcile sends no publish. The pending GET returns `409 cancelled` even on `PublishOutcomeUnknown`, never `409 run_canceled` or `503 start_unconfirmed`. Earlier committed success keeps its result | A queue-first stop; an unbound stop; resurrection; a lost acknowledgment masking a confirmed stop; replacing earlier success |
| A7 | `DELETE /` failures | A database failure gives `503` with `Retry-After` and zero stop or purge calls. A queue failure after the commit gives `503` and terminal state persists; a retry gives `204` with exactly one terminal transition | Destructive work before the commit; terminal state lost on a queue error |
| A8 | Token scope and identical answers | A wrong-topic token gets `403`, writes nothing and stops nothing. Matching tokens get the same `204` bytes for a prepared, an ordinary and an unknown topic. A dormant root stop performs no new lookup, and registered Run cancellation is unchanged | Split authorization; topic-kind disclosure; a legacy stop regression |
| A9 | WebSocket stop | A valid session commits terminal state before the bound stop and purges no stream. When the stop cannot be confirmed (database, queue or marker budget), the sending connection receives exactly one `ai.url4.error` with `code: stop_unconfirmed` and `ref_id` equal to the `StopEvent` id; a second connection on the topic receives none; heartbeats continue and the subscriber count is unchanged; a database failure makes zero queue stop calls. A successful stop still sends no acknowledgement | Silent session death; a shared or misattributed error; a stop that bypasses the durable decision |
| A10 | Orphan reaper | For an admitted prepared GET, terminal state commits before the reaper's bound stop. A database failure re-arms the deadline with zero stop or purge calls | The reaper bypasses the durable decision or loses its retry |
| A11 | Stop and admission race | Two replicas, paused around the first admission and stop decisions, in both commit orders. If stop wins before admission, A5 holds. After admission, a winning stop commits before the bound stop and gives the pending GET `409 cancelled` both before publication (zero publishes) and after a confirmed publish. An earlier committed success survives a later stop. A worker that accepts the stop and dies before its terminal frame starts no new execution | A stale empty lookup treated as final; answering from a frame before commit; replacing earlier success |
| A12 | Marker lifetime and budget | Pause a GET after token verification through marker cleanup: the expired marker does not let it enqueue. A `DELETE /` that needs a new marker over the budget gets `503` with `Retry-After` and makes zero queue stop or purge calls; at that budget an admitted execution can still be stopped | Cleanup reopening a stopped topic; the budget blocking admitted stops |
| A13 | Withdrawal and drain | After new prepared admissions are withdrawn, an admitted prepared GET can still be stopped through the durable path, before and through the drain. After the confirmed drain no runnable admission remains, and the root stop takes the legacy path with no new lookup | Withdrawal sending a pending prepared stop down the legacy path; a lookup kept after the drain |
| A14 | SDK `409` mapping | Prepared `409 run_canceled` gives the permanent error that says the call did not run, counted as `may_have_billed` false. Prepared `409 cancelled` raises `ExecutionError` with `code="cancelled"` and `permanent=True` even when the problem omits `permanent` or sets it to false. It says the call may have run and been billed, keeps `may_have_billed` true and opens no recovery WebSocket. Inline `run_canceled` after publish and other `409` responses, including a code-less duplicate, keep it true. Each case sends exactly one execution GET | A no-call claim after admission; a billing claim on a confirmed no-call refusal; any resend or recovery WebSocket on a confirmed stop |

Mutants: a `204` before the commit fails A7; dropping `start_unconfirmed` fails A2 while A3 stays
green; restoring the base WebSocket exception path fails A9; mapping every `run_canceled` to no
call fails A14; returning `run_canceled` or `start_unconfirmed` for a confirmed post-admission
stop fails A6 or A11. Returning `200` on a success frame before the stop commits fails the
paused-writer case. Recording only success independently and leaving failure to the HTTP
handler fails the first `failed` read after each exit. Replacing a committed failure on stop
fails the second read.

These local rows are not broker qualification. Generalized X4 covers the generalized key for both
admission kinds, durable transaction visibility, worker authorization and cleanup on the exact
schema candidate; generalized X5 exercises actual delivery, restart and recovery beyond the broker
deduplication window. Both pass before the product migration (C14, "Migration timing"). The C14
qualification gates need the real deployment path; under ground rule 5 no local row proves them.

### C15 stored-result falsifiers

Each stored-result leaf passes the rows marked for it. The pre-reader SDK is the SDK at the reader
leaf's base. A row marked activation is repeated in reader qualification before `router-v1` is
advertised (C12).

| ID | Leaf | Falsifier |
|---|---|---|
| F1 | Reader | Old-SDK poisoning handover: the pre-reader SDK reads a v2 `result.json` with a nested repeated member name, fails with its unsupported-schema error and leaves an index with a version 1 receipt. The new SDK, on the same directory, ignores that receipt, re-reads the raw body and refuses the repeated name |
| F2 | Reader, writer | Downgrade: a valid v2 body with only an operation `router`, only `router_definitions`, or both, relabelled `screamingface.candidate-result.v1`, is refused by the SDK on the inline and disk lanes and by the Engine `CandidateResult`; a v1 body with `"router": {...}, "router": null` on one operation is refused by the SDK on both lanes |
| F3 | Reader | Sorted keys and repeated `schema`: a v2 body serialized with sorted keys (`cases` before `schema`) holding, inside `cases[0]`, a nested repeated name, `1e500`, `NaN` or a lone surrogate, and a Router-bearing body that repeats `schema` as v2 and v1 in either order, are refused identically on the inline and disk lanes |
| F4 | Reader | Carrier preservation: a v2 saved run copied by `ResultStore.copy_run` into a fresh store, and a cross-machine read with only a reconstructed manifest (no index, no receipt), still read strictly: a nested repeated key in the body is refused by the v2 rules, for a ticketed run with a ticket that matches the altered bytes |
| F5 | Reader | Mixed Candidates: one Evaluation in one store with a Router-free v1 Candidate, its bytes as in the base fixtures, and a Router-bearing v2 Candidate decodes both; the v1 body, index and receipt keep their base bytes, and the pre-reader SDK still lists and reads the v1 Candidate (`saved-run.v1` unchanged) |
| F6 | Reader | Read-only archives: a base v1 saved run with an index, with and without a receipt and with an index that predates `case_stats`, reads as at the base from a `0o555` directory; an unindexed directory of either contract keeps the base storage failure; an indexed v2 directory follows F12 and never builds a second index |
| F7 | Writer | Parked and held parity: `CandidateResultBuilder` held (`finish_result`) and parked (`finish_body`), for (a) Router-free, (b) an inline Router with an operation `router` only, (c) a prepared Router with `router_definitions`, (d) a record revision that differs from its row and (e) `NaN` in a Router-bearing Case, gives v1 for (a) and v2 for (b) and (c) with identical bytes in both modes, refuses (d) at finish and never emits (e) |
| F8 | Reader, writer, activation | External readers and rollback: Router-free v1 and Router-bearing v2 bodies go to the pre-reader SDK, Studio's `checkCandidateResult` and the new SDK after an Engine rollback (retained v2 results beside new v1 results). V1 passes the old SDK and Studio unchanged; v2 fails closed on both without poisoning a later new-SDK read; retained v2 results stay readable after the rollback |
| F9 | Reader | Receipt binding: a v2 body with a version 1 receipt rebuilds to version 2; a v1 body with a version 2 receipt rebuilds to version 1; a wrong contract string or an altered index byte rebuilds; an altered result byte is an integrity error for a ticketed result and a rebuild otherwise |
| F10 | Reader | Validate once: a warm v2 read through an exact version 2 receipt makes no raw-rule pass |
| F11 | Reader | Repair after an old read: after the pre-reader SDK rewrites a valid v2 body's receipt to version 1, the next new read rebuilds exactly once and restores version 2, and the read after it is warm |
| F12 | Reader | Read-only v2: in a read-only directory a v2 result reads through an exact version 2 receipt; with none, with a version 1 receipt or with a mismatch it gives the storage failure, writes nothing and builds no temporary index |
| F13 | Reader | Bounded cost, measured by the [F13 cost protocol](#f13-cost-protocol): in every cell, on Python 3.12 and 3.13, the median raw-rule pass costs at most 0.25 × the median cold index build of the base, and its peak allocation does not grow with body size |
| F14 | Writer | Non-finite refusal: a Router-bearing result with a non-finite value fails to store with a named error in both builder modes, and no stored v2 body contains a `NaN`, `Infinity` or `-Infinity` token |
| F15 | Reader, writer | Shared corpus: the Engine `CandidateResult` and the SDK reader give the same accept or refuse verdict for every row of one shared v1/v2 corpus |
| F16 | Writer | v1 identity: for every Router-free result, held and parked, the body equals the base `compact_json` bytes, `NaN` included, and every pinned Benchmark revision and imported fingerprint is unchanged |
| F17 | Reader | No v2 index mutation: reading a v2 index never changes its bytes, and a v2 index with `case_stats` or `case_failures` removed is rebuilt, never upgraded in place |
| F18 | Reader | Full-order strict parsing: `schema` placed first, last, or between `cases` and `router_definitions`, and a v1 body whose Router key precedes `schema`, give the same verdict on both lanes and, when accepted, values equal to the key-ordered body; nothing is published before the whole body is read |

#### F13 cost protocol

F13 is measured only by this protocol. Its bounds are the reader leaf's acceptance gate once the
protocol has produced them on the leaf; until then they are candidates, set from the baseline
below. A run that the host rules refuse gives no verdict, never a pass.

- Corpus. Each body is generated at `27b8d9b42` with the lock-exact environment of
  `packages/screamingface`, from `large_report` in
  `packages/screamingface/tests/recovery_fixtures.py` (blob
  `672d203451a7a6972a51926b18ce0f553798d995`). It is `json.dumps(body).encode()` with default
  arguments, where `body` has the members `schema`, `"benchmark_id": "b"`,
  `"benchmark_revision": "r"`, `"case_count": N`, `"score": 1.0`, `"coverage": 1.0`,
  `"metrics": {}`, `"failures": []` and `cases`, in that order.
  - Wide shape: `cases` is `[c.to_dict() for c in large_report(N).candidates[0].cases]`.
  - Dense shape: the template `large_report(1).candidates[0].cases[0].to_dict()`, with `output`
    set to `"short answer"` and `metadata` set to `{f"k{i}": {"n": i, "x": i / 7, "s": "v" * 8,
    "l": [1, 2, 3]} for i in range(30)}`, repeated N times as `dict(template, case_id=i)` for i
    from 0 to N-1.
  - B1 is the Router-free v1 body. B2 is the same body with `schema` set to
    `screamingface.candidate-result.v2` and a last member `router_definitions` holding one row,
    `{"binding": "router_7", "revision", "definition"}` from `definitions.v1` of
    `apps/screamingface-engine/tests/unit/data/combine_contract/router_record_cases.json` (blob
    `c21127437f8cd50194790e53f897ef64ad772e0c`).
  - The generator must reproduce these sizes and SHA-256 digests; the digests are the same on
    Python 3.12 and 3.13.

| Shape | N | B1 bytes | B1 SHA-256 | B2 bytes | B2 SHA-256 |
|---|---|---|---|---|---|
| Wide | 4,182 | 48,303,230 | `7fe7773ab705bb5e36710abbe4abfb02fed1ab3196a0e3f9ef6b2980151e30fd` | 48,304,008 | `968bfefe04aa9a4bf6ac75dfd8ecf36918794db62bdc3445ad9a8536f899568f` |
| Wide | 20,000 | 231,033,089 | `ab752000d0c2ba5eb0a10d34376636861a7296127943efeef063eaa40e3c7a07` | 231,033,867 | `2d0c37d930e47ab001f114b964fa79a427ef86b51d098ce33b2729551b3484f2` |
| Dense | 20,000 | 274,189,079 | `3969e2ea54f5b6163ea6a51298e03b36fe2848fd81944a25f2c6b55f34114dc4` | 274,189,857 | `77c1b58ddf2a98982973cc8b58735e3000dc78884af38b8827e5d25335eeeb4c` |
| Dense | 60,000 | 822,589,079 | `93ef38b589136d3fe4cd34bd7fbbdf5c4dc284109e93aed1495d378b329519b2` | 822,589,857 | `897b190cd010f602de05a4953c1fc4719856e8f323a02892ffef6fa0e3a3ac15` |

- Commands. Each sample is one fresh `python -I` process that times one call with
  `time.perf_counter()`, after its imports.
  - Base: in the lock-exact environment at the leaf's base,
    `screamingface._results.cases.index_result(path)` on B1. This is the whole cold index build,
    `validate_unicode` and publication included.
  - Candidate: in the lock-exact environment at the leaf's head, the leaf's raw-rule entry point,
    named by its F13 test, over B2 opened for binary reading: the work a v2 cold read adds before
    S1-S4.
- Cache and process. A cell is one shape, size and Python version. Before a cell the driver reads
  B1 and B2 once in full, so both are in the page cache. Each sample gets a fresh, empty
  directory into which the driver copies the body as `result.json` outside the timed process,
  and the directory is deleted after the sample. One warm-up sample per command is discarded,
  then 7 samples per command are taken, base and candidate interleaved.
- Statistic and variance. A cell's ratio is the median candidate time over the median base time,
  and must be at most 0.25. Each command's spread, (maximum - minimum) / median over its 7
  samples, must be at most 0.20; a larger spread refuses the run as host noise. A refused run
  is repeated in full, and samples from different runs are never combined.
- Memory. The candidate call also runs under `tracemalloc`, started just before the call, in its
  own fresh process: one discarded warm-up and 3 samples per cell, keeping the largest peak. For
  each shape and Python version the larger size's peak is at most 1.25 × the smaller size's, and
  every peak is at most 4 MiB. The timed candidate processes also record the growth of
  `ru_maxrss` across the call (bytes on macOS, KiB on Linux; recorded in bytes), and the larger
  size's growth is at most the smaller size's plus 4 MiB. These bounds hold because each shape
  fixes the member count of its largest object: P3 keeps the member names of every object still
  open, so one object with very many members is outside F13.
- Python and host. CPython 3.12 and 3.13 each give their own verdict, and both must pass. Hosts:
  a dedicated physical or virtual machine, macOS arm64 or Linux x86-64 or arm64, with the corpus
  and the sample directories on a local disk, at least 8 GiB of available memory and no other
  benchmark or build load during the run. The run is refused on a shared CI runner, on a
  free-threaded, debug or non-CPython interpreter, under an emulated architecture, with an `ijson`
  backend other than `yajl2_c`, or when the variance rule fails.
- Record. The leaf records the host, both Python versions, the base and head commits, the B1 and
  B2 digests, every sample, and each cell's medians, spreads, ratio, peaks and `ru_maxrss` growth.
- Baseline. Measured at `27b8d9b42` on macOS arm64 (Apple M1 Pro, 10 cores, 32 GiB) with CPython
  3.12.9 and 3.13.11, following this protocol, with a streaming prototype of the raw-rule pass
  (P1-P3 and P5 over `ijson`; P4 is the existing `validate_unicode`, already inside the base
  build) as the candidate. Every cell passes. The tightest is the dense shape on Python 3.13, at
  0.22, so the leaf's pass must stay close to the prototype's cost.

| Shape | N | Python | Base median | Candidate median | Ratio | Largest spread | Peak | `ru_maxrss` growth |
|---|---|---|---|---|---|---|---|---|
| Wide | 4,182 | 3.12.9 | 0.60 s | 0.056 s | 0.09 | 0.06 | 159 KiB | 128 KiB |
| Wide | 20,000 | 3.12.9 | 2.71 s | 0.266 s | 0.10 | 0.05 | 159 KiB | 192 KiB |
| Dense | 20,000 | 3.12.9 | 9.03 s | 1.708 s | 0.19 | 0.05 | 314 KiB | 272 KiB |
| Dense | 60,000 | 3.12.9 | 27.06 s | 5.142 s | 0.19 | 0.05 | 314 KiB | 368 KiB |
| Wide | 4,182 | 3.13.11 | 0.58 s | 0.055 s | 0.10 | 0.05 | 160 KiB | 352 KiB |
| Wide | 20,000 | 3.13.11 | 2.66 s | 0.262 s | 0.10 | 0.13 | 160 KiB | 416 KiB |
| Dense | 20,000 | 3.13.11 | 8.10 s | 1.768 s | 0.22 | 0.03 | 317 KiB | 720 KiB |
| Dense | 60,000 | 3.13.11 | 24.22 s | 5.320 s | 0.22 | 0.02 | 317 KiB | 736 KiB |

## 6. Acceptance per Unit

| Unit | Must prove | Design acceptance (`engine/router-execution.md`) |
|---|---|---|
| 5.2 | Dynamic choices run through the generalized named-profile path with one selected generation; legacy profile bytes and errors unchanged; C8 matrix through the direct entry | 4, 8, 10 |
| 6 | C1-C6, C9-C13, C15, C17: standalone evaluation, inline answers, subset with quorum and synthesis, `no_selection`, capability refusal before `POST /runs`, raw malformed IR refused at ADMIT, a completed record for every standalone/root terminal path in stored results, capture and replay of every complete terminal path, partial classification capture on lost-reply ambiguity, binding/attempt-aware classify keys, report read-back; the exact built base wheel repeats Router/decode/report smoke in an exact-lock clean environment where Pydantic/Tortoise are absent before any Client writer release | 1, 5, 6, 7, 10, 11, 13 |
| 6, inputs | C2, C14, C15 and C16: the closed `router-spec-ref.v1` form, its two digests and the exact rebuilt-envelope bound, carrier parity, missing/denied/expired/mismatched/partial sources including queued worker reads, size extremes, unknown outcomes with no rerun, prepared drift refused at the replay boundary, read-back after input expiry or removal from `router_definitions` through C15 rules 4 and 6 with zero source reads, a bare `url4` refused; qualify each supported Uvicorn parser/protocol with one-write and fragmented delivery using the largest real Authorization/identity/trace header set, choose the Engine limit below the smallest whole-request envelope, assert in-envelope over-limit gives post-auth 414 and outer parser refusal may give pre-App 400 | 12 |
| 6, result reader | The C15 stored-result contract in the SDK, before any writer: v2 on both lanes, the v1 Router-key refusal, P1-P5 and S1-S4, the version 2 receipt and the old-SDK repair, and read-only, copy, download and mixed behavior; falsifiers F1-F6, F8-F13, F15, F17 and F18 | None; the stored-result contract version is a wire decision, not a design rule |
| 6, result writer | After the exact SDK reader candidate is approved, the dormant Engine writer: a separate v2 constant with the v1 constant, Benchmark revisions and v1 bytes unchanged, held and parked parity, strict v2 encoding and no capability advertised; falsifiers F2, F7, F8, F14, F15 and F16. Activation is not part of this leaf: the legacy audit and reader qualification come first (C15 rollout, C12) | None; the stored-result contract version is a wire decision, not a design rule |
| url4 leaf | C19 in both panels and the code binding; the refusals (no `;expand`, no name, the mark before every source-level key on an expression-valued source); the cross-version run on the `455166b0d` reader; parse, render and builder round trip; clean base-wheel execution with Pydantic absent; prior url4 suites unchanged | None; C19 is a url4 form, not a design rule |
| 7 | C18: one-Router and three-Router Fusion; every C18 row in §5 (Gate branch, Cascade tier and last tier, Pipeline stage, Fusion member under each quorum, synthesizer, budget); three-Router capture/replay preserves sibling identities and costs; a failed Router member keeps its C5 record; recursive candidates are refused; the `router-placement-v1` check (C12) | 2, 3, 9, 13, 14 |
| 8A | Model-free [fixed-label reference](contracts-replay.md#fixed-label-reference-unit-8a) matrix below, including actual Client → Engine → Gateway → loopback fixture through existing scalar classify; isolated build, lock and artifact verification | Scalar portion of 4 |
| 8B | After 6 and 8A, standalone fixed-label Router in the V4 form; complete label coverage, tie and unknown-winner handling, and over-bound native refusal reaching the Router as a classifier failure with no generation or default call | Router portion of 4 |
| 9 | The rebuilt SDK wheel repeats the Unit 6 clean-base proof; an exact exported `[runtime]` lock environment installs it with `--no-deps`, asserts material versions, boots its vendored Gateway and separate Engine environment and passes strict records, attempt headers and fake capture/replay; live BERT, Laya and Jev use separate approved endpoints; hosted Linux/NATS/JetStream run covers intermediary URL limits; a new App with an old eligible worker refuses standalone and composed Router plans, a C19-marked Fusion included, before any source, classifier, model, sibling or synthesizer I/O, with zero paid calls; withdrawing `router-placement-v1` stops new marked submissions while accepted ones drain (C12) | 8, 12, 13 |

Across Units, every Router test also checks: unselected candidates make zero calls, every Engine
attempt and every Gateway upstream attempt of every Router call is recorded or explicitly unknown,
unknown cost stays unknown, and no failure triggers an implicit fallback, a lowered quorum or a
claimed free retry. Every strict numeric boundary rejects `NaN`, positive/negative infinity,
`1e999`/`-1e999` after parsing and a boolean used as a number; every closed union rejects missing/extra keys and any input matching zero or
multiple variants. Run the same vectors through Gateway/Engine Pydantic models, raw JSON/stored-result
readers, the C13 envelope and the dependency-free SDK decoder.

### Unit 8A model-free first RED

Start with the real reference HTTP boundary and fake tokenizer/head ports with call counters.
Give the fixture synthetic token IDs and two logits, with output labels from the approved contract.
First pin exact text delivery and the token cliff: 511 and 512 IDs including special tokens are
accepted and passed unchanged to the head once; 513 returns the exact native 422 body and runs
the head zero times. Include a case where special tokens alone push it over and a fixture that
would pass if the server truncated at 512. This proves the adapter's control flow, not real counts
for any text under the selected checkpoint.

| Boundary | Required deterministic witness |
|---|---|
| Request codec | A text with leading/trailing whitespace, mixed case and Unicode reaches the tokenizer unchanged. Duplicate, missing and unknown keys, a batch, null or numeric input, and invalid UTF-8 or a lone surrogate refuse before tokenization. At the inclusive wire bound a valid body reaches JSON validation; one byte more, including fragmented delivery, refuses with zero tokenizer/head calls. |
| Media and precedence | Use the header/combined-failure vectors below. Check status, exact closed error body, uncompressed `application/json`, and body-reader/tokenizer/head counts at each rejected boundary. |
| Output codec | Equal logits give ordered `NEGATIVE`, `POSITIVE` at 0.5 each; another pair proves full-vector softmax rather than sorting, thresholding or taking a maximum. Test large finite logits and refuse wrong arity, NaN, infinities and booleans without emitting scores. |
| Offline provisioning | Use the exact fixture manifest below; verify when each malformed input fails before loader entry and while external networking is denied. |
| Scalar composition and readiness | Use separate pinned Gateway and Engine processes and the SDK over loopback. Gateway uses multi-account auth with synthetic identities and grants/Connections, not the single anonymous principal of disabled auth. Test one granted caller plus denied and missing-Connection callers (zero upstream calls). Verify the original text and ordered normalized scores, and readiness `ping` through the same codec. A native over-token 422 makes one upstream send with no overload resend and maps to sanitized 502 `provider_error` at Gateway. A C7 character limit refuses before any send; keep existing scalar top-k coverage unchanged. |
| Isolation | From the isolated project, use `uv lock --check --offline`, `uv run --frozen --offline pytest -q` and its pinned lint, type and build checks. Inspect the Linux x86_64 CPU / Python 3.12 wheel resolution and built reference artifact; exclude weights, fetched tokenizer/config files and caches. Check the product manifests, locks and SDK base/runtime inclusion paths did not acquire any serving dependency. |

**Native header and precedence vectors.** Unless noted, use body `{"inputs":"ping"}` and a
valid fake encoding and head. Treat each listed disallowed form as a separate case.

| Headers or body | Response and boundary |
|---|---|
| `application/json` with no `Content-Encoding`; `application/json; charset=utf-8` with `identity`; `Application/JSON ; CHARSET="UTF-8"` with `Identity` and surrounding spaces/tabs | Each returns 200 and one head call. |
| Missing or duplicate `Content-Type` (even identical), comma list, `application/problem+json`, wrong charset, extra or repeated charset parameter, whitespace around `=` | 415 `unsupported_media_type`; no body read. |
| Valid `Content-Type`, but empty, duplicate or comma-list `Content-Encoding`, or `gzip` | 415 `unsupported_media_type`; no body read. |
| Refused header and a body of 65,537 bytes that is also invalid JSON | 415 wins; no body read. |
| Valid headers and 65,537 bytes of invalid JSON in two chunks | 413 `request_too_large` wins; never call tokenizer/head. |
| Valid headers, at most 65,536 bytes, but `{"inputs":"ping","extra":0}` with a tokenizer double that would emit 513 IDs | 400 `invalid_request` wins; no tokenizer or head call. |
| Valid request, 513 IDs including specials, and a head double that would raise | 422 `input_token_limit_exceeded` wins; exactly one tokenizer call and no head call. At 512 IDs with the same failing head, return 500 `classifier_failed`. |

**Offline fixture.** Put only the manifest below and these four fake regular files at the test
artifact root: `config.json` and `tokenizer_config.json` contain the two bytes `{}`;
`model.safetensors` contains the four bytes `head`; `vocab.txt` contains the three bytes `abc`.
None has a newline. These bytes are for fake loaders only, not a model checkpoint. For the
manifest use the exact UTF-8 bytes of the fenced JSON below, with LF line endings and one final LF.
Set `SF_BERT_REFERENCE_MANIFEST_SHA256` outside that root to
`9f94a3b04de4138225dc013b8cb2d858f99279ea87eb658b184d127e64b699a7`.

```json
{
  "schema": "screamingface.bert-reference-artifacts.v1",
  "model": "distilbert/distilbert-base-uncased-finetuned-sst-2-english",
  "revision": "714eb0fa89d2f80546fda750413ed43d93601a13",
  "license": "Apache-2.0",
  "files": [
    {
      "path": "config.json",
      "size_bytes": 2,
      "sha256": "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"
    },
    {
      "path": "model.safetensors",
      "size_bytes": 4,
      "sha256": "9f2e6d33a3717ee826353a404ba4618d1aeeb6879ad7936bce8ed5f46814924d"
    },
    {
      "path": "tokenizer_config.json",
      "size_bytes": 2,
      "sha256": "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"
    },
    {
      "path": "vocab.txt",
      "size_bytes": 3,
      "sha256": "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    }
  ]
}
```

The valid snapshot reaches the fake loaders. Each invalid variant fails startup with zero loads:

- Keep the expected digest fixed and remove only the final LF; also test missing, malformed or
  mismatched external digest and an in-tree digest file in place of the external setting.
- Separately supply the matching digest of each malformed manifest from the test harness, so schema
  checks cannot pass merely by failing the digest check. Try wrong version/identity, missing,
  extra and duplicate keys at both record levels, empty files, repeated or reversed paths, `true`
  or `2e0` as a size, and uppercase hex. Try `/vocab.txt`, `../vocab.txt`, `./vocab.txt`, a nested or
  backslash path, a non-ASCII or uppercase alias, and the reserved `manifest.json` as file paths.
- Keep the manifest fixed and change one file's length, or change one byte without changing its length.
  Remove a listed file, add a hidden file or nested directory, or replace a listed file with a
  directory or FIFO. Reject a symlink replacing the root, manifest or a listed file, even if it points
  to the exact bytes inside or outside the root. Assert refusal without opening a non-regular
  payload for hashing, following a symlink, or making a fallback download.

Record exact base, interpreter, platform, lock/fixture digests, commands, outcomes, counters and
any skips. Keep the harness and fixtures in the isolated project so the product test suites do not
read them. A skipped or stubbed public path does not establish scalar composition. Preserve existing
product tests. Unit 8B tests the V4 fixed-score form with the qualified labels, exact matching and
no dynamic instructions/descriptions (reject even null or empty fields). Keep the existing C3 V4
hash vector unchanged. Neither the fixture result nor a sentiment score establishes real inference,
hosted readiness or Router quality; Unit 9 requires a separately approved window.

## 7. Not proven before Unit 9

| Item | Why | Detection |
|---|---|---|
| Live classifier behavior (BERT, Laya, Jev) | Needs approved endpoints, keys and a window | Unit 9 qualification |
| Hosted transport and auth | Local substitutes are not the hosted path | Unit 9 hosted run |
| Proxy and ingress URL limits | Not measurable locally | Unit 9, before enabling the hosted path |
| Mixed App/worker and App/Gateway rollout | Requires characterization of the actual old eligible worker, which may lack the C18 member endpoint even when its parser has C19 | First reproduce `endpoint_not_found` under required after ready-sibling/Router effects, and silent answered-member loss under optional (including possible Cascade escalation). Before hosted activation, prove new App, raw or stale-positive submission and C19-marked Fusion are refused by the C12 admission/fleet fence before any source, classifier, Model, sibling or synthesizer I/O, with zero paid calls. Withdraw, fence and drain before an older worker takes work again. |
| Classifier token budgets and truncation reporting | Provider-specific | Unit 5.1 fixtures, Unit 8 reference server, then Unit 9 live check |
| v1 results carrying a Router key in retained environments | Needs read access to the retained stores; local fixtures are not evidence | The C15 audit, with an explicit disposition for any cohort found, before `router-v1` is advertised |
