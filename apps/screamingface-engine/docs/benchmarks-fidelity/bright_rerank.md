---
benchmark: bright_rerank
origin: screamingface
verdict: not-comparable
verdict_reason: "Measured bounds exceed tolerance. On 240 real recorded replies, run through rerank.py's own reader, 38 marks differ (all from reading digit-string lists, declared) and the sample's headline is 0.2811 here against 0.2023 there (+0.079). Scoring an unreadable reply 0 where rerank.py keeps BM25's order (declared) changes 495/1384 Cases on the answer sheets. The paper's 17.0 also came from a different process: GPT-4 at temperature 0.8 / top_p 0.8 / max_tokens 2048, BM25 fallback on every failure, an unpublished --k, and a first-stage BM25 run scoring 14.3 where ours scores 14.6. Open and unsized, unable to change the verdict: system turn folded into user text, ids asked, sampling."
audited: 2026-12-07
audited_at: 62a8e9cca
fingerprint:
  benchmark: 6de5f00f29a931fa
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

**What was audited.** The working tree of branch `OME-2012-bright-rerank-task`. The audit started on an uncommitted tree on top of `f896a0e4c`. During the audit another session committed it as `62a8e9cca`; `git diff f896a0e4c 62a8e9cca | shasum` equals the `git diff | shasum` of the uncommitted tree taken at the start (`9533513731d3…`), so `62a8e9cca` is the tree this record describes. This replaces the 2026-12-03 record (fingerprint `bd0184b8a241a4aa`).

## Verdict

**`not-comparable`.** Our headline is the mean over 12 subjects of mean nDCG@10 on 1,384 questions, each reranking BM25's top 100. It must not be read on the same scale as the paper's "GPT-4, BM25 top 100 = 17.0" (paper v4, Table 3; per subject in Table 41), which is the row's `frontier_score`.

What agrees with the harness, each now checked by running the harness's own lines:

- **Prompt bytes.** `rerank.py`'s `OpenAIModel.rerank` built the prompt for all 1,384 Cases; its user text equals our `Sample.input` on 1,384 of 1,384, and its system text plus a blank line plus its user text equals our Case input on 1,384 of 1,384.
- **Metric.** Our mark equals the harness's (its reader, its score assignment, `pytrec_eval`'s `ndcg_cut_10`) on 11,072 of 11,072 marks (1,384 Cases × 8 rankings, max difference 2.2e-16).
- **Roll-up arithmetic.** Mean of subject means, equal to four decimals on sixteen mark vectors, five of them through the harness's own `calculate_retrieval_metrics`.
- **Candidates.** The file equals `xlangai/BRIGHT@c12d4458` on every id, query, gold list and passage text. The harness's own `retrieval_bm25` reproduces all 1,384 top-100 lists.

What does not:

- **Digit strings (D2, declared).** On the 240 real replies (gemini-3-flash-preview), 59 lists were digit strings. `rerank.py`'s reader returned an empty ranking for each. 38 of 240 marks differ, and that sample's headline is 0.2811 here against 0.2023 there.
- **No ranking scores 0 (D1, declared).** `rerank.py` keeps BM25's order when a reply cannot be read or the API call fails. The mark differs on the 495 Cases where BM25's own order scores above 0.
- **The published number's process.** GPT-4 (`gpt-4-0125-preview`) at temperature 0.8, top_p 0.8, max_tokens 2048, with the BM25 fallback, an unpublished `--k`, and a first-stage BM25 run that scores 14.3 where our candidates score 14.6.

Arithmetic: `bounds vs original harness = D1 495/1384 (0.358) + D2 841/1384 (0.608) + D3, D4, D5, D12 up to 841/1384 each + D8 unbounded + D9 24/1384 (0.017) ≫ 0.005 → not-comparable`. Measured on real replies: `D2 = 38/240 marks, headline +0.0788 > 0.005`.

Three `possibly-score-changing` items stay open with bound `unknown`: D6, D7, D10. By the rule they cannot bring a comparable verdict back.

The row already says the Frontier Score is "a reference and not a like-for-like score" (`apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py:8847-8850`). This record agrees and sizes it.

### After the audit (2026-12-07, by hand, not re-audited)

- The audit ran at fingerprint `75f011db271a7f5d`. The fingerprint above is `6de5f00f29a931fa` because two things changed afterwards, neither of which changes a grade: the comment on the reader's pattern in `…/bright_rerank/scoring.py` was corrected to state D12, and one test was added that pins D12's behaviour (`test_three_backticks_inside_a_string_end_the_block_early`).
- D12 is now declared on the Task card ("How a reply is read"). It is still absent from the row description. The D12 entry below reads as the audit wrote it.

### What changed since the 2026-12-03 record

- **Last-block rule (D3).** The reader now reads only the last fenced `json` block. Between the reader at `f896a0e4c` and the reader now, 0 of 240 real marks change (headline 0.2811 both). On the answer sheets the two readers differ on two shapes only: a list followed by an unparseable `json` block, and a list followed by a `json` object. Both went from the earlier list's mark to 0 on the 841 Cases with a gold passage shown.
- **Nine-digit cap.** No new deviation. `rerank.py` drops every string, so a ten-digit string is dropped on both sides (marks equal on 1,384 of 1,384). A JSON integer of ten digits is out of range on both sides (1,384 of 1,384 equal).
- **Never raises.** No new deviation. A 5,000-digit JSON number and a list nested 100,000 deep now score 0 here; `rerank.py`'s bare `except:` returns `None` for both and keeps BM25's order. That is D1's mechanism and D1's 495 Cases. At `f896a0e4c` these replies raised, which dropped the Case from the mean (D8's mechanism).
- **Declared status.** The four items the old record listed as undeclared (D4, D5, D6, D8) are now on the Task card, as are D7 and D9. One new undeclared item was found (D12).
- **The harness's code was run this time.** The old record's three "not run" items (prompt builder, reply reader and score assignment, `retrieval_bm25`) all ran.

### What is unverified

- **The data state behind Table 3 is not published.** Its BM25 row (14.3) is neither Table 2's (14.5) nor ours (14.6).
- **`--k` for the paper's run is not published.** `fork:rerank.py:210` has no default. The harness was run here with `--k 10 --input_k 100`.
- **No recorded replies from the authors exist** (searched: the harness repo, its README, the `xlangai` Hugging Face organisation, the paper's appendix).
- **Unsized without a paid run:** the system-turn fold (D6), the ids asked (D7), sampling (D10).
- **How the harness's lines were run.** `rerank.py` imports `torch` and `sentence_transformers` at module load and calls the API in its main block, so the module was not imported whole. Its `call_api`, `format_chat` and `OpenAIModel` (lines 48-67, 70-75, 125-183), its main loop (239-259) and its qrels block (265-276) were compiled from the pinned file unedited and run against a stand-in `openai` client that returns a fixed reply. `time.sleep` was a no-op. `retrieval_bm25` and `calculate_retrieval_metrics` were taken from `retrievers.py` likewise.
- **The harness pins no library versions for BM25.** `retrieval_bm25` ran with the builder's pins (`pyserini 1.6.0`, `gensim 4.4.0`, `numpy 2.4.6`, `scipy 1.17.1`).

## Dimensions

`…/` abbreviates `apps/screamingface-engine/src/screamingface_engine_inspect/`; `…/bright_rerank/` is `…/local_tasks/bright_rerank/`.

| dimension | status | severity | bound | evidence |
|---|---|---|---|---|
| dataset | deviation | score-changing | 24/1384 | See D9. **File = pinned BRIGHT:** all 1,384 rows compared with `xlangai/BRIGHT@c12d4458` `examples` + `documents` (24 parquet files, sha256 = LFS oid at the pin, `mismatching 0`): `mismatches: {'id': [], 'query': [], 'gold': [], 'cand_len': [], 'excluded_in_cands': [], 'gold_excluded_overlap': [], 'content': [], 'gold_not_in_corpus': [], 'row_order': [], …}`; subject order = the builder's (Checks 7). **Pin proven:** `candidates.jsonl` sha256 `96680ec9…878ea` = LFS oid at `9c43d743` = `CANDIDATES_SHA256` (`…/bright_rerank/bright_rerank.py:76`); Case Digest recomputed `e7b45d42…` = sealed (`…/prepare.py:2444`) (Checks 5, 6). **The harness's BM25 reproduces the file:** `fork:retrievers.py:196-225` run on all 12 subjects, then `fork:rerank.py:241` with `--input_k 100`: `top-100 lists identical to the file` 1384/1384 (Checks 8). **Labels:** 24 Cases' `gold_ids` differ from the pre-correction revision `3066d29c`; `documents` and `excluded_ids` do not (Checks 7). All 1,384 questions are kept, as in `fork:rerank.py:239`. |
| prompt | deviation | possibly-score-changing | unknown | See D6, D7. **Bytes, both ways:** `fork:rerank.py:140-165` run on every Case; `cases whose fork user prompt sha256 != ours Sample.input: []`; `cases whose fork system text != ours, or system+blank line+user != our Case input: []`; sha256 over all 1,384 folded prompts `22cccdb9…798c0d` on both sides; `message roles: {('system', 'user'): 1384}` (Checks 6, 9). Ours: `PROMPT_TEMPLATE` (`…/bright_rerank/bright_rerank.py:94-107`), `PASSAGE_TEMPLATE` (`:93`), `SYSTEM_MESSAGE` (`:90`), `build_prompt` (`:111-124`). Theirs: `fork:rerank.py:145,147,148-156,157`. No truncation on either side: `fork:rerank.py:243` passes `documents[did]` whole. The repo's `test_a_fixture_prompt_equals_what_rerank_py_builds` (`apps/screamingface-engine/tests/unit/inspect/test_local_task_bright_rerank.py:79`) passes. |
| answer extraction | deviation | score-changing | 841/1384 | See D1 to D5, D12. Both readers run on 39 reply shapes × 1,384 Cases and on 240 real replies. Ours: `parse_ranking` (`…/bright_rerank/scoring.py:40-102`). Theirs: `parse_json` and the map filter (`fork:rerank.py:167-183`), score assignment (`fork:rerank.py:247-255`). Marks equal on 1,384 of 1,384 for eleven shapes (ints, out-of-range mixed, twenty listed, a `python` fence before the `json` list, object, bracketed strings, JSON string, empty list, ten-digit strings, a ten-digit int among ints, a 5,000-digit string among ints). On the real replies 202 of 240 marks are equal; the 38 that differ are all D2 (Checks 10, 12). |
| metric | match | — | — | 8 rankings per Case (BM25 top 10, all 100, gold first, gold last in ten, reversed, one gold at rank 3, twenty listed, empty) as fenced int lists through the row's scorer `bright_ndcg10` (`…/bright_rerank/bright_rerank.py:217-255`; `…/bright_rerank/scoring.py:105-123`) and through `fork:rerank.py:239-259` + `pytrec_eval` 0.5 `ndcg_cut_10` on qrels built by `fork:rerank.py:269-276`: `METRIC marks compared 11072 equal within 1e-9 11072 max abs diff 2.220446049250313e-16 first diffs []` (Checks 11). Ideal DCG counts every gold id, shown or not (`…/bright_rerank/scoring.py:118,122`). 120 `theoremqa_questions` Cases repeat a gold id; both sides count it once. An unlisted passage is unranked on both sides (`fork:rerank.py:253-254`; `…/bright_rerank/bright_rerank.py:248`). The repo's `test_ndcg_at_10_matches_pytrec_eval` (`apps/screamingface-engine/tests/unit/inspect/test_local_task_bright_rerank_scoring.py:49`) passes. |
| roll-up | deviation | score-changing | unbounded | See D8 (which Cases reach the aggregator). **The arithmetic matches.** Theirs: mean over queries per subject (`fork:retrievers.py:573,580`), then the mean of the 12 subject numbers (paper Table 41: 203.6 / 12 = 16.97 → 17.0; `fork:scripts/collect_results.py:153`). Ours: `bright_task_mean` (`…/bright_rerank/bright_rerank.py:258-283`). Through the harness's own `calculate_retrieval_metrics` per subject, then the mean of 12, against `bright_task_mean`: ints `0.4698 / 0.4698`, digit strings `0.0000 / 0.0000`, prose `0.1460 / 0.1460`, repeated entry `0.3067 / 0.3067`, two blocks `0.1460 / 0.1460`. Against a restatement of those two steps: BM25 top 10 `0.1460 / 0.1460` (plain mean of Cases 0.1487), gold first `0.4698 / 0.4698`, gold last in ten `0.2003 / 0.2003`, reversed `0.0107 / 0.0107`, one gold at 3 `0.1561 / 0.1561`, all 1 `1.0000 / 1.0000`, all 0 `0.0000 / 0.0000`, alternating `0.5000 / 0.5000` (Checks 11). `bright_task_mean` now raises on a Case with no `task` (`…/bright_rerank/bright_rerank.py:274-275`); all 1,384 prepared Cases carry `task` and 100 `doc_ids` (Checks 13), so no real Case is affected. |
| judge | not applicable | — | — | `imported_benchmark("bright_rerank")` reports `judge None` (Checks 2). The harness grades with `pytrec_eval`. |
| sampling | deviation | possibly-score-changing | unknown | See D10. Ours: `attempts=1`; the Task's config holds `max_tokens=None top_p=None temperature=None` (Checks 2, 6). Theirs, as sent by the harness's own lines on 1,384 requests: `{"max_tokens": 2048, "model": "gpt-4-0125-preview", "temperature": 0.8, "top_p": 0.8}` (`fork:rerank.py:126,138,158-165`); one call per question, five tries on an API error (`fork:rerank.py:48-67`; `API-failure tries made by call_api: 5`) (Checks 9, 10). |

## Deviations

Bounds are counts of Cases whose mark can differ. Two sets recur:

- **The 841 Cases with a gold passage among the 100 shown** (1,384 − 543). Per subject: biology 67, earth_science 100, economics 62, psychology 63, robotics 66, stackoverflow 70, sustainable_living 77, leetcode 97, pony 109, aops 58, theoremqa_questions 53, theoremqa_theorems 19. On the other 543 every reading scores 0 on both sides.
- **The 495 Cases where BM25's own top 10 scores above 0.** Per subject: biology 47, earth_science 72, economics 34, psychology 31, robotics 39, stackoverflow 46, sustainable_living 42, leetcode 60, pony 58, aops 24, theoremqa_questions 33, theoremqa_theorems 9.

Both are recomputable from the pinned file: a Case is in the first set when `set(gold_ids) & set(doc_ids)` is non-empty, and in the second when BM25's order scores above 0 under `ndcg_cut_10`.

**Declared status.** "Card" is the Task's README, section "Where this differs from the paper" (`…/bright_rerank/README.md:108-138`). "Row" is the description on the catalogue row (`…/benchmarks.py:8793-8801`). The row carries no `# NAMED DEVIATION` comment line and does not link the card; the description names its deviations in its own text.

| | on the card | on the row description |
|---|---|---|
| D1 no ranking scores 0 | yes, `:116` | yes, `:8794-8795` |
| D2 digit strings | yes, `:118` | yes, `:8797-8798` |
| D3 last block | yes, `:117` and `:85-86` | yes, `:8795-8796` |
| D4 repeats keep first place | yes, `:119` | no |
| D5 `2.0` and `true` | yes, `:120` | no |
| D6 system message as user text | yes, `:127` | no |
| D7 ten ids asked | yes, `:128` | no (says ten are asked, not that the harness differs) |
| D8 failed Case | yes, `:129` | our behaviour only, `:8799-8801`; not that the harness scores BM25's order |
| D9 gold labels | yes, `:135` | no (a comment at `:8849-8850`) |
| D10 sampling | yes, `:126` | yes, `:8799` |
| D12 backticks inside a string | no | no |

### D1 — a reply with no readable ranking scores 0; `rerank.py` keeps BM25's order

- **Declared** on the card and the row; also the scorer's comment (`…/bright_rerank/bright_rerank.py:239-240`).
- **Where.** Ours: `parse_ranking` returns `None` (`…/bright_rerank/scoring.py:61-62,65-77`) → `Score(value=0.0)` (`…/bright_rerank/bright_rerank.py:241-247`). Theirs: `parse_json` returns `None` (`fork:rerank.py:167-174`, `:179-180`) → every candidate scored `args.k - rank_id` in BM25's order (`fork:rerank.py:248-251`).
- **What differs.** With no fenced JSON that parses, ours gives 0 and theirs gives BM25's nDCG@10 for that question.
- **Severity / bound.** `score-changing`, `495/1384 = 0.358`. Headline ceiling 0.146 if every reply is unreadable. Ours is never higher.
- **Evidence.** Ten shapes score 0 here and BM25's mark there, differing on exactly the 495: bare list, fence without `json`, `JSON` tag, unclosed fence, prose, empty reply, `json null`, an earlier `json` fence left unclosed, a 5,000-digit JSON number, a list nested 100,000 deep (`ours<fork 495`, `fork==BM25 1384` on each; Checks 10). The last two are new to this mechanism: the harness's bare `except:` (`fork:rerank.py:172-173`) catches the `ValueError` and `RecursionError` that ours now catches at `…/bright_rerank/scoring.py:76`. Real replies: 1 of 240 had no ranking (Case 646); the harness kept BM25's order there, whose mark is 0.0, so 0 real marks differ (Checks 12).

### D2 — digit strings (`"3"`) are read as passage numbers; `rerank.py` drops them

- **Declared** on the card and the row; also `…/bright_rerank/scoring.py:96-99`.
- **Where.** Ours: `_passage_number` (`…/bright_rerank/scoring.py:89-102`), strings of one to nine ASCII digits (`:37`). Theirs: `[indices_map[r] for r in response if r in indices_map]` with integer keys (`fork:rerank.py:146,181`): a string is never a key. An all-string list becomes an empty ranking, which is not `None`, so the fallback at `fork:rerank.py:248` does not fire and the question scores 0.
- **Severity / bound.** `score-changing`, `841/1384 = 0.608`. Either direction: an all-string list is 0 there, so ours is never lower on it; in a mixed list a string read here can push a gold passage past tenth place.
- **Evidence.** Sheets: a gold-first list as digit strings is `ours>fork 841, equal 543`; zero-padded to nine digits the same; alternating strings and ints `ours>fork 472`; a leading string that pushes the gold passage to place 11 `ours<fork 841`. Zero-padded to ten digits: 0 on both sides, equal on 1,384 (Checks 10). Real replies: 59 of 240 lists are all digit strings; the harness's reader returned `fork ranking length 0` for all 59. 38 marks differ, ours higher on all 38 (Case ids 2, 4, 8, 106, 107, 117, 119, 120, 122, 123, 221, 222, 225, 227, 233, 237, 238, 239, 323, 325, 329, 331, 426, 432, 434, 440, 442, 539, 541, 543, 643, 645, 1015, 1017, 1018, 1019, 1134, 1318). Headline 0.2811 here, 0.2023 through the harness's reader and its own `calculate_retrieval_metrics` (Checks 12). This measured item alone exceeds the tolerance.

### D3 — only the last fenced `json` block is read; `rerank.py`'s greedy pattern spans from the first `json` fence to the last fence

- **Declared** on the card and the row; also `…/bright_rerank/scoring.py:30-33,53-55`.
- **Where.** Ours: non-greedy pattern (`…/bright_rerank/scoring.py:34`), `blocks[-1]` only (`:68-72`). Theirs: one greedy pattern (`fork:rerank.py:168`).
- **What differs, by shape (Checks 10):**

  | reply | here | `rerank.py` | marks |
  |---|---|---|---|
  | draft list, then final list | final list | BM25's order | `ours>fork 767, equal 617` |
  | list, then a fence that is not `json` | the list | BM25's order | `ours>fork 767` |
  | list, then a lone trailing fence | the list | BM25's order | `ours>fork 767` |
  | unparseable `json` block, then a list | the list | BM25's order | `ours>fork 767` |
  | list, then an unparseable `json` block | 0 | BM25's order | `ours<fork 495` |
  | list, then a `json` object | 0 | BM25's order | `ours<fork 495` |
  | a `python` fence, then the `json` list | the list | the list | equal 1,384 |

- **Card wording.** "Two fenced blocks … the pattern fails" (`…/bright_rerank/README.md:117`) holds when the second fence follows the `json` block. A non-`json` fence before it is read by both. An earlier `json` fence left unclosed swallows the last block here (0 on 1,384 Cases), though the card says the last block is read.
- **Old reader against new.** The two readers differ only on the fifth and sixth rows: the reader at `f896a0e4c` walked back to the list (mean mark 0.4646); the reader now gives 0 (`new!=old 841` on each). On every other shape `new!=old 0`.
- **Severity / bound.** `score-changing`, `841/1384 = 0.608`. Either direction.
- **Evidence on real replies.** Fence marks per reply `{2: 238, 4: 1, 0: 1}`; our pattern finds one `json` block in 239 and none in 1. `marks that change between the old reader (f896a0e4c) and the new one: 0 []`. The one four-mark reply (Case 531) has a `python` block before its `json` block; both sides read it and mark it 0.0. 0 real marks differ under D3 (Checks 12).

### D4 — a repeated passage number keeps its first place; `rerank.py` gives it its last

- **Declared on the card** (`…/bright_rerank/README.md:119`); absent from the row description.
- **Where.** Ours: `number not in ranking` (`…/bright_rerank/scoring.py:84`). Theirs: `cur_score[r] = args.k - rank_id` in a loop over the list (`fork:rerank.py:253-254`), so a later repeat overwrites the earlier, higher score.
- **Severity / bound.** `score-changing`, `841/1384 = 0.608`.
- **Evidence.** A gold-first list repeating its first entry at the end: mean mark 0.4646 here, 0.3006 there; `ours>fork 813, equal 571` (Checks 10). Real replies: no list has a repeated entry (Checks 12).

### D5 — `2.0` and `true` are not passage numbers here; `rerank.py` accepts them

- **Declared on the card** (`…/bright_rerank/README.md:120`); absent from the row description.
- **Where.** Ours: `type(entry) is int` (`…/bright_rerank/scoring.py:94`). Theirs: `r in indices_map` (`fork:rerank.py:181`); `2.0 == 2` and `True == 1` hash alike, so both find the integer key.
- **Severity / bound.** `score-changing`, `841/1384 = 0.608`. Floats: ours is never higher. `true`: either direction.
- **Evidence.** A gold-first list of floats: 0 here, the int list's mark there; `ours<fork 841`. `true` ahead of a gold-first list: `ours>fork 14`. Nine non-gold numbers then `true`: `ours<fork 188` (Checks 10). Real replies: entry types are `int` in 180 lists and `str` in 59, no float or boolean (Checks 12).

### D6 — the system message reaches the Candidate as the first lines of the user text

- **Declared on the card** (`…/bright_rerank/README.md:127`) and at plugin level (`…/capture.py:75-79`); absent from the row description.
- **Where.** Ours: the Task declares `system_message(SYSTEM_MESSAGE)` (`…/bright_rerank/bright_rerank.py:293`); capture joins the messages with a blank line (`…/capture.py:549`). Theirs: a `system` turn and a `user` turn (`fork:rerank.py:72,157`).
- **Severity / bound.** `possibly-score-changing`, `unknown`.
- **Evidence.** `cases whose input does not start with SYSTEM_MESSAGE+blank line: []` over 1,384 Cases; the harness sent `('system', 'user')` on 1,384 requests (Checks 6, 9).

### D7 — the prompt asks for 10 ids; the harness does not fix that number

- **Declared on the card** (`…/bright_rerank/README.md:128`); the row description says ten are asked, not that the harness differs.
- **Where.** Ours: `RANKED_IDS_ASKED = 10` (`…/bright_rerank/bright_rerank.py:92`). Theirs: `{topk}` in the prompt (`fork:rerank.py:155`) is `--k`, an argument with no default (`fork:rerank.py:210`) that also sets the score offsets (`fork:rerank.py:251,254`). The value behind Table 3 is not published; paper Table 43 writes `{k}` for both.
- **Severity / bound.** `possibly-score-changing`, `unknown`. Only ten places are scored, so ten is the natural reading, but not a documented one.

### D8 — a failed Case leaves its subject's mean; `rerank.py` credits BM25's order

- **Declared on the card** (`…/bright_rerank/README.md:129`). The row description states our behaviour (`…/benchmarks.py:8799-8801`, `failure_policy="coverage_declare"` at `:8813`) but not the harness's.
- **Where.** Ours: `bright_task_mean` never sees a failed Case (`…/bright_rerank/bright_rerank.py:279-281`). Theirs: after five failed tries `call_api` returns `None` (`fork:rerank.py:48-67`), `rerank` returns `None` (`fork:rerank.py:183`), and BM25's order is scored (`fork:rerank.py:248-251`).
- **What differs.** A prompt longer than the Candidate's context (the largest is 778,456 characters) is dropped from our mean and scored as BM25 in theirs.
- **Severity / bound.** `score-changing`, `unbounded`: which Cases fail depends on the Candidate, up to all 1,384.
- **Evidence.** With the stand-in client raising on every call, `fork API-failure mark == BM25's own mark on 1384 of 1384` (Checks 10). The recorded run had `failures 0` and coverage 1.0. A reply can no longer fail a Case through the reader: 0 raises on 51,208 sheet replies and 200,000 random replies (Checks 10, 13).

### D9 — candidates and gold labels come from a later dataset revision than the paper's numbers

- **Declared on the card** (`…/bright_rerank/README.md:135`) and in a comment on the row (`…/benchmarks.py:8849-8850`); absent from the row description.
- **Where.** Ours: `BRIGHT_REVISION = c12d4458…` (`candidates:build/build_candidates.py:34`). Theirs: `load_dataset('xlangai/bright', …)` with no revision (`fork:rerank.py:217,224`; `fork:run.py:42,46`).
- **What differs.** Against the harness as it runs today, nothing on `gold_ids`: `main` is `8c3fa985`, whose only change after our pin is `gold_ids_long` for 11 biology questions (0 `gold_ids` rows differ). Against `3066d29c`, 24 Cases' `gold_ids` differ, with 117 labels added and 3 removed: biology 7, earth_science 3, robotics 1, stackoverflow 13. The 12 `documents` files have equal LFS oids at both revisions and no Case's `excluded_ids` differs, so the candidate lists are unaffected.
- **Severity / bound.** `score-changing`, `24/1384 = 0.0173`. Case ids: 15, 42, 49, 50, 58, 63, 66, 110, 111, 194, 484, 526, 528, 532, 534, 535, 536, 537, 538, 540, 601, 615, 617, 641. In 12 of them an added gold id is among the 100 shown.
- **Measured effect on BM25's own order.** Headline 14.49 under `3066d29c` labels, 14.60 under the pin (+0.0011). Biology 18.69 → 19.08, earth_science 27.17 → 27.71, stackoverflow 18.41 → 18.81; robotics unchanged at 13.58 (Checks 7).

### D10 — sampling: the Engine's settings, not `temperature=0.8, top_p=0.8, max_tokens=2048`

- **Declared** on the card (`…/bright_rerank/README.md:126`) and the row (`…/benchmarks.py:8799`).
- **Where.** Ours: nothing imposed. Theirs: `fork:rerank.py:126,138,158-165`.
- **What differs.** Temperature and nucleus, plus the 2,048-token cap. A capped reply that never reaches its list is BM25's order in theirs (D1) and 0 in ours if a cap applies. The recorded run's 240 replies all ended `finish_reason stop`.
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D11 — the reranker itself

Not a deviation of the Benchmark, but it limits the comparison. The paper's 17.0 is one Candidate, `gpt-4-0125-preview` (paper: "GPT-4 refers to the version gpt-4-0125-preview throughout this work"), under D1's fallback and D10's settings. Any Candidate's score on this Benchmark is beside it, not above or below it on one scale.

### D12 — three backticks inside a JSON string end the block early here; `rerank.py` reads the list

- **Undeclared.** On neither the card nor the row. The comment at `…/bright_rerank/scoring.py:30-32` ("only ever accepts replies their parser rejects") and the spec's §2 give the impression that the non-greedy pattern reads a superset of what the harness reads; it does not.
- **Where.** Ours: the non-greedy pattern stops at the first three backticks after `json` (`…/bright_rerank/scoring.py:34`), so the block is cut inside the string and does not parse → 0. Theirs: the greedy pattern runs to the last fence (`fork:rerank.py:168`), the list parses, and the string entry is dropped by the map filter (`fork:rerank.py:181`).
- **Severity / bound.** `score-changing`, `841/1384 = 0.608`. Ours is never higher.
- **Evidence.** A gold-first list with one extra entry `"```"`: 0 here on 1,384 Cases, the int list's mark there; `ours<fork 841`. The reader at `f896a0e4c` did the same, so this is not new with the last-block change. Constructed only: no real reply has it (Checks 10, 12).

## Checks run

- [ ] **Read-only on the checkout.** Not ticked as written. `git status --porcelain` was not empty before: it listed the 13 modified files under audit and one untracked file (`docs/tasks/2026-12-04-OME-2118-case-preparation-memory.md`). After, it lists only the untracked file, because another session committed the 13 files as `62a8e9cca` at 11:32 during the audit. This audit wrote nothing under the repo, staged nothing and committed nothing. Every file it created was under `$SCRATCH` (`/private/tmp/claude-501/s/000296580942/scratchpad/fidelity/audit-p854Wq`, deleted at the end). `git diff f896a0e4c 62a8e9cca | shasum` = `9533513731d3c7f9fef2efc50c41bf086e6a9dff` = `git diff | shasum` at the start; `git diff HEAD` is empty at the end.
- [x] **No keys, no model.** `env -i PATH="$PATH" HOME="$SCRATCH" UV_CACHE_DIR="$SCRATCH/uv-cache" env | grep -iE 'key|token|secret'` → empty (`grep exit=1`), before the first third-party command. The harness's lines, `pytrec_eval`, `pyarrow`, `gensim` and `pyserini` ran under that prefix with `python -I`. The harness's API client was a stand-in object; no model, gateway or provider was called. The 240 real replies were read from a report file already on disk.
- [x] **Harness over paper.** Paper Table 43's prompt (Gemini's) differs from `fork:rerank.py:148-156`, and Table 3's BM25 row differs from Table 2's → Upstream notes.
- [x] **Declared is not a finding.** D1 to D10 are declared on the card; D1, D2, D3, D10 also on the row. D12 is a finding. The row has no `# NAMED DEVIATION` comment line and no link to the card; see Upstream notes.
- [x] **Every cell has evidence.** Each `match` names its command and output line. The four required free checks ran on both sides.
- [x] **Every `file:line` is copied from command output.** Ours: `cat -n` of `scoring.py`, `bright_rerank.py` and `README.md` in the Task package; `sed -n '8770,8870p'` and `grep -n` on `benchmarks.py`; `grep -n` on `prepare.py`, `capture.py` and the two test files. Fork: `cat -n rerank.py`, `grep -n "def retrieval_bm25" -A 28` and `grep -n "def calculate_retrieval_metrics" -A 45` on `retrievers.py`, `cat -n run.py`, `grep -n` and `sed -n` on `scripts/collect_results.py`, and `ast` line numbers for the nodes run. Builder: `cat -n build/build_candidates.py`.
- [x] **Every citation names its tree.** `fork:` = xlang-ai/BRIGHT at `d99e8391d967d4c2b3a74732530d2309e2fc92b6`. `candidates:` = `https://huggingface.co/datasets/shubham3121/bright-bm25-top100/tree/9c43d743859d706f448e87fed9ca6550eeb86da7`. "paper Table N" = arXiv 2407.12883v4 PDF. `…/` as defined above Dimensions.
- [x] **A verdict never claims more than its evidence.** `not-comparable` rests on measured bounds (D2 on real replies through the harness's reader; D1's 495 Cases on the sheets).
- No `ours` override was set.

1. Start: `git rev-parse --short HEAD` → `f896a0e4c`; `git status --porcelain` → 13 ` M` lines and one `??`. Package: `bright_rerank.py` (296 lines), `scoring.py` (129), `README.md` (183). Row at `…/benchmarks.py:8776`; Cases row at `…/prepare.py:2441`.
2. Engine root, `uv run --isolated --extra inspect python -c …`: `fingerprint 75f011db271a7f5d`, `origin screamingface`, `harness_url https://github.com/xlang-ai/BRIGHT/tree/d99e8391…`, `judge None`, `declaration BenchmarkDeclaration(failure_policy='coverage_declare', interaction='single_shot', difficulty='hard', attempts=1)`, `inspect-ai 0.3.263 inspect-evals 0.20.0`. `scripts/fidelity_check.py` → `bright_rerank stale fingerprint bd0184b8a241a4aa → 75f011db271a7f5d`. Recomputed at the end: `75f011db271a7f5d`.
3. `git clone https://github.com/xlang-ai/BRIGHT harness && git checkout d99e8391d967d4c2b3a74732530d2309e2fc92b6` → `d99e8391… 2025-09-13 Update citation in README.md`. `git log --follow -- rerank.py` → `84af2f2 2024-07-16`, `af2edba 2024-06-12`.
4. Paper: `arxiv.org/abs/2407.12883` → v4, "last revised 26 Mar 2025"; `pdftotext -layout` on the v4 PDF. Table 3: None 14.3; MiniLM 10 → 13.1, 100 → 8.3; Gemini 10 → 15.7; GPT-4 10 → 17.4; GPT-4 100 → 17.0. Table 41, GPT-4 top 100: 33.8, 34.2, 16.7, 27.0, 22.3, 27.7, 11.1, 3.4, 15.6, 1.2, 2.0, 8.6, Avg. 17.0; its "None" row: 19.2, 27.1, 14.9, 12.5, 13.5, 16.5, 15.2, 24.4, 7.9, 6.2, 9.8, 4.8, Avg. 14.3. Table 2 BM25: 18.9, 27.2, 14.9, 12.5, 13.6, 18.4, 15.0, 24.4, 7.9, 6.2, 10.4, 4.9, Avg. 14.5. §5.1: "rerank the top k = {10, 100} retrieved documents … detailed prompts can be found in Table 43". Table 43 is titled "Gemini prompt to rerank documents".
5. Pins. HF tree API for the candidates repo at `9c43d743…`: `candidates.jsonl 246403587`, LFS oid `96680ec95fd27c7586ce84239a97e2e20d1a1ac3d279f1b9107789fdd00878ea`. `shasum -a 256` of the copy of the cache snapshot (folder name `9c43d743…`) and of `/Users/shubham/Repos/OpenMined/bright-bm25-candidates/candidates.jsonl` → the same. `git hash-object` of the local `build/build_candidates.py` → `605d1373…`, `build/requirements.txt` → `4faa43af…`, `candidates.report.json` → `13875703…`, each equal to the blob oid at the pin. The local dataset `README.md` (`9a41797e…`) differs from the pinned one (`4c232a5f…`) and was not used. Dataset access: route 1 (local copies at the pinned revisions, copied into `$SCRATCH`, read with `HF_HUB_OFFLINE=1`). The twelve pre-correction `examples` files were fetched from `xlangai/BRIGHT@3066d29c9651a576c8aba4832d249807b181ecae` and biology's from `8c3fa985` (public, anonymous).
6. Ours, prompts (`HF_HOME=$SCRATCH/hf HF_HUB_OFFLINE=1 uv run --isolated --extra inspect python ours_prompts.py`): `prepared cases 1384 spec case_count 1384`; `case_digest computed e7b45d42… equal sealed: True`; `case_set_digest computed 41e60e2f… equal sealed: True`; `sha256 of all inputs 22cccdb94a23027d327ef20cf7bf5a03dcd26b91fedcecec7abd40ea60798c0d`; `cases whose input does not start with SYSTEM_MESSAGE+blank line: []`; `cases whose input minus that prefix != Sample.input: []`; `cases where prepared_case(sample, n, input, spec) != the captured record: []`; `input chars median/max 144857.0 778456`; Grading Material keys `metadata` (`doc_ids`, `task`) and `target`; Task config `max_tokens=None top_p=None temperature=None`.
7. Dataset (`env -i … python -I dataset_check.py`; own code with `pyarrow 26.0.1` and `pytrec_eval 0.5`): `parquet files checked 24 mismatching 0`; `rows 1384`; `task order equals builder TASKS: True`; the mismatch line quoted in Dimensions; `Cases with a repeated gold id: 120 {'theoremqa_questions': 120}`; `BM25 nDCG@10 x100, pinned labels … mean 14.6`; `3066d29c labels {'biology': 18.69, 'earth_science': 27.17, … 'stackoverflow': 18.41, …} mean 14.49`, equal to paper Table 2 to one decimal on 11 of 12 subjects (biology 18.7 vs 18.9); `Cases whose gold_ids differ … 3066d29c vs c12d4458: 24`; `labels added/removed (set): 117 3`; `Cases whose excluded_ids differ: []`; `changed Cases where an added gold id is among the 100 shown: 12`; `documents files at 3066d29c 12 equal LFS oid at c12d4458: 12`; `biology rows main/pin 103 103 gold_ids differ: 0 gold_ids_long differ: 11`; `Cases with a gold among the 100: 841`. HF API: `main sha 8c3fa985016abc6b0e914d82dd01950e0669c0b7`; commits `8c3fa985 2026-11-18`, `c12d4458 2026-11-07`, `3066d29c 2025-03-01`.
8. The harness's BM25 (`env -i … JAVA_HOME=/opt/homebrew/opt/openjdk@21/… venv-bm25/bin/python -I fork_bm25.py <subject>`; `pyserini 1.6.0`, `gensim 4.4.0`, `numpy 2.4.6`, `scipy 1.17.1`): `retrieval_bm25` compiled from `fork:retrievers.py:196-225`, fed the pinned parquet in the shape `fork:run.py:47-51,59-65` builds, its scores passed through a JSON round trip and `fork:rerank.py:241`. `top-100 lists identical to the file`: pony 112/112, theoremqa_theorems 76/76, robotics 101/101, biology 103/103, economics 103/103, psychology 101/101, stackoverflow 117/117, sustainable_living 108/108, aops 111/111, earth_science 116/116, theoremqa_questions 194/194, leetcode 142/142. Lists holding an exact score tie: 33, 27, 88, 103, 48, 48, 115, 69, 59, 82, 178, 5 in that order, so tie order matters and agrees. The builder's own `bm25_top_k` (`candidates:build/build_candidates.py:68-95`) was not re-run.
9. Prompt, both ways (`env -i … venv/bin/python -I fork_side.py prompts`): `fork nodes run: [('call_api', 48, 67), ('format_chat', 70, 75), ('OpenAIModel', 125, 183)]`; `fork main loop lines 239 259 qrels block lines 265 276`; `fork model settings: 0.8 0.8 2048`; `cases rendered by the fork: 1384`; `message roles: {('system', 'user'): 1384}`; the two empty-list lines quoted in Dimensions; `sha256 over all (fork system + '\n\n' + fork user): 22cccdb9…798c0d`; `request settings sent: {'{"max_tokens": 2048, "model": "gpt-4-0125-preview", "temperature": 0.8, "top_p": 0.8}': 1384}`.
10. Answer sheets, both sides. Ours: `sheets_ours.py` under `uv run --isolated --extra inspect`, every reply through `bright_ndcg10` and through `parse_ranking` of `git show f896a0e4c:…/bright_rerank/scoring.py`: `cases 1384 shapes 37 replies 51208`. Theirs: `fork_side.py sheets` under `env -i`, every reply through `fork:rerank.py:140-183,239-259` and `pytrec_eval` on qrels from `fork:rerank.py:269-276`: `cases 1384 shapes 37 fork raises: {('nested_list_entry', 'TypeError'): 1384, ('object_entry', 'TypeError'): 1384, ('scalar_json', 'TypeError'): 1384}`; `pytrec on an empty run for a query: {'q': {'ndcg_cut_10': 0.0}}`; `Cases where BM25's own order scores > 0: 495`. `compare.py` table (mean mark ours / old reader / fork, then Cases equal, ours lower, ours higher, and Cases where new ≠ old):

   | shape | ours | old | fork | equal | ours< | ours> | new≠old |
   |---|---|---|---|---|---|---|---|
   | ints | 0.4646 | 0.4646 | 0.4646 | 1384 | 0 | 0 | 0 |
   | digit_strings | 0.4646 | 0.4646 | 0.0000 | 543 | 0 | 841 | 0 |
   | mixed_str_int | 0.4646 | 0.4646 | 0.3740 | 912 | 0 | 472 | 0 |
   | dup_first_then_again_last | 0.4646 | 0.4646 | 0.3006 | 571 | 0 | 813 | 0 |
   | two_blocks_last_is_answer | 0.4646 | 0.4646 | 0.1487 | 617 | 0 | 767 | 0 |
   | json_block_then_other_fence | 0.4646 | 0.4646 | 0.1487 | 617 | 0 | 767 | 0 |
   | list_then_lone_trailing_fence | 0.4646 | 0.4646 | 0.1487 | 617 | 0 | 767 | 0 |
   | unparseable_then_list_last_block | 0.4646 | 0.4646 | 0.1487 | 617 | 0 | 767 | 0 |
   | list_then_unparseable_last_block | 0.0000 | 0.4646 | 0.1487 | 889 | 495 | 0 | 841 |
   | list_then_object_last_block | 0.0000 | 0.4646 | 0.1487 | 889 | 495 | 0 | 841 |
   | first_block_unclosed_then_list | 0.0000 | 0.0000 | 0.1487 | 889 | 495 | 0 | 0 |
   | python_fence_then_json_list | 0.4646 | 0.4646 | 0.4646 | 1384 | 0 | 0 | 0 |
   | backticks_inside_a_string_entry | 0.0000 | 0.0000 | 0.4646 | 543 | 841 | 0 | 0 |
   | out_of_range_mixed, twenty_listed | 0.4646 | 0.4646 | 0.4646 | 1384 | 0 | 0 | 0 |
   | floats | 0.0000 | 0.0000 | 0.4646 | 543 | 841 | 0 | 0 |
   | true_then_ints | 0.4646 | 0.4646 | 0.4623 | 1370 | 0 | 14 | 0 |
   | object_with_list, bracketed_strings, json_string, empty_list | 0.0000 | 0.0000 | 0.0000 | 1384 | 0 | 0 | 0 |
   | bare_list_no_fence, fence_without_json_tag, upper_JSON_tag, unclosed_fence, prose_only, empty_reply, json_null | 0.0000 | 0.0000 | 0.1487 | 889 | 495 | 0 | 0 |
   | ten_digit_strings | 0.0000 | 0.4646 | 0.0000 | 1384 | 0 | 0 | 841 |
   | nine_digit_strings | 0.4646 | 0.4646 | 0.0000 | 543 | 0 | 841 | 0 |
   | ten_digit_int_among_ints | 0.4646 | 0.4646 | 0.4646 | 1384 | 0 | 0 | 0 |
   | huge_json_int_5000_digits | 0.0000 | raises | 0.1487 | 889 | 495 | 0 | — |
   | huge_digit_string_5000_among_ints | 0.4646 | raises | 0.4646 | 1384 | 0 | 0 | — |
   | list_nested_100000_deep | 0.0000 | raises | 0.1487 | 889 | 495 | 0 | — |
   | nested_list_entry | 0.1235 | 0.1235 | raises | — | — | — | 0 |
   | object_entry | 0.2105 | 0.2105 | raises | — | — | — | 0 |
   | scalar_json | 0.0000 | 0.0000 | raises | — | — | — | 0 |

   `ours raises anywhere: 0`. The differing Cases equal the 841 for `digit_strings`, `floats` and `backticks_inside_a_string_entry`, and equal the 495 for `prose_only`, `list_then_unparseable_last_block`, `huge_json_int_5000_digits` and `json_null`. `fork API-failure mark == BM25's own mark on 1384 of 1384`. Two more shapes (`extra.py`): `string_first_pushes_gold_to_place_11: {'eq': 543, 'ours_lower': 841, 'ours_higher': 0}`; `nine_non_gold_then_true: {'eq': 1196, 'ours_lower': 188, 'ours_higher': 0}`.
11. Metric and roll-up (`fork_metric.py` under `env -i`, then `compare.py`): `fork metric marks 11072`; the `METRIC` line quoted in Dimensions; the roll-up lines quoted in Dimensions. `fork_side.py agg` ran whole subjects through `fork:rerank.py:239-259` and the harness's `calculate_retrieval_metrics` (`fork:retrievers.py:544-588`).
12. Real replies: `/Users/shubham/Repos/OpenMined/screamingface/bright-eval/reports/bright-gemini-3-flash-preview-240cases-20261203-104525.json` (read-only; `report revision bd0184b8a241a4aa`, `openrouter/google/gemini-3-flash-preview`, 20 Cases per subject, `score 0.2811 coverage 1.0 failures 0`). Ours (`real_ours.py`): `recorded inputs whose sha256 != our rendered Case: []`; `status {'scored': 240} finish_reason {'stop': 240}`; fence marks `0: 1, 2: 238, 4: 1`; `json blocks (our pattern): 0: 1, 1: 239`; `list length: 10: 239`; `list entry types {'int': 180, 'str': 59}`; notes: Case 644 holds a `0` entry, Case 646 has no ranking, no repeated entry, no string outside one to three digits; `marks: new reader == recorded grade (4 dp): 240 of 240`; `marks that change between the old reader (f896a0e4c) and the new one: 0 []`; `headline new 0.2811 | old reader 0.2811 | recorded marks 0.2811 | report score 0.2811`. Theirs (`real_fork.py` under `env -i`): `fork outcomes: {'fork ranking length 10': 179, 'fork ranking length 0': 59, 'fork ranking length 9': 1, "fork kept BM25's order (100 scored)": 1}`; `real replies: 240 | marks equal ours vs fork: 202 | differ: 38`; `ours higher: 38 ours lower: 0`; `of the differing, fork ranking empty: 38`; `headline ours 0.2811 | fork marks, mean of subject means 0.2023 | fork's own calculate_retrieval_metrics per subject then mean of 12 0.2023 | BM25 on these Cases 0.1218`; `difference ours - fork: 0.0788`; Case 646 `ours 0.0 fork 0.0 BM25 0.0`; Case 644 `ours 0.3066 fork 0.3066`; Case 531 `ours 0.0 fork 0.0`.
13. Reader robustness (`fuzz_ours.py`): `Cases whose Grading Material holds both 'task' and 'doc_ids' (100 ids): 1384 of 1384`; fourteen fixed edge replies (a 4,301-digit number, objects nested 100,000 deep, `1e400`, `NaN`, non-ASCII digits, a NUL byte, 1,000 unclosed fences, nine- and ten-digit strings) → no raise; `random replies 200000: raised 0`. The scorer on a Sample with no `task`: `raises ValueError Sample is missing 'task' in its metadata`.
14. Repo tests: `uv run --isolated --extra inspect pytest tests/unit/inspect/test_local_task_bright_rerank.py tests/unit/inspect/test_local_task_bright_rerank_scoring.py -q -p no:cacheprovider` → `58 passed`.
15. Authors' recorded replies: none found. Looked in the harness repo at `d99e8391` (the only `.json` files are `configs/`; no rerank invocation in `scripts/` or the README), the paper's appendix (Tables 41 to 43), and the `xlangai` Hugging Face organisation (`xlangai datasets listed 40`; only `xlangai/BRIGHT` matches).
16. End: `rm -rf "$SCRATCH"`; `git rev-parse --short HEAD` → `62a8e9cca`; `git status --porcelain` → the one untracked file.

## Recommended paid runs

None is needed for the verdict. If the row were ever to claim comparability, these would have to be sized:

- **D1, D3, D8 and the 2,048-token cap together.** One full 1,384-Case run of a GPT-4-class Candidate, graded twice from the same replies: once by our scorer, once by `rerank.py`'s own reader as run in Checks 10.
- **D6, D7, D10.** A 240-Case A/B (first 20 per subject) with a real system turn, `topk` 10 against 100, and `temperature=0.8, top_p=0.8, max_tokens=2048`.

No judge is involved.

## Upstream notes

- **The paper's reranking table was not run on the paper's main-table BM25.** Table 41's "None" row (Avg. 14.3) differs from Table 2's BM25 row (Avg. 14.5) on seven subjects, by 1.9 points on Stack Overflow (16.5 vs 18.4). Its first nine columns equal an older BM25 row still embedded in `fork:scripts/collect_results.py:130`. The candidates GPT-4 reranked for the published 17.0 are therefore not what the pinned harness and data yield today, and cannot be rebuilt from anything published. Our candidates are what the pinned `retrieval_bm25` yields (Checks 8) and reproduce Table 2 under the pre-correction labels. Bound: unknown, on the published number's side.
- **The row's comment cites Table 3's BM25 = 14.3** (`…/benchmarks.py:8847`). The card prints Table 2's 14.5 as the like-for-like figure and explains the 14.3 (`…/bright_rerank/README.md:101-106`).
- **Biology under pre-correction labels is 18.69 here; Table 2 prints 18.9.** The other eleven subjects agree to one decimal. Not explained.
- **Paper Table 43 is not the prompt that produced the GPT-4 rows.** It is titled "Gemini prompt", says "related to the query" and "the most relevant {k} passages", and ends with an example fence. `fork:rerank.py:148-156` (the OpenAI path) says "related to query", adds "First think step by step and write the reasoning process…", shows no example fence, and adds a system message (`fork:rerank.py:157`). The harness wins; ours copies the OpenAI path. The harness has no Gemini path; its Claude path (`fork:rerank.py:87-122`) has a third wording and no system message.
- **`--k` and `--input_k` have no defaults** (`fork:rerank.py:209-210`) and no script in the repo calls `rerank.py`.
- **Three of GPT-4's top-100 numbers sit far below BM25**: LeetCode 3.4 (BM25 24.4), AoPS 1.2 (6.2), TheoremQA-Questions 2.0 (9.8). Under the pinned `rerank.py` a failed or unparsed reply returns BM25's order, so these cannot be fallbacks. An all-string list would score 0 there (D2). Recorded, not resolved.
- **The harness pins no dataset revision** (`fork:rerank.py:217,224`; `fork:run.py:42,46`). Run today it reads `main` (`8c3fa985`), whose passage-level `gold_ids` equal our pin's.
- **The harness's reader stops the run on three reply shapes ours scores.** A nested-list entry, an object entry, and a fenced JSON scalar each raise `TypeError` at `fork:rerank.py:181`, outside `call_api`, on 1,384 of 1,384 Cases (Checks 10). Ours reads the remaining ints, or scores 0. There is no harness mark to compare with. `json null` is different: `json.loads` returns `None`, which the harness treats as a failed parse and scores as BM25's order.
- **The row has no `# NAMED DEVIATION` comment line and does not link the Task card.** Its deviations are named in the description text, and the card lists the rest. This record counts both as declared, as the 2026-12-03 record did. A reviewer applying the rule's forms strictly would call D4 to D9 undeclared on the row.
- **[inspect_evals v0.20.0](https://github.com/UKGovernmentBEIS/inspect_evals/tree/v0.20.0) has no BRIGHT task** in the row's provenance (`…/benchmarks.py:8814-8818`: "no eval.yaml and no inspect porter"). `comparable-to-inspect` does not apply to this origin.
