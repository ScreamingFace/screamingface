# Test plan: similarity vote

This document gives the test strategy for the full feature. The test cases are in the TDD tables of the
PRDs; this document does not repeat them.

## 1. Strategy

- **Risk first.** In each PRD the tests are in risk order (impact × likelihood). The build of a unit starts
  with its first rows. `[proposed]`
- **The pyramid.** Most tests are unit tests of pure code: the group rule, the cosine arithmetic, the error
  map, the compiler bytes. An integration test covers each contract of `contracts.md` at least one time.
  There are two end-to-end tests, on the kind cluster. `[proposed]`
- **No paid call in a test.** Each automatic test uses a stub server or a mock transport. A test never uses a
  platform key. `[existing apps/analytics/CLAUDE.md:5]`
- **No full evaluation.** The end-to-end tests run a few Cases with a stub embedding server and cached or
  stub model answers. A calibration run on real benchmarks is the owner's decision and is not a part of this
  plan. `[stated ans:Q5]`

| PRD | Kind | Scenarios | TDD cases | High-impact cases | Levels |
|---|---|---|---|---|---|
| `prd/strict-group-operator.md` | component | 23 | 25 | 7 | unit 23, integration 1, repo check 1 |
| `prd/similarity-call.md` | flow | 29 | 35 | 14 | unit 31, integration 2, unit + chart test 1, E2E 1 |
| `prd/similarity-vote-step.md` | flow | 16 | 19 | 8 | unit 18, E2E 1 |
| `prd/report-display.md` | flow | 11 | 11 | 0 | unit 11 |
| **Total** | | **79** | **90** | | |

## 2. Risk register

| # | Risk | Impact × likelihood | Control | Tests |
|---|---|---|---|---|
| R1 | The group rule puts answers with different meanings in one group, and the cascade keeps a wrong answer. | H×M | The strict rule (`[stated ans:Q9]`); a threshold with no default (`[stated ans:Q12]`); the numbers in the Case view. | OP-1, OP-2, OP-6, OP-7; RD-5, RD-6 |
| R2 | The route and the combine step compute different voters or different texts, so the vote uses a matrix for other texts. | H×M | The route uses the combine core's own parser and steps; the digests are checked. | SC-9, OP-4 |
| R3 | The key of the embedding server leaks through a log, a result, an error text or a stored entry. | H×L | The key is a secret value in the client; the log builder has an allow-list; a key needs HTTPS or loopback HTTP. | SC-29, SC-30 |
| R4 | A failure is hidden by a fallback, and a report shows agreement numbers that have a different meaning. | H×L | No fallback (`[stated ans:Q10]`, confirmed by `[stated ans:Q28]`); declared failure codes. | SC-1, SC-2, SC-7, SC-23 |
| R5 | A replay is not exact: it makes a live call, or it reads the entry of a different call. | H×M | The tool lane with the capture tally; a miss is a failure. | SC-3, SC-4, SC-5, SC-17, SC-25 |
| R6 | The cost of a Candidate is lower than the real cost: the server gives no cost in the reply and the operator set no price for a server that has one, so each embedding call shows a cost of zero. | M×M | The cost of the reply is used first (`[stated ans:Q25]`), and the hosted server gives it; the price is one deploy-time value for a server that gives none (`[stated ans:Q24]`); the chart README says to set it for a paid server. A price with no reply cost and no token count fails the call. | SC-13, SC-31, SC-32, SC-33, SC-34, SC-35, RD-10 |
| R7 | The operator points the URL at other weights with the same model name, and old and new similarity numbers are compared. | H×L | The model name and the dimensions are in each result and in the evidence. There is no revision of the weights in version 1; this risk stays. | SC-8, OP-17 |
| R8 | Two servers or two machines give numbers that differ in the last digits, and a pair at the threshold changes its group. | M×M | The matrix is stored in the evidence and in the frozen copy; a replay reads it and does not compute it again. A live run on a different server can give a different group; the documentation says so. | SC-19, SC-3, OP-6 |
| R9 | An Engine or an SDK of an older release gets the new values of the closed sets. | M×M | The capability id, the operator catalogue pin, strict decoders. | ST-1, ST-10, OP-14, OP-18, RD-2 |
| R10 | An author chooses a bad threshold. | M×H | No default; the similarity table in the Case view; the README section. | ST-4, RD-6, ST-18 |
| R11 | With the whole reply as the embedded text (`[stated ans:Q14]`), a long answer is longer than the limit of the server and the step fails. With most servers the code is `embedding_refused`, because the reply is 400 and not 413. | M×H | A permanent code; no cut; `over=` lets the author select a shorter text; the README names the two codes. | SC-2, SC-15, ST-6 |
| R12 | The runner cannot reach the server on a cluster (network policy, wrong URL). | M×M | The code `embedding_unavailable`; the plan checks the network policy of the runner pods; the kind walkthrough before the first dev run. | SC-1, SC-22, ST-19 |
| R13 | A change of a pinned test file is pushed with no owner approval. | M×M | §5 of this plan. | — |
| R14 | The key is in the runner environment, and benchmark plugin code in the runner child can read it. | H×L | The same exposure as `TAVILY_API_KEY` today; the owner accepts it (`[stated ans:Q21]`). The key is in no log, result or stored entry. | SC-29, SC-22 |
| R15 | The answer texts of the members go to a third party when the URL is a hosted platform. | M×M | The hosted Engine uses OpenRouter (`[stated ans:Q26]`); an operator of a different deployment selects the server. The request has no identity of the caller and no trace id. | SC-28 |
| R16 | A model id that the server does not have is found only at the first Case, after the member calls of that Case. | M×M | The permanent code `embedding_model_unknown` stops the step at the first Case; version 1 has no model list (`[stated ans:Q22]`). | SC-15 |
| R17 | The embeddings reply of OpenRouter is not as its documentation says (the `usage.cost` field, the model names). | M×L | One live call before the build of the route (`prd/similarity-call.md` §6). With no cost in the reply, the price value still gives a cost. | SC-13, SC-34 |
| R18 | A reader takes a failed Case for a Case with disagreement, or the reverse. | M×L | A failed embedding call fails the step with a declared code (`[stated ans:Q28]`); a failed member is a pair value of 0 in `min` and `mean` (`[stated ans:Q29]`). | SC-1, OP-23 |

## 3. TDD rules for each unit

- RED first: write the test, run it, and see it fail on the assertion of the behavior that is not there. A
  test that passes immediately is not a RED test; correct the test.
- GREEN with the smallest change. Refactor only when the tests are green.
- One behavior for each test. The test name says the behavior.
- A characterization test (marked CHAR) passes on the current code. There are two: ST-16 and RD-1.
- Each constraint that the owner stated has its own test: no cache (SC-27), strict groups (OP-1), no
  fallback (SC-1), no default threshold (ST-4), unweighted (ST-5, OP-12), the whole reply (ST-6), capture and
  replay (SC-3, SC-5), a direct call with no component (SC-24), a key from an environment variable (SC-28,
  SC-22), a cost for each call (SC-13, SC-31), no aigateway change (C10 of `contracts.md`).

## 4. Test data and test doubles

- **Stub embedding server** (Engine tests): a small ASGI app with the OpenAI embeddings wire and a
  deterministic function from a text to a vector. The same text always gives the same vector. The kind
  walkthrough runs the same stub as a Pod. `[proposed]`
- **Scripted vectors** (Engine unit tests): the test gives the vectors directly to a stub of the port
  `EmbeddingClient`, so that each similarity number of a scenario is exact (for example 0.93, 0.41, 0.38).
  `[proposed]`
- **Mock transport** for the Engine HTTP client. No test opens a network connection to a platform.
  `[proposed]`
- **Boundary values:** threshold 0, the smallest positive float, 0.85, 1, 1.0000001, NaN; similarity equal to
  the threshold; 0, 1, 2, 16 and 17 voters; an empty text; a vector of zeros. `[proposed]`
- **Decision table** for the error map (C2 of `contracts.md`): one test row for each row of the table.
  `[proposed]`
- **Shared contract fixture:** the Engine writes the similarity evidence cases to the combine contract
  fixture directory, and the SDK decoder test reads the same file.
  `[existing apps/screamingface-engine/tests/unit/data/combine_contract/evidence_cases.json:1]`
- **Golden fixture:** one file for `similarity_mode@1`, as for each built-in operator.
  `[existing apps/screamingface-engine/src/screamingface_engine/combine/ports.py:27]`

## 5. Changes to pinned test files (owner approval before the push)

The push hook refuses a change of an existing test without an approval record from the owner. The files
below hold closed sets or snapshots that this feature extends. The implementation plan must list the exact
tests after a dry run of the append-only check, and the owner must approve that list in plain words before
the first push. `[proposed]`

| Area | What changes |
|---|---|
| SDK public surface snapshot | `sf.SimilarityVote` is added. `[existing packages/screamingface/tests/public_surface_snapshot.json:1]` |
| Declared failure codes (Engine set and SDK copy) | eight codes are added (`contracts.md` C8). `[existing apps/screamingface-engine/src/screamingface_engine/benchmarks/contract.py:67]` |
| Combine closed sets | the reducer `similarity_vote`, the context key `similarity`, one `REDUCE_SELECT_RULES` row. `[existing apps/screamingface-engine/src/screamingface_engine/combine/spec.py:66]` |
| Operator catalogue pins and golden fixtures | `similarity_mode@1` is added. |
| Combine evidence contract fixtures | cases with the `similarity` key are added. |
| Recognized capability ids | `similarity-vote-v1` is added. `[existing apps/screamingface-engine/src/screamingface_engine/config.py:63]` |
| Runner environment names and the chart test | `EMBEDDINGS_BASE_URL`, `EMBEDDINGS_API_KEY` and `EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS` are added. `[existing apps/screamingface-engine/src/screamingface_engine/job_env.py:861]` |
| SDK topology and operation kinds | the kind `similarity` is added. `[existing packages/screamingface/src/screamingface/_evaluation/topology.py:169]` |

New test files are not in the scope of the check.

## 6. Environments and gates

- **Local gates:** `uv run .claude/scripts/run_gates.py <stack>` for the Engine and the SDK, one stack at a
  time. `[existing .claude/sdlc.local.md:26]`
- **CI:** `screamingface-engine-tests.yml`, `screamingface-tests.yml`, `charts.yml`.
  `[existing .claude/skills/working-in-this-repo/SKILL.md:56]`
- **Kind cluster:** the Engine, aigateway and the stub embedding server. Two walkthroughs: ST-19 (a cascade
  keeps and escalates) and SC-25 (capture, then replay with no call). `[proposed]`
- **Dev:** one small live call to the server confirms the reply shape (`prd/similarity-call.md` §6). The
  owner starts it. `[proposed]`

## 7. Exit criteria

1. Each TDD case of the four PRDs is green, and each was seen RED first (CHAR cases excepted).
2. The gates of the two stacks are green, with the coverage floor of each stack.
3. The two kind walkthroughs pass.
4. The owner approved the list of §5.
5. No file under `apps/aigateway` changed.

## 8. Not tested in this plan

- The quality of an embedding model, and the correct threshold for a benchmark. That is the calibration work
  of the researcher. `[stated ans:Q5]`
- The limits and the load behavior of the embedding server. `[stated ans:Q22]`
- A prod deployment. `[proposed]`
