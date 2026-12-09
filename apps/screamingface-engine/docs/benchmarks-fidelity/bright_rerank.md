---
benchmark: bright_rerank
origin: screamingface
verdict: not-comparable
verdict_reason: "Measured bounds exceed tolerance. On 240 real recorded replies, run through rerank.py's own reader, 38 marks differ (all from reading digit-string lists, declared) and the sample's headline is 0.2811 here against 0.2023 there (+0.079). Scoring an unreadable reply 0 where rerank.py keeps BM25's order (declared) changes 495/1384 Cases on the answer sheets. The paper's 17.0 also came from a different process: GPT-4 at temperature 0.8 / top_p 0.8 / max_tokens 2048, BM25 fallback on every failure, an unpublished --k, and a first-stage BM25 run scoring 14.3 where ours scores 14.6. Open and unsized, unable to change the verdict: system turn folded into user text, ids asked, sampling. D13 is narrowed to the cut-off rule's two limits, both now declared on the Task card; four rare spellings of the second limit are not stated there."
audited: 2026-12-08
audited_at: f6acb790d
fingerprint:
  benchmark: 38457929649529a4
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

**What was audited.** The working tree of branch `OME-2012-bright-rerank-task`: commit `f6acb790d` plus uncommitted changes to ten files, and one untracked, unrelated file. `audited_at` is that commit; the grading change this audit is about is not in it.

- HEAD was `f6acb790d` at the start and at the end.
- `git diff | shasum` was `f4e18c5114f1…` at the start and `b6e744bf16a3…` at the end.
- The only cause of that change is the Task card: it gained one paragraph during the audit (`…/bright_rerank/README.md:132-139`, the two limits of the cut-off rule). `scoring.py` had sha256 `88259b74…` at the start and at the end.
- "Declared on the card" below is judged against the card as it read at the end.
- The fingerprint was computed twice, before and after the card changed: `38457929649529a4` both times.

This replaces the record of earlier the same day (audited at `f6acb790d` with a clean tree, fingerprint `0e9f3f4aaea9c5cc`). Every check below was run again on this tree except where "What is unverified" says otherwise.

## Verdict

**`not-comparable`.** Our headline is the mean over 12 subjects of mean nDCG@10 on 1,384 questions, each reranking BM25's top 100. It must not be read on the same scale as the paper's "GPT-4, BM25 top 100 = 17.0" (paper v4, Table 3; per subject in Table 41), which is the row's `frontier_score`.

What agrees with the harness, each checked by running the harness's own lines:

- **Prompt bytes.** `rerank.py`'s `OpenAIModel.rerank` built the prompt for all 1,384 Cases. Its user text equals our `Sample.input` on 1,384 of 1,384, and its system text plus a blank line plus its user text equals our Case input on 1,384 of 1,384.
- **Metric.** Our mark equals the harness's (its reader, its score assignment, `pytrec_eval`'s `ndcg_cut_10`) on 11,072 of 11,072 marks (1,384 Cases × 8 rankings, max difference 2.2e-16).
- **Roll-up arithmetic.** The harness's own per-question marks, fed through `bright_task_mean`, equal the mean of the harness's 12 `calculate_retrieval_metrics` numbers on 95 mark vectors (max difference 1.55e-06, which is the harness's rounding).
- **Candidates.** The file equals `xlangai/BRIGHT@c12d4458` on every id, query, gold list and passage text. The harness's own `retrieval_bm25` reproduces all 1,384 top-100 lists.

What does not:

- **Digit strings (D2, declared).** On the 240 real replies (gemini-3-flash-preview), 59 lists were digit strings. `rerank.py`'s reader returned an empty ranking for each. 38 of 240 marks differ, and that sample's headline is 0.2811 here against 0.2023 there.
- **No ranking scores 0 (D1, declared).** `rerank.py` keeps BM25's order when a reply cannot be read or the API call fails. The mark differs on the 495 Cases where BM25's own order scores above 0.
- **The published number's process.** GPT-4 (`gpt-4-0125-preview`) at temperature 0.8, top_p 0.8, max_tokens 2048, with the BM25 fallback, an unpublished `--k`, and a first-stage BM25 run that scores 14.3 where our candidates score 14.6.

Arithmetic: `bounds vs original harness = D1 495/1384 (0.358) + D2 841/1384 (0.608) + D3, D4, D5, D12, D13 up to 841/1384 each + D8 unbounded + D9 24/1384 (0.017) ≫ 0.005 → not-comparable`. Measured on real replies: `D2 = 38/240 marks, headline +0.0788 > 0.005`.

Three `possibly-score-changing` items stay open with bound `unknown`: D6, D7, D10. By the rule they cannot bring a comparable verdict back.

The row already says the Frontier Score is "a reference and not a like-for-like score" (`apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py:9018-9021`). This record agrees and sizes it.

### What changed since the earlier record of 2026-12-08

The only grading change is the cut-off test in `_last_block`. It was the plain text of a `json` fence anywhere after the last closed block. It is now the pattern `\n[ \t]*` followed by the fence (`…/bright_rerank/scoring.py:41`), searched from the end of the last closed block (`:83`). Three readers were run side by side on every sheet: the reader now, the reader at `f6acb790d`, and the reader at `62a8e9cca` (last closed block only).

**The last record's D13 shapes, re-measured (1,384 Cases each; draft or list = the gold-first list, mean mark 0.4646):**

| reply | now | at `f6acb790d` | at `62a8e9cca` | `rerank.py` | now vs `62a8e9cca` | now vs `f6acb790d` |
|---|---|---|---|---|---|---|
| list, then "I gave the list in a `` ```json `` fence as asked." | the list | 0 | the list | BM25's order | same | 841 differ |
| list, then `` ```json `` inside inline code | the list | 0 | the list | BM25's order | same | 841 differ |
| list, then `` ```json `` on the closing fence's own line | the list | 0 | the list | BM25's order | same | 841 differ |
| list, then an unclosed non-`json` fence holding `` ```json `` in mid line | the list | 0 | the list | BM25's order | same | 841 differ |
| list, then an unclosed non-`json` fence holding a line that starts with `` ```json `` | 0 | 0 | the list | BM25's order | 841 differ | same |
| list, then prose holding `` ```json `` and, later, three backticks | 0 | 0 | 0 | BM25's order | same | same |
| list, then a closed non-`json` fence holding `` ```json `` | 0 | 0 | 0 | BM25's order | same | same |
| "I will answer in a `` ```json `` block.", then the list | 0 | 0 | 0 | BM25's order | same | same |

The last record did not say where in its line the opener sat in the unclosed-fence shape; both positions are measured here.

**Which replies still differ between "last closed block only" (`62a8e9cca`) and the reader now.** The belief tested: a `json` fence at the start of a line, optionally indented, after the last closed block, with no later three backticks. It holds, with three refinements.

- **Measured.** 2,000,000 random replies through all three readers, checked against a statement of the belief written without the reader's patterns:
  - now ≠ `62a8e9cca` on 517, every one "a ranking before, no ranking now", every one inside the belief;
  - replies inside the belief where `62a8e9cca` read a ranking and now still does: 0;
  - now ≠ `f6acb790d` on 6,644, every one "no ranking at `f6acb790d`, a ranking now", every one a `json` fence after the last block that does not start a line;
  - every reply where now ≠ `f6acb790d` has now = `62a8e9cca`;
  - raised: 0; outside the belief: 0.
- **Refinement 1: "start of a line" is the reader's, not a person's.** Only `\n` begins a line, and only spaces and tabs indent. `\r\n` works because it ends in `\n`.
- **Refinement 2: "no later three backticks" has one exception.** An opener glued to three backticks (the fence, `json`, the fence again, nothing between) is not a closed block to the pattern, so it counts as an opened one. 90 of the 517 are that shape.
- **Refinement 3: the tag is a prefix.** A cut-off `jsonc` fence at a line start counts as an opener (0 on 1,384 Cases; the list at `62a8e9cca`).
- The mark changes only when the last closed block held a JSON list; otherwise both readers already gave 0.

**Shapes that remain, sized (1,384 Cases each):**

| reply | now | at `f6acb790d` | at `62a8e9cca` | `rerank.py` | marks now vs `rerank.py` | on the card |
|---|---|---|---|---|---|---|
| list, then an unclosed non-`json` fence holding a line that starts with `` ```json `` | 0 | 0 | the list | BM25's order | `ours<fork 495` | yes, `:136-137` |
| list, then prose in which a line begins with `` ```json `` (a wrapped sentence), flush or indented | 0 | 0 | the list | BM25's order | `ours<fork 495` | yes, `:136-137` |
| list, then an opener glued to three backticks | 0 | 0 | the list | BM25's order | `ours<fork 495` | yes, by `:136-137` |
| draft, then "Corrected: `` ```json ``" and a cut-off list | the draft | 0 | the draft | BM25's order | `ours>fork 767, equal 617` | yes, `:138-139` |
| draft, then a bold label, a list-item dash or a blockquote mark before the cut-off opener | the draft | 0 | the draft | BM25's order | `ours>fork 767` | yes, `:138-139` |
| draft, then a cut-off opener on the closing fence's line, glued or after a space; a one-line reply | the draft | 0 | the draft | BM25's order | `ours>fork 767` | yes, `:138-139` |
| draft, then a cut-off block in a reply whose line ends are bare `\r` | the draft | 0 | the draft | BM25's order | `ours>fork 767` | **no** |
| draft, then a cut-off block after U+2028 or a form feed as the line break | the draft | 0 | the draft | BM25's order | `ours>fork 767` | **no** |
| draft, then a cut-off opener indented with no-break spaces | the draft | 0 | the draft | BM25's order | `ours>fork 767` | **no** |
| draft, then a cut-off block opened with four backticks | the draft | 0 | the draft | BM25's order | `ours>fork 767` | **no** |

On each "the draft" row the reader now and the reader at `f6acb790d` differ on the 841 Cases with a gold passage shown, and the reader now equals the reader at `62a8e9cca` on 1,384.

**Windows line endings.**

- `\r\n` throughout, draft then cut-off block: no ranking, 0 on 1,384 Cases, as intended.
- Bare `\r` throughout, same reply: the draft is graded (the row above).
- A single closed list with `\r\n` or with bare `\r` line ends is read, and marks equal the harness's on 1,384 of 1,384.

**Uppercase and spaced tags.** Both of our patterns and `rerank.py`'s are case-sensitive and want `json` directly after the backticks.

| reply | here | `rerank.py` | marks |
|---|---|---|---|
| one closed block tagged `JSON`, `Json` or `json` after a space | 0, no ranking | BM25's order | `ours<fork 495` (D1) |
| one closed block tagged `json5` or `jsonc`; a `~~~json` fence | 0, no ranking | BM25's order | `ours<fork 495` (D1) |
| list, then a cut-off block tagged `JSON`, or `json` after a space | the list (not an opener) | BM25's order | `ours>fork 767` (D3) |
| list, then a closed block tagged `JSON` holding another list | the first list | BM25's order | `ours>fork 767` (D3) |

None of these changed between the three readers.

**Real replies.** 0 of 240 marks change between `62a8e9cca`, `f6acb790d` and now on the 2026-12-03 run (headline 0.2811 with all three), and 0 of 240 on the 2026-12-02 set (0.2204 with all three). In all 479 closed blocks of the two sets:

- the opener sits at the very start of a line;
- nothing but whitespace follows the last closed block;
- no reply holds `\r`, U+2028, a form feed, four backticks, a `~~~` fence, or a `JSON`, spaced or `json5`-style tag.

No remaining shape has a real instance.

**Other changes.**

- `fidelity_check.py` reports this record `stale  fingerprint 0e9f3f4aaea9c5cc → 38457929649529a4` until this body is written.
- Repo tests: 68 passed (was 64); the four new ones are the three "naming the fence" shapes and the indented cut-off block.

### What is unverified

- **The data state behind Table 3 is not published.** Its BM25 row (14.3) is neither Table 2's (14.5) nor ours (14.6).
- **`--k` for the paper's run is not published.** `fork:rerank.py:210` has no default. The harness was run here with `--k 10 --input_k 100`.
- **No recorded replies from the authors exist** (searched: the harness repo, the paper's appendix, the `xlangai` Hugging Face organisation).
- **Unsized without a paid run:** the system-turn fold (D6), the ids asked (D7), sampling (D10).
- **How the harness's lines were run.** `rerank.py` imports `torch` and `sentence_transformers` at module load and calls the API in its main block, so the module was not imported whole. Its `call_api`, `format_chat` and `OpenAIModel` (lines 48-67, 70-75, 125-183), its main loop (239-259) and its qrels block (265-276) were compiled from the pinned file unedited and run against a stand-in `openai` client that returns a fixed reply. `time.sleep` was a no-op. `retrieval_bm25` and `calculate_retrieval_metrics` were taken from `retrievers.py` likewise.
- **The harness pins no library versions for BM25.** `retrieval_bm25` ran with the builder's pins (`pyserini 1.6.0`, `gensim 4.4.0`, `numpy 2.4.6`, `scipy 1.17.1`).
- **The builder's own `bm25_top_k` was not re-run.**
- **No live Run went through the Engine.** The scorer and the metric were called directly, and the Engine's dict split through `_headline_and_run_metrics`. The 240 recorded grades were recomputed, not re-run.
- **Shared Engine code since `62a8e9cca` was not diffed again.** HEAD has not moved since the earlier record, which did that diff. This audit measured instead: both Case digests equal the sealed ones, 240 of 240 recorded grades recompute equal, and the metric's `subject_mean` equals the old float.
- **A closed block opened with four backticks was not put on a sheet.** Only the cut-off four-backtick opener was.
- **Whether a slow reader can fail a Case.** See Upstream notes, last item: a timing, not a mark.

## Dimensions

`…/` abbreviates `apps/screamingface-engine/src/screamingface_engine_inspect/`; `…/bright_rerank/` is `…/local_tasks/bright_rerank/`.

| dimension | status | severity | bound | evidence |
|---|---|---|---|---|
| dataset | deviation | score-changing | 24/1384 | See D9. **File = pinned BRIGHT:** all 1,384 rows compared with `xlangai/BRIGHT@c12d4458` `examples` + `documents` (24 parquet files, `sha256 != LFS oid at c12d4458: 0`): `mismatches: {'id': [], 'query': [], 'gold': [], 'cand_len': [], 'excluded_in_cands': [], 'gold_excluded_overlap': [], 'content': [], 'gold_not_in_corpus': [], 'row_order': [], 'dup_cand': []}`; subject order = the builder's (Checks 6). **Pin proven:** `candidates.jsonl` sha256 `96680ec9…878ea` = LFS oid at `9c43d743` = `CANDIDATES_SHA256` (`…/bright_rerank/bright_rerank.py:76`); Case Digest recomputed `e7b45d42…` = sealed (`…/prepare.py:2449`) (Checks 4, 5). **The harness's BM25 reproduces the file:** `fork:retrievers.py:196-225` run on all 12 subjects, then `fork:rerank.py:241` with `--input_k 100`: `top-100 lists identical to the file` 1384/1384 (Checks 7). **Labels:** 24 Cases' `gold_ids` differ from the pre-correction revision `3066d29c`; `documents` and `excluded_ids` do not (Checks 6). All 1,384 questions are kept, as in `fork:rerank.py:239`. |
| prompt | deviation | possibly-score-changing | unknown | See D6, D7. **Bytes, both ways:** `fork:rerank.py:140-165` run on every Case with passage texts from the pinned `documents` parquet and the harness's own BM25 scores. Per Case, sha256 of the fork's user text = sha256 of our `Sample.input`, and sha256 of (fork system + blank line + fork user) = sha256 of our Case input, on 1,384 of 1,384. sha256 over the 1,384 per-Case digests joined: `80735457…147f5b98` on both sides. `message roles: {('system', 'user'): 1384}` (Checks 5, 8). Ours: `PROMPT_TEMPLATE` (`…/bright_rerank/bright_rerank.py:94-107`), `PASSAGE_TEMPLATE` (`:93`), `SYSTEM_MESSAGE` (`:90`), `build_prompt` (`:111-124`). Theirs: `fork:rerank.py:145,147,148-156,157`. No truncation on either side: `fork:rerank.py:243` passes `documents[did]` whole. The repo's `test_a_fixture_prompt_equals_what_rerank_py_builds` (`apps/screamingface-engine/tests/unit/inspect/test_local_task_bright_rerank.py:79`) passes. |
| answer extraction | deviation | score-changing | 841/1384 | See D1 to D5, D12, D13. Three of our readers and the harness's run on 97 reply shapes × 1,384 Cases and on 240 real replies. Ours: `parse_ranking` (`…/bright_rerank/scoring.py:47-70`), `_last_block` (`:73-91`). Theirs: `parse_json` and the map filter (`fork:rerank.py:167-183`), score assignment (`fork:rerank.py:247-255`). Marks equal on 1,384 of 1,384 for twelve shapes (ints, out-of-range mixed, twenty listed, a `python` fence before the `json` list, plain text after the list, a list with `\r\n` ends, a list with bare `\r` ends, ten-digit strings, a ten-digit int among ints, a 5,000-digit string among ints, object, empty list). On the real replies 202 of 240 marks are equal; the 38 that differ are all D2 (Checks 9, 11). |
| metric | match | — | — | 8 rankings per Case (BM25 top 10, all 100, gold first, gold last in ten, reversed, one gold at rank 3, twenty listed, empty) as fenced int lists through the row's scorer `bright_ndcg10` (`…/bright_rerank/bright_rerank.py:217-255`; `…/bright_rerank/scoring.py:119-137`) and through `fork:rerank.py:239-259` + `pytrec_eval` 0.5 `ndcg_cut_10` on qrels built by `fork:rerank.py:265-276`: `METRIC marks compared 11072 equal within 1e-9 11072 max abs diff 2.220446049250313e-16` (Checks 10). Ideal DCG counts every gold id, shown or not (`…/bright_rerank/scoring.py:132,136`). 120 `theoremqa_questions` Cases repeat a gold id; both sides count it once. An unlisted passage is unranked on both sides (`fork:rerank.py:253-254`; `…/bright_rerank/bright_rerank.py:248`). The repo's `test_ndcg_at_10_matches_pytrec_eval` (`apps/screamingface-engine/tests/unit/inspect/test_local_task_bright_rerank_scoring.py:49`) passes. |
| roll-up | deviation | score-changing | unbounded | See D8 (which Cases reach the aggregator). **The arithmetic matches.** Theirs: mean over queries per subject (`fork:retrievers.py:573,580`), then the mean of the 12 subject numbers (paper Table 41: Avg. 17.0; `fork:scripts/collect_results.py:153`). Ours: `bright_task_mean` (`…/bright_rerank/bright_rerank.py:258-297`), key `subject_mean`, named the headline by the row (`…/benchmarks.py:9038`). Same marks through both: the harness's per-question marks for 95 sheets (API failure included) through `bright_task_mean`, against the mean of the harness's own 12 `calculate_retrieval_metrics` `NDCG@10` values: `95 mark vectors, max abs diff 1.55e-06`. To four decimals, ours / theirs: BM25 top 10 `0.1460 / 0.1460` (plain mean of Cases 0.1487), all 100 `0.1460 / 0.1460`, gold first `0.4698 / 0.4698`, gold last in ten `0.2003 / 0.2003`, reversed `0.0107 / 0.0107`, one gold at 3 `0.1561 / 0.1561`, twenty listed `0.4698 / 0.4698`, empty `0.0000 / 0.0000`. Against a restatement: all 1 `1.0000 / 1.0000`, all 0 `0.0000 / 0.0000`, alternating `0.5000 / 0.5000`. `subjects 12 cases 1384` on each (Checks 10). `bright_task_mean` raises on a Case with no `task` (`…/bright_rerank/bright_rerank.py:284-285`); all 1,384 prepared Cases carry `task` and 100 `doc_ids` (Checks 5). |
| judge | not applicable | — | — | `imported_benchmark("bright_rerank")` reports `judge None` (Checks 2). The harness grades with `pytrec_eval`. |
| sampling | deviation | possibly-score-changing | unknown | See D10. Ours: `attempts=1`; the Task's config holds `max_tokens=None top_p=None temperature=None` (Checks 2, 5). Theirs, as sent by the harness's own lines on 1,384 requests: `{"max_tokens": 2048, "model": "gpt-4-0125-preview", "temperature": 0.8, "top_p": 0.8}` (`fork:rerank.py:126,138,158-165`); one call per question, five tries on an API error (`fork:rerank.py:48-67`; `API-failure tries made by call_api per question: {5.0}`) (Checks 8, 9). |

## Deviations

Bounds are counts of Cases whose mark can differ. Two sets recur, both recomputed from the pinned file (Checks 6):

- **The 841 Cases with a gold passage among the 100 shown** (1,384 − 543). Per subject: biology 67, earth_science 100, economics 62, psychology 63, robotics 66, stackoverflow 70, sustainable_living 77, leetcode 97, pony 109, aops 58, theoremqa_questions 53, theoremqa_theorems 19. On the other 543 every reading scores 0 on both sides.
- **The 495 Cases where BM25's own top 10 scores above 0.** Per subject: biology 47, earth_science 72, economics 34, psychology 31, robotics 39, stackoverflow 46, sustainable_living 42, leetcode 60, pony 58, aops 24, theoremqa_questions 33, theoremqa_theorems 9. The 495 are a subset of the 841.

**Declared status.** "Card" is the Task's README, section "Where this differs from the paper" (`…/bright_rerank/README.md:116-157`), as it read at the end of the audit. "Row" is the description on the catalogue row (`…/benchmarks.py:8964-8972`). The row carries no `# NAMED DEVIATION` comment line and does not link the card; the description names its deviations in its own text.

| | on the card | on the row description |
|---|---|---|
| D1 no ranking scores 0 | yes, `:124` | yes, `:8964-8966` |
| D2 digit strings | yes, `:128` | yes, `:8968-8969` |
| D3 last block | yes, `:125` and `:90-91` | yes, `:8966-8967` |
| D3 cut-off final block | yes, `:126` | no |
| D4 repeats keep first place | yes, `:129` | no |
| D5 `2.0` and `true` | yes, `:130` | no |
| D6 system message as user text | yes, `:146` | no |
| D7 ten ids asked | yes, `:147` | no (says ten are asked, `:8956-8957`, not that the harness differs) |
| D8 failed Case | yes, `:148` | our behaviour only, `:8970-8972`; not that the harness scores BM25's order |
| D9 gold labels | yes, `:154` | no (a comment at `:9020-9021`) |
| D10 sampling | yes, `:145` | yes, `:8970` |
| D12 backticks inside a string | yes, `:127` | no |
| D13 limit 1: a line after the answer that starts with a `json` fence scores 0 | yes, `:136-137` | no |
| D13 limit 2: a cut-off block whose fence follows other text on its line; the block before it is graded | yes, `:138-139` | no |
| D13 limit 2, four spellings (bare `\r`, U+2028 or form feed, no-break-space indent, four backticks) | no | no |

### D1 — a reply with no readable ranking scores 0; `rerank.py` keeps BM25's order

- **Declared** on the card and the row; also the scorer's comment (`…/bright_rerank/bright_rerank.py:239-240`).
- **Where.** Ours: `parse_ranking` returns `None` (`…/bright_rerank/scoring.py:70,83-84,90-91`) → `Score(value=0.0)` (`…/bright_rerank/bright_rerank.py:241-247`). Theirs: `parse_json` returns `None` (`fork:rerank.py:167-174`, `:179-180`) → every candidate scored `args.k - rank_id` in BM25's order (`fork:rerank.py:248-251`).
- **What differs.** With no fenced JSON that parses, ours gives 0 and theirs gives BM25's nDCG@10 for that question.
- **Severity / bound.** `score-changing`, `495/1384 = 0.358`. Headline ceiling 0.146 if every reply is unreadable. Ours is never higher.
- **Evidence.** Seventeen shapes score 0 here and BM25's mark there, differing on exactly the 495: bare list, fence without a tag, tags `JSON`, `Json`, `json` after a space, `json5`, `jsonc`, a `~~~json` fence, prose, empty reply, `json null`, an earlier `json` fence left unclosed with text before the list, a 5,000-digit JSON number, a list nested 100,000 deep, and the three single-block cut-offs. `ours<fork 495`, fork `kept BM25 (100 scored)` on 1,384, on each (Checks 9). The harness's bare `except:` (`fork:rerank.py:172-173`) catches the `ValueError` and `RecursionError` that ours catches at `…/bright_rerank/scoring.py:90`. Real replies: 1 of 240 had no ranking (Case 646); the harness kept BM25's order there, whose mark is 0.0, so 0 real marks differ (Checks 11).

### D2 — digit strings (`"3"`) are read as passage numbers; `rerank.py` drops them

- **Declared** on the card and the row; also `…/bright_rerank/scoring.py:110-113`.
- **Where.** Ours: `_passage_number` (`…/bright_rerank/scoring.py:103-116`), strings of one to nine ASCII digits (`:44`). Theirs: `[indices_map[r] for r in response if r in indices_map]` with integer keys (`fork:rerank.py:146,181`): a string is never a key. An all-string list becomes an empty ranking, which is not `None`, so the fallback at `fork:rerank.py:248` does not fire and the question scores 0.
- **Severity / bound.** `score-changing`, `841/1384 = 0.608`. Either direction.
- **Evidence.** Sheets: a gold-first list as digit strings is `ours>fork 841, equal 543`; zero-padded to nine digits the same; strings and ints alternating, string first, `ours>fork 841`; ten non-gold strings ahead of the gold numbers, `ours<fork 841`. Zero-padded to ten digits: 0 on both sides, equal on 1,384 (Checks 9). Real replies: 59 of 240 lists are all digit strings; the harness's reader returned `fork ranking length 0` for all 59. 38 marks differ, ours higher on all 38 (Case ids 2, 4, 8, 106, 107, 117, 119, 120, 122, 123, 221, 222, 225, 227, 233, 237, 238, 239, 323, 325, 329, 331, 426, 432, 434, 440, 442, 539, 541, 543, 643, 645, 1015, 1017, 1018, 1019, 1134, 1318); the other 21 score 0 on both sides. Headline 0.2811 here, 0.2023 through the harness's reader and its own `calculate_retrieval_metrics` (Checks 11). This measured item alone exceeds the tolerance.
- **The card's "35 lists" sentence** (`…/bright_rerank/README.md:156-157`) is true of the run it names. Three report files dated 2026-12-02 hold one set of 240 replies; 35 of its 240 lists are all digit strings. That run showed 30 passages per prompt, an earlier Benchmark revision. The 2026-12-03 run at 100 passages has 59 (Checks 11).

### D3 — only the last closed `json` block is read, and a cut-off final block is no ranking; `rerank.py`'s greedy pattern spans from the first `json` fence to the last fence

- **Declared** on the card (`:125`, `:126`, `:90-91`) and, for the last-block rule only, on the row; also `…/bright_rerank/scoring.py:30-32,60-63,79-82`.
- **Where.** Ours: non-greedy pattern (`…/bright_rerank/scoring.py:36`), the last match only (`:76-78`), and `None` when a `json` fence starts a line after it (`:41,83-84`). Theirs: one greedy pattern (`fork:rerank.py:168`).
- **What differs, by shape (Checks 9):**

  | reply | here | `rerank.py` | marks |
  |---|---|---|---|
  | draft list, then final list | final list | BM25's order | `ours>fork 767, equal 617` |
  | list, then a fence that is not `json` | the list | BM25's order | `ours>fork 767` |
  | list, then a lone trailing fence | the list | BM25's order | `ours>fork 767` |
  | unparseable `json` block, then a list | the list | BM25's order | `ours>fork 767` |
  | list, then a cut-off `JSON`, spaced-`json`, untagged or `python` fence | the list | BM25's order | `ours>fork 767` |
  | list, then an unparseable `json` block | 0 | BM25's order | `ours<fork 495` |
  | list, then a `json` object | 0 | BM25's order | `ours<fork 495` |
  | list, then a `json` block cut off (mid list, whole list unclosed, opener only; flush, indented by spaces or a tab, list on the opener's line, `\r\n` ends) | 0 | BM25's order | `ours<fork 495` |
  | a `python` fence, then the `json` list | the list | the list | equal 1,384 |
  | a `json` draft never closed, then directly a closed `json` list | **the draft** | BM25's order | `ours>fork 767` with a gold-first draft; `ours<fork 495` with a non-gold draft |
  | list, then a closed non-`json` fence that holds a closed `json` example | the example | BM25's order | `ours<fork 495` with a non-gold example |

- **The cut-off rule against `rerank.py`.** For a draft followed by a cut-off block, and for a single cut-off block, both sides find no ranking: ours scores 0, theirs keeps BM25's order. That is D1's mechanism and D1's 495 Cases. The rule adds no Case to the bound.
- **Card wording.** "Two fenced blocks … the pattern fails" (`…/bright_rerank/README.md:125`) holds when the second fence follows the `json` block. A non-`json` fence before it is read by both.
- **"An earlier block is never read" does not hold in two cases.** That is the card's wording at `…/bright_rerank/README.md:90-91`, and the reader's INVARIANT at `…/bright_rerank/scoring.py:60-63`. First, the unclosed-draft row above: the pattern pairs the draft's opener with the next opener's backticks, so the draft is the block read and the final list is not. The same in all three readers; constructed only. Second, D13's limit 2, which the card itself now states at `:138-139`.
- **Severity / bound.** `score-changing`, `841/1384 = 0.608`. Either direction.
- **Evidence on real replies.** Three-backtick marks per reply `{2: 238, 4: 1, 0: 1}`; our pattern finds one closed `json` block in 239 and none in 1. The one four-mark reply (Case 531) has another block before its `json` block; both sides read it and mark it 0.0. 0 real marks differ under D3 (Checks 11).

### D4 — a repeated passage number keeps its first place; `rerank.py` gives it its last

- **Declared on the card** (`…/bright_rerank/README.md:129`); absent from the row description.
- **Where.** Ours: `number not in ranking` (`…/bright_rerank/scoring.py:98`). Theirs: `cur_score[r] = args.k - rank_id` in a loop over the list (`fork:rerank.py:253-254`), so a later repeat overwrites the earlier, higher score.
- **Severity / bound.** `score-changing`, `841/1384 = 0.608`.
- **Evidence.** A gold-first list repeating its first entry at the end: mean mark 0.4646 here, 0.3006 there; `ours>fork 813, equal 571` (Checks 9). Pinned by `test_a_repeated_number_keeps_its_first_place` (`apps/screamingface-engine/tests/unit/inspect/test_local_task_bright_rerank_scoring.py:157`). Real replies: no list in the 2026-12-03 run has a repeated entry; one in the 2026-12-02 set does (Case 339) (Checks 11).

### D5 — `2.0` and `true` are not passage numbers here; `rerank.py` accepts them

- **Declared on the card** (`…/bright_rerank/README.md:130`); absent from the row description.
- **Where.** Ours: `type(entry) is int` (`…/bright_rerank/scoring.py:108`). Theirs: `r in indices_map` (`fork:rerank.py:181`); `2.0 == 2` and `True == 1` hash alike, so both find the integer key.
- **Severity / bound.** `score-changing`, `841/1384 = 0.608`. Floats: ours is never higher. `true`: either direction.
- **Evidence.** A gold-first list of floats: 0 here, the int list's mark there; `ours<fork 841`. `true` ahead of a gold-first list: `ours>fork 14, equal 1370`. Nine non-gold numbers then `true`: `ours<fork 188, equal 1196` (Checks 9). Real replies: entry types are `int` in 180 lists and `str` in 59, no float or boolean (Checks 11).

### D6 — the system message reaches the Candidate as the first lines of the user text

- **Declared on the card** (`…/bright_rerank/README.md:146`) and at plugin level (`…/capture.py:75-79`); absent from the row description.
- **Where.** Ours: the Task declares `system_message(SYSTEM_MESSAGE)` (`…/bright_rerank/bright_rerank.py:307`); capture joins the messages with a blank line (`…/capture.py:549`). Theirs: a `system` turn and a `user` turn (`fork:rerank.py:72,157`).
- **Severity / bound.** `possibly-score-changing`, `unknown`.
- **Evidence.** `cases whose input does not start with SYSTEM_MESSAGE+blank line: []` over 1,384 Cases; the harness sent `('system', 'user')` on 1,384 requests (Checks 5, 8).

### D7 — the prompt asks for 10 ids; the harness does not fix that number

- **Declared on the card** (`…/bright_rerank/README.md:147`); the row description says ten are asked, not that the harness differs.
- **Where.** Ours: `RANKED_IDS_ASKED = 10` (`…/bright_rerank/bright_rerank.py:92`). Theirs: `{topk}` in the prompt (`fork:rerank.py:155`) is `--k`, an argument with no default (`fork:rerank.py:210`) that also sets the score offsets (`fork:rerank.py:251,254`). The value behind Table 3 is not published.
- **Severity / bound.** `possibly-score-changing`, `unknown`. Only ten places are scored, so ten is the natural reading, but not a documented one.

### D8 — a failed Case leaves its subject's mean; `rerank.py` credits BM25's order

- **Declared on the card** (`…/bright_rerank/README.md:148`). The row description states our behaviour (`…/benchmarks.py:8970-8972`, `failure_policy="coverage_declare"` at `:8984`) but not the harness's.
- **Where.** Ours: `bright_task_mean` never sees a failed Case (`…/bright_rerank/bright_rerank.py:289-290`). Theirs: after five failed tries `call_api` returns `None` (`fork:rerank.py:48-67`), `rerank` returns `None` (`fork:rerank.py:183`), and BM25's order is scored (`fork:rerank.py:248-251`).
- **What differs.** A prompt longer than the Candidate's context (the largest is 778,456 characters) is dropped from our mean and scored as BM25 in theirs.
- **Severity / bound.** `score-changing`, `unbounded`: which Cases fail depends on the Candidate, up to all 1,384.
- **Evidence.** With the stand-in client raising on every call, `fork API-failure mark == BM25's own mark on 1384 of 1384` (Checks 9). The recorded run had `failures 0` and coverage 1.0. A reply cannot fail a Case by raising in the reader: 0 raises on 134,248 sheet replies, 12 fixed edge replies and 2,000,000 random replies (Checks 9, 12).

### D9 — candidates and gold labels come from a later dataset revision than the paper's numbers

- **Declared on the card** (`…/bright_rerank/README.md:154`) and in a comment on the row (`…/benchmarks.py:9020-9021`); absent from the row description.
- **Where.** Ours: `BRIGHT_REVISION = c12d4458…` (`candidates:build/build_candidates.py:34`). Theirs: `load_dataset('xlangai/bright', …)` with no revision (`fork:rerank.py:217,224`; `fork:run.py:42,46`).
- **What differs.** Against the harness as it runs today, nothing on `gold_ids`: `main` is `8c3fa985`, whose only change after our pin is `gold_ids_long` for 11 biology questions (0 `gold_ids` rows differ). Against `3066d29c`, 24 Cases' `gold_ids` differ, with 117 labels added and 3 removed: biology 7, earth_science 3, robotics 1, stackoverflow 13. The 12 `documents` files have equal LFS oids at both revisions and no Case's `excluded_ids` differs, so the candidate lists are unaffected.
- **Severity / bound.** `score-changing`, `24/1384 = 0.0173`. Case ids: 15, 42, 49, 50, 58, 63, 66, 110, 111, 194, 484, 526, 528, 532, 534, 535, 536, 537, 538, 540, 601, 615, 617, 641. In 12 of them an added gold id is among the 100 shown.
- **Measured effect on BM25's own order.** Headline 14.49 under `3066d29c` labels, 14.60 under the pin (+0.0011). Biology 18.69 → 19.08, earth_science 27.17 → 27.71, stackoverflow 18.41 → 18.81; robotics unchanged at 13.58 (Checks 6).

### D10 — sampling: the Engine's settings, not `temperature=0.8, top_p=0.8, max_tokens=2048`

- **Declared** on the card (`…/bright_rerank/README.md:145`) and the row (`…/benchmarks.py:8970`).
- **Where.** Ours: nothing imposed. Theirs: `fork:rerank.py:126,138,158-165`.
- **What differs.** Temperature and nucleus, plus the 2,048-token cap. A capped reply that never closes its list is BM25's order in theirs (D1) and 0 in ours; when a draft block came first, the cut-off rule and its limits (D13) decide.
- **On the recorded run.** Its Candidate set `max_tokens=8192` and its own system prompt in its url4; that is the Candidate's choice, not the Benchmark's. All 240 replies ended `finish_reason stop`.
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D11 — the reranker itself

Not a deviation of the Benchmark, but it limits the comparison. The paper's 17.0 is one Candidate, `gpt-4-0125-preview` (paper: "GPT-4 refers to the version gpt-4-0125-preview throughout this work"), under D1's fallback and D10's settings. Any Candidate's score on this Benchmark is beside it, not above or below it on one scale.

### D12 — three backticks inside a JSON string end the block early here; `rerank.py` reads the list

- **Declared on the card** (`…/bright_rerank/README.md:127`) and in the reader's comment (`…/bright_rerank/scoring.py:33-35`); absent from the row description.
- **Where.** Ours: the non-greedy pattern stops at the first three backticks after `json` (`…/bright_rerank/scoring.py:36`), so the block is cut inside the string and does not parse → 0. Theirs: the greedy pattern runs to the last fence (`fork:rerank.py:168`), the list parses, and the string entry is dropped by the map filter (`fork:rerank.py:181`).
- **Severity / bound.** `score-changing`, `841/1384 = 0.608`. Ours is never higher.
- **Evidence.** A gold-first list with one extra entry of three backticks: 0 here on 1,384 Cases, the int list's mark there; `ours<fork 841`. The same in all three readers. Pinned by `test_three_backticks_inside_a_string_end_the_block_early` (`apps/screamingface-engine/tests/unit/inspect/test_local_task_bright_rerank_scoring.py:138`). Constructed only (Checks 9, 11).

### D13 — the cut-off rule's line-start test: its two limits

Narrowed from the earlier record, and kept under this number because the code, a test and the spec cite "Fidelity Record D13" (`…/bright_rerank/scoring.py:37-38`; `apps/screamingface-engine/tests/unit/inspect/test_local_task_bright_rerank_scoring.py:126`; `docs/spec/2026-11-20-bright-rerank-task.md:58`).

- **What the earlier record found is fixed.** The text of a `json` opener in a closing sentence, in inline code, on the closing fence's line, or in mid line inside an unclosed fence no longer scores a complete list 0: read on 1,384 of 1,384 Cases, equal to the reader at `62a8e9cca`. Pinned by `test_naming_the_json_fence_after_the_last_block_does_not_unread_it` (`apps/screamingface-engine/tests/unit/inspect/test_local_task_bright_rerank_scoring.py:125`).
- **Where.** Ours: `_JSON_OPENER` (`…/bright_rerank/scoring.py:41`), searched from the end of the last closed block (`:83`). Theirs: the greedy pattern (`fork:rerank.py:168`), which fails on every shape below, so BM25's order is kept (`kept BM25 (100 scored)` on 1,384 for each).
- **Limit 1, declared (`…/bright_rerank/README.md:136-137`): a line after the answer that starts with a `json` fence scores a complete list 0.** Shapes: a wrapped sentence whose next line begins with the fence, flush or indented; an unclosed non-`json` fence holding such a line; an opener glued to three backticks; a cut-off `jsonc` fence. Each: 0 here, the list at `62a8e9cca`, BM25's order there; `ours<fork 495`, and 841 Cases against our reader at `62a8e9cca`. It cannot be told from the reply the rule is for (a draft, then a real block cut off).
- **Limit 2, declared (`…/bright_rerank/README.md:138-139`): a cut-off final block is caught only when its fence starts a line; otherwise the block before it is graded.** Shapes: "Corrected:" or a bold label before the fence; a list-item dash or a blockquote mark before it; the opener on the closing fence's line; a one-line reply. Each: the draft's mark here and at `62a8e9cca`, 0 at `f6acb790d`, BM25's order there; `ours>fork 767, equal 617` with a gold-first draft. Against the harness this is D3's mechanism.
- **Limit 2, four spellings not on the card.** The fence does start a line to a person, but not to the pattern, so the draft is graded:
  - bare `\r` line ends;
  - U+2028 or a form feed as the line break;
  - an opener indented with no-break spaces;
  - an opener written with four backticks.

  Each: `ours>fork 767`; now ≠ `f6acb790d` on 841 Cases; now = `62a8e9cca`. The card's sentence covers "other text on the same line", not these. A closed list with bare `\r` ends is read (equal on 1,384), so the reader accepts the spelling when the block is closed and misses it when it is cut off.
- **Severity / bound.** `score-changing`. Limit 1: `495/1384 = 0.358`, ours never higher. Limit 2: up to `841/1384 = 0.608`, either direction (767 measured with a gold-first draft). Neither adds a Case beyond D1's and D3's sets.
- **Evidence.** The sheets (Checks 9); 2,000,000 random replies (Checks 12). Constructed only: in the 479 closed blocks of the two real sets every opener is at the very start of a line, nothing but whitespace follows the last block, and no reply holds `\r`, U+2028, a form feed or four backticks (Checks 11).
- **Wording beside the rule.** The comment at `…/bright_rerank/scoring.py:82` and the test comment at `apps/screamingface-engine/tests/unit/inspect/test_local_task_bright_rerank_scoring.py:112` say "on a line of its own". The pattern asks only that the fence start a line: an opener with the list on the same line also counts (0 on 1,384 Cases).

## Checks run

- [ ] **Read-only on the checkout.** Not ticked as written: `git status --porcelain` was not empty before or after. Both times it listed the same ten modified files and the one untracked file, 11 lines. This audit wrote nothing under the repo. `git rev-parse --short HEAD` → `f6acb790d` before and after. `git diff | shasum` → `f4e18c5114f1…` before, `b6e744bf16a3…` after; the difference is the card paragraph added by another session (`git diff` of the card shows the cut-off row and the nine new lines; `scoring.py` sha256 `88259b74…` both times). Every file this audit created was under `$SCRATCH` (`/private/tmp/claude-501/s/000296580942/scratchpad/fidelity3/audit-6rBGsD`), deleted at the end with its parent folder. Python ran with `PYTHONDONTWRITEBYTECODE=1` and `-B`, pytest with `-p no:cacheprovider`.
- [x] **No keys, no model.** `env -i PATH="$PATH" HOME="$SCRATCH" UV_CACHE_DIR="$SCRATCH/uv-cache" env | grep -iE 'key|token|secret'` → empty (`grep exit=1`), before the first third-party command. The harness's lines, `pytrec_eval`, `pyarrow`, `gensim` and `pyserini` ran under that prefix (plus `HF_HUB_OFFLINE=1`, and `JAVA_HOME` for BM25) with `python -I`. Our own Engine code also ran under `env -i`, with `uv run --isolated --extra inspect`, `HF_HOME` in scratch, `HF_HUB_OFFLINE=1` and the machine's uv cache. The harness's API client was a stand-in object; no model, gateway or provider was called. The real replies were read from scratch copies of report files already on disk.
- [x] **Harness over paper.** Paper Table 43's prompt (Gemini's) is not the OpenAI path's, and Table 3's BM25 row differs from Table 2's → Upstream notes.
- [x] **Declared is not a finding.** D1 to D10, D12 and D13's two limits are declared on the card; D1, D2, D3 (last block), D10 also on the row. Findings: four spellings of D13's limit 2, and the unclosed-draft shape under D3. The row has no `# NAMED DEVIATION` comment line and no link to the card; see Upstream notes.
- [x] **Every cell has evidence.** Each `match` names its command and output line. The four required free checks ran on both sides.
- [x] **Every `file:line` is copied from command output.** Ours: `cat -n` of `scoring.py`, of `bright_rerank.py` (`sed -n '60,310p'`) and of the card (`sed -n '116,170p'`, re-taken after the card changed); `sed -n '8940,9045p'` and `grep -n` on `benchmarks.py`; `grep -n` and `sed -n` on `prepare.py`, `capture.py`, `single_shot.py`; `cat -n … | sed -n '40,220p'` and `grep -n "def test_…"` on the two test files; `cat -n … | sed -n '48,68p'` on the spec. Fork: `cat -n rerank.py | sed -n '40,80p;120,280p'`, `cat -n retrievers.py | sed -n '190,228p;540,588p'`, `cat -n run.py | sed -n '36,70p'`, `sed -n '130p;153p' scripts/collect_results.py`, and `ast` line numbers for the nodes run. Builder: `cat -n … | sed -n '25,60p'` and `grep -n` on `build/build_candidates.py`.
- [x] **Every citation names its tree.** `fork:` = xlang-ai/BRIGHT at `d99e8391d967d4c2b3a74732530d2309e2fc92b6`. `candidates:` = `https://huggingface.co/datasets/shubham3121/bright-bm25-top100/tree/9c43d743859d706f448e87fed9ca6550eeb86da7`. "paper Table N" = arXiv 2407.12883v4 PDF. `…/` as defined above Dimensions. `docs/spec/…` is repo-relative.
- [x] **A verdict never claims more than its evidence.** `not-comparable` rests on measured bounds (D2 on real replies through the harness's reader; D1's 495 Cases on the sheets).
- No `ours` override was set.

1. Start: `git rev-parse HEAD` → `f6acb790dbb2a7b8e1eb5c6855efcc770999c9be`; branch `OME-2012-bright-rerank-task`; `git diff | shasum` → `f4e18c5114f117b98869ed21002b39f5693f6b85`. Package: `bright_rerank.py` (310 lines), `scoring.py` (143), `README.md` (193 at the start). Row at `…/benchmarks.py:8947`; Cases row at `…/prepare.py:2446`. `git diff` of the grading files: the opener pattern and its search in `scoring.py`, one line in `benchmarks.py` (`published_revision`), one line in each of the two pin tests. `bright_rerank.py` has no diff.
2. Engine root, `uv run --isolated --extra inspect python -B -c …`: `fingerprint 38457929649529a4`, `revision 38457929649529a4` (= `published_revision`, `…/benchmarks.py:8948`), `origin screamingface`, `harness_url https://github.com/xlang-ai/BRIGHT/tree/d99e8391…`, `judge None`, `declaration BenchmarkDeclaration(failure_policy='coverage_declare', interaction='single_shot', difficulty='hard', attempts=1)`, `whole_run_headline subject_mean`, `inspect-ai 0.3.263 inspect-evals 0.20.0`. `scripts/fidelity_check.py` → `bright_rerank stale fingerprint 0e9f3f4aaea9c5cc → 38457929649529a4`. Recomputed after the card changed: `38457929649529a4`.
3. `git clone https://github.com/xlang-ai/BRIGHT harness && git checkout d99e8391d967d4c2b3a74732530d2309e2fc92b6` → `d99e8391… 2025-09-13 Update citation in README.md`. `git log --follow -- rerank.py` → `84af2f2 2024-07-16`, `af2edba 2024-06-12`. Paper: `arxiv.org/abs/2407.12883` lists v1 to v4, "last revised 26 Mar 2025"; `pdftotext -layout` on the v4 PDF. Table 3, BM25 block: MiniLM 100 → 8.3; Gemini 10 → 15.7; GPT-4 10 → 17.4; GPT-4 100 → 17.0. Table 41, GPT-4 top 100: 33.8, 34.2, 16.7, 27.0, 22.3, 27.7, 11.1, 3.4, 15.6, 1.2, 2.0, 8.6, Avg. 17.0; its "None" row: 19.2, 27.1, 14.9, 12.5, 13.5, 16.5, 15.2, 24.4, 7.9, 6.2, 9.8, 4.8, Avg. 14.3. Table 2 BM25: 18.9, 27.2, 14.9, 12.5, 13.6, 18.4, 15.0, 24.4, 7.9, 6.2, 10.4, 4.9, Avg. 14.5. §5.1: "rerank the top k = {10, 100} retrieved documents … detailed prompts can be found in Table 43". Table 43 is titled "Gemini prompt to rerank documents".
4. Pins. HF tree API for the candidates repo at `9c43d743…`: `candidates.jsonl 246403587`, LFS oid `96680ec95fd27c7586ce84239a97e2e20d1a1ac3d279f1b9107789fdd00878ea`. `shasum -a 256` of the scratch copy of the cache snapshot (folder name `9c43d743…`) and of `/Users/shubham/Repos/OpenMined/bright-bm25-candidates/candidates.jsonl` → the same. `git hash-object` of the local `build/build_candidates.py` → `605d1373…`, `build/requirements.txt` → `4faa43af…`, `candidates.report.json` → `13875703…`, each equal to the blob oid at the pin. Dataset access: route 1 (local copies at the pinned revisions; `xlangai/BRIGHT` snapshot folder `c12d4458…`, copied into `$SCRATCH`, read offline). The twelve pre-correction `examples` files were fetched from `xlangai/BRIGHT@3066d29c9651a576c8aba4832d249807b181ecae` and biology's from `8c3fa985` (public, anonymous), each checked against its LFS oid.
5. Ours, Cases and prompts (`ours_side.py cases`): `samples 1384 spec case_count 1384`; `Task config max_tokens=None top_p=None temperature=None`; `prepared cases 1384`; `case_digest computed e7b45d42fc126347e23f3a9cd33f8b5be80a0821157d3359a20a88ffaef38f46 equal sealed: True`; `case_set_digest computed 41e60e2f816bd73a80446eb288f2e93cd0bd6006bf7014449990c539477e064b equal sealed: True`; `sha256 over the per-Case sha256 hex digests of all inputs 80735457c71124139ceb53e10350e8d2a71a54cca9e4ce1e5c738d1b147f5b98`; `cases whose input does not start with SYSTEM_MESSAGE+blank line: []`; `cases whose input minus that prefix != Sample.input: []`; `cases where prepared_case(sample, n, input, spec) != the captured record: []`; `cases whose Grading Material lacks task or 100 doc_ids: []`; `cases whose Grading Material target/doc_ids/task differ from the candidates file: []`; `grading material keys ['metadata', 'target'] ['doc_ids', 'task']`; `input chars median/max 144857.0 778456`.
6. Dataset (`dataset_check.py` under `env -i`; own code with `pyarrow 26.0.1` and `pytrec_eval 0.5`): `parquet files checked 24 sha256 != LFS oid at c12d4458: 0`; `documents files at 3066d29c with LFS oid equal to c12d4458's: 12 of 12`; `downloaded 3066d29c examples files whose sha256 != LFS oid at 3066d29c: 0`; `rows 1384 | task order in the file equals builder TASKS: True`; the mismatch line quoted in Dimensions; `Cases with a repeated gold id: 120 {'theoremqa_questions': 120}`; `Cases with a gold passage among the 100 shown: 841 {…}` and `Cases where BM25's own top 10 scores above 0: 495 {…}` with the per-subject counts quoted in Deviations; `BM25 nDCG@10 x100, pinned labels … {'biology': 19.08, 'earth_science': 27.71, 'economics': 14.87, 'psychology': 12.53, 'robotics': 13.58, 'stackoverflow': 18.81, 'sustainable_living': 15.0, 'leetcode': 24.37, 'pony': 7.86, 'aops': 6.2, 'theoremqa_questions': 10.36, 'theoremqa_theorems': 4.88}, 14.6, 14.87`; `3066d29c labels: {'biology': 18.69, 'earth_science': 27.17, … 'stackoverflow': 18.41, …}, 14.49, 14.76`; `Cases whose gold_ids differ 3066d29c vs c12d4458: 24 {'biology': 7, 'earth_science': 3, 'robotics': 1, 'stackoverflow': 13}` with the ids quoted in D9; `labels added/removed (set): 117 3 | Cases whose excluded_ids differ: [] | changed Cases where an added gold id is among the 100 shown: 12`; `biology rows main(8c3fa985)/pin 103 103 gold_ids differ: 0 gold_ids_long differ: 11`. HF API: `main sha 8c3fa985016abc6b0e914d82dd01950e0669c0b7 gated False`; commits `8c3fa985 2026-11-18`, `c12d4458 2026-11-07`, `3066d29c 2025-03-01`.
7. The harness's BM25 (`fork_bm25.py <subject>` under `env -i` with `JAVA_HOME=/opt/homebrew/opt/openjdk@21/…`; `pyserini 1.6.0`, `gensim 4.4.0`, `numpy 2.4.6`, `scipy 1.17.1`): `retrieval_bm25` compiled from `fork:retrievers.py:196-225`, fed the pinned parquet in the shape `fork:run.py:47-51,59-65` builds, its scores passed through a JSON round trip and `fork:rerank.py:241`. `top-100 lists identical to the file`: pony 112/112, theoremqa_theorems 76/76, robotics 101/101, biology 103/103, economics 103/103, psychology 101/101, stackoverflow 117/117, sustainable_living 108/108, aops 111/111, earth_science 116/116, theoremqa_questions 194/194, leetcode 142/142. Lists holding an exact score tie: 33, 27, 88, 103, 48, 48, 115, 69, 59, 82, 178, 5 in that order, so tie order matters and agrees. These BM25 scores were the score file for every harness run below.
8. Prompt, both ways (`fork_side.py prompts` under `env -i`): `fork nodes run: [('call_api', 48, 67), ('format_chat', 70, 75), ('OpenAIModel', 125, 183), ('calculate_retrieval_metrics', 544, 588)] | main loop lines 239 259 | qrels block lines 265 276`; `fork model settings: 0.8 0.8 2048 gpt-4-0125-preview`; `cases rendered by the fork: 1384`; `message roles: {('system', 'user'): 1384}`; `system messages: Counter({'You are a helpful assistant': 1384})`; `request settings sent: {'{"max_tokens": 2048, "model": "gpt-4-0125-preview", "temperature": 0.8, "top_p": 0.8}': 1384}`; `sha256 over all (fork system + '\n\n' + fork user): 80735457c71124139ceb53e10350e8d2a71a54cca9e4ce1e5c738d1b147f5b98 (hash of the per-Case hex digests joined)`, equal to ours in Checks 5. This aggregate is built from per-Case digests, so it is not the earlier record's `22cccdb9…`, which hashed the texts themselves.
9. Answer sheets, both sides. Ours (`ours_side.py sheets`): every reply through `bright_ndcg10`, and through `parse_ranking` of `git show f6acb790d:…/bright_rerank/scoring.py` and of `git show 62a8e9cca:…/bright_rerank/scoring.py`: `sheets: cases 1384 shapes 97 replies 134248`; `raises (reader now / at f6acb790d / at 62a8e9cca): {}`. Theirs (`fork_side.py sheets` under `env -i`): every reply through `fork:rerank.py:140-183,239-259`, whole subjects at a time, and `pytrec_eval` on qrels from `fork:rerank.py:265-276`: `fork raises: {('nested_list_entry', 'TypeError'): 1384, ('object_entry', 'TypeError'): 1384, ('scalar_json', 'TypeError'): 1384}`; `pytrec on an empty run for a query: {'q': {'ndcg_cut_10': 0.0}}`; `API-failure tries made by call_api per question: {5.0}`; `fork API-failure mark == BM25's own mark on 1384 of 1384`; `sets: 841 495 495 subset of 841: True`. `compare.py` table (mean mark now / at `f6acb790d` / at `62a8e9cca` / fork; Cases equal, ours lower, ours higher against the fork; Cases where the reader now differs from each earlier reader):

   | shape | now | f6a | 62a | fork | equal | ours< | ours> | now≠62a | now≠f6a |
   |---|---|---|---|---|---|---|---|---|---|
   | ints, out_of_range_mixed, twenty_listed, ten_digit_int_among_ints, huge_digit_string_5000_among_ints, python_fence_then_json_list, list_then_plain_text_after, crlf_single_list, cr_single_list | 0.4646 | 0.4646 | 0.4646 | 0.4646 | 1384 | 0 | 0 | 0 | 0 |
   | digit_strings, nine_digit_strings | 0.4646 | 0.4646 | 0.4646 | 0.0000 | 543 | 0 | 841 | 0 | 0 |
   | mixed_str_int | 0.4646 | 0.4646 | 0.4646 | 0.1604 | 543 | 0 | 841 | 0 | 0 |
   | string_first_pushes_gold_to_place_11, floats, backticks_inside_a_string_entry | 0.0000 | 0.0000 | 0.0000 | 0.4646 | 543 | 841 | 0 | 0 | 0 |
   | dup_first_then_again_last | 0.4646 | 0.4646 | 0.4646 | 0.3006 | 571 | 0 | 813 | 0 | 0 |
   | true_then_ints | 0.4646 | 0.4646 | 0.4646 | 0.4623 | 1370 | 0 | 14 | 0 | 0 |
   | nine_non_gold_then_true | 0.0000 | 0.0000 | 0.0000 | 0.0202 | 1196 | 188 | 0 | 0 | 0 |
   | ten_digit_strings, object_with_list, bracketed_strings, json_string, empty_list | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 1384 | 0 | 0 | 0 | 0 |
   | bare_list_no_fence, fence_without_json_tag, upper_JSON_tag, mixed_case_Json_tag, space_before_json_tag, json5_tag, jsonc_tag, tilde_fence, prose_only, empty_reply, json_null, first_block_unclosed_then_list, huge_json_int_5000_digits, list_nested_100000_deep, single_block_cut_off_mid_list, unclosed_fence, single_block_opened_and_empty | 0.0000 | 0.0000 | 0.0000 | 0.1487 | 889 | 495 | 0 | 0 | 0 |
   | two_blocks_last_is_answer, json_block_then_other_fence, list_then_lone_trailing_fence, unparseable_then_list_last_block, list_then_upper_JSON_block_cut_off, list_then_space_json_block_cut_off, list_then_untagged_fence_cut_off, list_then_python_fence_cut_off, list_then_upper_JSON_closed_block, unclosed_gold_draft_then_closed_list | 0.4646 | 0.4646 | 0.4646 | 0.1487 | 617 | 0 | 767 | 0 | 0 |
   | list_then_unparseable_last_block, list_then_object_last_block, unclosed_draft_then_closed_list, list_then_literal_opener_in_prose_with_later_fence, list_then_non_json_fence_holding_opener, list_then_closed_fence_holding_json_example, literal_opener_in_prose_before_list | 0.0000 | 0.0000 | 0.0000 | 0.1487 | 889 | 495 | 0 | 0 | 0 |
   | draft_then_block_cut_off_mid_list, draft_then_whole_list_no_closing_fence, draft_then_opened_and_empty, draft_then_indented_opener_cut_off, draft_then_tab_indented_opener_cut_off, draft_then_opener_with_list_on_its_line_cut_off, draft_then_crlf_cut_off, list_then_jsonc_block_cut_off, list_then_unclosed_non_json_fence_holding_opener_line_start, list_then_line_start_mention_in_wrapped_prose, list_then_line_start_mention_indented, list_then_opener_glued_to_three_backticks | 0.0000 | 0.0000 | 0.4646 | 0.1487 | 889 | 495 | 0 | 841 | 0 |
   | bm25_draft_then_block_cut_off_mid_list (draft = BM25's top ten) | 0.0000 | 0.0000 | 0.1487 | 0.1487 | 889 | 495 | 0 | 495 | 0 |
   | draft_then_midline_opener_cut_off, draft_then_bold_label_midline_opener_whole_list, draft_then_list_item_opener_cut_off, draft_then_blockquote_opener_cut_off, draft_then_opener_glued_to_closing_fence, draft_then_opener_on_closing_fence_line, one_line_reply_cut_off, draft_then_bare_cr_cut_off, draft_then_u2028_cut_off, draft_then_formfeed_cut_off, draft_then_nbsp_indented_opener_cut_off, draft_then_four_backtick_opener_cut_off | 0.4646 | 0.0000 | 0.4646 | 0.1487 | 617 | 0 | 767 | 0 | 841 |
   | list_then_literal_opener_in_prose, list_then_literal_opener_in_inline_code, list_then_opener_on_the_closing_fence_line, list_then_unclosed_non_json_fence_holding_opener_midline | 0.4646 | 0.0000 | 0.4646 | 0.1487 | 617 | 0 | 767 | 0 | 841 |
   | nested_list_entry, object_entry | 0.2105 | 0.2105 | 0.2105 | raises | — | — | — | 0 | 0 |
   | scalar_json | 0.0000 | 0.0000 | 0.0000 | raises | — | — | — | 0 | 0 |

   The differing Cases equal the 841 on every row whose count is 841, and equal the 495 on every row whose count is 495. On every row whose fork mean is 0.1487 the fork's outcome was `kept BM25 (100 scored)` on 1,384 Cases. In `unclosed_draft_then_closed_list` and `list_then_closed_fence_holding_json_example` our reader parsed a list on 1,384 Cases (the draft, the example); their 0.0000 is that list's mark.
10. Metric and roll-up (same runs, then `compare.py` and `rollup.py`): `METRIC marks compared 11072 equal within 1e-9 11072 max abs diff 2.220446049250313e-16`; `the fork's own per-query marks through bright_task_mean vs the fork's calculate_retrieval_metrics per subject, mean of 12: 95 mark vectors, max abs diff 1.55e-06 (the harness rounds each subject to five places)`; the nine `ours / theirs` lines quoted in Dimensions, each with `subjects 12 cases 1384`; `all 1: 1.0000 / 1.0000`, `all 0: 0.0000 / 0.0000`, `alternating: 0.5000 / 0.5000`; `max |subject_mean now - float returned at 62a8e9cca| over 18 vectors: 0.0`; `bright_task_mean -> {'subject_mean': 0.75, 'subjects': 2, 'cases': 3} | Engine split with the row's whole_run_headline: (0.75, {'subjects': 2, 'cases': 3})` through `_headline_and_run_metrics` in `…/single_shot.py`.
11. Real replies. `/Users/shubham/Repos/OpenMined/screamingface/bright-eval/reports/bright-gemini-3-flash-preview-240cases-20261203-104525.json`, read from a scratch copy (`revision bd0184b8a241a4aa`, `openrouter/google/gemini-3-flash-preview`, 20 Cases per subject, `score 0.2811 coverage 1.0 failures 0`). Ours (`real_ours.py`): `recorded inputs whose sha256 != our rendered Case: 0`; `status {'scored': 240} finish_reason {'stop': 240}`; `three-backtick marks per reply: {2: 238, 4: 1, 0: 1} | closed json blocks (our pattern): {1: 239, 0: 1}`; `where each closed block's opener sits: {'at the very start of a line': 239}`; `after the last closed block: {'nothing or whitespace': 239}`; `replies with the text ```json after their last closed json block: [] | with any three backticks after it: []`; `line endings: {'has \r\n': 0, 'has bare \r': 0, 'has U+2028/U+2029/FF/VT/NEL': 0} | other fence spellings: {'```JSON or other case': 0, '``` json (space)': 0, '~~~ fence': 0, 'four backticks': 0, 'json5/jsonc/jsonl tag': 0}`; `list length: {10: 239} | list entry types: {'int': 180, 'str': 59} | lists all digit strings: 59`; notes: Case 644 holds an out-of-range entry, Case 646 has no closed json block; `marks: reader now == recorded grade (4 dp): 240 of 240`; `marks that change between the reader at 62a and the reader at f6a: 0 []`, `… f6a and … now: 0 []`, `… 62a and … now: 0 []`; `headline: reader now 0.2811 | at f6a 0.2811 | at 62a 0.2811 | recorded marks 0.2811 | report score 0.2811`. Theirs (`fork_side.py real` under `env -i`): `fork outcomes: {'fork ranking length 10': 179, 'fork ranking length 0': 59, 'fork ranking length 9': 1, "fork kept BM25's order (100 scored)": 1}`; `real replies: 240 | marks equal ours vs fork: 202 | differ: 38`; `ours higher: 38 ours lower: 0 | of the differing, fork ranking empty: 38 | fork-empty rankings where marks are equal (both 0): 21`; `headline ours 0.2811 | fork marks, mean of subject means 0.2023 | BM25 on these Cases 0.1218 | difference ours - fork 0.0788`; `fork's own calculate_retrieval_metrics per subject … mean of 12 = 0.2023`; Case 646 `ours 0.0 fork 0.0 BM25 0.0`; Case 644 `ours 0.3066 fork 0.3066`; Case 531 `ours 0.0 fork 0.0`.
    The three 2026-12-02 files beside it (`bright-eval/reports-1/…-20261202-070804.json`, `bright-eval/reports-2/…-20261202-092259.json`, `bright-eval/…-20261202-100012.json`) hold identical replies (one sha256 over the 240 outputs; the first cost $2.31, the other two $0). Their prompts show 30 passages (`highest passage number in the prompt: {30: 240}`), so `recorded inputs whose sha256 != our rendered Case: 240`. On them: `closed json blocks: {1: 240}`, every opener at the very start of a line, nothing after the last block; `list entry types: {'int': 205, 'str': 35} | lists all digit strings: 35`; one repeated entry (Case 339); 0 marks change between any two of the three readers; headline 0.2204 with all three. The harness's reader on that set: `fork ranking length 0` on 35, mean of 12 subjects 0.1756.
12. Reader robustness and the belief.
    - `fuzz.py 2000000` (seeded; 37 tokens: fences with tags `json`, `JSON`, spaced `json`, four backticks; `\n`, `\r\n`, `\r`, U+2028, form feed, no-break space, spaces, tabs; lists, prose, list and blockquote marks): `random replies 2000000`; raised 0; `now != 62a : 517`; `now != 62a: now None, before a ranking : 517`; `now != f6a : 6644`; `now != f6a: now a ranking, at f6a None : 6644`; `f6a != 62a : 7161`; `among now != 62a: {'no later three backticks': 427, 'a later three backticks exists': 90, '... and it is glued to the opener': 90}`; `now != f6a, what precedes the opener: {'no newline before it (same line as the closing fence)': 3065, 'four-backtick fence': 2285, 'text before it on its line': 638, 'after a bare \r': 164, 'after U+2028 or form feed': 435, 'indented by NBSP / other whitespace / \r': 57}`; `unexplained: 0 []`; `scanner mismatches: []`. The script's "four-backtick fence" bucket is any opener with a backtick directly before it. The belief was stated by a scanner that finds the last closed block with `str.find`, not with the reader's patterns; it agreed with the reader at `62a8e9cca` on what the last block is on every reply.
    - `edge.py`: `fixed edge replies 12 raised 0` (a 4,301-digit number, objects nested 100,000 deep, `1e400`, `NaN`, non-ASCII digits, a NUL byte, 1,000 unclosed fences, 500 closed blocks then an opener, an opener glued to a closing fence, 100,000 newlines then a line-start opener, 100,000 lines of spaces after the list, a lone surrogate). Timing lines are in Upstream notes.
13. Repo tests: `uv run --isolated --extra inspect pytest tests/unit/inspect/test_local_task_bright_rerank.py tests/unit/inspect/test_local_task_bright_rerank_scoring.py -q -p no:cacheprovider` → `68 passed`. `… pytest tests/unit/inspect/test_benchmark_fingerprints.py tests/unit/inspect/test_published_revisions.py tests/unit/inspect/test_whole_run_metric.py -q -p no:cacheprovider` → `246 passed`.
14. Authors' recorded replies: none found. Looked in the harness repo at `d99e8391` (the only `.json` files are under `configs/`; `grep -rln rerank .` finds `rerank.py` alone), the paper's appendix (Tables 41 to 43), and the `xlangai` Hugging Face organisation (`xlangai datasets listed 40`; only `xlangai/BRIGHT` matches).
15. End: `rm -rf` of the scratch folder; `git rev-parse --short HEAD` → `f6acb790d`; `git diff | shasum` → `b6e744bf16a3…`; `git status --porcelain` → the same 11 lines; merge-base with `origin/main` `898dbe1e9`.

## Recommended paid runs

None is needed for the verdict. If the row were ever to claim comparability, these would have to be sized:

- **D1, D3, D8, D13 and the 2,048-token cap together.** One full 1,384-Case run of a GPT-4-class Candidate, graded twice from the same replies: once by our scorer, once by `rerank.py`'s own reader as run in Checks 9.
- **D6, D7, D10.** A 240-Case A/B (first 20 per subject) with a real system turn, `topk` 10 against 100, and `temperature=0.8, top_p=0.8, max_tokens=2048`.

No judge is involved.

## Upstream notes

- **The paper's reranking table was not run on the paper's main-table BM25.** Table 41's "None" row (Avg. 14.3) differs from Table 2's BM25 row (Avg. 14.5) on seven subjects, by 1.9 points on Stack Overflow (16.5 vs 18.4). Its first nine columns equal an older BM25 row still embedded in `fork:scripts/collect_results.py:130`. The candidates GPT-4 reranked for the published 17.0 are therefore not what the pinned harness and data yield today, and cannot be rebuilt from anything published. Our candidates are what the pinned `retrieval_bm25` yields (Checks 7) and reproduce Table 2 under the pre-correction labels. Bound: unknown, on the published number's side.
- **The row's comment cites Table 3's BM25 = 14.3** (`…/benchmarks.py:9018`). The card prints Table 2's 14.5 as the like-for-like figure and explains the 14.3 (`…/bright_rerank/README.md:107-114`).
- **Biology under pre-correction labels is 18.69 here; Table 2 prints 18.9.** The other eleven subjects agree to one decimal. Not explained.
- **Paper Table 43 is not the prompt that produced the GPT-4 rows.** It is titled "Gemini prompt" and says "related to the query". `fork:rerank.py:148-156` (the OpenAI path) says "related to query", adds "First think step by step and write the reasoning process…", and adds a system message (`fork:rerank.py:157`). The harness wins; ours copies the OpenAI path.
- **`--k` and `--input_k` have no defaults** (`fork:rerank.py:209-210`) and no script in the repo calls `rerank.py`.
- **Three of GPT-4's top-100 numbers sit far below BM25**: LeetCode 3.4 (BM25 24.4), AoPS 1.2 (6.2), TheoremQA-Questions 2.0 (9.8). Under the pinned `rerank.py` a failed or unparsed reply returns BM25's order, so these cannot be fallbacks. An all-string list would score 0 there (D2). Recorded, not resolved.
- **The harness pins no dataset revision** (`fork:rerank.py:217,224`; `fork:run.py:42,46`). Run today it reads `main` (`8c3fa985`), whose passage-level `gold_ids` equal our pin's.
- **The harness's reader stops the run on three reply shapes ours scores.** A nested-list entry, an object entry, and a fenced JSON scalar each raise `TypeError` at `fork:rerank.py:181`, outside `call_api`, on 1,384 of 1,384 Cases (Checks 9). Ours reads the remaining ints, or scores 0. There is no harness mark to compare with.
- **The row has no `# NAMED DEVIATION` comment line and does not link the Task card.** Its deviations are named in the description text, and the card lists the rest. This record counts both as declared, as the earlier records did. A reviewer applying the rule's forms strictly would call D4 to D9, D12, D13 and the cut-off rule undeclared on the row.
- **The spec's sentence on where the paper's parser credits a reply ours does not** (`docs/spec/2026-11-20-bright-rerank-task.md:63-65`) names D12 and D5. D1 (BM25's order kept), one direction of D2 and D13's limit 1 are of the same kind.
- **A timing, not a mark: an unclosed `json` fence followed by a long run of whitespace is slow to read, here and in `rerank.py`.** Both patterns try the lazy or greedy scan once per whitespace character. Measured on an opener followed by n newlines (Checks 12): n = 4,000 → 0.05 s here, 0.03 s there; 8,000 → 0.21 s, 0.14 s; 16,000 → 0.85 s, 0.54 s. The time grows with the square of n. The reader at `62a8e9cca` takes the same time, so the cut-off rule did not cause it, and the new opener pattern itself is linear (100,000 newlines then an opener: 0.001 s). A reply that degenerates into newlines inside its final block is a plausible way to hit an output cap. Whether a slow scorer can fail a Case in the Engine was not checked.
- **[inspect_evals v0.20.0](https://github.com/UKGovernmentBEIS/inspect_evals/tree/v0.20.0) has no BRIGHT task** in the row's provenance (`…/benchmarks.py:8985-8989`: "no eval.yaml and no inspect porter"). `comparable-to-inspect` does not apply to this origin.
