# PRD: strict group operator (`similarity_mode@1`)

**Source:** ans:Q1, ans:Q9, ans:Q12, ans:Q13, ans:Q29 · **Priority:** P1
**Lifecycle:** planned (with additions to existing contracts) · **Owner:** the owner of OME-2183

## 1. Summary

This is a component PRD. The operator is a pure reduce operator of the Engine combine core. It serves two
flows: the similarity vote step (`prd/similarity-vote-step.md`) and the report display
(`prd/report-display.md`). It reads the voters and a similarity matrix, and it gives vote groups.

## 2. Background and constraints

- "`sf.Vote` only counts identical strings, so a three-model cascade can miss agreement when cheaper models
  express the same reasoning answer in different words." `[stated prompt]`
- "An answer joins a group only if it is similar to EVERY answer in that group." `[stated ans:Q9]`
- The threshold has no default; the author writes it. `[stated ans:Q12]`
- Version 1 is unweighted: one vote for each member. `[stated ans:Q13]`

### 2.1 Current behavior

- An operator is a pure function. It does no I/O, and it reads no clock and no environment.
  `[existing apps/screamingface-engine/src/screamingface_engine/combine/ports.py:25]`
- The combine route handler is "sync pure CPU work". A combine error is permanent, because a second try gives
  the same result. `[existing apps/screamingface-engine/src/screamingface_engine/world/combine.py:17]`
- `mode@1` puts voters in one row only when their normalized values are the same text.
  `[existing apps/screamingface-engine/src/screamingface_engine/combine/operators/reduce.py:48]`
- A failed member is in no row. It is one vote against the winner (`failed_score`).
  `[existing apps/screamingface-engine/src/screamingface_engine/combine/operators/reduce.py:67]` `[existing apps/screamingface-engine/src/screamingface_engine/combine/ports.py:383]`
- `first_holder@1` selects the first holder of the first row. The agreement is the score of the first row
  divided by the total score plus the failed score. A tie is true when the first two rows have the same score.
  `[existing apps/screamingface-engine/src/screamingface_engine/combine/operators/select.py:44]` `[existing apps/screamingface-engine/src/screamingface_engine/combine/operators/select.py:58]`
- The set of reducers, the set of context keys and the keys of the spec and of the evidence are closed.
  `[existing apps/screamingface-engine/src/screamingface_engine/combine/ports.py:44]` `[existing apps/screamingface-engine/src/screamingface_engine/combine/spec.py:66]`
  `[existing apps/screamingface-engine/src/screamingface_engine/combine/spec.py:186]` `[existing apps/screamingface-engine/src/screamingface_engine/combine/evidence.py:297]`
- A reduce operator that has a row in `REDUCE_SELECT_RULES` can pair only with the select operators of that row.
  `[existing apps/screamingface-engine/src/screamingface_engine/combine/spec.py:161]`
- The earlier spec put "Semantic or embedding similarity" out of scope.
  `[existing docs/spec/2026-09-30-e4a-deterministic-combine/prd/answer-operators.md:142]`

**The delta:** a new reducer `similarity_vote`, a new reduce operator `similarity_mode@1`, a new context key
`similarity`, a new field on the combine input, a new error code, and a new optional evidence key. `sf.Vote`,
`mode@1` and `weighted_mode@1` do not change. The rule "the vote adds no model call" stays true for the combine
step: the embedding call is a different url4 source (`prd/similarity-call.md`). `[stated ans:Q1]`

### 2.2 The group rule `[stated ans:Q9]`

Input: the voters `v1..vn` in author order, the matrix `sim`, the threshold `t`.

```
groups = []
for v in voters (author order):
    for g in groups (creation order):
        if sim(v, m) >= t for every member m of g:
            add v to g; stop the inner loop
    if v joined no group:
        groups.append([v])
rows = one tally row for each group:
    value   = the normalized value of the first member of the group
    score   = the number of members
    holders = the member ids, in author order
sort rows by score, largest first; the sort is stable
```

- Two voters with the same normalized value have the similarity 1, so they are always in one group when the
  threshold is not more than 1. `[implied]`
- The result depends on the author order. This is by design: the existing tie rule depends on it too.
  `[existing apps/screamingface-engine/src/screamingface_engine/combine/operators/reduce.py:48]`

## 3. Scenarios and acceptance criteria

### 3.1 Happy path

- **OP-S1 two members agree in different words.** `[stated prompt]`
  Given three voters, `sim(1,2) = 0.93`, `sim(1,3) = 0.41`, `sim(2,3) = 0.38` and `t = 0.85`,
  when the operator runs, then the rows are `{member_1, member_2}` with score 2 and `{member_3}` with score 1.
  `first_holder@1` selects `member_1`, the agreement is 2/3, and tie is false.
- **OP-S2 all agree.** `[stated prompt]`
  Given three voters with each pair at or above `t`, then there is one row with score 3 and the agreement is 1.
- **OP-S3 none agree.** `[stated prompt]`
  Given three voters with each pair below `t`, then there are three rows with score 1, the first row is
  `member_1`, the agreement is 1/3 and tie is true.

### 3.2 Error paths

- **OP-S4 the matrix does not match the voters.** `[proposed — gap §per-connection/data]` H×L
  Given a matrix whose `members` list is not the list of voter ids in author order, or whose `digests` are not
  the SHA-256 texts of the voters' normalized values, then the combine call fails with the new code
  `similarity_mismatch`. The operator never votes on a matrix that was made for other texts.
- **OP-S5 the matrix is not valid.** `[proposed — gap §boundary inputs]` H×L
  Given a matrix that is not square, not symmetric, has a diagonal value that is not 1, or has a value that is
  not a finite number from -1 to 1, then the combine call fails with `similarity_mismatch`.
- **OP-S6 the context key is absent or not wanted.** `[proposed]` M×L
  Given the reduce operator `similarity_mode@1` and no `similarity` context key, or the key with a different
  reduce operator, then the call fails with `combine_spec_invalid`.
  `[existing apps/screamingface-engine/src/screamingface_engine/benchmarks/contract.py:167]`
- **OP-S7 a bad threshold.** `[stated ans:Q12]` M×M
  Given a threshold that is absent, not a number, not finite, not more than 0, or more than 1, then
  `check_args` refuses the spec with `combine_spec_invalid` before the operator reads an output.
- **OP-S8 a select operator that is not permitted.** `[stated ans:Q13]` M×L
  Given `similarity_mode@1` with a select operator other than `first_holder@1`, then the call fails with
  `combine_spec_invalid`.

### 3.3 Derived scenarios (risk order)

- **OP-S9 a chain does not make a group.** `[stated ans:Q9]` H×M
  Given `sim(1,2) = 0.9`, `sim(2,3) = 0.9`, `sim(1,3) = 0.5` and `t = 0.85`, then the rows are
  `{member_1, member_2}` and `{member_3}`. Member 3 is similar to member 2 but not to member 1.
- **OP-S10 the first group that accepts the voter gets it.** `[stated ans:Q9]` M×M
  Given groups `{1}` and `{2}` (`sim(1,2) < t`) and voter 3 with `sim(3,1) >= t` and `sim(3,2) >= t`, then
  voter 3 joins the group of member 1.
- **OP-S11 a failed member counts against the winner.** `[existing apps/screamingface-engine/src/screamingface_engine/combine/operators/select.py:44]` H×M
  Given three members, one failed, and the two voters in one group, then the row has score 2, `failed_score` is
  1, and the agreement is 2/3.
- **OP-S12 a tie between groups of the same size.** `[existing apps/screamingface-engine/src/screamingface_engine/combine/operators/reduce.py:48]` M×M
  Given four voters in two groups of two, then the first row is the group that has the earliest member, and
  tie is true.
- **OP-S13 one voter.** `[implied]` M×M
  Given one voter and a 1×1 matrix, then there is one row with score 1. With two failed members the agreement
  is 1/3.
- **OP-S14 no voter.** `[existing apps/screamingface-engine/src/screamingface_engine/combine/ports.py:152]` M×M
  Given no voter, then the step abstains in the same way as `mode@1` (the internal `NoVotes` path).
- **OP-S15 the threshold is exactly the similarity.** `[proposed — gap §boundary inputs]` M×M
  Given `sim(1,2) = 0.85` and `t = 0.85`, then the two voters are in one group. The comparison is `>=`.
- **OP-S16 same values, any threshold.** `[implied]` M×M
  Given two voters with the same normalized value and `t = 1`, then they are in one group.
- **OP-S17 the result does not depend on hash order.** `[existing docs/spec/2026-09-30-e4a-deterministic-combine/test-plan.md:16]` M×L
  Given the same input under different `PYTHONHASHSEED` values, then the output bytes are the same.
- **OP-S18 the evidence shows the groups.** `[stated ans:Q15]` M×H
  When the combine call succeeds, then the evidence has the key `similarity` with the model, the
  dimensions, the threshold, the members, the matrix and the groups, and `groups[k]` is equal to
  `tally[k].holders`.
- **OP-S20 the minimum and the mean are in the evidence.** `[stated ans:Q29]` M×H
  Given three voters with the pair values 0.93, 0.41 and 0.38 and no failed member, then the `similarity` record
  has `min = 0.38`, and `mean` is the sum of the three values (`math.fsum`) divided by 3.
- **OP-S21 a failed member is a pair value of 0.** `[stated ans:Q29]` H×M
  Given two voters with the pair value 0.93 and one failed member, then there are three pairs with the values
  0.93, 0 and 0. Thus `min = 0`, and `mean` is 0.93 divided by 3. A skipped member is in no pair.
- **OP-S22 fewer than two members.** `[proposed — gap §boundary inputs]` M×L
  Given one member that the step asked and did not skip, then there is no pair, and `min` and `mean` are null.
- **OP-S23 a gate on the similarity vote.** `[stated prompt]` H×H
  Given a combine spec with the reducer `similarity_vote` and a gate that reads `agreement`, then the Engine
  accepts the spec and the gate compares the agreement of the vote. A gate that reads `chosen:<name>` on this
  reducer is refused with `combine_spec_invalid`. Today the Engine accepts an agreement gate only on the
  reducer `vote`. `[existing apps/screamingface-engine/src/screamingface_engine/combine/spec.py:446]`
- **OP-S19 the catalogue serves the operator.** `[existing apps/screamingface-engine/src/screamingface_engine/combine/registry.py]` M×M
  When a client reads `GET /v1/operators`, then the list has `similarity_mode@1` with its stage, its summary
  and its argument schema.
- **Cancel, retry, concurrent variants.** Not applicable: the operator is a pure function with no state.
  `[existing apps/screamingface-engine/src/screamingface_engine/combine/ports.py:25]`

## 4. Non-functional requirements

- **Complexity:** O(n²) comparisons for n voters. For n = 16 that is fewer than 256 comparisons. `[proposed]`
- **Determinism:** the operator reads the matrix numbers as they are and compares each with `>=`. It does no
  arithmetic on them. `[proposed]`
- **Layering:** the operator module imports only the standard library and the combine ports. The layering
  check of the repository must pass with no new exception.
  `[existing .claude/scripts/check_layering.py]`
- **Version rule:** a later change of the group rule is a new operator id (`similarity_mode@2`).
  `[existing apps/screamingface-engine/src/screamingface_engine/combine/ports.py:27]`
- **Observability:** the existing combine log line (one line for a success and for each combine error) covers
  this operator. `[existing apps/screamingface-engine/src/screamingface_engine/combine/endpoint.py:389]`

## 5. Out of scope

- A weighted operator. `[stated ans:Q13]`
- Chained groups and first-answer groups. `[stated ans:Q9]`
- A different select rule, for example the member nearest to the center of its group. `[proposed]`
- A change of `mode@1`, `weighted_mode@1` or `sf.Vote`. `[stated ans:Q8]`
- A custom match for `sf.Consistency`. The consistency spec keeps it as "not planned".
  `[existing docs/spec/2026-10-16-e4b-consistency/00-overview.md]`
- A Gate that reads the minimum or the mean of the similarity. This is follow-up work (overview §9).
  `[stated ans:Q29]`

## 6. Open questions

None.

## 7. TDD plan

The discipline for each test: write the test first and see it fail for the correct reason (RED). Make the
smallest change that passes (GREEN). Refactor only when the tests are green. One behavior for each test. The order is core-out: the pure group rule first, then the checks on the matrix, then the spec and
context rules, then the evidence. The reason: a wrong group keeps a wrong answer, so the rule gets the first
tests.

Some tests below change files that the append-only test check protects (snapshots, contract fixtures, pinned
sets). Each such change needs the owner's approval record before the push. The test plan lists them
(`test-plan.md` §5).

| # | Test (RED) | Level | Source | Risk | GREEN note |
|---|-----------|-------|--------|------|-----------|
| OP-1 | a chain A~B, B~C, A≁C gives {A,B} and {C} (OP-S9) | unit | [stated ans:Q9] | H×M | the loop of §2.2 with "every member" |
| OP-2 | two of three similar gives rows 2 and 1, agreement 2/3 through `first_holder@1` (OP-S1) | unit | [stated prompt] | H×H | build `Reduction(tally, failed_score)` |
| OP-3 | a failed member lowers the agreement (OP-S11) | unit | [existing apps/screamingface-engine/src/screamingface_engine/combine/operators/select.py:44] | H×M | `failed_score = len(failed)` as `mode@1` |
| OP-25 | a spec with the reducer `similarity_vote` and an agreement gate is accepted; a `chosen:<name>` gate on it is refused (OP-S23) | unit | [stated prompt] | H×H | the reducer joins the gated reducers; the agreement rule names the two vote reducers |
| OP-4 | a matrix for other members or other digests fails with `similarity_mismatch` (OP-S4) | unit | [proposed] | H×L | compare ids and SHA-256 before the loop |
| OP-5 | a matrix that is not square, not symmetric, or not finite fails (OP-S5) | unit | [proposed] | H×L | one check function |
| OP-6 | similarity equal to the threshold joins the group (OP-S15) | unit | [proposed] | M×M | `>=` |
| OP-7 | a voter joins the first group that accepts it (OP-S10) | unit | [stated ans:Q9] | M×M | creation order |
| OP-8 | groups of the same size: the earliest group is first, tie is true (OP-S12) | unit | [existing apps/screamingface-engine/src/screamingface_engine/combine/operators/reduce.py:48] | M×M | a stable sort |
| OP-9 | all agree / none agree / one voter / no voter (OP-S2, S3, S13, S14) | unit | [stated prompt] | M×M | no special case in the loop |
| OP-10 | same normalized values are in one group at threshold 1 (OP-S16) | unit | [implied] | M×M | the matrix gives 1; no extra code |
| OP-11 | a threshold that is absent, 0, negative, above 1, or not finite is refused by `check_args` (OP-S7) | unit | [stated ans:Q12] | M×M | `args_schema` + `check_args` |
| OP-12 | `similarity_mode@1` with `max_weight_holder@1` is refused; with `first_holder@1` it is accepted (OP-S8) | unit | [stated ans:Q13] | M×L | a parse-time rule for the reducer, as the mean reducer has; no row in `REDUCE_SELECT_RULES`, because the guard test of that table needs a run with an excluded member |
| OP-13 | the operator without the context key, and the key without the operator, are refused (OP-S6) | unit | [proposed] | M×L | `parse_context` + `_CONTEXT_KEYS` |
| OP-14 | the spec with `reducer: "similarity_vote"` parses; an unknown key is still refused | unit | [existing apps/screamingface-engine/src/screamingface_engine/combine/spec.py:186] | M×M | the `Reducer` literal + a `REDUCER_RULES` row |
| OP-15 | the output is the same under `PYTHONHASHSEED` 0, 1, 2 (OP-S17) | unit | [existing docs/spec/2026-09-30-e4a-deterministic-combine/test-plan.md:16] | M×L | lists, no set iteration |
| OP-16 | the golden fixture `similarity_mode@1.json` exists and passes | unit | [existing apps/screamingface-engine/tests/unit/combine_golden_support.py] | M×M | add the fixture |
| OP-17 | the evidence has `similarity`, and `groups[k] == tally[k].holders` (OP-S18) | unit | [stated ans:Q15] | M×H | an optional evidence model |
| OP-18 | evidence without the key is still valid for each other reducer | unit | [existing apps/screamingface-engine/src/screamingface_engine/combine/evidence.py:297] | M×M | the key is optional |
| OP-22 | the record has `min` and `mean` of the pair values, with `math.fsum` (OP-S20) | unit | [stated ans:Q29] | M×H | two fields on the evidence model, computed in the combine core |
| OP-23 | a failed member gives pair values of 0; a skipped member is in no pair (OP-S21) | unit | [stated ans:Q29] | H×M | the pairs are over the asked members that are not skipped |
| OP-24 | with fewer than two such members, `min` and `mean` are null (OP-S22) | unit | [proposed] | M×L | no pair, no division |
| OP-19 | `GET /v1/operators` lists `similarity_mode@1` (OP-S19) | integration | [existing apps/screamingface-engine/src/screamingface_engine/combine/registry.py] | M×M | add to the built-in list |
| OP-20 | `similarity_mismatch` is a declared failure code, in the Engine set and in the SDK copy | unit | [existing apps/screamingface-engine/src/screamingface_engine/benchmarks/contract.py:67] | M×M | add to both sets |
| OP-21 | the operator module imports only the standard library and the ports | repo check | [existing .claude/scripts/check_layering.py] | M×L | no import to add |
