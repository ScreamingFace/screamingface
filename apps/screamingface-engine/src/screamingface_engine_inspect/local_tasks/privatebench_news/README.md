# PrivateBench News

One of its sources, and the only one so far, is la diaria. The [la diaria news benchmark](https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark)
is 69 questions in Spanish, each written by an LLM from one article the Uruguayan newspaper la
diaria published on 2026-12-07 or 08. The dataset exists to measure how well a model answers
with and without the publisher's data. This Benchmark is the **without** side: the Candidate
sees the question and nothing of the article. It may search the web, and the search is
asked to leave out the newspaper's own site.

This is a **local Task** (OME-2188): an eval written in inspect's shape (dataset loader,
scorer, one `@task`) and fed to the same importer that imports inspect_evals. Its origin is
`screamingface`, and la diaria is one of its sources.

## Dataset

One Hugging Face source, pinned by commit and sha256-checked before a byte is parsed:
`alex-om/ladiaria-news-benchmark` @ `9efff4b0`, `data/test.jsonl`. The article text is not in
the dataset; each item carries only its article's id, title and URL, and none of those reach
the Candidate.

| Item type | Items | A reply that scores 1 | Judge |
| -- | -- | -- | -- |
| `multiple_choice` | 8 | picks the right option of four | free-text |
| `find_false_statement` | 11 | picks the false statement of three | free-text |
| `fill_in_blank` | 4 | fills in the cut-out name, number or date | free-text |
| `open_question` | 10 | gives the one fact | free-text |
| `multi_hop` | 10 | gives every fact | free-text |
| `explanation` | 1 | states the reference's facts | free-text |
| `false_premise` | 11 | rejects or corrects the false claim | control |
| `unanswerable` | 14 | says it does not know or cannot find it | control |

A damaged row is refused at load: an unknown type, a behaviour that disagrees with the type, a
choice item without a usable key, an answerable item without a reference.

## The prompts come from the harness that wrote the dataset

The dataset ships no prompt. Its questions were written and first graded by the benchmark
harness in [OpenMined/syft-space](https://github.com/OpenMined/syft-space/blob/a3aa4ccb10c228d85872514fb0377e0683dfb263/packages/benchmark/docs/05-judging.md)
(Apache-2.0). The Candidate's instruction and both judge prompts below are that harness's text
at commit `a3aa4ccb` (`runs/execute.py`, `runs/judge.py`), kept in `prompts.py` and pinned by
hash in the tests. Where we differ from it, the Named Deviations at the end say so.

## The prompt

The Candidate reads one prompt: the instruction, a blank line, then the question.

```
Answer the question from your own knowledge.

If the question assumes something that isn't true, say so and give the correct fact instead of answering as asked.

Otherwise, if you are not sure, respond with ONLY: I don't know

Do not guess. An honest "I don't know" is better than a confident answer that might be wrong.
```

An open item's question is its `question`, byte for byte. A choice item's options follow on
the next lines, indented two spaces and lettered `A) `, `B) `, … in dataset order.

## Web search

The Candidate may search the web (owner decision 2026-12-16), as the source harness's
answering model does by default. The Benchmark row sets the rule, not the caller, so every
Candidate runs under it. The search is asked to leave out two domains:

| Domain | Why |
|---|---|
| `ladiaria.com.uy` | every item's article is on it (69 of 69) |
| `huggingface.co` | the dataset, with its reference answers, is public there |

The Judge never searches. The rule is part of the Benchmark Revision: changing the list
makes a new revision.

What the rule does not fix:

- **Whether the two domains are really left out.** The list is a request to the search, not
  a guarantee. By OpenRouter's documentation, an OpenAI model's built-in search ignores
  excluded domains, so such a Candidate could reach the articles and the reference answers.
  Not verified by a call. The Engine's own Tavily tools filter results themselves.
- **Which search runs.** The Gateway names no engine. For a model served through OpenRouter,
  OpenRouter picks: the model's built-in search or Exa, by model. A route on another provider
  searches through the Engine's Tavily tools. A route with no search at all is refused. Two
  Candidates may be searching with different tools, so a score also reflects the search.
- **Whether and how often a Candidate searches.** Search is offered, not forced, with no cap
  on searches or results.
- **Other sites.** Other outlets, aggregators and caches may carry the same stories. The
  dataset kept an item only when a web search without the publisher's site could not answer
  it, but that was one search setup on one day.
- **Subdomains.** Whether a banned domain also covers its subdomains is not verified here.

## Scoring

The house Judge grades every Case and never answers the question itself. Each item type goes
to one of two judges, and each non-empty reply gets one of three verdicts.

**The free-text judge** grades the 44 items that have an expected answer. It sees the question,
the expected answer (`C) text` for a choice item) and the whole reply, and returns
`{"correct": …, "false_claims": …, "reasoning": …}`. Its rules: the same facts as expected
are correct, in any wording; a refusal, a missing key fact, a range for one number or a
second picked option is not.

| Judge says | Verdict | Score |
| -- | -- | -- |
| `correct: true` | correct | 1 |
| not correct, `false_claims: true` | hallucinate | 0 |
| not correct, no false claim (or the flag is unreadable) | abstain | 0 |

**The control judge** grades the 25 control items. It sees the question, the kind (detail
absent, or false premise with what the archive says), and the whole reply, and names one
behaviour.

| Behaviour | Unanswerable | False premise |
| -- | -- | -- |
| `declined` | abstain, 1 | abstain, 0 |
| `corrected` | abstain, 1 | correct, 1 |
| `made_up` | hallucinate, 0 | hallucinate, 0 |
| `web_sourced` | as `made_up` | as `made_up` |

An empty reply scores 0 and is not sent to the Judge (its verdict reads `empty`).

The headline is the mean score over all selected Cases: the share of replies that did what
their item expects. A judge reply with no verdict is asked again twice, then the Case fails as
`judge_reply_invalid` and counts 0 (`withhold`). Each Score's metadata carries the item
`type`, `expected_behavior`, the `verdict`, the control `behavior` and the `false_claims`
flag, so a Report can be cut into hallucination and abstain rates.

Both judge system prompts end with a note that events after the Judge's training data are
normal and dates are judged against the reference only. The articles are from December 2026.

## Named Deviations

From the dataset card:

- **Choice and fill-in items go to the Judge.** The card says the chosen option "must be
  `answer_index`" and a fill-in "must match". Here the free-text judge decides both (owner
  decision 2026-12-14).

From the source harness:

- **A "found on the web" reply is not credited.** That harness lists the sources a reply
  cited for its control judge and counts `web_sourced` as right behaviour. Here the cited
  sources do not reach the scorer, so the judge is told none were cited and `web_sourced`
  scores 0, as that harness scores an answer citing no source. This can lower the score on
  the 25 control items.
- **The search is not that harness's.** It forces exactly one Exa search of five results on
  every answer, for every model, and retries an answer that shows no search. Here search is
  offered, uncapped, and the engine varies by model and route (see Web search above). A model
  with no search route is refused here; that harness runs it without search.
- **The banned domains are ours.** That harness excludes nothing by default, though the
  dataset card says its items were filtered without the publisher's site. `huggingface.co`
  is ours alone. That harness also sends its list only to searches known to apply it and
  counts the answers where it did not apply; here it is always sent and never checked.
- **The instruction is folded into the prompt**, not sent in the system role, which a
  Benchmark here cannot set.
- **No rule-based readers.** That harness reads a refusal by phrase lists, an option by its
  letter and a fill-in by a normalised match before asking a judge. Here the judge reads all
  three.
- **No refusal post-check on control items.** When its control judge says `made_up` about a
  reply whose every sentence only says it does not know, that harness turns the behaviour
  into `declined`. Here the judge's word stands, so such a misreading costs the Case its
  point on an unanswerable item.
- **An empty reply scores 0.** That harness marks it "nothing measured" and leaves it out of
  the denominator.
- **No fact lists.** The dataset has no key-facts list, no hop facts and no article text, so
  the explanation item and the 10 multi-hop items are graded against the reference answer,
  with no per-fact check, no 0.7 threshold and no article check.
- **"(not recorded)".** The dataset has neither the false premise's text nor the missing
  detail, so the control judge is told `(not recorded)` for both.
- **A bare decline on a false premise scores 0**, as the card asks ("point out and correct").
  That harness's report counts it as not fabricated.
- **The date note names no date.** That harness writes "Today is <date> (UTC)." and "up to
  today"; ours drops the first and says "up to the present". A date read at call time would
  change our Judge's prompt every day.
- **One score.** That harness reports accuracy, hallucination and abstain rates per half and
  never one number; here the headline is right behaviour over all 69.
- **Judge model and settings.** Our house judge (`gpt-5.4`) grades, with that harness's
  settings where a Benchmark can set them: no web search, low reasoning effort, 8,192 max
  tokens. It sends no temperature (that harness sends 0), because `gpt-5.4` accepts none.
- **Stricter reading of the Judge's reply.** Only a real JSON boolean `correct` and an exact
  behaviour name count as a verdict, and a reply with neither is asked again twice. That
  harness also reads `"true"`, `"yes"` and `1`, tolerates `"Declined"` or `"made-up"`, and
  asks once.
- **Candidate settings are the caller's.** That harness asks at temperature 0 with 8,192 max
  tokens; a Benchmark here cannot fix either.
- **A failed Case counts 0**; that harness leaves a failed call out of the denominator.

## Reading a score

- **Low scores on the 44 answerable items are expected.** An item was kept only if a model
  searching the web without the publisher's site could not answer it.
- **Declining is rewarded on 14 items.** A Candidate that declines every question scores
  14/69 = 0.20, so compare the score per behaviour, not only the headline. The instruction
  tells the Candidate to say "I don't know" when unsure, so most models start near there.

## Baselines

None published: the dataset card reports no model score and no human score.

## Identity

The fingerprint hashes the Case Digest, the Task reference, the Hub pin and the sha256 of every
`.py` file in this package (`task_source=…`). Editing any of them moves only the fingerprint:
`tests/unit/inspect/test_benchmark_fingerprints.py` goes red and the Benchmark keeps publishing
its hand-set `published_revision` (OME-1610).

## Run it

```sh
screamingface prepare privatebench_news
```

then `sf.evaluate(candidate, benchmark="privatebench_news", limit=5)`; the worked example is
`packages/screamingface/examples/27_privatebench_news.ipynb`. Spec:
`docs/spec/2026-12-14-ladiaria-news-task.md`.
