# Spec — the la diaria news benchmark as a local inspect Task

- **Unit:** `ladiaria-news-task` (ledger `docs/work/2026-12-14-ladiaria-news-task.md`)
- **Stack:** `screamingface-engine` (+ one example notebook in `packages/screamingface`)
- **Ticket:** `OME-2188`, under epic `OME-2161`
- **Status:** approved by the owner on 2026-12-14; amended 2026-12-16 (web search on, §3.1)

## 1. What and why

[`alex-om/ladiaria-news-benchmark`](https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark)
holds 69 Spanish questions, each written by an LLM from one article of the Uruguayan
newspaper la diaria (31 articles, published 2026-12-07 and 08). Its purpose is to measure
how well a model answers with and without the publisher's data. The article text is not in
the dataset.

This unit adds the **without** side as the Benchmark `privatebench_news`: the Candidate sees the
question and its options, never the article, and its reply is compared with the reference
answer. Since 2026-12-16 it may search the web under the Benchmark's rule (§3.1).
It is a local Task under `screamingface_engine_inspect/local_tasks/privatebench_news/`, fed to the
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

## 3. The Candidate's prompt (owner decision 2026-12-15)

The dataset publishes no prompt. The owner chose the closed-book instruction of the harness
that wrote the dataset: `CLOSED_BOOK_SYSTEM` in
[OpenMined/syft-space](https://github.com/OpenMined/syft-space/blob/a3aa4ccb10c228d85872514fb0377e0683dfb263/packages/benchmark/src/syft_benchmark/runs/execute.py)
at commit `a3aa4ccb` (Apache-2.0). It tells the model to answer from its own knowledge, to
correct a question that assumes something untrue, and otherwise to reply "I don't know" when
unsure. This replaces the provisional question-only prompt of 2026-12-14.

- **The instruction** is the Task's system message. Task replay folds it in front of the
  question as one prompt (instruction, blank line, question), because a Benchmark cannot set
  the Candidate's system role.
- **Open items** (every type without choices): the row's `question`, byte for byte.
- **Choice items**: the question, then the options on the next lines, indented two spaces
  and lettered `A) `, `B) `, … in dataset order (that harness's layout).
- **No tools in the Task.** Web search is the Benchmark row's rule (§3.1).

### 3.1 Web search (owner decision 2026-12-16)

The Candidate may search the web. The source harness sends the same instruction with search
on, its default (`config.py:662`), so the wording does not change. A Benchmark fixes the
search rule for every Candidate; a caller cannot turn it on or off per run. The owner chose
one Benchmark with search on over a search-off and a search-on pair.

The row declares `RetrievalPolicyDeclaration(policy_id="privatebench-news/web",
excluded_domains=("huggingface.co", "ladiaria.com.uy"))` (the owner's list):

- `ladiaria.com.uy`: every item's `article_url` is on it (69 of 69).
- `huggingface.co`: the dataset, with its reference answers, is public there.

The policy is part of the Benchmark Revision. The Judge's search stays off; the Engine
refuses a searching row whose Judge could search.

Limits, declared on the row and in the README:

- **The search is not the source harness's.** That harness forces exactly one Exa search of
  five results on every answer, for every model. Here the Gateway never names an engine
  (OME-800): through OpenRouter, OpenRouter picks the model's built-in search or Exa by
  model; a route on another provider uses the Engine's Tavily tools; a route with no search
  is refused. Search is offered, not forced, with no cap. A Benchmark cannot pin any of
  this, so a score also reflects the search.
- **The ban is a request, not a guarantee** (fidelity audit, 2026-12-16). By OpenRouter's
  documentation an OpenAI model's built-in search ignores excluded domains, so such a
  Candidate could reach the articles and the reference answers. Not verified by a call.
  Enforcing it needs a Gateway change (naming an engine that applies the list), which is
  outside this unit. That harness excludes nothing by default; the list is the owner's.
- **A "found on the web" reply is not credited.** The source harness lists the sources a
  reply cited for its control judge (`judge.py:906-917`) and counts `web_sourced` as right
  behaviour. Our scorer receives the reply's text only, so the judge is still told no source
  was cited and `web_sourced` scores 0. Carrying cited sources to the scorer is a later
  Engine change.
- **Not verified:** whether a banned domain covers its subdomains, and whether other sites
  carry the same stories.

The first paid run (Gemini 3 Flash, 2026-12-15, headline 0.1594) was made with search off at
revision `de0116d0d032f465`. It is kept as an informal search-off reference; it cannot be
repeated on the published Benchmark.

The prompt is Benchmark identity: every Case Digest changed with it. The Benchmark had never
been published, so there is no previous Revision.

`target` is empty on every Case and the importer runs with `--no-answer-key`: 14 items have
no reference, and a judged row cannot mix keyed and key-less Cases. Every grading fact rides
the private `metadata`: `type`, `expected_behavior`, `question`, `choices`, `answer_index`,
`reference_answer`, `doc_id`.

## 4. Scoring: the source harness's two judges (owner decision 2026-12-15)

One scorer, `privatebench_judge`, gives each Case 1.0 or 0.0. The Judge never answers the
question itself. The judge prompts are that harness's, from `runs/judge.py` at the same
commit, byte for byte except where §4.2 says otherwise. They replace the six rules we wrote
on 2026-12-14. The judging document they implement is
`packages/benchmark/docs/05-judging.md` in that repository.

Each item type goes to one of two judges:

| Judge | Item types | Items | Sees | Returns |
|---|---|---|---|---|
| free-text | `multiple_choice`, `find_false_statement`, `fill_in_blank`, `open_question`, `multi_hop`, `explanation` | 44 | the question (with options), the expected answer, the reply | `correct`, `false_claims`, `reasoning` |
| control | `unanswerable`, `false_premise` | 25 | the question, the kind and what the archive says, the reply | `behavior`, `reasoning` |

Each non-empty reply gets one of three verdicts, and a score (an empty reply: `empty`, 0):

| Item | Judge says | Verdict | Score |
|---|---|---|---|
| Answer | `correct: true` | correct | 1 |
| Answer | not correct, `false_claims: true` | hallucinate | 0 |
| Answer | not correct, no false claim or an unreadable flag | abstain | 0 |
| Unanswerable | `declined` or `corrected` | abstain | 1 |
| Unanswerable | `made_up` | hallucinate | 0 |
| False premise | `corrected` | correct | 1 |
| False premise | `declined` | abstain | 0 |
| False premise | `made_up` | hallucinate | 0 |

`web_sourced` is counted as `made_up`: the sources a reply cited do not reach the scorer
(§3.1), and that harness does the same for an uncited answer.

- The Judge is the house judge, `screamingface/openrouter/openai/gpt-5.4`, with the
  source harness's settings where a row can set them (no web search, low reasoning effort,
  8,192 max tokens), called through `judge_until_parsed`. A
  reply with no verdict is redrawn twice; after that the Case fails as `judge_reply_invalid`
  and counts 0 under `withhold`.
- The shared judge-reply parser gains two optional reads for this (`judge_evidence.py`): the
  explanation may come from a named field (`reasoning`), and a dialect may carry yes/no flags
  (`false_claims`) beside its verdict. A flag is a real JSON boolean or `None`; it never
  makes a reply invalid. Existing dialects name neither and are unchanged.
- Each Score's metadata carries `type`, `expected_behavior`, `verdict`, `behavior` and
  `false_claims`.

### 4.1 Headline

A Benchmark publishes one number per Run on the leaderboard: the Headline Score. Here it is
the share of all 69 selected Cases whose reply did what its item expects (owner decision
2026-12-15, over reporting accuracy on the 44 answerable items only). A failed Case counts 0.

Hallucination and abstain rates are not published as their own numbers. Anyone holding a
Report can compute them from the verdict on each Case.

A Candidate that declines every question scores 14/69 = 0.20 from the unanswerable items
alone. The instruction tells it to decline when unsure, so most models start near there. The
README and the catalogue description say so.

### 4.2 Where this departs from the source harness

- **Choice and fill-in items go straight to the free-text judge** (owner decision
  2026-12-14). That harness first reads an option by its letter and a fill-in by a
  normalised match, and a refusal by phrase lists, without a judge.
- **No fact lists.** The dataset has no `key_facts`, no `hop_facts` and no article text. The
  explanation item (1) and the multi-hop items (10) are graded against the reference answer,
  with no per-fact check, no 0.7 threshold and no article check.
- **`(not recorded)`** stands for the false premise's text and for the missing detail, which
  the dataset does not hold.
- **A bare decline on a false premise scores 0**, following the dataset card ("point out and
  correct the false claim"). That harness's report counts it as not fabricated.
- **The date note names no date.** That harness's "Today is <date> (UTC)." is dropped and
  "up to today" reads "up to the present", so the Judge's prompt does not change daily.
- **The post-check that turns `made_up` into `declined`** for an answer whose every sentence
  only says it does not know is not applied: it needs that harness's phrase lists.
- **An empty reply scores 0 with no judge call** (owner decision 2026-12-15, after the
  fidelity audit). That harness marks it "nothing measured" and leaves it out.
- **Judge settings.** The row sets that harness's where it can: no web search, low reasoning
  effort, 8,192 max tokens. No temperature (that harness sends 0): `gpt-5.4` accepts none.
- **Stricter reading of the Judge's reply**, with two re-asks: only a JSON boolean `correct`
  and an exact behaviour name are a verdict. That harness also reads `"true"`, `"yes"`, `1`
  and loosely spelt behaviour names, and asks once.
- **Candidate temperature and max tokens are the caller's.** That harness fixes 0 and 8,192.
- **One headline, our judge model, failed Cases count 0.** That harness reports rates per
  half, defaults to another judge, and leaves a failed call out of the denominator.

## 5. Generation, failure policy, feedback

- `solver=[system_message(CANDIDATE_INSTRUCTION), generate()]`: one Candidate call per Case,
  no tools in the Task; the row's retrieval policy turns the Candidate's web search on (§3.1).
- Failure policy `withhold`, as FRAMES.
- Draft Feedback off (`with_check_surface=False`), as every judged row.

## 6. The catalogue row

- `key="privatebench_news"`, title "la diaria news", focus "Answering, abstaining
  and rejecting false premises on news without the article".
- `origin="screamingface"`; the licence is an owner input (§8).
- No paper, no human baseline, no frontier score: each is `NotPublished` with its reason.
  `harness_url` is the source harness at commit `a3aa4ccb`.
- `published_revision` = the fingerprint on the day it is added, pinned in the two golden
  tests.

## 7. Fidelity

The `sf-benchmark-fidelity` agent audits the Task against the dataset card and, since
2026-12-15, the source harness at commit `a3aa4ccb` (its prompts and its judging document).
Expected verdict: `not-comparable`, since no published score exists. Named Deviations to
declare: the departures listed in §4.2, the folded instruction (§3), the uncredited
`web_sourced` reply and the provider's own search (§3.1), and the Judge on the choice and `fill_in_blank` items where the card says "must be"
and "must match".

## 8. Decisions

Settled by the owner on 2026-12-14:

1. The Judge grades every item, choice items included (§4).
2. A provisional plain prompt now; the owner's exact prompt replaces it before publication (§3).
3. `origin="screamingface"`: the dataset's author is on the team.

Settled by the owner on 2026-12-15, after reading the source harness's judging document:

6. The Candidate's instruction and both judge prompts are the source harness's (§3, §4).
7. The headline stays right behaviour over all 69 Cases (§4.1).
8. A bare decline on a false-premise item scores 0, as the dataset card asks (§4).
9. No web search for the Candidate for now. The owner may later make the dataset private and
   try runs with search on; that is a later unit.
10. The shared judge-reply parser is extended to carry `false_claims` (§4).
11. After the fidelity audit: an empty reply scores 0 with no judge call, the judge takes the
    source harness's reasoning effort and token cap, and every remaining difference from
    that harness is declared on the row and in the README (§4.2).

Settled by the owner on 2026-12-16, after the first paid run:

12. No date note in the Candidate's instruction: it stays the source harness's text. A
    model that answers from stale data is failing fairly.
13. Web search is on for the Candidate, in this one Benchmark; no search-off twin (§3.1).
    This replaces decision 9.
14. Blocked domains: `ladiaria.com.uy` and `huggingface.co`.
15. A "found on the web" reply scores 0 for now (§3.1).

Open:

4. **Licence.** The card says `other` with no text. Owner decision 2026-12-14: the row
   carries Apache-2.0 for now, with a note that it is provisional; the owner updates it when
   the publisher's terms are settled.
5. **Per-behaviour numbers on the leaderboard.** Not in this unit (§4.1). Adding them later
   needs a run-level metric and the `coverage_declare` failure policy.

Settled by the owner on 2026-12-16 and 2026-12-21:

6. **Name and key.** The card title is "PrivateBench News" (2026-12-16) and the key is
   `privatebench_news` (2026-12-21; it was `ladiaria_news`). la diaria is its one source so
   far. The Task package, scorer, schema names and retrieval policy id follow the key. No
   prompt, Case or scoring rule changed; the revision moved because the Task package did.
7. **Licence.** Apache-2.0, set by the owner (2026-12-16); no longer provisional.
8. **Search limits.** The row keeps "no cap on searches or results": any limit belongs to
   the model's provider and route, not to the Benchmark (2026-12-21).
9. **Sourced web answers on control items.** The source harness shows its judge the
   provider's list of cited pages (`url_citation` annotations) and credits a control reply
   those pages support. The Engine does not carry that list to a scorer, so such a reply
   scores 0 here, declared as a Named Deviation. It is closed in a separate Engine unit, not
   by reading links out of the reply text (2026-12-21).

## 9. Out of scope

- The **with** side: the article in the prompt, or a Candidate that queries the publisher's
  Syft Space archive. Both need the article text or a retrieval seat.
- Carrying a reply's cited sources to the scorer (a creditable `web_sourced`), pinning one
  search tool for every Candidate, and a search-off twin of this Benchmark.
- The judge-side points from the first paid run: a stricter false-premise rule, and the
  chosen option alone deciding a choice item.
- Retrieval metrics (Recall@5, MRR): they grade a ranked list, which a Run does not have.
- A larger or refreshed item set: a new pin, a later unit.
