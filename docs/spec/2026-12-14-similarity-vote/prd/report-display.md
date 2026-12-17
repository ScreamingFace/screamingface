# PRD: report display for a similarity vote

**Source:** ans:Q15, ans:Q24, ans:Q29 · **Priority:** P2
**Lifecycle:** existing (characterize + delta) · **Owner:** the owner of OME-2183

## 1. Summary and user story

As a researcher, I want to see the groups and the similarity numbers of each Case, so that I can choose a
threshold and understand why a Case was kept or escalated.

## 2. Background and constraints

- "Case view + export": the Case view shows the groups, the winning group and the pairwise similarity
  numbers, and the JSON export has the full evidence. `[stated ans:Q15]`
- `threshold=` has no default, so the author needs the numbers to choose it. `[stated ans:Q12]`
- Component PRD that this flow uses: `prd/strict-group-operator.md` (the evidence record).

### 2.1 Current behavior

- The Case view has one "Combine" section for each combine step, with a table of members (member, status,
  value, chosen) and a row of chips. `[existing packages/screamingface/src/screamingface/_ui/combine_view.py:99]`
- The SDK decodes the combine evidence into a frozen `CombineEvidence` value; optional records such as
  `consistency` are optional fields. `[existing packages/screamingface/src/screamingface/combine_evidence.py:459]`
- The schema id of the evidence is `screamingface.combine-evidence.v1`.
  `[existing packages/screamingface/src/screamingface/combine_evidence.py:41]`

**The delta:** the decoder reads the optional `similarity` record. The Combine section of a similarity vote
shows a group column, a chip for the model and the threshold, and a similarity table. The JSON export has the
record. Each other Combine section is not changed.

## 3. Scenarios and acceptance criteria

### 3.1 Happy path

- **RD-S1 groups in the member table.** `[stated ans:Q15]`
  Given a Case with the groups `{member_1, member_2}` and `{member_3}`, when the Case view opens, then each
  member row shows its group number, the rows of the winning group are marked, and the chosen member is
  marked as today.
- **RD-S2 the similarity table.** `[stated ans:Q15]`
  Then the section shows one table with a row and a column for each voter and the similarity of each pair,
  with four significant digits and the exact value on hover. A pair at or above the threshold is marked.
- **RD-S3 the chips.** `[stated ans:Q15]`
  Then the section shows the embedding model id, the threshold, the agreement and the tie state.
- **RD-S4 the export.** `[stated ans:Q15]`
  When the author exports the report as JSON, then the combine trace of the Case has the `similarity` record
  with the same numbers as the Engine evidence.

### 3.2 Error paths

- **RD-S5 a record that is not valid.** `[proposed — gap §external]` M×L
  Given evidence with a `similarity` record whose matrix is not square or whose groups name a member that is
  not in the list, then the decoder refuses the result with the existing contract error of the SDK. It does
  not show a part of it.

### 3.3 Derived scenarios

- **RD-S6 a failed member.** `[existing apps/screamingface-engine/src/screamingface_engine/combine/operators/reduce.py:67]` M×M
  Given a member that failed, then its row shows the failure as today and no group, and it has no row and no
  column in the similarity table.
- **RD-S7 no embedding call was necessary.** `[proposed]` M×M
  Given all voters had the same text, then the table shows ones, and the chip says that no embedding call was
  made (`dimensions` is null).
- **RD-S8 an older result with no record.** `[implied]` M×M
  Given a result of a vote with no `similarity` record, then the section is the same as before this feature.
- **RD-S9 the similarity operation in the Case.** `[stated ans:Q24]` M×M
  Then the operation list of the Case has the `similarity` operation with its tokens and its cost. The cost is
  always a number, so the Case total and the Candidate total include it and stay complete. When no call was
  necessary (RD-S7), or no price is set, the cost of the operation is zero.
- **RD-S10 text that comes from a model.** `[proposed — gap §security sweep]` M×L
  Each text in the section (the model id, the member values) is escaped as the existing view escapes it.
- **Retry, cancel, concurrent variants.** Not applicable: the view is a pure function of the result.
  `[existing packages/screamingface/src/screamingface/_ui/combine_view.py:99]`
- **RD-S11 the minimum and the mean.** `[stated ans:Q29]` M×M
  Then the chips of the Combine section show the minimum and the mean of the pairwise similarity, and the JSON
  export has the two values. When the values are null, the chips do not show them.

## 4. Non-functional requirements

- **Size:** the table has not more than 16 rows and 16 columns. `[proposed]`
- **Number format:** four significant digits, exact value on hover, as the existing combine numbers.
  `[existing packages/screamingface/src/screamingface/_ui/combine_view.py:65]`
- **No new dependency** in the SDK. `[proposed]`

## 5. Out of scope

- A run-level summary (for example the mean similarity for each Candidate). `[stated ans:Q15]`
- A chart of the similarity numbers. `[proposed]`
- A Python accessor other than the decoded evidence value. `[proposed]`
- The leaderboard portal. `[implied]`

## 6. Open questions

None.

## 7. TDD plan

The discipline for each test: write the test first and see it fail for the correct reason (RED). Make the
smallest change that passes (GREEN). Refactor only when the tests are green. One behavior for each test. The plan starts with a characterization test, then goes core-out: the decoder, then the view.

| # | Test (RED) | Level | Source | Risk | GREEN note |
|---|-----------|-------|--------|------|-----------|
| RD-1 | CHAR: the Combine section of an `sf.Vote` result renders the same HTML as today (RD-S8) | unit | [existing packages/screamingface/src/screamingface/_ui/combine_view.py:99] | M×M | passes on the current code |
| RD-2 | the decoder reads the `similarity` record; evidence with no record decodes as before (RD-S4, RD-S8) | unit | [stated ans:Q15] | M×H | an optional field on `CombineEvidence` |
| RD-3 | a record with a matrix that is not square, or a group with an unknown member, is refused (RD-S5) | unit | [proposed] | M×L | checks in the decoder |
| RD-4 | the decoder accepts each case of the Engine contract fixture for similarity evidence | unit | [existing apps/screamingface-engine/tests/unit/data/combine_contract/evidence_cases.json:1] | M×M | a shared fixture file, read by both test suites |
| RD-5 | the member table shows the group number and marks the winning group (RD-S1) | unit | [stated ans:Q15] | M×H | a column in `_section` |
| RD-6 | the similarity table shows each pair, marks pairs at or above the threshold, and has no row for a failed member (RD-S2, RD-S6) | unit | [stated ans:Q15] | M×H | a new table builder |
| RD-7 | the chips show the model, the threshold, and "no embedding call" when `dimensions` is null (RD-S3, RD-S7) | unit | [stated ans:Q15] | M×M | `_chips` |
| RD-8 | the JSON export has the record (RD-S4) | unit | [stated ans:Q15] | M×M | the export of the evidence value |
| RD-9 | a model id with HTML characters is escaped (RD-S10) | unit | [proposed] | M×L | the existing escape helper |
| RD-10 | the `similarity` operation shows its tokens and its cost, and the totals include it; a cost of zero shows as zero, not as "—" (RD-S9) | unit | [stated ans:Q24] | M×M | the operation kind in the Case view rules |
| RD-11 | the decoder reads `min` and `mean`; the chips show them; null values show no chip; the export has them (RD-S11) | unit | [stated ans:Q29] | M×M | two optional fields on the record |
