# BRIGHT reranking

BRIGHT ([paper](https://arxiv.org/abs/2407.12883)) is a retrieval benchmark: 1,384 questions
over 12 subjects, each with a corpus and a list of gold documents. The Engine cannot run a
retriever, so this Benchmark runs BRIGHT's own **reranking** experiment instead.

## What happens

1. Offline, once: the paper's BM25 picks each question's top 100 candidates. They are
   published as [`shubham3121/bright-bm25-top100`](https://huggingface.co/datasets/shubham3121/bright-bm25-top100),
   pinned here by commit and sha256. The builder lives in that dataset's `build/` folder,
   not in this repo.
2. The Task shows the Candidate the first `CANDIDATES_SHOWN` of them: all 100, one of the
   paper's two settings (it reranks 10 and 100). Prompts are long: about 145,000 characters
   at the median and 778,000 at the largest.
3. The Candidate sees the question and the candidates numbered `[1]`, `[2]`, ... and returns
   the ten most relevant numbers, best first, as a fenced JSON list.
4. The scorer maps the numbers back to document ids and computes nDCG@10 against the gold ids.

## Prompt

`rerank.py`'s OpenAI-path prompt, byte for byte, after its system message "You are a helpful
assistant". It asks for step-by-step reasoning and then the list.

## Scoring

- **Case score:** nDCG@10 with binary gain, equal to `pytrec_eval`'s `ndcg_cut_10` for the
  same order. In [0, 1]; the paper prints ×100.
- **Headline:** the mean of the 12 subject means (`bright_task_mean`).
- A gold document that is not among the shown candidates still counts in the best possible
  score, so many Cases cannot reach 1.0. 543 of the 1,384 questions have no gold document
  among the 100 shown and score 0 for any reranker.

## Where this differs from the paper

- A reply with no readable ranking scores 0. `rerank.py` keeps BM25's order in that case.
- The reply reader takes the last fenced JSON list; `rerank.py`'s pattern fails on a reply
  with two fenced blocks.
- A passage number written as a digit string (`"3"`) is read as that number; `rerank.py` drops
  it. The prompt shows no example list, and in a 240-Case run on 2026-12-02 one model wrote 35
  of its lists this way.
- The Candidate's sampling settings are the Engine's, not `rerank.py`'s
  (`temperature=0.8, top_p=0.8, max_tokens=2048`).

## Not covered

Dedicated rerankers and classifiers (no rerank route on the gateway), other first-stage
retrievers, and the long-document setting.

## How to run

```sh
screamingface prepare bright_rerank   # first run only: download the pinned candidates (246 MB)
```

Then `sf.evaluate(candidate, benchmark="bright_rerank", limit=5)`; see
`packages/screamingface/examples/24_bright_rerank.ipynb`. Spec:
`docs/spec/2026-11-20-bright-rerank-task.md`.
