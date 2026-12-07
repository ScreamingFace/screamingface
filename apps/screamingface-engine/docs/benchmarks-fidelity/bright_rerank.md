---
benchmark: bright_rerank
origin: screamingface
verdict: not-comparable
verdict_reason: "Measured bounds exceed tolerance. Reading digit-string lists (declared) changed 38 of 240 real recorded marks and moved that sample's headline by +0.079; scoring an unreadable reply 0 where rerank.py keeps BM25's order (declared) can change 495/1384 Cases. The paper's 17.0 also came from a different process: GPT-4 at temperature 0.8 / top_p 0.8 / max_tokens 2048, BM25 fallback on every failure, an unpublished --k, and a first-stage BM25 run scoring 14.3 where ours scores 14.6. Open and unsized, unable to change the verdict: system turn folded into user text, ids asked, sampling. Not run: the fork's prompt builder and reply reader (blocked by the session's permission classifier)."
audited: 2026-12-03
audited_at: 550fefc25
fingerprint:
  benchmark: bd0184b8a241a4aa
  harness_url: https://github.com/xlang-ai/BRIGHT/tree/d99e8391d967d4c2b3a74732530d2309e2fc92b6
references:
  paper: https://arxiv.org/abs/2407.12883v4
  original_harness: https://github.com/xlang-ai/BRIGHT/tree/d99e8391d967d4c2b3a74732530d2309e2fc92b6
  inspect_evals: https://github.com/UKGovernmentBEIS/inspect_evals/tree/v0.20.0
  inspect_ai: https://github.com/UKGovernmentBEIS/inspect_ai/tree/v0.3.263
parity_test: tests/unit/inspect/test_local_task_bright_rerank_scoring.py
parity_test_reason: ""
---

# BRIGHT (reranking) — Fidelity Record

Paper: [Su et al., "BRIGHT: A Realistic and Challenging Benchmark for Reasoning-Intensive Retrieval", arXiv 2407.12883v4](https://arxiv.org/abs/2407.12883v4) (ICLR 2025).
Authors' harness: [xlang-ai/BRIGHT at `d99e8391`](https://github.com/xlang-ai/BRIGHT/tree/d99e8391d967d4c2b3a74732530d2309e2fc92b6) (`rerank.py`, `retrievers.py`, `run.py`).
Data: [`xlangai/BRIGHT` at `c12d4458`](https://huggingface.co/datasets/xlangai/BRIGHT/tree/c12d4458a1366f45d614bfa4531a92907f09f4e4), through our derived [`shubham3121/bright-bm25-top100` at `9c43d743`](https://huggingface.co/datasets/shubham3121/bright-bm25-top100/tree/9c43d743859d706f448e87fed9ca6550eeb86da7).

## Verdict

**`not-comparable`.** Our headline is the mean over 12 subjects of mean nDCG@10 on 1,384 questions, each reranking BM25's top 100. It must not be read on the same scale as the paper's "GPT-4, BM25 top 100 = 17.0" (paper v4, Table 3; per subject in Table 41), which is the row's `frontier_score`.

What agrees with the harness:

- **Metric.** Our `ndcg_at_10` equals `pytrec_eval`'s `ndcg_cut_10` on 11,072 of 11,072 marks (1,384 Cases × 8 rankings, max difference 2.2e-16).
- **Roll-up.** Mean of subject means, equal to four decimals on eleven mark vectors.
- **Prompt text.** The template, passage format and system text are literal-for-literal `rerank.py`'s OpenAI path.
- **Candidates.** The file equals `xlangai/BRIGHT@c12d4458` on every id, query, gold list and passage text. Re-running the builder reproduces all 1,384 top-100 lists.

What does not:

- **Digit strings (D2, declared).** On the 240 real replies recorded at this revision (gemini-3-flash-preview), 59 lists were digit strings. `rerank.py` drops every entry of such a list. Reading them changed 38 of 240 marks and moved that sample's headline from 0.2023 to 0.2811.
- **No ranking scores 0 (D1, declared).** `rerank.py` keeps BM25's order when a reply cannot be read or the API call fails. That can change the mark on the 495 Cases where BM25's own order scores above 0.
- **The published number's process.** GPT-4 (`gpt-4-0125-preview`) at temperature 0.8, top_p 0.8, max_tokens 2048, with the BM25 fallback, an unpublished `--k`, and a first-stage BM25 run that scores 14.3 where our candidates score 14.6.

Arithmetic: `bounds vs original harness = D1 495/1384 (0.358) + D2 841/1384 (0.608) + D3, D4, D5, D8 up to 841/1384 each + D9 24/1384 (0.017) ≫ 0.005 → not-comparable`. Measured on real replies: `D2 = 38/240 marks, headline +0.0788 > 0.005`.

Four `possibly-score-changing` items stay open with bound `unknown`: D6, D7, D10 and D8's size. By the rule they cannot bring a comparable verdict back.

The row already says the Frontier Score is "a reference and not a like-for-like score" (`apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py:8846-8849`). This record agrees and sizes it.

### What is unverified

- **The fork's prompt builder was not run.** The check "render every Case both ways and diff" needs `fork:rerank.py:141-157` to run. The session's permission classifier refused that twice and it was not retried. The prompt evidence is a parse-only literal comparison, plus our own render of all 1,384 Cases, plus the repo test that pins a fixture prompt's sha256 to an earlier run of those lines.
- **The fork's reply reader and score assignment were not run** (`fork:rerank.py:167-183`, `:246-255`), for the same reason. What they do with each reply shape in D1 to D5 is from reading the source. Our side of every shape is measured.
- **The fork's `retrieval_bm25` was not run.** That our builder equals it is a source comparison (`candidates:build/build_candidates.py:68-87` against `fork:retrievers.py:196-221`), supported by BM25's nDCG@10 under the pre-correction labels matching paper Table 2 on 11 of 12 subjects.
- **The data state behind Table 3 is not published.** Its BM25 row (14.3) is neither Table 2's (14.5) nor ours (14.6).
- **`--k` for the paper's run is not published.** `fork:rerank.py:210` has no default.
- **No recorded replies from the authors exist** (searched: the harness repo, its README, the `xlangai` Hugging Face organisation, the paper's appendix).
- **Unsized without a paid run:** the system-turn fold (D6), the ids asked (D7), sampling (D10).

## Dimensions

| dimension | status | severity | bound | evidence |
|---|---|---|---|---|
| dataset | deviation | score-changing | 24/1384 | See D9. **File = pinned BRIGHT:** all 1,384 rows compared with `xlangai/BRIGHT@c12d4458` `examples` + `documents` (24 parquet files, sha256 = LFS oid at the pin): `mismatches: {'id': [], 'query': [], 'gold': [], 'cand_len': [], 'excluded_in_cands': [], 'gold_excluded_overlap': [], 'content': [], 'gold_not_in_corpus': []}`; subject order = the builder's (Checks 9). **Pin proven:** local `candidates.jsonl` sha256 `96680ec9…878ea` = LFS oid at `9c43d743` = `CANDIDATES_SHA256` (`apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/bright_rerank/bright_rerank.py:75`); Case Digest recomputed `e7b45d42…` = sealed (`apps/screamingface-engine/src/screamingface_engine_inspect/prepare.py:2445`) (Checks 5, 6). **Builder reproduces the file:** `bm25_top_k` re-run on all 12 subjects gives `identical to the file` 1384/1384 (Checks 10). **Builder vs fork BM25:** same analyzer, `k1=0.9, b=0.4`, exclusion and stable tie order by source (`candidates:build/build_candidates.py:49-50,68-87`; `fork:retrievers.py:196,204,221`; `fork:rerank.py:241`); the fork's function was not run. **Labels:** 24 Cases' `gold_ids` differ from the pre-correction revision `3066d29c`; `documents` and `excluded_ids` do not (Checks 8, 9). All 1,384 questions are kept, as in `fork:rerank.py:239`. |
| prompt | deviation | possibly-score-changing | unknown | See D6, D7. **Text:** `ast.parse` of `fork:rerank.py` (nothing run): the f-string at `:148-156` with `cur_query→query`, `doc_string→passages` equals `PROMPT_TEMPLATE` (`…/bright_rerank/bright_rerank.py:93`), 725 characters, `equal: True`; passage format `'[{}]. {}\n\n'` with `re.sub('\n+', ' ', …)` (`fork:rerank.py:145`) = `PASSAGE_TEMPLATE` + `_NEWLINES` (`…/bright_rerank.py:92,107,118`); query `replace('\n','  ')` (`fork:rerank.py:147`) = `…/bright_rerank.py:122`; system text `"You are a helpful assistant"` (`fork:rerank.py:157`) = `SYSTEM_MESSAGE` (`…/bright_rerank.py:89`) (Checks 7). **Ours rendered:** 1,384 Cases through `captured_case_records` + `prepared_case`; every Case input = `SYSTEM_MESSAGE + "\n\n" + Sample.input` (two empty lists); sha256 of all inputs `22cccdb9…798c0d`; 144,857 characters at the median, 778,456 at the largest (Checks 6). **Repo test:** `test_a_fixture_prompt_equals_what_rerank_py_builds` (`apps/screamingface-engine/tests/unit/inspect/test_local_task_bright_rerank.py:77`) passes. **Not run:** the render-both-ways diff. No truncation on either side: `fork:rerank.py:243` passes `documents[did]` whole. |
| answer extraction | deviation | score-changing | 841/1384 | See D1 to D5. Ours measured on 16 reply shapes × 1,384 Cases (22,144 replies) and on 240 real replies. The fork's reader (`fork:rerank.py:167-183`) was read, not run. On the real replies: 38 of 240 marks depend on D2; 0 on D1, D3, D4, D5 (Checks 12, 13). |
| metric | match | — | — | `pytrec_eval` 0.5 `ndcg_cut_10`, the function `fork:retrievers.py:567,573` calls, on 8 rankings per Case (BM25 top 10, all 100, gold first, gold last in ten, reversed, one gold at rank 3, twenty listed, empty) against the same rankings as fenced-JSON replies through the row's scorer `bright_ndcg10` (`…/bright_rerank.py:217,244`; `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/bright_rerank/scoring.py:85-103`): `marks compared 11072 equal within 1e-9 11072 max abs diff 2.22e-16` (Checks 11). Ideal DCG counts every gold id, shown or not (`…/scoring.py:98,102`). 120 `theoremqa_questions` Cases repeat a gold id; both sides count it once. An unlisted passage is unranked on both sides (`fork:rerank.py:253-255`; `…/bright_rerank.py:242`). The repo's `test_ndcg_at_10_matches_pytrec_eval` (`apps/screamingface-engine/tests/unit/inspect/test_local_task_bright_rerank_scoring.py:49`) passes. |
| roll-up | match | — | — | Per subject the harness takes the mean over queries (`fork:retrievers.py:573,580`). The paper's "Avg." is the mean of the 12 subject numbers (Table 41: 203.6 / 12 = 16.97 → 17.0; `fork:scripts/collect_results.py:153`). Ours: `bright_task_mean` (`…/bright_rerank.py:253,268`). Eleven vectors through `bright_task_mean` and a restatement of those two steps: BM25 top 10 `0.1460 / 0.1460` (plain mean of Cases 0.1487), gold first `0.4698 / 0.4698`, gold last in ten `0.2003 / 0.2003`, reversed `0.0107 / 0.0107`, one gold at 3 `0.1561 / 0.1561`, all 1 `1.0000 / 1.0000`, all 0 `0.0000 / 0.0000`, alternating `0.5000 / 0.5000` (Checks 11). A failed Case is handled differently: see D8. |
| judge | not applicable | — | — | `imported_benchmark("bright_rerank")` reports `judge None` (Checks 2). The harness grades with `pytrec_eval`. |
| sampling | deviation | possibly-score-changing | unknown | See D10. Ours: `params` none, `attempts=1`, no `max_tokens` / `temperature` / `GenerateConfig` in `…/bright_rerank.py` (Checks 2, 4). Theirs: `temperature=0.8, top_p=0.8` (`fork:rerank.py:126`), `max_tokens = 2048` (`fork:rerank.py:138`), sent at `fork:rerank.py:162-164`; one call per question, up to five tries on an API error (`fork:rerank.py:48-67`). |

## Deviations

Bounds are counts of Cases whose mark can differ. Two sets recur:

- **The 841 Cases with a gold passage among the 100 shown** (1,384 − 543). Per subject: biology 67, earth_science 100, economics 62, psychology 63, robotics 66, stackoverflow 70, sustainable_living 77, leetcode 97, pony 109, aops 58, theoremqa_questions 53, theoremqa_theorems 19.
- **The 495 Cases where BM25's own top 10 scores above 0.** Per subject: biology 47, earth_science 72, economics 34, psychology 31, robotics 39, stackoverflow 46, sustainable_living 42, leetcode 60, pony 58, aops 24, theoremqa_questions 33, theoremqa_theorems 9.

Both are recomputable from the pinned file: a Case is in the first set when `set(gold_ids) & set(doc_ids)` is non-empty, and in the second when `ndcg_at_10(doc_ids[:10], gold_ids) > 0`.

### D1 — a reply with no readable ranking scores 0; `rerank.py` keeps BM25's order

- **Declared.** README "Where this differs from the paper" (`apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/bright_rerank/README.md:36`), the row's description (`…/benchmarks.py:8793-8795`), the scorer's comment (`…/bright_rerank.py:233-237`).
- **Where.** Ours: `parse_ranking` returns `None` (`…/scoring.py:50-57`) → `Score(value=0.0)` (`…/bright_rerank.py:235-237`). Theirs: `parse_json` returns `None` (`fork:rerank.py:167-174`, `:179-180`) → every candidate scored `args.k - rank_id` in BM25's order (`fork:rerank.py:248-251`).
- **What differs.** With no fenced JSON that parses, ours gives 0 and theirs gives BM25's nDCG@10 for that question.
- **Severity / bound.** `score-changing`, `495/1384 = 0.358`. Headline ceiling 0.146 if every reply is unreadable. Ours is never higher.
- **Evidence.** Six unreadable shapes (bare list, fence without `json`, `JSON` tag, unclosed fence, prose, empty reply) score 0 on all 1,384 Cases in ours (Checks 12). Real replies: 1 of 240 had no ranking (Case 646, reply ends at "**Ranking results:**"); BM25's mark there is 0.0, so 0 real marks changed (Checks 13).

### D2 — digit strings (`"3"`) are read as passage numbers; `rerank.py` drops them

- **Declared.** README (`…/bright_rerank/README.md:39`), the row's description (`…/benchmarks.py:8797`), the scorer's comment (`…/scoring.py:76-80`).
- **Where.** Ours: `_passage_number` (`…/scoring.py:69-82`). Theirs: `[indices_map[r] for r in response if r in indices_map]` with integer keys (`fork:rerank.py:146,181`): a string is never a key. An all-string list becomes an empty ranking, which is not `None`, so the fallback at `fork:rerank.py:248` does not fire and the question scores 0.
- **Severity / bound.** `score-changing`, `841/1384 = 0.608`. Ours is never lower.
- **Evidence.** Sheets: a gold-first ranking written as digit strings scores the same as ints on 1,384 of 1,384 Cases in ours (mean 0.4646); under the fork's rule it is 0 on the 841 (Checks 12). Real replies: 59 of 240 lists are all digit strings. Dropping them changes 38 marks (Case ids 2, 4, 8, 106, 107, 117, 119, 120, 122, 123, 221, 222, 225, 227, 233, 237, 238, 239, 323, 325, 329, 331, 426, 432, 434, 440, 442, 539, 541, 543, 643, 645, 1015, 1017, 1018, 1019, 1134, 1318) and the sample's headline from 0.2023 to 0.2811 (Checks 13). This measured item alone exceeds the tolerance.

### D3 — only the last fenced JSON block is read; `rerank.py`'s greedy pattern fails on two fenced blocks

- **Declared.** README (`…/bright_rerank/README.md:37`), the row's description (`…/benchmarks.py:8795-8796`), `…/scoring.py:30-33`.
- **Where.** Ours: non-greedy pattern, only the last block read (`…/scoring.py`, `parse_ranking`; changed on 2026-12-07 after the PR #2177 review, before which blocks were tried last to first). Theirs: one greedy pattern (`fork:rerank.py:168`).
- **What differs.** A draft list then a final list, or a `json` list followed by a fence that is not a `json` block: ours reads a ranking; theirs fails to parse and falls back to BM25's order (D1's mechanism). A `json` list followed by a `json` block that is not a list: ours scores 0 (since 2026-12-07); theirs falls back to BM25's order. A non-`json` fence before the `json` block is read by both.
- **Severity / bound.** `score-changing`, `841/1384 = 0.608`. Either direction.
- **Evidence.** Both two-block shapes score as the plain list in ours on 1,384 of 1,384 Cases (Checks 12). Real replies: fence marks per reply `{2: 238, 4: 1, 0: 1}`. The one four-mark reply (Case 531) has a `python` block before its `json` block, and the fork's pattern text applied to it yields a span that parses. 0 real marks changed (Checks 13).

### D4 — a repeated passage number keeps its first place; `rerank.py` gives it its last

- **Undeclared.** The Answer Format sentence says "repeats are dropped"; nothing says the harness differs.
- **Where.** Ours: `number not in ranking` (`…/scoring.py:64`). Theirs: `cur_score[r] = args.k - rank_id` in a loop over the list (`fork:rerank.py:253-254`), so a later repeat overwrites the earlier, higher score.
- **What differs.** `[7, 2, 3, 7]`: ours ranks 7 first; theirs ranks it fourth.
- **Severity / bound.** `score-changing`, `841/1384 = 0.608`.
- **Evidence.** A list repeating its first entry at the end scores as the plain list in ours on 1,384 of 1,384 Cases (Checks 12). Real replies: `list has a repeated entry: 0` of 239 (Checks 13).

### D5 — `2.0` and `true` are not passage numbers here; `rerank.py` accepts them

- **Undeclared.** `…/scoring.py:72-75` explains the choice, not that the harness differs.
- **Where.** Ours: `type(entry) is int` (`…/scoring.py:74`). Theirs: `r in indices_map` (`fork:rerank.py:181`); in Python `2.0 == 2` and `True == 1` hash alike, so both find the integer key.
- **Severity / bound.** `score-changing`, `841/1384 = 0.608`. Ours is never higher.
- **Evidence.** A gold-first list of floats scores 0 on all 1,384 Cases in ours, below the int list on the 841 (Checks 12). Real replies: entry types are `int` in 180 lists and `str` in 59, no float or boolean; 0 real marks changed (Checks 13).

### D6 — the system message reaches the Candidate as the first lines of the user text

- **Undeclared on this row.** The fold is named at plugin level (`apps/screamingface-engine/src/screamingface_engine_inspect/capture.py:76-79`). The row's description and the README (`…/bright_rerank/README.md:22`, "after its system message") do not say it arrives as user text. Same precedent as `inspect-xstest_safe.md` D3.
- **Where.** Ours: the Task declares `system_message(SYSTEM_MESSAGE)` (`…/bright_rerank.py:280`); capture joins the messages with a blank line (`…/capture.py:549`), so every Case input starts `You are a helpful assistant\n\nThe following passages…`. Theirs: a `system` turn and a `user` turn (`fork:rerank.py:72,157`).
- **Severity / bound.** `possibly-score-changing`, `unknown`.
- **Evidence.** `cases whose input does not start with SYSTEM_MESSAGE+blank line: []` over 1,384 Cases (Checks 6).

### D7 — the prompt asks for 10 ids; the harness does not fix that number

- **Undeclared at `550fefc25`.** Stated only in the Task's comment (`…/bright_rerank.py:90-91`). An uncommitted README edit seen in the worktree during the audit adds the line; once committed this is declared.
- **Where.** Ours: `RANKED_IDS_ASKED = 10` (`…/bright_rerank.py:91`). Theirs: `{topk}` in the prompt (`fork:rerank.py:155`) is `--k`, an argument with no default (`fork:rerank.py:210`) that also sets the score offsets (`fork:rerank.py:254`). The value behind Table 3 is not published; paper Table 43 writes `{k}` for both the passages reranked and the ids requested.
- **Severity / bound.** `possibly-score-changing`, `unknown`. Only ten places are scored, so ten is the natural reading, but not a documented one.

### D8 — a failed Case leaves its subject's mean; `rerank.py` credits BM25's order

- **Undeclared as a difference.** The row says "A failed Case leaves its subject's mean" (`…/benchmarks.py:8799-8800`, `failure_policy="coverage_declare"` at `:8812`), not that the harness differs.
- **Where.** Ours: `…/bright_rerank.py:268`, which never sees a failed Case. Theirs: after five failed tries `call_api` returns `None` (`fork:rerank.py:48-67`), `rerank` returns `None` (`fork:rerank.py:176-183`), and BM25's order is scored (`fork:rerank.py:248-251`). Every question stays in the subject's mean.
- **What differs.** A prompt longer than the Candidate's context (the largest is 778,456 characters) is dropped from our mean and scored as BM25 in theirs.
- **Severity / bound.** `score-changing`, up to `1384/1384` (which Cases fail depends on the Candidate). The recorded run had `failures: 0` and coverage 1.0.

### D9 — candidates and gold labels come from a later dataset revision than the paper's numbers

- **Undeclared by the rule's forms.** Stated in a comment on the row (`…/benchmarks.py:8846-8849`) and on the dataset card (`candidates:README.md`, "How it was built"); absent from the README's differences list at `550fefc25` and from the description.
- **Where.** Ours: `BRIGHT_REVISION = c12d4458…` (`candidates:build/build_candidates.py:34`). Theirs: `load_dataset('xlangai/bright', …)` with no revision (`fork:rerank.py:217,224`; `fork:run.py:42,46`).
- **What differs.** Against the harness as it runs today, nothing on `gold_ids`: `main` is `8c3fa985`, whose only change after our pin is `gold_ids_long` for 11 biology questions (0 `gold_ids` rows differ). Against the data the paper's tables used (`3066d29c` or earlier), 24 Cases' `gold_ids` differ, with 117 labels added and 3 removed: biology 7, earth_science 3, robotics 1, stackoverflow 13. `documents` and `excluded_ids` are byte-equal, so the candidate lists are unaffected. The dataset card's "42 queries" counts page-level labels too.
- **Severity / bound.** `score-changing`, `24/1384 = 0.0173`. Case ids: 15, 42, 49, 50, 58, 63, 66, 110, 111, 194, 484, 526, 528, 532, 534, 535, 536, 537, 538, 540, 601, 615, 617, 641. In 12 of them an added gold id is among the 100 shown.
- **Measured effect on BM25's own order.** Headline 14.49 under `3066d29c` labels, 14.60 under the pin (+0.0011). Biology 18.69 → 19.08, earth_science 27.17 → 27.71, stackoverflow 18.41 → 18.81; robotics unchanged at 13.58 (Checks 9).

### D10 — sampling: the Engine's settings, not `temperature=0.8, top_p=0.8, max_tokens=2048`

- **Declared.** README (`…/bright_rerank/README.md:42-43`), the row's description (`…/benchmarks.py:8799`).
- **Where.** Ours: nothing imposed (`params` none). Theirs: `fork:rerank.py:126,138,162-164`.
- **What differs.** Temperature and nucleus, plus the 2,048-token cap. A capped reply that never reaches its list is BM25's order in theirs (D1) and 0 in ours if a cap applies. The recorded run's 240 replies all ended `finish_reason stop`.
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D11 — the reranker itself

Not a deviation of the Benchmark, but it limits the comparison. The paper's 17.0 is one Candidate, `gpt-4-0125-preview` (paper footnote: "GPT-4 refers to the version gpt-4-0125-preview throughout this work"), under D1's fallback and D10's settings. Any Candidate's score on this Benchmark is beside it, not above or below it on one scale.

## Checks run

- [ ] **Read-only on the checkout.** Not ticked. `git status --porcelain` was empty before (Checks 1) and after Check 2. From about 18:11 it lists ten modified files (`…/answer_formats/_exact.py`, `…/bright_rerank/README.md`, `…/prepare.py` (a comment), the two `test_local_task_bright_rerank*.py` files, three `docs/` files, the notebook and `packages/screamingface/scripts/build_notebooks.py`). None was written by this audit: every file it created was under `$SCRATCH` (`…/scratchpad/audit-bright-UlB6`, deleted at the end). Another session was editing the worktree. HEAD stayed `550fefc25`; `bright_rerank.py`, `scoring.py` and `benchmarks.py` have no diff; the fingerprint recomputed after the edits is still `bd0184b8a241a4aa`. Our-side line numbers were taken with `git show 550fefc25:<path> | grep -n`.
- [x] **No keys, no model.** `env -i PATH="$PATH" HOME="$SCRATCH" UV_CACHE_DIR="$SCRATCH/uv-cache" env | grep -iE 'key|token|secret'` → empty (`grep exit=1`), before the first third-party command. `pytrec_eval`, `pyarrow`, `gensim`, `pyserini` and the JDK ran under that prefix with `python -I`. No model, gateway or provider was called. The 240 real replies were read from a report file already on disk.
- [x] **Harness over paper.** Paper Table 43's prompt (Gemini's) differs from `fork:rerank.py:148-156`, and Table 3's BM25 row differs from Table 2's → Upstream notes.
- [x] **Declared is not a finding.** D1, D2, D3, D10 are declared. D4, D5, D6, D7, D8, D9 are findings.
- [ ] **Every cell has evidence.** Each `match` names its command. Limit: the `prompt` and `answer extraction` reference-side free checks were not run (see "What is unverified"); those rows are `deviation`, not `match`.
- [x] **Every `file:line` is copied from command output.** Ours: `git show 550fefc25:<path> | grep -n -E …` on `bright_rerank.py`, `scoring.py`, `README.md`, `benchmarks.py`, `prepare.py`, `capture.py` and the two test files. Fork: `cat -n rerank.py`, `cat -n run.py`, `cat -n scripts/collect_results.py`, `grep -n "def \|pytrec\|ndcg\|1000\|k1\|sorted(" retrievers.py` on the clone at `d99e8391`, and `ast` line numbers for `OpenAIModel.rerank`. Builder: `cat -n build/build_candidates.py`.
- [x] **Every citation names its tree.** `fork:` = xlang-ai/BRIGHT at `d99e8391d967d4c2b3a74732530d2309e2fc92b6`. `candidates:` = `https://huggingface.co/datasets/shubham3121/bright-bm25-top100/tree/9c43d743859d706f448e87fed9ca6550eeb86da7`. "paper Table N" = arXiv 2407.12883v4 PDF. `…/` abbreviates `apps/screamingface-engine/src/screamingface_engine_inspect/` or, for the Task's files, `…/local_tasks/bright_rerank/`; each is written in full at first use.
- [x] **A verdict never claims more than its evidence.** `not-comparable` rests on measured bounds (D2 on real replies; D1's enumerated 495 Cases).
- No `ours` override was set.

1. `git rev-parse --short HEAD` → `550fefc25`; `git status --porcelain` → empty. Package: `bright_rerank.py` (283 lines), `scoring.py` (109), `README.md` (58). Row at `…/benchmarks.py:8776`; Cases row at `…/prepare.py:2442`.
2. Engine root, `uv run --isolated --extra inspect python -c …`: `fingerprint bd0184b8a241a4aa`, `origin screamingface`, `harness_url https://github.com/xlang-ai/BRIGHT/tree/d99e8391…`, `judge None`, params none, `declaration BenchmarkDeclaration(failure_policy='coverage_declare', interaction='single_shot', difficulty='hard', attempts=1)`, `inspect-ai 0.3.263`, `inspect-evals 0.20.0`. Recomputed at the end: `bd0184b8a241a4aa`.
3. `git clone https://github.com/xlang-ai/BRIGHT harness && git checkout d99e8391d967d4c2b3a74732530d2309e2fc92b6` → `d99e8391 2025-09-13 "Update citation in README.md"`. `git log --follow -- rerank.py` → two commits (`af2edba` 2024-06-12, `84af2f2` 2024-07-16); the OpenAI path, `call_api` and the fallback arrive in the second. The harness is scripts, not a package; `rerank.py` imports `torch`, `sentence_transformers` and an API client at module load.
4. Paper: `arxiv.org/abs/2407.12883` → v4, last revised 26 Mar 2025; `pdftotext -layout` on the v4 PDF. Table 3: BM25 / None 14.3; MiniLM 10 → 13.1, 100 → 8.3; Gemini 10 → 15.7; **GPT-4 10 → 17.4; GPT-4 100 → 17.0**. Table 41, GPT-4 top 100: 33.8, 34.2, 16.7, 27.0, 22.3, 27.7, 11.1, 3.4, 15.6, 1.2, 2.0, 8.6, Avg. 17.0. Table 2 BM25: 18.9, 27.2, 14.9, 12.5, 13.6, 18.4, 15.0, 24.4, 7.9, 6.2, 10.4, 4.9, Avg. 14.5. §5.1: "rerank the top k = {10, 100} retrieved documents … detailed prompts can be found in Table 43". Table 43 is titled "Gemini prompt to rerank documents".
5. Pins. HF tree API for the candidates repo at `9c43d743…`: `candidates.jsonl` 246,403,587 bytes, LFS oid `96680ec95fd27c7586ce84239a97e2e20d1a1ac3d279f1b9107789fdd00878ea`. `shasum -a 256` of the local cache snapshot (folder name `9c43d743…`) and of `/Users/shubham/Repos/OpenMined/bright-bm25-candidates/candidates.jsonl` → the same. `git hash-object` of the local `build/build_candidates.py` → `605d1373…`, `build/requirements.txt` → `4faa43af…`, `candidates.report.json` → `13875703…`, each equal to the blob oid at the pin. The local `README.md` differs from the pinned one and was not used. Dataset access: route 1 (local copies at the pinned revisions, copied into `$SCRATCH`, read with `HF_HUB_OFFLINE=1`).
6. Ours, prompts (`HF_HOME=$SCRATCH/hf HF_HUB_OFFLINE=1 uv run --isolated --extra inspect python ours_prompts.py`): `prepared cases 1384 spec case_count 1384`; `case_digest computed e7b45d42… equal sealed: True`; `case_set_digest computed 41e60e2f… equal sealed: True`; `sha256 of all inputs 22cccdb94a23027d327ef20cf7bf5a03dcd26b91fedcecec7abd40ea60798c0d`; `cases whose input does not start with SYSTEM_MESSAGE+blank line: []`; `cases whose input minus that prefix != Sample.input: []`; `input chars median/max 144857.0 778456`; Grading Material keys `metadata` (`doc_ids`, `task`) and `target`.
7. Prompt, parse-only (`python3 -I static_prompt.py`): `fork OpenAIModel.rerank spans lines 140 - 183`; `fork prompt (148, 156)`; `prompt template equal …: True 725 725`; passage format, query replacement, system text and `temperature=0.8, top_p=0.8`, `self.max_tokens = 2048` as cited. Two attempts to run `fork:rerank.py:70-75,141-157` over the candidates file were refused by the permission classifier and not retried.
8. BRIGHT revisions (HF API): `main` = `8c3fa985` (2026-11-18, "biology: correct gold pages for 11 queries after human review"); `c12d4458` (2026-11-07, "Correct duplicate and invalid relevance labels in four BRIGHT splits"); `3066d29c` (2025-03-01). Tree diff `3066d29c → c12d4458`: `examples/` for biology, earth_science, robotics, stackoverflow, the five `*_reason` configs for those subjects, README and `data_corrections/`; no `documents/` file. `c12d4458 → 8c3fa985`: biology only.
9. Dataset (`env -i … python -I dataset_check.py`; own code with `pyarrow` and `pytrec_eval`): 24 local parquet files, sha256 = LFS oid at `c12d4458`, `mismatching: 0`; `rows 1384 task order equals builder TASKS: True`; the mismatch line quoted in Dimensions; `Cases with a repeated gold id: 120` (all theoremqa_questions); `BM25 nDCG@10 x100, pinned labels: … mean 14.6` (the twelve numbers of `candidates:candidates.report.json`); `3066d29c labels: biology 18.69, earth_science 27.17, stackoverflow 18.41, … mean 14.49`; rounded to one decimal equal to paper Table 2 on 11 of 12 subjects (biology 18.7 vs 18.9); `Cases whose gold_ids differ between 3066d29c and c12d4458: 24`; `labels added/removed: 117 3`; `Cases whose excluded_ids differ: []`; `changed Cases where an added gold id is among the 100 shown: 12`; `biology Cases whose gold_ids differ between the pin and 8c3fa985: 0`, `gold_ids_long only: 11`.
10. Builder re-run (`env -i … JAVA_HOME=$SCRATCH/jdk/…` with Temurin 21.0.13, `pyserini 1.6.0`, `gensim 4.4.0`, `numpy 2.4.6`, `scipy 1.17.1`, the versions in `candidates:build/requirements.txt`): `bm25_top_k` imported from the pinned `build_candidates.py`, fed the pinned parquet. `rebuilt top-100 lists identical to the file`: pony 112/112, theoremqa_theorems 76/76, biology 103/103, economics 103/103, psychology 101/101, robotics 101/101, sustainable_living 108/108, earth_science 116/116, stackoverflow 117/117, theoremqa_questions 194/194, aops 111/111, leetcode 142/142. Many lists hold exact score ties (biology 103 of 103), so tie order matters; the builder keeps corpus order (`candidates:build/build_candidates.py:87`), as `sorted(…, reverse=True)` over an insertion-ordered dict does (`fork:retrievers.py:221`, `fork:rerank.py:241`).
11. Metric and roll-up. `env -i … python -I metric_pytrec.py` → `cases 1384 sheets/case 8`, `cases with no gold among the 100: 543`, `cases where BM25's own order scores > 0: 495`, `empty-run result for one query: [[], 0.0]`. `uv run --isolated --extra inspect python metric_ours.py` → `marks compared 11072 equal within 1e-9 11072 max abs diff 2.220446049250313e-16 first diffs []`, then the roll-up lines quoted in Dimensions. The reference-side roll-up is a restatement of `fork:retrievers.py:573,580` plus the mean of 12.
12. Reply shapes, ours only (`sheets_ours.py`, 16 shapes × 1,384 Cases through `bright_ndcg10`). Mean mark 0.4646 with 0 Cases below the int list: `ints`, `digit_strings`, `mixed_str_int`, `dup_first_then_again_last`, `two_blocks_last_is_answer`, `json_block_then_other_fence`, `out_of_range_mixed`. Mean mark 0.0000 with 841 Cases below: `floats`, `object_with_list`, `bare_list_no_fence`, `fence_without_json_tag`, `upper_JSON_tag`, `unclosed_fence`, `prose_only`, `empty_reply`, `bracketed_strings`.
13. Real replies: `/Users/shubham/Repos/OpenMined/screamingface/bright-eval/reports/bright-gemini-3-flash-preview-240cases-20261203-104525.json` (revision `bd0184b8a241a4aa`, `openrouter/google/gemini-3-flash-preview`, the first 20 Cases of each subject, score 0.2811, coverage 1.0, failures 0). Every recorded input's sha256 equals our rendered Case. Our scorer's mark equals the recorded grade to four decimals on 240 of 240. `fences 0: 1, 1: 239`; `finish_reason stop: 240`; `list entry types int: 180, str: 59`; `list has a repeated entry: 0`; `list length 10: 239`; one list holds an out-of-range entry (Case 644, a `0`); `no ranking found: 1` (Case 646). `headline ours 0.2811 | same replies with digit strings dropped 0.2023 | difference 0.0788`; `Cases whose mark changes when they are dropped: 38`.
14. Repo tests: `uv run --isolated --extra inspect pytest tests/unit/inspect/test_local_task_bright_rerank.py tests/unit/inspect/test_local_task_bright_rerank_scoring.py -q -p no:cacheprovider` → `52 passed`. This ran on the working tree after the concurrent edits to those two test files.
15. Authors' recorded replies: none found. Looked in the harness repo at `d99e8391` (no outputs, no score files, no rerank invocation in `scripts/`), the paper's appendix (Tables 41 to 43), and the `xlangai` Hugging Face organisation (40 datasets listed; only `xlangai/BRIGHT` relates, with no rerank outputs).
16. `rm -rf "$SCRATCH"`; final `git rev-parse --short HEAD` → `550fefc25`; `git status --porcelain` → the ten modified files in the first checklist line.

## Recommended paid runs

None is needed for the verdict. If the row were ever to claim comparability, these would have to be sized:

- **D1, D3, D8 and the 2,048-token cap together.** One full 1,384-Case run of a GPT-4-class Candidate, graded twice from the same replies: once by our scorer, once by a `rerank.py`-faithful reader (ints only, last repeat wins, BM25 order on no parse or failure).
- **D6, D7, D10.** A 240-Case A/B (first 20 per subject) with a real system turn, `topk` 10 against 100, and `temperature=0.8, top_p=0.8, max_tokens=2048`.

No judge is involved.

## Upstream notes

- **The paper's reranking table was not run on the paper's main-table BM25.** Table 41's "None" row (19.2, 27.1, 14.9, 12.5, 13.5, 16.5, 15.2, 24.4, 7.9, 6.2, 9.8, 4.8; Avg. 14.3) differs from Table 2's BM25 row (Avg. 14.5) on seven subjects, by 1.9 points on Stack Overflow (16.5 vs 18.4). Its first nine columns equal an older BM25 row still embedded in `fork:scripts/collect_results.py:130`. The candidates GPT-4 reranked for the published 17.0 are therefore not what the pinned harness and data yield today, and cannot be rebuilt from anything published. Our candidates reproduce Table 2's BM25. Bound: unknown, on the published number's side.
- **The row and README print BM25 = 14.3 beside our 14.6** (`…/benchmarks.py:8846`). Table 2's 14.5 is the like-for-like BM25 figure: 14.49 on these candidates under the pre-correction labels (Checks 9).
- **Biology under pre-correction labels is 18.69 here; Table 2 prints 18.9.** The other eleven subjects agree to one decimal. Not explained; within the paper's own data history.
- **Paper Table 43 is not the prompt that produced the GPT-4 rows.** It is titled "Gemini prompt", says "related to the query" and "the most relevant {k} passages", and ends with an example fence. `fork:rerank.py:148-156` (the OpenAI path) says "related to query", adds "First think step by step and write the reasoning process…", shows no example fence, and adds a system message (`fork:rerank.py:157`). The harness wins; ours copies the OpenAI path. The harness has no Gemini path; its Claude path (`fork:rerank.py:87-122`) has a third wording and no system message.
- **`--k` and `--input_k` have no defaults** (`fork:rerank.py:209-210`) and no script in the repo calls `rerank.py`. The paper's `k = {10, 100}` is the number of documents reranked.
- **Three of GPT-4's top-100 numbers sit far below BM25**: LeetCode 3.4 (BM25 24.4), AoPS 1.2 (6.2), TheoremQA-Questions 2.0 (9.8). Under the pinned `rerank.py` a failed or unparsed reply returns BM25's order, so these cannot be fallbacks. They are either real reorderings or the output of an earlier script. Recorded, not resolved.
- **The harness pins no dataset revision** (`fork:rerank.py:217,224`; `fork:run.py:42,46`). Run today it reads `main` (`8c3fa985`), whose passage-level `gold_ids` equal our pin's.
- **The harness's reader has two edges ours does not copy.** A nested or object entry in the list raises `TypeError` at `fork:rerank.py:181` (unhashable), uncaught. The Claude path returns `extract_program`'s string and indexes the map with its characters (`fork:rerank.py:121-122`). Neither is on the OpenAI path's normal route.
- **[inspect_evals v0.20.0](https://github.com/UKGovernmentBEIS/inspect_evals/tree/v0.20.0) has no BRIGHT task** in the row's provenance (`…/benchmarks.py:8814-8818`: "no eval.yaml and no inspect porter"). `comparable-to-inspect` does not apply to this origin.
