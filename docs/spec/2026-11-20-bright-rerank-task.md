# Spec — BRIGHT reranking runs as a local inspect Task: fixed BM25 candidates, the Candidate reorders them, scored by nDCG@10

- Status: proposal approved by the requester in session, 2026-11-20. Decisions D1–D9 below;
  D4 was settled by the requester on 2026-12-02 (all 100 candidates). The dataset was published on 2026-11-24.
- Component: `apps/screamingface-engine` (`screamingface_engine_inspect`).
- Ticket: OME-2012. Ledger: `docs/work/2026-11-20-bright-rerank-task.md`.
- Background: the feasibility report (Claude doc, linked from the ledger).

## TLDR

BRIGHT is a retrieval benchmark: 1,384 questions over 12 subjects, each with a corpus and a
list of gold documents. Its headline is **nDCG@10**: how well the ten highest-ranked documents
match the gold ones, averaged per subject and then over the 12 subjects.

ScreamingFace cannot run a retriever: the model under test (the Candidate) takes a prompt and
returns text, and there is no embedding seat. What it can run is BRIGHT's own **reranking**
experiment (`rerank.py` in the paper's repo): a fixed first-stage retriever picks candidate
documents, an LLM reorders them, and the new order is scored.

**The change:** a builder outside the Engine runs the paper's BM25 once and publishes each
question's top candidates as one pinned file. A local Task reads that file, shows the Candidate
the question and the numbered candidates, and a deterministic scorer computes nDCG@10 from the
order it returns. No Judge, no second model, no Engine change.

The rule that must hold: **for the same reply, our Case score equals `pytrec_eval`'s
`ndcg_cut_10`**, the function the paper scores with.

## 1. Decisions

| # | Decision | Why |
|---|---|---|
| D1 | **The first stage is the paper's BM25**, copied from `retrieval_bm25` (`pyserini` Lucene analyzer, `gensim` `LuceneBM25Model(k1=0.9, b=0.4)`), run offline. Each subject's corpus is an in-memory sparse matrix; nothing is indexed or stored except the output file. | Same candidates as the paper's reranking table. BM25 needs no embeddings and no vector database. |
| D2 | **The builder lives beside the published dataset** (its `build/` folder), not in this repo. | Every `.py` under `local_tasks/<name>/` is hashed into the Benchmark Revision; a builder there would move the Revision on an edit that changes no Case. It also keeps `pyserini`, `gensim` and Java out of the Engine. Same route FRAMES took (`docs/work/2026-10-12-OME-1481-frames-snapshot.md`). |
| D3 | **Cases come from one `candidates.jsonl`** on Hugging Face, pinned by commit and sha256, fetched with `hf_hub_download`. BRIGHT itself is pinned in the builder at `xlangai/BRIGHT@c12d4458` (includes the 2026-11-07 label corrections). | One Case Source with one hash. The Task never downloads BRIGHT's 1.33M documents. |
| D4 | **The published file holds BM25's top 100 per question; the prompt shows the first `CANDIDATES_SHOWN`, a constant in the Task, set to 100 (30 to start; raised by the requester on 2026-12-02, before first publication, to match the paper's top-100 setting).** Documents are not truncated. Changing the constant needs a re-import (it changes every prompt, so it is a new Benchmark Revision) but no rebuild of the file. | Measured on the built file (2026-11-20): at 100 the median prompt is 145k characters and the largest 778k, past some models' context windows, and a run reads 232M characters; at 30 it is 44k, 376k and 73M. The paper reranks 10 and 100, so 30 was not a paper setting. A 240-Case run at 30 (2026-12-02) showed prompts well inside a 1M-token model's window; at 100 an estimated 13 prompts pass 128k tokens and 1 passes 200k. The price of fewer candidates: questions with no gold document shown rise from 543 (at 100) to 716 (at 30) of 1,384. |
| D5 | **A reply with no readable ranking scores 0** and is flagged in the Case's metadata. Named Deviation on the row. | `rerank.py` falls back to BM25's order, which credits a model for output it did not produce. |
| D6 | **All 1,384 questions are Cases**, including those where BM25 found no gold document among the candidates. | The paper keeps them; dropping them would raise every score and break comparison. |
| D7 | **Case score = nDCG@10 with binary gain**, ideal DCG over **all** gold ids of the question; implemented in pure Python and pinned to `pytrec_eval` values by test. Documents the reply does not list are unranked. | `pytrec_eval` is a C extension; the formula is fifteen lines. Counting gold documents BM25 missed in the ideal DCG is what `pytrec_eval` does and what makes the number comparable. |
| D8 | **The Headline Score is the mean of the 12 subject means**, through a whole-run metric that groups Cases by `metadata["task"]`. | The paper averages per subject first; subjects differ in size (biology 103 questions, leetcode 142, ...), so a per-Case mean would weight them differently. Pattern: `arc_per_task_accuracy`. |
| D9 | **Prompt: `rerank.py`'s OpenAI-path prompt, byte-for-byte**, passages numbered `[1]. …` with newlines collapsed (pinned by a test on the prompt's sha256). | Same question the paper's rerankers were asked. |

Scores are in [0, 1]; the paper prints them ×100.

## 2. Reading the reply (D5, D7)

1. Find fenced ```` ```json ```` blocks in the reply; read only the **last** one. An earlier
   block is a draft the Candidate replaced and is never graded (PR #2177 review, decided by
   the requester on 2026-12-07; until then the reader walked back to an earlier list).
2. Keep entries that name a passage from 1 to K, in order, first occurrence only: a whole
   number (`3`) or the same number as a digit string (`"3"`). Anything else in the list is
   dropped. `rerank.py` drops digit strings too; reading them is a Named Deviation, decided by
   the requester on 2026-12-02 after a 240-Case run in which one model wrote 35 of its lists
   as strings and each scored 0.
3. Map numbers to document ids through the Case's private `doc_ids`.
4. No fenced block, a last block that is not a JSON list, or a `json` fence opened at the
   start of a line after the last closed block and never closed (a reply cut off while
   writing its final list; second review of PR #2177, decided by the requester on 2026-12-08.
   Naming the fence inside a sentence does not count: Fidelity Record D13) → no ranking → the Case scores 0
   with `parsed: false`. A reply the reader cannot read never raises.

`rerank.py` uses one greedy pattern from the first ```` ```json ```` to the last fence, so a
reply with two fenced blocks fails there. We read the last block instead. This mostly reads
replies the paper's parser rejects, but not only those. The Fidelity Record lists where the
paper's parser reads or credits a reply that ours does not: an unreadable reply, which the
paper credits with BM25's order (D1), a list holding three backticks inside a string, which
our pattern cuts short (D12), and `2.0` or `true` in a list (D5).

## 3. Out of scope

- A dedicated reranker or classifier (Cohere Rerank, zerank, Jev) as the Candidate: the gateway
  serves chat completions only.
- Answering from the reranked documents and judging the answer: needs a second scorer-side
  model, which the lane refuses.
- Other first-stage retrievers, and the long-document setting.

## 4. Blast radius

One new Benchmark (`bright_rerank`), one new package under `local_tasks/`, its tests and
catalogue rows. No existing Benchmark's Revision moves. No new Engine dependency.

## 5. Order of work

1. Builder, run and self-check (BM25 nDCG@10 per subject against the paper's BM25 row).
2. Owner publishes the dataset.
3. This repo: `scoring.py` first (needs no data), then the Task, importer rows, tests,
   fidelity record, notebook.
