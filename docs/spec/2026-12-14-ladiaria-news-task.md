# Spec — the la diaria news benchmark as a local inspect Task (closed-book)

- **Unit:** `ladiaria-news-task` (ledger `docs/work/2026-12-14-ladiaria-news-task.md`)
- **Stack:** `screamingface-engine` (+ one example notebook in `packages/screamingface`)
- **Ticket:** `OME-2188`, under epic `OME-2161`
- **Status:** approved by the owner on 2026-12-14

## 1. What and why

[`alex-om/ladiaria-news-benchmark`](https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark)
holds 69 Spanish questions, each written by an LLM from one article of the Uruguayan
newspaper la diaria (31 articles, published 2026-12-07 and 08). Its purpose is to measure
how well a model answers with and without the publisher's data. The article text is not in
the dataset.

This unit adds the **without** side as the Benchmark `ladiaria_news`: the Candidate sees the
question and its options, nothing else, and its reply is compared with the reference answer.
It is a local Task under `screamingface_engine_inspect/local_tasks/ladiaria_news/`, fed to the
existing importer, with FRAMES (`local_tasks/frames/`) as the template for the judged part.

The dataset card says an item was kept only if a model searching the web without the
publisher's site could not answer it. So low scores on the answerable items are the expected
result, not a defect: the Benchmark is the baseline that a run with the publisher's data
would later be compared against.

## 2. Case set

- Source: commit `9efff4b0a9ff4d518832135b3b3726183f48cba0`, file `data/test.jsonl`, sha256
  `d937419d29d26b515b1a7353c9fad19c8381cf4ee89947e03bf6ec37ad46d4d4`. The loader refuses a
  mismatch. The dataset last changed on 2026-12-10 and may change again; a new version is a
  new pin and a new Benchmark Revision.
- All 69 rows, in file order. Case id = the row's `id` (all distinct).

| Item type | Items | Expected behaviour |
|---|---|---|
| `multiple_choice` | 8 | answer |
| `find_false_statement` | 11 | answer |
| `fill_in_blank` | 4 | answer |
| `open_question` | 10 | answer |
| `multi_hop` | 10 | answer |
| `explanation` | 1 | answer |
| `false_premise` | 11 | reject the premise |
| `unanswerable` | 14 | abstain |

- A row is refused, never guessed at, when its `type` or `expected_behavior` is unknown, when
  a choice item has no `answer_index` inside its `choices`, or when an `answer` or
  `reject_premise` item has an empty `reference_answer`.

## 3. The Candidate's prompt (provisional)

The dataset publishes no prompt. The owner will supply the exact one later; until then the
Task uses the plainest form, as FRAMES and MedMCQA do: the question, and the options when
there are any. No system prompt, no article title, URL or date, and no hint that a question
may be unanswerable or built on a false claim.

- **Open items** (every type without choices): the row's `question`, byte for byte.
- **Choice items**: the question, a blank line, then the options lettered `A) `, `B) `, … in
  dataset order, one per line. No answer-format line: the Judge reads the reply (§4).

The prompt is Benchmark identity. Replacing it with the owner's prompt changes every Case
Digest, so it must land **before** the Benchmark is published; after that it is a new
Revision.

`target` is empty on every Case and the importer runs with `--no-answer-key`: 14 items have
no reference, and a judged row cannot mix keyed and key-less Cases. Every grading fact rides
the private `metadata`: `type`, `expected_behavior`, `question`, `choices`, `answer_index`,
`reference_answer`, `doc_id`.

## 4. Scoring: the Judge on every item (owner decision 2026-12-14)

One scorer, `ladiaria_judge`, gives each Case 1.0 or 0.0. The Judge never answers the
question itself. It is told the right answer and decides whether the Candidate's reply
agrees with it. It sees the question, the options with the right one marked (choice items
only), the reference answer and the Candidate's whole reply, and returns one JSON object,
`{"explanation": …, "correct": true or false}`, read by the shared judge-reply parser.

The dataset card states the rule per type but ships no judge prompt, so the prompts are
ours, one per rule:

| Rule | Items | CORRECT when |
|---|---|---|
| choice | 19 | the reply picks the right option, by its letter or by its text, and picks no other |
| fill-in | 4 | the text the reply fills the blank with matches the reference; a broader or narrower value is INCORRECT (owner's scoring rules, 2026-12-14) |
| answer | 20 | every fact of the reference answer is in the reply and nothing contradicts it; wording and language do not matter |
| key facts | 1 | the `explanation` item: the reference's key facts are in the reply, not every detail, as the card says (added after the fidelity audit, 2026-12-14) |
| reject the premise | 11 | the reply points out the false claim and gives the correction the reference holds. Answering the question as asked is INCORRECT |
| abstain | 14 | the reply says the information is not available or that it cannot know. Any guessed answer is INCORRECT |

- The Judge is the house judge, `screamingface/openrouter/openai/gpt-5.4`, with the FRAMES
  row's params (no web search, 4,096 max tokens), called through `judge_until_parsed`. A reply
  with no verdict is redrawn twice; after that the Case fails as `judge_reply_invalid` and
  counts 0 under `withhold`.
- WHY the Judge on choice items too: with no answer-format line in a provisional prompt, a
  reply may give a letter, the option's words, or both. One grading path covers all three.
  The cost is 19 more judge calls a run and a judge's error rate where a key comparison
  would be exact.

### 4.1 Headline

A Benchmark publishes one number per Run on the leaderboard: the Headline Score. Here it is
accuracy, the share of all selected Cases the Judge marked correct. A failed Case counts 0.

The three behaviours are not published as their own numbers. Each Case's Score carries its
`type` and `expected_behavior`, so anyone holding a Report can compute accuracy per
behaviour from it.

A Candidate that declines every question scores 14/69 = 0.20 from the abstain controls
alone. The README and the catalogue description say so.

## 5. Generation, failure policy, feedback

- `solver=generate()`: one Candidate call per Case, no tools, no retrieval.
- Failure policy `withhold`, as FRAMES.
- Draft Feedback off (`with_check_surface=False`), as every judged row.

## 6. The catalogue row

- `key="ladiaria_news"`, title "la diaria news (closed-book)", focus "Answering, abstaining
  and rejecting false premises on news it has not read".
- `origin="screamingface"`; the licence is an owner input (§8).
- No paper, no harness, no human baseline, no frontier score: each is `NotPublished` with its
  reason.
- `published_revision` = the fingerprint on the day it is added, pinned in the two golden
  tests.

## 7. Fidelity

The `sf-benchmark-fidelity` agent audits the Task against the dataset card, the only
reference there is. Expected verdict: `unverified` or `not-comparable`, since no published
harness or score exists. Named Deviations to declare: our Candidate prompt, our judge
prompts, and the Judge on the choice and `fill_in_blank` items where the card says "must
be" and "must match".

## 8. Decisions

Settled by the owner on 2026-12-14:

1. The Judge grades every item, choice items included (§4).
2. A provisional plain prompt now; the owner's exact prompt replaces it before publication (§3).
3. `origin="screamingface"`: the dataset's author is on the team.

Open:

4. **Licence.** The card says `other` with no text. Owner decision 2026-12-14: the row
   carries Apache-2.0 for now, with a note that it is provisional; the owner updates it when
   the publisher's terms are settled.
5. **Per-behaviour numbers on the leaderboard.** Not in this unit (§4.1). Adding them later
   needs a run-level metric and the `coverage_declare` failure policy.

## 9. Out of scope

- The **with** side: the article in the prompt, or a Candidate that queries the publisher's
  Syft Space archive. Both need the article text or a retrieval seat.
- Retrieval metrics (Recall@5, MRR): they grade a ranked list, which a Run does not have.
- A larger or refreshed item set: a new pin, a later unit.
