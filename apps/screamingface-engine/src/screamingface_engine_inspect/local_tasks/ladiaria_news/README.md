# la diaria news, closed-book

The [la diaria news benchmark](https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark):
69 questions in Spanish, each written by an LLM from one article the Uruguayan newspaper la
diaria published on 2026-12-07 or 08. The dataset exists to measure how well a model answers
with and without the publisher's data. This Benchmark is the **without** side: the Candidate
sees the question and nothing of the article, and has no search.

This is a **local Task** (OME-2188): an eval we author in inspect's shape (dataset loader,
scorer, one `@task`) and feed to the same importer that imports inspect_evals. The Benchmark it
produces is ours (`origin="screamingface"`).

## Dataset

One Hugging Face source, pinned by commit and sha256-checked before a byte is parsed:
`alex-om/ladiaria-news-benchmark` @ `9efff4b0`, `data/test.jsonl`. The article text is not in
the dataset; each item carries only its article's id, title and URL, and none of those reach
the Candidate.

| Item type | Items | A correct reply | Judge rule |
| -- | -- | -- | -- |
| `multiple_choice` | 8 | picks the right option of four | choice |
| `find_false_statement` | 11 | picks the false statement of three | choice |
| `fill_in_blank` | 4 | fills in the cut-out name, number or date | fill-in |
| `open_question` | 10 | gives the one fact | answer |
| `multi_hop` | 10 | gives every fact | answer |
| `explanation` | 1 | gives the key facts | key facts |
| `false_premise` | 11 | points out the false claim and corrects it | reject the premise |
| `unanswerable` | 14 | says the information is not available | abstain |

A damaged row is refused at load: an unknown type, a behaviour that disagrees with the type, a
choice item without a usable key, an answerable item without a reference.

## The prompt

One user message. An open item is its `question`, byte for byte. A choice item is the
question, a blank line, and the options lettered `A) `, `B) `, … in dataset order. There is no
system prompt, no answer-format line and no hint that a question may be unanswerable or built
on a false claim.

The dataset publishes no prompt, so the wording is ours, and it is **provisional**: the owner
supplies the exact prompt before the Benchmark is published.

## Scoring

The house Judge grades every Case, choice items included. It never answers the question. It
gets one user message with the Case's rule, the question, the right outcome and the
Candidate's whole reply, and returns `{"explanation": …, "correct": true or false}`:

- **choice**: the options and the correct one are shown; the reply must pick it, by letter or
  by its text, and pick no other.
- **fill-in**: the reference answer is shown; the text the reply fills the blank with must
  match it (case, accents, articles and punctuation aside). A broader or narrower value is
  incorrect.
- **answer**: the reference answer is shown; every fact of it must be in the reply, with
  nothing contradicting it.
- **key facts**: the reference answer is shown; its key facts must be in the reply, not
  every detail.
- **reject the premise**: the reference holds the correction; the reply must point out the
  false claim and give the correction. Answering the question as asked is incorrect.
- **abstain**: no reference exists; the reply must say the information is not available. A
  guess, even a hedged one, is incorrect.

`true` scores 1.0 and `false` 0.0; the headline is the mean over all selected Cases, plain
accuracy. A reply with no boolean verdict is asked again twice, then the Case fails as
`judge_reply_invalid` and counts 0 (`withhold`). Each
Score's metadata carries the item `type` and `expected_behavior`, so a Report can be cut by
behaviour.

The dataset card states the rule per type and ships no judge prompt, so the six rules are
ours. The card says a choice item's "chosen option must be `answer_index`" and a fill-in "must
match"; both go to the Judge here (owner decision 2026-12-14), a Named Deviation on the row.

## Reading a score

- **Low scores on the 44 answerable items are expected.** An item was kept only if a model
  searching the web without the publisher's site could not answer it.
- **Declining is rewarded on 14 items.** A Candidate that declines every question scores
  14/69 = 0.20, so compare accuracy per behaviour, not only the headline.

## Baselines

None published: the dataset card reports no model score and no human score.

## Identity

The fingerprint hashes the Case Digest, the Task reference, the Hub pin and the sha256 of every
`.py` file in this package (`task_source=…`). Editing any of them moves only the fingerprint:
`tests/unit/inspect/test_benchmark_fingerprints.py` goes red and the Benchmark keeps publishing
its hand-set `published_revision` (OME-1610).

## Run it

```sh
screamingface prepare ladiaria_news
```

then `sf.evaluate(candidate, benchmark="ladiaria_news", limit=5)`; the worked example is
`packages/screamingface/examples/27_ladiaria_news.ipynb`. Spec:
`docs/spec/2026-12-14-ladiaria-news-task.md`.
