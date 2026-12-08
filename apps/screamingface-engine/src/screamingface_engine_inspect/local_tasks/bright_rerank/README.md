# BRIGHT reranking

BRIGHT ([paper](https://arxiv.org/abs/2407.12883)) is a retrieval benchmark: 1,384 questions
over 12 subjects, each with a corpus and a list of gold documents. Matching a question to its
documents takes reasoning, not keyword overlap.

The Engine cannot run a retriever, so this Benchmark runs BRIGHT's own **reranking**
experiment. A keyword search (BM25) picks 100 candidate documents per question once, offline.
The Candidate's job is to put them in the right order.

This is a **local Task**: it is written in this package, not imported from `inspect_evals`.

## At a glance

| | |
|---|---|
| Benchmark id | `bright_rerank` |
| Cases | 1,384 questions, 12 subjects |
| The Candidate sees | The question and 100 numbered passages |
| The Candidate returns | The ten most relevant passage numbers, best first |
| Case score | nDCG@10, in [0, 1] (the paper prints ×100) |
| Headline | Mean of the 12 subject means |
| Judge | None. Grading is deterministic |
| Compared with the paper | Beside its numbers, not on the same scale (see [Fidelity](#fidelity)) |

## How one Case runs

```
offline, once      BRIGHT question ──► BM25 ──► top 100 passages ──► pinned file on Hugging Face

every run          question + 100 numbered passages ──► Candidate ──► ten numbers, best first

grading            numbers ──► document ids ──► nDCG@10 against the gold ids
```

## What is fixed and what varies

One thing varies between runs: the **Candidate** that reorders the passages, a chat model or a
Fusion. Everything else is held fixed, so two runs differ only by their reranker.

| Component | Status | Where it comes from |
|---|---|---|
| Questions, corpora and gold documents | Fixed | BRIGHT's dataset at a pinned revision |
| First-stage retriever | Fixed | The paper's BM25 (same analyzer, `k1=0.9`, `b=0.4`), run once, offline |
| Candidates per question | Fixed at 100 | The paper's top-100 setting |
| Prompt and system message | Fixed | `rerank.py`'s OpenAI path, byte for byte |
| Metric | Fixed | nDCG@10, as `pytrec_eval` computes it |
| Headline | Fixed | Mean of the 12 subject means, as in the paper |
| Reranker | **Varies** | The Candidate under test |
| Reranker's sampling settings | Varies with the Candidate | The Engine's, not `rerank.py`'s |

Two fixed parts are ours and not the paper's: how a reply is read into a ranking, and what a
failed or unreadable reply scores. Both are listed under
[Where this differs from the paper](#where-this-differs-from-the-paper).

## Dataset

| | |
|---|---|
| Candidates file | [`shubham3121/bright-bm25-top100`](https://huggingface.co/datasets/shubham3121/bright-bm25-top100), `candidates.jsonl`, 246 MB |
| Pin | Commit `9c43d743859d706f448e87fed9ca6550eeb86da7`, sha256 `96680ec9…878ea`. The loader refuses any other bytes |
| Built from | [`xlangai/BRIGHT`](https://huggingface.co/datasets/xlangai/BRIGHT) at revision `c12d4458a1366f45d614bfa4531a92907f09f4e4` |
| Built with | The paper's BM25 (`retrieval_bm25` in the authors' `retrievers.py`) |
| Builder | In the candidates dataset's `build/` folder, not in this repo |
| Licence | CC-BY-4.0 |

One row holds a question, its gold document ids and BM25's top 100 documents, best first. All
1,384 questions are Cases.

## The prompt

`rerank.py`'s OpenAI-path prompt, byte for byte, after its system message "You are a helpful
assistant".

- The Candidate sees the question, then the first `CANDIDATES_SHOWN` passages numbered `[1]`,
  `[2]`, and so on. That is all 100, one of the paper's two settings (it reranks 10 and 100).
- It is asked to reason step by step, then give the ten most relevant numbers, best first, "as
  a list of ids in a json format". The prompt does not ask for a fence.
- The reader does require one: the ranking must be a JSON list inside a fenced `json` block,
  as `rerank.py`'s parser also requires. A bare list such as `[2, 1, 3]` is read as no
  ranking and scores 0. The Benchmark's Answer Format says so, and a Candidate whose model
  does not fence its list by itself should be told to in its own prompt, as the example
  notebook does.

Prompts are long: about 145,000 characters at the median and 778,000 at the largest. A
Candidate with a small context window cannot take every Case.

## Scoring

1. The scorer reads the last fenced `json` block in the reply. If that block is not a JSON
   list, the Case scores 0 (one accepted limit: the note under "How a reply is read").
2. It maps the numbers back to document ids.
3. It computes nDCG@10 with binary gain against the question's gold ids. For the same order
   this equals `pytrec_eval`'s `ndcg_cut_10`.

The headline is the mean of the 12 subject means (`bright_task_mean`, key `subject_mean`).
Beside it the Run reports `subjects` and `cases`: how many of each the headline covers. A full
Run says 12 and 1,384. A Run over fewer subjects is a mean over those subjects only; the first
100 Cases, for example, are all biology.

**Scores are low by construction.** A gold document that is not among the 100 shown still
counts in the best possible score. For 543 of the 1,384 questions no gold document is among
the 100, so every reranker scores 0 on them.

## Baselines

| Reranker | Score (×100) | Source |
|---|---|---|
| None: BM25's own order | 14.6 | The pinned file through this scorer |
| None: BM25 in the paper | 14.5 | Paper, Table 2 |
| GPT-4 on BM25's top 100 | 17.0 | Paper, Table 3 (arXiv v4) |

No human baseline is published. The paper's reranking table starts from a different BM25 run,
at 14.3, which cannot be rebuilt from anything published.

## Where this differs from the paper

"Theirs" is the authors' `rerank.py`.

**How a reply is read**

| Situation | Here | Theirs |
|---|---|---|
| No readable ranking in the reply | Scores 0 | Keeps BM25's order |
| Two fenced blocks in the reply | Only the last fenced `json` block is read | The pattern fails, so BM25's order is kept |
| A draft block, then a final `json` block cut off before its closing fence | No ranking, so the Case scores 0. A block counts as opened when its `json` fence starts a line; naming the fence inside a sentence does not withdraw the list before it | The pattern fails, so BM25's order is kept |
| Three backticks inside a string in the list (```` [2, "```", 1] ````) | The block ends at those backticks and does not parse, so the Case scores 0 | The whole block is read and the string is dropped |
| A number written as a digit string (`"3"`) | Read as 3 | Dropped |
| A number listed twice | Keeps its first place | Gets its last place |
| `2.0` or `true` in the list | Not read as a passage number | Read as 2 and 1 |

The reader expects the reply to end with one well-formed fenced `json` block and reads
nothing else. A reply that writes more fence marks after its answer may not be read as its
author meant, here or by `rerank.py`:

- a line after the answer that starts with a `json` fence, in prose or inside another open
  fence, reads as an answer begun and not finished, so the Case scores 0;
- a final block cut off before its closing fence is caught only when its `json` fence starts
  a line. If the fence follows other text on the same line, the block before it is graded.

**How a run is made**

| Situation | Here | Theirs |
|---|---|---|
| Sampling settings | The Engine's | `temperature=0.8, top_p=0.8, max_tokens=2048` |
| System message | Arrives as the first lines of the user text | A separate system turn |
| How many numbers the prompt asks for | Ten | An argument whose value for the paper's table is not published |
| A Case that fails, for example a prompt longer than the Candidate's context | Leaves its subject's mean | Scores BM25's order |

**Data**

| Situation | Here | Theirs |
|---|---|---|
| Gold labels | BRIGHT's corrected labels (revision `c12d4458`) | The labels behind the paper's tables, which differ on 24 questions |

The digit-string rule matters in practice: the prompt shows no example list, and in a
240-Case run on 2026-12-02 one model wrote 35 of its lists as digit strings.

## Fidelity

The Fidelity Record, `docs/benchmarks-fidelity/bright_rerank.md`, gives the verdict
**`not-comparable`**: a score here sits beside the paper's 17.0, not on its scale.

- **Agrees with the authors' harness:** the metric, the mean of subject means, the prompt text
  and the candidates.
- **Does not:** how replies are read (the tables above), and the BM25 run behind the paper's
  reranking table.

The record sizes each difference by the number of Cases it can affect.

## Not covered

- Dedicated rerankers and classifiers: the gateway has no rerank route.
- Other first-stage retrievers.
- The long-document setting.
- Answering from the reranked documents with a judge.

## Identity

The fingerprint hashes the Case Digest, the Task reference, the Hub pin and the sha256 of
every `.py` file in this package (`task_source=…`). Editing any of them moves only the
fingerprint: `tests/unit/inspect/test_benchmark_fingerprints.py` goes red and the Benchmark
keeps publishing its hand-set `published_revision` (OME-1610). Whether that id moves too is
the owner's call, under [Changing a Benchmark's published revision](../../../../docs/adding-an-imported-benchmark.md#changing-a-benchmarks-published-revision).

`CANDIDATES_SHOWN` and the prompt templates are inside every Case, so changing one changes
the Case Digest and needs a re-import.

## Running it locally

```sh
# import (two clean-room replays + the two rows; already done, re-run only to re-seal)
uv run python -m screamingface_engine_inspect.importer \
    screamingface_engine_inspect.local_tasks.bright_rerank.bright_rerank:bright_rerank \
    --key bright_rerank --keep-sample-metadata --whole-run-metric honour
# prepare the Cases (downloads the pinned file; peaks at about 5.5 GB of memory)
screamingface prepare bright_rerank
```

Then `sf.evaluate(candidate, benchmark="bright_rerank", limit=5)`; see
`packages/screamingface/examples/24_bright_rerank.ipynb`. Spec:
`docs/spec/2026-11-20-bright-rerank-task.md`.
