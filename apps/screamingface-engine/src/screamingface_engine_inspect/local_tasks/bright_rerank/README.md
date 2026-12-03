# BRIGHT reranking

BRIGHT ([paper](https://arxiv.org/abs/2407.12883)) is a retrieval benchmark: 1,384 questions
over 12 subjects, each with a corpus and a list of gold documents. The Engine cannot run a
retriever, so this Benchmark runs BRIGHT's own **reranking** experiment instead: BM25 picks
100 candidates per question once, offline, and the Candidate puts them in order.

This is a **local Task**: it is written in this package, not imported from `inspect_evals`.

## Dataset

- **Candidates:** [`shubham3121/bright-bm25-top100`](https://huggingface.co/datasets/shubham3121/bright-bm25-top100),
  file `candidates.jsonl` (246 MB), pinned at commit
  `9c43d743859d706f448e87fed9ca6550eeb86da7` and sha256 `96680ec9…878ea`. The loader refuses
  any other bytes. Licence CC-BY-4.0.
- **Built from:** [`xlangai/BRIGHT`](https://huggingface.co/datasets/xlangai/BRIGHT) at
  revision `c12d4458a1366f45d614bfa4531a92907f09f4e4`, with the paper's BM25
  (`retrieval_bm25` in the authors' `retrievers.py`). The builder lives in the candidates
  dataset's `build/` folder, not in this repo.
- **Cases:** all 1,384 questions. One row holds a question, its gold document ids and BM25's
  top 100 documents, best first.

## The prompt

`rerank.py`'s OpenAI-path prompt, byte for byte, after its system message "You are a helpful
assistant". The Candidate sees the question and the first `CANDIDATES_SHOWN` candidates
numbered `[1]`, `[2]`, ...: all 100, one of the paper's two settings (it reranks 10 and 100).
It is asked for step-by-step reasoning and then the ten most relevant numbers, best first, as
a fenced JSON list.

Prompts are long: about 145,000 characters at the median and 778,000 at the largest.

## Scoring

- **Case score:** the scorer maps the numbers back to document ids and computes nDCG@10 with
  binary gain, equal to `pytrec_eval`'s `ndcg_cut_10` for the same order. In [0, 1]; the paper
  prints ×100.
- **Headline:** the mean of the 12 subject means (`bright_task_mean`).
- A gold document that is not among the shown candidates still counts in the best possible
  score, so many Cases cannot reach 1.0. 543 of the 1,384 questions have no gold document
  among the 100 shown and score 0 for any reranker.

## Baselines

- BM25's own order, from the pinned file through this scorer: 0.146. The paper's Table 2
  prints 14.5 (×100). Its reranking table (Table 3) starts from a different BM25 run, at 14.3.
- GPT-4 reranking BM25's top 100: 17.0 (×100), paper Table 3 (arXiv v4).
- No human baseline is published.

## Where this differs from the paper

- A reply with no readable ranking scores 0. `rerank.py` keeps BM25's order in that case.
- The reply reader takes the last fenced JSON list; `rerank.py`'s pattern fails on a reply
  with two fenced blocks.
- A passage number written as a digit string (`"3"`) is read as that number; `rerank.py` drops
  it. The prompt shows no example list, and in a 240-Case run on 2026-12-02 one model wrote 35
  of its lists this way.
- The Candidate's sampling settings are the Engine's, not `rerank.py`'s
  (`temperature=0.8, top_p=0.8, max_tokens=2048`).
- The prompt asks for ten numbers. `rerank.py` takes that count from an argument whose value
  for the paper's table is not published.

The Fidelity Record, `docs/benchmarks-fidelity/bright_rerank.md`, judges each of these.

## Not covered

Dedicated rerankers and classifiers (no rerank route on the gateway), other first-stage
retrievers, the long-document setting, and answering from the reranked documents with a judge.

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
