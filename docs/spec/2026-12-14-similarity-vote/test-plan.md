# Test plan: similarity vote and the embeddings component

This document gives the test strategy for the full feature. The test cases are in the TDD tables of the
PRDs; this document does not repeat them.

## 1. Strategy

- **Risk first.** In each PRD the tests are in risk order (impact × likelihood). The build of a unit starts
  with its first rows. `[proposed]`
- **The pyramid.** Most tests are unit tests of pure code: the group rule, the cosine arithmetic, the caps,
  the price arithmetic, the compiler bytes. An integration test covers each contract of `contracts.md` at
  least one time. There are two end-to-end tests, on the kind cluster. `[proposed]`
- **No paid call in a test.** Each automatic test uses the `fake` backend or a mock transport. A test never
  uses a platform key. `[existing apps/analytics/CLAUDE.md:5]`
- **No full evaluation.** The end-to-end tests run a few Cases with the `fake` backend and cached or stub
  model answers. A calibration run on real benchmarks is the owner's decision and is not a part of this
  plan. `[stated ans:Q5]`

| PRD | Kind | Scenarios | TDD cases | High-impact cases | Levels |
|---|---|---|---|---|---|
| `prd/embeddings-service.md` | component | 24 | 27 | 9 | unit 20, integration 6, image job 1, chart script 1 |
| `prd/strict-group-operator.md` | component | 19 | 21 | 5 | unit 19, integration 1, repo check 1 |
| `prd/similarity-call.md` | flow | 21 | 27 | 10 | unit 24, integration 2, chart test 1, E2E 1 |
| `prd/similarity-vote-step.md` | flow | 17 | 20 | 9 | unit 19, E2E 1 |
| `prd/report-display.md` | flow | 10 | 10 | 0 | unit 10 |
| **Total** | | **91** | **105** | | |

## 2. Risk register

| # | Risk | Impact × likelihood | Control | Tests |
|---|---|---|---|---|
| R1 | The group rule puts answers with different meanings in one group, and the cascade keeps a wrong answer. | H×M | The strict rule (`[stated ans:Q9]`); a threshold with no default (`[stated ans:Q12]`); the numbers in the Case view. | OP-1, OP-2, OP-6, OP-7; RD-5, RD-6 |
| R2 | The route and the combine step compute different voters or different texts, so the vote uses a matrix for other texts. | H×M | The route uses the combine core's own parser and steps; the digests are checked. | SC-9, OP-4 |
| R3 | The platform key leaks, or a peer that is not the Engine uses the component as a free embedding service. | H×M | Peer network check, key as a secret value, input caps. There is no rate limit (`[stated ans:Q16]`): the remaining risk is a permitted peer that sends many requests. | ES-1, ES-2, ES-3, ES-4, ES-5 |
| R4 | A failure is hidden by a fallback, and a report shows agreement numbers that have a different meaning. | H×L | No fallback (`[stated ans:Q10]`); declared failure codes. | SC-1, SC-2, SC-7, SC-23 |
| R5 | A replay is not exact: it makes a live call, or it reads the entry of a different call. | H×M | The tool lane with the capture tally; a miss is a failure. | SC-3, SC-4, SC-5, SC-17, SC-25 |
| R6 | The cost of the embedding call is absent or wrong in the report. | M×M | The cost comes from the component as a fixed-point text; null is "not priced". | ES-7, SC-13, SC-14, SC-18, RD-10 |
| R7 | An operator changes the weights behind a model id, and old and new similarity numbers are compared. | H×L | `revision` and `dimensions` in each result and in the evidence; the rule INV-M2. The component cannot find a silent change at a hosted platform; this risk stays. | ES-8, SC-7, OP-17 |
| R8 | Two backends or two machines give numbers that differ in the last digits, and a pair at the threshold changes its group. | M×M | The matrix is stored in the evidence and in the frozen copy; a replay reads it and does not compute it again. A live run on a different backend can give a different group; the documentation says so. | SC-19, SC-3, OP-6 |
| R9 | An Engine or an SDK of an older release gets the new values of the closed sets. | M×M | The capability id, the operator catalogue pin, strict decoders. | ST-1, ST-10, OP-14, OP-18, RD-2 |
| R10 | An author chooses a bad threshold. | M×H | No default; the similarity table in the Case view; the README section. | ST-4, RD-6, ST-18 |
| R11 | With the whole reply as the embedded text (`[stated ans:Q14]`), a long answer is longer than the model cap and the step fails. | M×H | A clear permanent code; no cut; `over=` lets the author select a shorter text. | SC-2, ES-3, ST-6 |
| R12 | The runner cannot reach the component on a cluster (network policy, wrong URL). | M×M | The code `embedding_unavailable`; the kind walkthrough before the first dev run. | SC-1, SC-22, ST-19 |
| R13 | A change of a pinned test file is pushed with no owner approval. | M×M | §5 of this plan. | — |

## 3. TDD rules for each unit

- RED first: write the test, run it, and see it fail on the assertion of the behavior that is not there. A
  test that passes immediately is not a RED test; correct the test.
- GREEN with the smallest change. Refactor only when the tests are green.
- One behavior for each test. The test name says the behavior.
- A characterization test (marked CHAR) passes on the current code. There are two: ST-16 and RD-1.
- Each constraint that the owner stated has its own test: no cache (ES-22), input caps (ES-3, ES-4, ES-5),
  strict groups (OP-1), no fallback (SC-1), no default threshold (ST-4), unweighted (ST-5, OP-12), the whole
  reply (ST-6), capture and replay (SC-3, SC-5), a backend that can be replaced (ES-20, ES-14), no aigateway
  change (C10 of `contracts.md`).

## 4. Test data and test doubles

- **`fake` backend** (`apps/embeddings`): a deterministic function from a text to a vector. The same text
  always gives the same vector. It is a registered backend, so the component tests and the kind walkthrough
  use the real registry path. `[proposed]`
- **Scripted vectors** (Engine unit tests): the test gives the vectors directly to a stub of the port
  `EmbeddingClient`, so that each similarity number of a scenario is exact (for example 0.93, 0.41, 0.38).
  `[proposed]`
- **Mock transport** for the adapter `openai_compatible` and for the Engine HTTP client. No test opens a
  network connection to a platform. `[proposed]`
- **Boundary values:** threshold 0, the smallest positive float, 0.85, 1, 1.0000001, NaN; similarity equal to
  the threshold; 0, 1, 2, 16 and 17 voters; an empty text; a text of exactly the cap and the cap plus 1;
  a vector of zeros. `[proposed]`
- **Decision table** for the component error map (C2 and C3 of `contracts.md`): one test row for each row of
  the two tables. `[proposed]`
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
| Runner environment names and the chart test | `EMBEDDINGS_BASE_URL` is added. `[existing apps/screamingface-engine/src/screamingface_engine/job_env.py:861]` |
| SDK topology and operation kinds | the kind `similarity` is added. `[existing packages/screamingface/src/screamingface/_evaluation/topology.py:169]` |

New test files are not in the scope of the check.

## 6. Environments and gates

- **Local gates:** `uv run .claude/scripts/run_gates.py <stack>` for the stacks `embeddings` (new), the Engine
  and the SDK, one stack at a time. `[existing .claude/sdlc.local.md:26]`
- **CI:** `embeddings-tests.yml` (new), `screamingface-engine-tests.yml`, `screamingface-tests.yml`,
  `charts.yml`. `[existing .claude/skills/working-in-this-repo/SKILL.md:56]`
- **Kind cluster:** the Engine, aigateway and `apps/embeddings` with the `fake` backend. Two walkthroughs:
  ST-19 (a cascade keeps and escalates) and SC-25 (capture, then replay with no call). `[proposed]`
- **Dev:** one small live call with the hosted backend confirms the token count and the cost before the
  first run with a price (`prd/similarity-call.md` §6). The owner starts it. `[proposed]`

## 7. Exit criteria

1. Each TDD case of the five PRDs is green, and each was seen RED first (CHAR cases excepted).
2. The gates of the three stacks are green, with the coverage floor of each stack.
3. The two kind walkthroughs pass.
4. The owner approved the list of §5.
5. No file under `apps/aigateway` changed.

## 8. Not tested in this plan

- The quality of an embedding model, and the correct threshold for a benchmark. That is the calibration work
  of the researcher. `[stated ans:Q5]`
- Load on the component above the caps of `prd/embeddings-service.md` §4. `[stated ans:Q16]`
- A prod deployment. `[stated ans:Q17]`
