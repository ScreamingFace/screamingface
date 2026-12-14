---
benchmark: ladiaria_news
origin: screamingface
verdict: not-comparable
verdict_reason: "No published number exists to sit beside: the dataset card is the only reference and reports no model score, no prompt, no judge prompt and no harness. The Candidate prompt is ours and provisional (declared Named Deviation), a score-changing deviation with no reference bytes to bound it (unbounded). The card's deterministic rule on 23 of 69 items (choice, fill_in_blank) is applied by the house Judge instead of a key comparison (declared), with a bound that only a paid judge run could measure."
audited: 2026-12-14
audited_at: 19f8e9f0f
fingerprint:
  benchmark: 9aad10566a1b42bb
  harness_url: https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark/tree/9efff4b0a9ff4d518832135b3b3726183f48cba0
references:
  paper: https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark/blob/9efff4b0a9ff4d518832135b3b3726183f48cba0/README.md
  original_harness: https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark/tree/9efff4b0a9ff4d518832135b3b3726183f48cba0
  inspect_evals: https://github.com/UKGovernmentBEIS/inspect_evals/tree/v0.20.0
  inspect_ai: https://github.com/UKGovernmentBEIS/inspect_ai/tree/v0.3.263
parity_test: none
parity_test_reason: "No harness and no recorded replies exist (the dataset repo holds .gitattributes, README.md and data/test.jsonl only), so there is nothing to run our scorer beside. tests/unit/inspect/test_local_task_ladiaria_news.py (42 passed) pins our own prompt, row checks, judge messages and verdict reader."
---

# la diaria news (closed-book) — Fidelity Record

Path shorthand used below, defined once:

- `TASK/` = `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/ladiaria_news/`
- `SFI/` = `apps/screamingface-engine/src/screamingface_engine_inspect/`
- `TESTS/` = `apps/screamingface-engine/tests/unit/inspect/`
- `hub:` = `alex-om/ladiaria-news-benchmark` at commit `9efff4b0a9ff4d518832135b3b3726183f48cba0` (https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark/tree/9efff4b0a9ff4d518832135b3b3726183f48cba0)

## Verdict

**`not-comparable`.** There is no published number for our headline to be comparable to. The only reference is the dataset card, which reports no model score and no human score, and ships no prompt, no judge prompt and no harness (`hub:README.md:1-73`; the repo tree holds `.gitattributes`, `README.md`, `data/test.jsonl`, Checks 3).

By rule (spec §2.3) the verdict is settled by D1: the Candidate prompt is ours and provisional, a `score-changing` deviation with no reference bytes to diff against, so its bound is `unbounded`. The open items stay listed:

| deviation | declared | bound |
|---|---|---|
| D1 Candidate prompt is ours | yes | `unbounded` |
| D2 judge model, six rules, reply format are ours | yes | `unknown` |
| D3 the Judge, not a key comparison, applies the card's rule on choice and fill_in_blank items | yes | `unknown`, at most `23/69 = 0.3333` |

Arithmetic: `unbounded` (D1) → `not-comparable`. Even without D1, D3's ceiling `23/69 = 0.3333 > COMPARABLE_TOLERANCE (0.005)` could only be brought under tolerance by a paid judge run.

What does match, with evidence:

- The pinned file is the card's file byte for byte (sha256 equal), 69 rows, counts per type and per behaviour equal to the card's tables.
- All 69 Samples carry the file's facts unchanged, and the Case Digest recomputed from the downloaded file equals the declared one.
- Each of the six judge rules states the card's "How to score" cell for its item types in substance: pick `answer_index`, match the filled-in text, every fact, key facts, correct the false claim, say the information is not available.
- The Judge's message for every Case carries the right outcome for its rule and nothing of the article's title or URL.
- The headline is `correct / 69` to four decimals on five fixed mark vectors, and a failed Case counts 0, as the row, the README and the Task docstring say.

## Dimensions

| dimension | status | severity | bound | evidence |
|---|---|---|---|---|
| dataset | match | — | — | `data/test.jsonl` downloaded at the pin: sha256 `d937419d…46d4d4` = `DATASET_SHA256` (`TASK/ladiaria_news.py:67`, check at `:101-102`). 69 rows, 69 distinct ids. Types `{find_false_statement: 11, multi_hop: 10, open_question: 10, unanswerable: 14, fill_in_blank: 4, multiple_choice: 8, false_premise: 11, explanation: 1}` = card `hub:README.md:38-45`. Behaviours `{answer: 44, abstain: 14, reject_premise: 11}` = card `:51-53`. `samples_from(data)` → `samples 69 ids in file order True`, `rows whose Sample facts differ from the file: []`. `recomputed case_digest 8c714c9e…c51c73 == declared True` (`SFI/prepare.py:2513`); `source_pins` = the same commit (`SFI/prepare.py:2518-2520`); no `excluded_sample_ids`. On the 19 choice rows `reference_answer == choices[answer_index]`, as the card says (`hub:README.md:68`). Checks 4, 5. |
| prompt | deviation | score-changing | `unbounded` (D1) | Ours: `candidate_prompt` (`TASK/prompts.py:103-112`): the question, or the question, a blank line and `A) …` options; one user message, no system message, `solver=generate()` (`TASK/ladiaria_news.py:283`). All 69 Cases rendered through `prepared_case(…, TASK_REPLAY_CASES["ladiaria_news"])` and compared with an independent re-render of the README rule: `Cases whose Candidate input != independent re-render: []`; sha256 of the 69 inputs `a4c0d53c…b65f4a`, the same in all three passes (Checks 5). Theirs: none published; `grep -n -i prompt hub:README.md` → no match (Checks 9). Declared: `# NAMED DEVIATION` at `SFI/benchmarks.py:9284-9285`, `TASK/README.md:41-42`, `TASK/prompts.py:8-9`. |
| answer extraction | deviation | possibly-score-changing | `unknown`, at most `23/69` (D3) | Card: "The chosen option must be `answer_index`" / "The chosen statement must be `answer_index`" (`hub:README.md:43`, `:41`) and "The filled-in text must match `reference_answer`" (`:40`), each of which implies pulling one value from the reply: the chosen option, the filled-in text. Ours extracts nothing in code: the whole reply `state.output.completion` goes to the Judge (`TASK/ladiaria_news.py:255`), who is shown the options and the correct one (`TASK/prompts.py:139-140`) or the reference (`:141-142`) and finds the chosen option or the filled-in text itself. The card publishes no extractor, so no answer sheet can be marked on its side. Declared: `SFI/benchmarks.py:9288-9290`. |
| metric | deviation | possibly-score-changing | `unknown`, at most `23/69` (D3) | Per-Case mark is the Judge's boolean on all 69 Cases: `Score(value=1.0 if correct else 0.0)` (`TASK/ladiaria_news.py:266`). Card rule vs ours (`RULE_BY_TYPE`, `TASK/prompts.py:20-29`; `JUDGE_RULES`, `:48-89`), source to source; each agrees in substance. `multiple_choice`, `find_false_statement`: card `:43`, `:41` vs choice rule `:49-53`. `fill_in_blank`: card `:40` "The filled-in text must match `reference_answer`" vs fill_in rule `:56-63` "correct when the text it fills the blank with matches the reference answer … with a broader or narrower value … is incorrect". `open_question`, `multi_hop`: card `:44`, `:42` vs answer rule `:64-69`. `explanation`: card `:38` vs key_facts rule `:72-77`. `false_premise`: card `:39` vs `:78-83`. `unanswerable`: card `:45` vs `:84-88`. What still differs is who applies the rule on 23 items: a judge model where the card's rule is a key comparison (D3). All 69 judge messages checked against their rule's layout: `Cases whose judge message is off its rule's layout: []`; `rule counts {choice: 19, answer: 20, abstain: 14, fill_in: 4, reject_premise: 11, key_facts: 1}` (Checks 5). |
| roll-up | not applicable | — | — | The card defines no whole-run number (`hub:README.md:36-53` give per-item rules only). Ours, for the record: `@scorer(metrics=[mean(), stderr()])` (`TASK/ladiaria_news.py:225`), no whole-run metric on the row, `failure_policy="withhold"` (`SFI/benchmarks.py:9278`). Five fixed vectors over all 69 Cases through `benchmark_aggregate_async` with a scripted judge: all-1 → 1.0, all-0 → 0.0, alternating → 0.4928, every-3rd → 0.3333, decline-everything → 0.2029; each equals `sum(marks)/69` to four decimals. A Case whose Judge never gives a verdict counts 0 and stays in the denominator: `score 0.3188 = 22/69, coverage 0.9855, scored_cases 68` (22/68 would be 0.3235). Measured in the second pass at revision `6b6276a6f70a697d` and not rerun (Checks 7). The row (`SFI/benchmarks.py:9266-9267`), `TASK/README.md:64-66` and the Task docstring (`TASK/ladiaria_news.py:24-25`) say the same. |
| judge | deviation | possibly-score-changing | `unknown` (D2) | Ours: `openrouter/openai/gpt-5.4`, params `web_search=false, max_tokens=4096`, no seed (`SFI/benchmarks.py:9293-9301`; `scorer_kwargs` `:9292`; `TASK/ladiaria_news.py:71`). One user message, no system message (`TASK/prompts.py:115-145`). Reply is a JSON object with a real boolean `correct` (`TASK/ladiaria_news.py:75-87`, `:209-222`); two redraws, then `judge_reply_invalid` (`SFI/judge_redraw.py:38`; `TESTS/test_local_task_ladiaria_news.py:471`). Theirs: the card names "an LLM judge" for three types only (`hub:README.md:38`, `:42`, `:44`) and gives no model, prompt, params or reply format. Verdict sheets through `parse_verdict` in Checks 6. Declared: `SFI/benchmarks.py:9286-9287`, `TASK/README.md:70-72`. |
| sampling | match | — | — | Ours: `BenchmarkDeclaration(failure_policy='withhold', interaction='single_shot', difficulty='hard', attempts=1)` (Checks 4); row `params None` (first pass; the row's fields other than the rule-count comment and the revision are unchanged). Theirs: `grep -n -i "temperature\|max_tokens\|seed" hub:README.md` → no match (Checks 9). A knob the card leaves open. |

## Deviations

### D1 — the Candidate prompt is ours, and provisional

- **Declared.** `# NAMED DEVIATION: the dataset ships no prompt; the Candidate's is ours (the question, then the lettered options), and provisional.` (`SFI/benchmarks.py:9284-9285`); `# AIDEV-NOTE` on the row (`:9252`); `TASK/README.md:36-42`; `TASK/prompts.py:8-9`.
- **Where.** Ours: `TASK/prompts.py:103-112` (`return question` at `:111`, lettered form at `:112`, letters `:17`). Theirs: none; the card describes fields only (`hub:README.md:65-66`: "`question` … without the answer options", "`choices` … without letters").
- **What differs.** Everything a prompt adds beyond the row: the `A) ` lettering, the blank line, no answer-format line, no system message, and no hint that an item may be unanswerable or rest on a false claim.
- **Severity / bound.** `score-changing`, `unbounded`: no reference bytes exist to diff against.

### D2 — the judge model, the six rules and the reply format are ours

- **Declared.** `# NAMED DEVIATION: the card states one scoring rule per item type and ships no judge prompt; the six judge rules are ours.` (`SFI/benchmarks.py:9286-9287`); the JudgeSpec comment ("The dataset names none", `:9295`); `TASK/README.md:70-72`.
- **Where.** Ours: `JUDGE_HEAD` (`TASK/prompts.py:41-46`), `JUDGE_RULES` (`:48-89`), `JUDGE_OUTPUT_FORMAT` (`:91-94`), `judge_user_text` (`:115-145`); model and params `SFI/benchmarks.py:9293-9301`. Theirs: "an LLM judge" on three types (`hub:README.md:38`, `:42`, `:44`), nothing else.
- **What differs.** The card leaves the judge fully open. Ours fixes gpt-5.4, one English instruction block over Spanish content, a JSON boolean verdict, and six rule texts. Each rule adds clauses the card does not state; none contradicts the card's cell. Two examples: key facts adds "nothing in it contradicts the reference"; fill-in adds "Differences of case, accents, articles or punctuation do not matter, and the reply may repeat the whole sentence".
- **Severity / bound.** `possibly-score-changing`, `unknown`. No reference judge exists, so no run can bound it against the card; a human-agreement check would qualify it (Recommended paid runs).

### D3 — the Judge, not a key comparison, marks the 19 choice items and the 4 fill_in_blank items

- **Declared.** `# NAMED DEVIATION: the card says a choice item's "chosen option must be answer_index" and a fill-in "must match"; both go to the Judge, who is shown the key (owner decision 2026-12-14)…` (`SFI/benchmarks.py:9288-9290`); `TASK/README.md:70-72`.
- **Where.** Ours: `"multiple_choice": "choice"`, `"find_false_statement": "choice"`, `"fill_in_blank": "fill_in"` (`TASK/prompts.py:21-23`); choice rule `:49-53`, fill_in rule `:56-63`. Theirs: `hub:README.md:43`, `:41`, `:40`.
- **What differs.** The rule is now the card's on all 23 items; the examiner is not. The card's rule is a comparison with a key (an index, a string); ours is a model reading the whole reply and deciding whether the chosen option is the marked one, or whether the filled-in text matches the reference.
  - For the 19 choice items the Judge accepts the letter or the option's words and refuses a reply that picks two.
  - For the 4 fill_in_blank items the Judge is told the text must match, and that a broader or narrower value, several alternatives, or a decline is incorrect. The earlier allowance for "extra detail that does not contradict the reference" no longer applies to these items. What "match" tolerates (case, accents, articles, punctuation, the sentence repeated) is our wording; the card does not define it.
- **Severity / bound.** `possibly-score-changing`, `unknown` without a paid run; at most `23/69 = 0.3333`. The Cases are enumerable by type: 8 `multiple_choice`, 11 `find_false_statement`, 4 `fill_in_blank` (Cases 10, 14, 20, 29; row ids `b6abd51b179a489d93bbc5bf15baa45e`, `a49b72f3d15a48359080ccc5b97f4f4d`, `4336ac6a5e8144ffa19e1fb7fa676de6`, `b36b7a629db74c2dabe7fd10b25512e1`).

### Closed since the first audit pass

- **The `explanation` item was judged by "every fact" where the card says "key facts"** (1/69, row id `5f5dbf3dc125484295a8c30e20b6e0f5`, Case 61). Fixed in the second pass: `explanation` maps to its own rule (`TASK/prompts.py:26`, `:72-77`), pinned by `TESTS/test_local_task_ladiaria_news.py:321`; README `TASK/README.md:27`, `:57-58`.
- **The fill_in_blank items were judged by the answer rule, which accepted extra detail** where the card says "must match" (part of D3 in the first two passes). Fixed in the third pass: `fill_in_blank` maps to its own rule (`TASK/prompts.py:23`, `:56-63`), pinned by `TESTS/test_local_task_ladiaria_news.py:302`; README `TASK/README.md:24`, `:52-54`; spec §4 table. What remains of D3 is stated above.

## Checks run

- [x] **Read-only on the checkout.** `git status --porcelain` was **not empty** before: 19 lines, the calling session's uncommitted work that holds this Benchmark, plus its copy of this record. After: 20 lines; the new one is `?? .claude/test-change-approvals/OME-2188.json`, which no command of this audit wrote. The sha256 of each of the nine audited files was equal at the start and end of the pass (Checks 12). Every path this audit wrote was under `$SCRATCH` (`PYTHONDONTWRITEBYTECODE=1`, `-p no:cacheprovider`, `uv run --isolated`, cache and HOME in `$SCRATCH`). `$SCRATCH=/private/tmp/claude-501/s/000296580942/scratchpad/audit-ladiaria3-cHtn`, deleted at the end (`rm -rf`, confirmed gone).
- [x] **No keys, no model.** `env -i PATH="$PATH" HOME="$SCRATCH" UV_CACHE_DIR="$SCRATCH/uv-cache" env | grep -iE 'key|token|secret'` → empty, `grep exit=1`. There is no third-party harness to run; the only third-party inputs were the card and the data file, downloaded into `$SCRATCH` and read as data. No model, gateway or provider was called.
- [x] **Harness over paper.** Neither exists; the card is the only reference (`SFI/benchmarks.py:9305`, `:9315-9318`).
- [x] **Declared is not a finding.** D1, D2, D3 are `# NAMED DEVIATION` lines on the row. No undeclared difference from the card was found.
- [x] **Every cell has evidence.** Each `match` names its command and output lines; `roll-up` is `not applicable` with our aggregator's numbers for the record.
- [x] **Every `file:line` is copied from command output.** Ours from `cat -n`, `grep -n`, `sed -n` and `awk` with real line numbers on the final file state (Checks 10); the card's from `cat -n` and `grep -n` on the downloaded `README.md`.
- [x] **Every citation names its tree.** Shorthand defined under the title.
- [x] **A verdict never claims more than its evidence.** No dimension is `unchecked`; the verdict rests on D1's `unbounded`.
- No `ours` override was set.
- **Recorded replies:** looked in the dataset repo tree, the card, and our `tests/unit/inspect/goldens/` and `tests/fixtures/` (`grep -i ladiaria`, first pass) → none found. The card reports no run.
- **Three passes.** Fingerprints read: `22b02d400d349fe1`, then `6b6276a6f70a697d` (key-facts rule, wording), then `9aad10566a1b42bb` (fill-in rule). The third pass reran Checks 2, 3 (downloads and hashes), 4, 5, 8, 10, 11, 12 on the final state. Carried over, with the reason:
  - Checks 3's Hub tree and commit list, Checks 5's row-hygiene lines, Checks 9's card greps: first pass; the card and data file were re-downloaded with equal sha256.
  - Checks 6's verdict sheets: first and second pass; `parse_verdict` and `VERDICT_FORMAT` sit at the same lines (`TASK/ladiaria_news.py:75-87`, `:209-222`) and the test file's verdict tests pass.
  - Checks 7's roll-up: second pass, at revision `6b6276a6f70a697d`; the change since is one rule's text and mapping, which no aggregator reads.

1. `git status --porcelain` → 19 lines; `git rev-parse --short HEAD` → `19f8e9f0f`. The Benchmark is not in that commit, only in the working tree.
2. `env -i … env | grep -iE 'key|token|secret'` → empty, exit 1.
3. `curl -sL …/resolve/9efff4b0…/README.md` and `…/data/test.jsonl` → 200, 200; `shasum -a 256` → `d937419d29d26b515b1a7353c9fad19c8381cf4ee89947e03bf6ec37ad46d4d4 test.jsonl`, `b223ca6e…3e1d70 README.md` (equal in all three passes). First pass: `curl -sL https://huggingface.co/api/datasets/alex-om/ladiaria-news-benchmark/tree/9efff4b0…?recursive=true` → `.gitattributes` (2,504 bytes), `README.md` (3,614), `data/test.jsonl` (66,701); dataset API `sha 9efff4b0…` (the pin is today's `main`), `gated False`, `license other`; commits `9efff4b0 2026-12-10T16:01:53 "v2: question/choices/answer_index schema, item types and scoring in the card"`, `5786a1e6`, `a3f4069e`.
4. `env -i PATH HOME=$SCRATCH UV_CACHE_DIR=$SCRATCH/uv-cache PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 uv run --isolated --extra inspect python $SCRATCH/scripts/audit3.py $SCRATCH/data/test.jsonl` from the Engine root → `fingerprint 9aad10566a1b42bb | harness_url https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark/tree/9efff4b0…`; `judge JudgeSpec(model='openrouter/openai/gpt-5.4', params=(('web_search','false'),('max_tokens','4096')), model_role=None, seed_per_pass=False, redraw_repeats=False)`; `declaration BenchmarkDeclaration(failure_policy='withhold', interaction='single_shot', difficulty='hard', attempts=1)`; `DATASET_SHA256 == file True`. First pass: `inspect-ai 0.3.263 inspect-evals 0.20.0`; `origin screamingface`; `license Apache-2.0`; `case_count 69`; `TaskReplayCasesSpec(case_count=69, case_digest='8c714c9e…', keep_sample_metadata=True, has_answer_key=False, excluded_sample_ids=None, keep_sample_input=True, source_pins={…: '9efff4b0…'})` (`SFI/prepare.py` hash unchanged); `params None attempts 1 whole_run_metric None dropped_scorers ()`.
5. Same script:
   - Samples: `samples 69 ids in file order True`; `rows whose Sample facts differ from the file: []`.
   - Prompt: `Cases whose Candidate input != independent re-render: []`; `sha256 of 69 inputs a4c0d53c4c01275e35ee86d83b63ad25ab11a3ab1a578129f6dcd6d247b65f4a`; `recomputed case_digest 8c714c9e…c51c73 == declared True`.
   - Judge messages: `Cases whose judge message is off its rule's layout: []`; `rules ['choice','fill_in','answer','key_facts','reject_premise','abstain']`; `rule counts {choice: 19, answer: 20, abstain: 14, fill_in: 4, reject_premise: 11, key_facts: 1}`; `sha256 of 69 judge messages 31780dac…cb5b28` (with a fixed stand-in reply); no `JUDGE SEES ARTICLE FIELD` line printed.
   - Fill-in Cases: `fill_in rows [(10, 'b6abd51b…', 'grandes clubes brasileños'), (14, 'a49b72f3…', 'Antoine de Saint-Exupéry'), (20, '4336ac6a…', 'segunda mitad del siglo XX'), (29, 'b36b7a62…', '29 de setiembre de 2026')]`; `fill_in questions all contain a blank '______': True`. Case 10's message was printed in full: head, `===Rule===` with the fill_in text, `===Question===` ("Fill in the blank: … ______."), `===Reference answer===` ("grandes clubes brasileños"), `===Model reply===`, `===Output format===`.
   - First pass, file unchanged: `rows 69 distinct ids 69`; types and behaviours as in the Dimensions table; `docs 31`; options per type `find_false_statement 3, multiple_choice 4`; all `[]`: `choice rows where reference_answer != choices[answer_index]`, `duplicate options`, `options start with a letter marker`, `unanswerable with reference`, `non-abstain without reference`, `rows containing '==='`; prompt chars min/median/max 118/235/993; no `LEAK?` or `REF IN PROMPT` line.
6. Verdict sheets through `parse_verdict` (first and second pass):
   - Verdict read: `{"explanation":"ok","correct":true}` → `(True,'ok')`; `…false` → `(False,'no')`; fenced json → `(True,'ok')`; `{"correct": true}` → `(True,'')`; `{"explanation": 5, "correct": true}` → `(True,'')`.
   - No verdict (`None`): `{"correct":"true"}`, `{"correct":1}`, `{"correct":null}`, empty, `It is correct.`, `[]`, `{"explanation":"x"}`, `{"Correct": true}`, `… "correct": True}`, and the echoed format line `…"correct": true or false}`.
   - Lenient reads, no reference to compare against: JSON wrapped in prose → read; two objects (false, then true) → `(False,'a')`, first wins; duplicate key `{"correct": true, "correct": false}` → `(False,'')`, last wins.
7. Roll-up (second pass, `rev 6b6276a6f70a697d`, not rerun), `… python $SCRATCH/scripts/rollup.py`: 69 prepared Cases written with `_write_cases`, `benchmark_aggregate_async(imported_benchmark("ladiaria_news"), …)`, a scripted judge bound through `JudgeTransport`, the test file's own machinery:
   - `all-1 score 1.0 coverage 1.0 {correct: 69, scored_cases: 69}`
   - `all-0 0.0`
   - `alternating 0.4928 (34/69)`
   - `every-3rd 0.3333 (23/69)`
   - `decline-all 0.2029 (14/69)`
   - each equals `sum(marks)/69`; `judge calls 69` each.
   - `every-3rd, no verdict on Case 1 (a correct one): score 0.3188 coverage 0.9855 {correct: 22, scored_cases: 68} | sum(graded)/69 0.3188 | sum(graded)/len(graded) 0.3235 | judge calls 71` (68 + 3 draws).
8. `… pytest tests/unit/inspect/test_local_task_ladiaria_news.py -q -p no:cacheprovider` → `42 passed`; with `test_benchmark_fingerprints.py` and `test_published_revisions.py` → `252 passed`. `grep -n ladiaria_news` → `TESTS/test_benchmark_fingerprints.py:207` and `TESTS/test_published_revisions.py:180`, both `9aad10566a1b42bb`. `sed -n '302,320p'` on the test file: `test_the_fill_in_rule_asks_for_a_match_not_for_facts_among_others` asserts the fill_in rule text and the `===Reference answer===` section.
9. Card greps on the downloaded `README.md`: `grep -n "must match"` → `:40`. First and second pass, same bytes: `grep -n "key facts"` → `:38`; `grep -n -i "temperature\|max_tokens\|seed\|prompt\|judge"` → only `:38`, `:42`, `:44` ("an LLM judge"); `cat -n` for `:26-28`, `:32`, `:36-45`, `:49-53`, `:61-73`, `:2` (`license: other`).
10. Citations, ours, all on the final state: `cat -n TASK/prompts.py` (145 lines); `cat -n TASK/README.md | sed -n '18,75p'`; `wc -l`, `sed -n '12,30p'` and `grep -n` on `TASK/ladiaria_news.py` (283 lines); `awk` with real line numbers over the row at `SFI/benchmarks.py:9251-9333`; `grep -n '"ladiaria_news": TaskReplayCasesSpec' -A14 SFI/prepare.py` (`:2510-2524`); `grep -n ladiaria -A11 SFI/answer_formats/_judged.py` (`:180-191`); `grep -n "^def test_\|^async def test_"` on the test file; `grep -n` on the spec's §4 table (`:82-87`). `SFI/judge_redraw.py:38` is from the second pass; that file is not in the working tree's change list.
11. `… python scripts/fidelity_check.py` → `ladiaria_news  stale  fingerprint 6b6276a6f70a697d → 9aad10566a1b42bb  not-comparable  2026-12-14` (the calling session's copy of the second-pass record); totals `46 fresh 57 stale 2 no record 0 orphan record`.
12. File state, sha256 prefixes, equal at the start and end of the pass: `ladiaria_news.py 2b7e625521d6`, `prompts.py 895816db3b9f`, `README.md 1337cfd29043`, `benchmarks.py 759b1830cd69`, `prepare.py 22294f14dd0f`, `test_local_task_ladiaria_news.py 1344037da07d`, spec `63000a1076b3`, `_judged.py ba63783ca205`, `__init__.py 5303607782aa`. `git status --porcelain` → 20 lines (see the checklist); HEAD `19f8e9f0f`; `rm -rf "$SCRATCH"` → gone.

## Recommended paid runs

None can change the verdict: D1 has no reference to bound against. These would qualify D2 and D3, all with the pinned judge `openrouter/openai/gpt-5.4`:

- **Choice items, judge against key (D3).** For each of the 19 choice Cases, five pre-written replies (the key's letter; the key's text; a wrong letter; two letters; a decline): 95 judge calls, each with a known right mark. On the 11 `find_false_statement` Cases the Judge is shown the *false* statement under the label "Correct option" (`TASK/prompts.py:140`); this run shows whether that label confuses it.
- **fill_in_blank, judge against string match (D3).** The 4 Cases with six replies each: the reference verbatim; the whole sentence with the blank filled; the reference without accents or article; a narrower or broader value ("siglo XX" for "segunda mitad del siglo XX", "setiembre de 2026" for "29 de setiembre de 2026"); two alternatives; a wrong value. 24 calls, each with a known right mark under the rule as written.
- **explanation (D2).** The 1 Case with a reply holding the key facts but not every detail, and one with a key fact wrong: 2 calls.
- **Human agreement.** A human check of the Judge's verdicts on one full run (69 Cases), chiefly the 14 abstain and 11 reject-premise Cases, where a closed-book Candidate's "I have no access to that article" must be told from a real correction.

## Upstream notes

- **No harness, no paper, no recorded replies.** `references.paper` points at the card at the pinned commit and `references.original_harness` at the dataset tree, as the row does (`SFI/benchmarks.py:9315-9318`). inspect_evals is not involved; its pin and inspect_ai's record the installed versions only.
- **The card mixes languages.** It says `Language: es` (`hub:README.md:27`), but the task stems of three types are English: "One of the following three statements is FALSE. Identify which one.", "Fill in the blank: …", "Explain this at a middle-school level with clear cause and effect.\n\nTopic: …". The Candidate sees them as written on both sides; bound 0.
- **The card does not define "match" for a fill-in.** "The filled-in text must match `reference_answer`" (`hub:README.md:40`) names no normalisation. Ours lets case, accents, articles and punctuation differ (`TASK/prompts.py:59`); a strict string comparison would not. Counted inside D3.
- **The card's scoring table was written for a run with the archive.** "A plausible question the archive holds no answer to" (`hub:README.md:45`) is scored the same way closed-book, where a Candidate may decline every item and score 14/69 = 0.2029 (Checks 7). The row says so (`SFI/benchmarks.py:9271`).
- **The pin is today's `main`** (Checks 3); the dataset changed three times on 2026-12-10.
- **The Candidate prompt is provisional.** When the owner's prompt lands the fingerprint moves and this record goes `stale`; audit again then.
