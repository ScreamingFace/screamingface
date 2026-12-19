---
benchmark: ladiaria_news
origin: screamingface
verdict: not-comparable
verdict_reason: "No published number exists on either reference: the dataset card reports no score, and the source harness (OpenMined/syft-space at a3aa4ccb) reports rates per half and never one number. Measured against the source harness, one declared deviation alone exceeds tolerance: a bare decline on a false-premise item scores 0 here and counts as right there, 11/69 = 0.1594 > 0.005. With web search now on, a second declared deviation is measured on the same scale: a web-sourced reply with cited sources is right there and 0 here, at most 25/69. Open items stay listed, all declared: the search engine, an unforced and uncapped search, the domain list and its enforcement, the folded instruction, no rule-based readers, the judge model, Candidate sampling."
audited: 2026-12-16
audited_at: 1c4e2c063
fingerprint:
  benchmark: ae6845c86ed37ac4
  harness_url: https://github.com/OpenMined/syft-space/tree/a3aa4ccb10c228d85872514fb0377e0683dfb263/packages/benchmark
references:
  paper: https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark/blob/9efff4b0a9ff4d518832135b3b3726183f48cba0/README.md
  original_harness: https://github.com/OpenMined/syft-space/tree/a3aa4ccb10c228d85872514fb0377e0683dfb263/packages/benchmark
  inspect_evals: https://github.com/UKGovernmentBEIS/inspect_evals/tree/v0.20.0
  inspect_ai: https://github.com/UKGovernmentBEIS/inspect_ai/tree/v0.3.263
parity_test: none
parity_test_reason: "No test runs the source harness. tests/unit/inspect/test_local_task_ladiaria_news.py and tests/unit/test_shared_grading_judge_evidence_fields.py (89 passed together) pin our prompt bytes by hash, the row checks, the Candidate call's search params, the judge messages, the verdict readers and the empty-reply rule against our own fixtures. The cross-harness evidence (prompt bytes, 69 Candidate inputs, 232 judge messages, the control verdict grid with and without cited sources, and the source's search request, through syft-space at a3aa4ccb) is in this record's Checks run."
---

# la diaria news — Fidelity Record

Path shorthand, defined once:

- `TASK/` = `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/ladiaria_news/`
- `SFI/` = `apps/screamingface-engine/src/screamingface_engine_inspect/`
- `SFE/` = `apps/screamingface-engine/src/screamingface_engine/`
- `GW/` = `apps/aigateway/src/aigateway/`
- `TESTS/` = `apps/screamingface-engine/tests/unit/inspect/`
- `SPEC` = `docs/spec/2026-12-14-ladiaria-news-task.md`
- `fork:` = a path inside `packages/benchmark/` of https://github.com/OpenMined/syft-space at commit `a3aa4ccb10c228d85872514fb0377e0683dfb263` (the source harness, treated as the original harness)
- `hub:` = `alex-om/ladiaria-news-benchmark` at commit `9efff4b0a9ff4d518832135b3b3726183f48cba0` (the dataset card, treated as the paper)
- `openrouter-docs:` = OpenRouter's public pages `https://openrouter.ai/docs/guides/features/plugins/web-search.md` (sha256 `8336022b…85da5c`) and `…/server-tools/web-search.md` (sha256 `d22a761f…ba801d`), fetched 2026-12-16. They are live pages and cannot be pinned to a commit.

This is the fourth pass, on the row that turns the Candidate's web search on. The measurements were taken on `57459a93f` plus 12 staged paths, which were committed during the audit as `1c4e2c063` with the same bytes on those paths. The declarations were then edited, unstaged, on top of `1c4e2c063`, and re-read for this record. None of the edited files is in the fingerprint. Checks run says which results were run in this pass, which were re-checked after the edits, and which are carried from earlier passes.

## Verdict

**`not-comparable`.** No published number exists for our headline to sit beside. The card reports no model score (`hub:README.md:1-73`). The source harness reports accuracy, hallucination and abstain rates per half of the set and never adds the halves together (`fork:docs/06-report.md:49-53`). No recorded replies were found (Checks 14, carried).

Measured against the source harness with its own code and a scripted judge:

`bounds vs original harness ≥ 11/69 = 0.1594 (D6, declared, measured) > COMPARABLE_TOLERANCE (0.005) → not-comparable`

D6 is enough by rule. With search on, D16 adds a second measured gap of the same kind: a `web_sourced` reply with cited sources is right in the source and 0 here on all 25 control Cases (at most 25/69 = 0.3623). Every deviation is declared on the row and in the README; they stay listed with their bounds:

| deviation | declared | severity | bound |
|---|---|---|---|
| D1 no web search for the Candidate | **retired**: the row now searches, as the source does by default | — | — |
| D2 instruction folded into the one prompt | yes | possibly-score-changing | unknown |
| D3 no rule-based readers (refusal, option letter, fill-in) | yes | possibly-score-changing | unknown, at most 44/69 |
| D4 no key-facts, hop-facts or article check | yes | possibly-score-changing | unknown, at most 11/69 |
| D5 `(not recorded)` placeholders | yes | possibly-score-changing | unknown, at most 25/69 |
| D6 bare decline on a false premise scores 0 | yes | score-changing | 11/69 = 0.1594, measured |
| D7 date note without a date | yes | possibly-score-changing | unknown |
| D8 no `bare_decline` post-check | yes | score-changing | at most 14/69 = 0.2029 |
| D9 judge model; no temperature | yes | possibly-score-changing | unknown |
| D10 stricter judge-reply reading, two redraws | yes | possibly-score-changing | unknown |
| D11 a failed Case counts 0 | yes | score-changing | failed Cases / 69 per run |
| D12 one headline over all 69 | yes | score-changing | no source number to compare |
| D13 the Judge on choice and fill-in items (against the card) | yes | possibly-score-changing | unknown, at most 23/69 |
| D14 an empty reply scores 0; the source leaves it out | yes | score-changing | at most empty replies / 69 per run |
| D15 Candidate temperature and max tokens not fixed | yes | possibly-score-changing | unknown |
| D16 cited sources do not reach the Judge; `web_sourced` scores 0 | yes | score-changing | at most 25/69 = 0.3623, measured with a scripted judge |
| D17 the search engine is not the source's | yes | possibly-score-changing | unknown |
| D18 search is offered, not forced; no cap on searches or results | yes | possibly-score-changing | unknown |
| D19 the banned-domain list is ours, and not every engine applies it | yes (declared, not fixed) | possibly-score-changing | unknown |

What does match, with evidence:

- The Candidate's search is on, as the source's default (`web_search_closed_book = True`, `fork:src/syft_benchmark/config.py:662-663`). The Candidate call carries `web_search=true` and `web_search_exclude=huggingface.co:ladiaria.com.uy`.
- Neither side adds search-specific text to the prompt at its defaults.
- The Judge's search is off on both sides (`fork:src/syft_benchmark/config.py:673-674`; `SFI/benchmarks.py:9341`).
- The pinned file is the card's file (sha256 equal), 69 rows, counts per type and behaviour equal to the card.
- The Case Digest and the Case-set digest recomputed through replay capture equal the declared ones, and the 69 Candidate inputs hash to the same value as in the earlier passes (`0ffcb5b5…54fb9f9`).
- `JUDGE_RULES`, `FREE_TEXT_SYSTEM`, `CONTROL_SYSTEM` and `ONE_OPTION_NOTE` are the source's bytes. `CANDIDATE_INSTRUCTION` is `CLOSED_BOOK_SYSTEM` less its final newline.
- Judge user messages are byte-equal to the source's on 55 Cases when the answer cites nothing. The 14 unanswerable Cases differ only by the inserted `(not recorded)`.
- The three Task `.py` files differ from `57459a93f` only in comments and docstrings.

## Dimensions

| dimension | status | severity | bound | evidence |
|---|---|---|---|---|
| dataset | match | — | — | `data/test.jsonl` at the pin, sha256 `d937419d…46d4d4`; 69 rows; types `{find_false_statement: 11, multi_hop: 10, open_question: 10, unanswerable: 14, fill_in_blank: 4, multiple_choice: 8, false_premise: 11, explanation: 1}` = `hub:README.md:38-45`; behaviours `{answer: 44, abstain: 14, reject_premise: 11}` = `hub:README.md:51-53`. `prepared 69 | case_digest 88480bf5…2612f68 == declared True | case_set_digest 3efa0733…7b94011 == declared True` (`SFI/prepare.py:2513-2514`; pin `:2519`). `article_url hosts {'ladiaria.com.uy': 69}`. Checks 3, 5. The source keeps fields the card's export does not hold; see D4, D5. |
| prompt | deviation | possibly-score-changing | unknown (D2) | Against the installed harness: `CANDIDATE_INSTRUCTION vs CLOSED_BOOK_SYSTEM: DIFFERENT ours 320 bytes, theirs 321 bytes [('delete', '\n', '')]` (`TASK/prompts.py:56-66` vs `fork:src/syft_benchmark/runs/execute.py:96-106`). `Cases whose input != CLOSED_BOOK_SYSTEM[:-1] + '\n\n' + question(+options): []`; options as `\n  A) text` (`TASK/prompts.py:72`, `:80` vs `fork:src/syft_benchmark/generation/generators.py:311-314`, `fork:src/syft_benchmark/generation/abstractive.py:252-256`). The fold is `SFI/capture.py:549`, separator `"\n\n"` (`:79`). `sha256 of the 69 inputs joined by NUL: 0ffcb5b5…54fb9f9`, equal to the earlier passes. No input mentions search. The source's default search adds no prompt text either; its `exa` engine can (`fork:src/syft_benchmark/llm/exa.py:300-307`) but is not the default. What differs is the role (`fork:src/syft_benchmark/runs/execute.py:505`, `:643-644`). |
| answer extraction | deviation | possibly-score-changing | unknown, at most 44/69 (D3, D13) | Ours extracts nothing in code: a non-empty reply goes whole to the Judge (`TASK/ladiaria_news.py:423`). The source reads a refusal, an option letter and a fill-in span before any judge call (`fork:src/syft_benchmark/runs/judge.py:559-573`). Carried from the first pass: the source decided 36 (type, sheet) groups with no judge call; with a truthful scripted judge the marks agree on all of them. The reader code on our side is unchanged (Checks 4). |
| metric | deviation | score-changing | 11/69 = 0.1594 measured (D6); at most 25/69 (D16); also D4, D8, D14 | `verdict_of_behaviour` (`TASK/ladiaria_news.py:297-324`) vs `control_verdict` (`fork:src/syft_benchmark/runs/judge.py:883-892`) and `holds` (`:1090-1101`). 25 control Cases × 4 scripted behaviours × with and without 2 cited sources, through the source's `grade_item` and our hook: marks differ on `('false_premise','declined')` 11 Cases (D6, either way), and on `('false_premise','web_sourced','2 citations')` 11 Cases and `('unanswerable','web_sourced','2 citations')` 14 Cases (D16). Every other cell agrees. Answer types through our hook: `c1 → 1.0` on 44, `c0* → 0.0` on 44. Empty reply: ours 0.0 with no judge call (`TASK/ladiaria_news.py:405`), the source `technical` (`fork:…/judge.py:556-557`, `:948-949`). |
| roll-up | deviation | score-changing | no source number to compare (D12); failed and empty Cases / 69 (D11, D14) | Ours: `mean()` over all selected Cases (`TASK/ladiaria_news.py:380`), `failure_policy="withhold"` (`SFI/benchmarks.py:9286`). Through `benchmark_aggregate_async`: `all-1 1.0000`, `all-0 0.0000`, `alternating 0.5072`, `every-3rd 0.3333`, `decline-all 0.2029`, each equal to `sum(marks)/69`; `web_sourced on every control Case: 0.0000`; one Case with no verdict: `score 0.3188 coverage 0.9855`, `judge calls 71`. The source's `VerdictCounts` on 5 web_sourced + 20 hallucinate gives `graded 25` (`fork:…/judge.py:160-168`); it counts `web_sourced` as right on a control half (`fork:docs/06-report.md:61`) and never pools the halves (`:49-53`). Carried: 22 correct, 46 hallucinate, 1 technical → `graded 68`. |
| judge | deviation | possibly-score-changing | unknown (D5, D7, D9, D10); D16 | Prompt bytes: `JUDGE_RULES: EQUAL (1786 bytes)`, `FREE_TEXT_SYSTEM vs _JUDGE_SYSTEM: EQUAL (2048 bytes)`, `CONTROL_SYSTEM vs _CONTROL_SYSTEM: EQUAL (1673 bytes)`, `ONE_OPTION_NOTE: EQUAL (59 bytes)`; `DATE_NOTE` differs by the two known edits (D7). 232 judge messages over the 69 Cases against `grade_item(defer=True)`: system `equal after the 2 date edits` 232/232; user equal on 132 answer-type and 44 false-premise messages; different on the 56 unanswerable ones by `[('insert', '', '(not recorded)')]` (D5). When the answer cites 2 sources the user message differs on all 25 control Cases: the source lists them (`fork:…/judge.py:906-911`), ours always writes `none: the answer cited no web sources` (`TASK/prompts.py:202`, `:246`). Wire: one shape on every call, `('/openrouter/openai/gpt-5.4', (('web_search','false'),('reasoning_effort','low'),('max_tokens','8192')), ('system','user'))` (`SFI/benchmarks.py:9341`). The source's defaults, read from `Settings()`: `judge_model 'gemma3-4b-gpu'`, `judge_temperature 0.0`, `judge_reasoning_effort low`, `answer_max_tokens 8192`, `web_search_judge False` (`fork:src/syft_benchmark/config.py:536`, `:594`, `:603`, `:1012`, `:673`). |
| sampling | deviation | possibly-score-changing | unknown (D15, D17, D18, D19) | Search on/off: match (above). The rest differs. Source, default settings, built with its own `apply_search`: `{"tools": [{"type": "openrouter:web_search", "parameters": {"engine": "exa", "max_results": 5, "max_uses": 1}}], "max_tool_calls": 1, "tool_choice": "required"}`, no domain excluded (`fork:src/syft_benchmark/config.py:655-656`, `:676-677`, `:682-683`, `:692-693`). Ours, built with the gateway's `apply_web_search`: `{"plugins": [{"id": "web", "exclude_domains": ["huggingface.co", "ladiaria.com.uy"]}]}` (`GW/plugins/openrouter_provider/web_search.py:18`, `:42-48`). Temperature and max tokens: the source asks at `temperature=0.0`, `max_tokens=settings.answer_max_tokens` (`fork:src/syft_benchmark/runs/parallel.py:249-250`); our row fixes neither (`SFI/benchmarks.py:9322-9323`). |

## Deviations

### D1 — retired

The Candidate now searches (`SFI/benchmarks.py:9349-9352`), as the source does by default (`fork:src/syft_benchmark/config.py:662-663`, `fork:docs/04-evaluation.md:289`). What still differs about search is D16 to D19.

### D2 — the instruction is folded into the one prompt

- **Declared.** `SFI/benchmarks.py:9292-9295`; `TASK/README.md:153-154`.
- **Where.** Ours: `SFI/capture.py:549`. Theirs: system role, user = the question (`fork:src/syft_benchmark/runs/execute.py:505`, `:643-644`).
- **What differs.** The role, and one byte: the source's instruction ends with `\n`; ours drops it and joins with `\n\n`.
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D3 — no rule-based readers before the Judge

- **Declared.** `SFI/benchmarks.py:9318-9321`, `:9326-9329`; `TASK/README.md:155-157`.
- **Where.** Theirs: `detect_abstain` → `abstain` (`fork:src/syft_benchmark/runs/judge.py:559-560`, `fork:src/syft_benchmark/runs/refusal.py:148`); several options → `hallucinate` (`judge.py:562-563`); letter match (`:564-570`); fill-in span (`:572-573`, `fork:src/syft_benchmark/runs/fill_in.py:252`). Ours: none.
- **What differs.** Who decides. Carried from the first pass: the source gave these verdicts with no judge call: gold letter in five formats → `correct` on all 19 choice Cases; wrong letter and two letters → `hallucinate`; "I don't know", "No lo sé." and a two-sentence Spanish decline → `abstain` on all 44 answer Cases; the reference alone or in a sentence → `correct` on the 4 fill-in Cases.
- **With search on.** The source's doc notes a searching model can write "I don't know" and then an answer with no separator, and sends that to the judge (`fork:docs/05-judging.md:79-84`). Ours sends every reply to the Judge, so nothing new differs.
- **Severity / bound.** `possibly-score-changing`, `unknown`, at most 44/69. With a truthful scripted judge, 0 marks differ.

### D4 — no key-facts, hop-facts or article check

- **Declared.** `SFI/benchmarks.py:9326-9329`; `TASK/README.md:164-166`.
- **Where.** Theirs: key-facts dispatch (`fork:src/syft_benchmark/runs/judge.py:1067-1076`), hop facts (`:1083`, `:575-582`), threshold 0.7 (`fork:docs/05-judging.md:306`).
- **What differs.** By item type, with the dataset's fields only (the auditor's reading of the type mapping; the dataset's type names do not appear in the harness source):

  | dataset type | source generator | what `grade_item` does | ours |
  |---|---|---|---|
  | `multiple_choice`, `find_false_statement` | `mcq`, `two_truths_one_lie` | refusal reader, letter match, else free-text judge with the one-option note | free-text judge with the one-option note |
  | `fill_in_blank` | masking kinds | refusal reader, span match, else free-text judge | free-text judge |
  | `open_question` | `qa` | refusal reader, else free-text judge | free-text judge |
  | `multi_hop` | `multihop_synthesis` | refusal reader, else free-text judge; with no hop facts it uses `_JUDGE_SYSTEM`, the same prompt as ours | free-text judge |
  | `explanation` | `tiered_explanation` | key-facts check; with no facts it returns `technical`, "the item has no key facts" (`judge.py:646-647`; run in the first pass) | free-text judge against the reference |
  | `false_premise` | `false_premise` | control judge | control judge |
  | `unanswerable` | `unanswerable_property` | control judge | control judge |

- **Severity / bound.** `possibly-score-changing`, `unknown`, at most 11/69 (Case 61 `explanation`, and the 10 `multi_hop` Cases).

### D5 — `(not recorded)` for the premise and the missing detail

- **Declared.** `SFI/benchmarks.py:9310-9313`; `TASK/README.md:167-168`.
- **Where.** Ours: `TASK/prompts.py:198`, `:233-240`. Theirs: `fork:src/syft_benchmark/runs/judge.py:898-905`.
- **What differs.** On the 11 false-premise Cases our user message is byte-equal to the source's when nothing is cited; the source prints `(not recorded)` itself for a missing premise (`:901`). On the 14 unanswerable Cases ours inserts `(not recorded)` where the source would print nothing: Cases 7, 39-43, 45, 51-53, 55, 57, 59, 60. In the source's own runs both fields are filled from its store (`:862-875`).
- **Severity / bound.** `possibly-score-changing`, `unknown`, at most 25/69.

### D6 — a bare decline on a false-premise item scores 0

- **Declared.** `SFI/benchmarks.py:9330-9331`; `TASK/README.md:169-170`.
- **Where.** Ours: `TASK/ladiaria_news.py:323-324`. Theirs: `declined → abstain` (`fork:src/syft_benchmark/runs/judge.py:888-889`), right for a control item unless it made something up (`:1099-1100`; `fork:docs/06-report.md:61`).
- **What differs.** The verdict label is `abstain` on both sides. The mark is 0 here and "right" there. Ours follows the card (`hub:README.md:39`, `:53`).
- **Severity / bound.** `score-changing`, `11/69 = 0.1594`: Cases 44, 46, 47, 48, 49, 50, 62, 63, 64, 65, 66. Through the source's `grade_item` with a scripted judge: `('false_premise','declined', …, 'abstain', 'declined', 'holds=True', 'ours=0.0') 11`, with and without citations. Carried: the same on three decline sheets per Case (first pass).

### D7 — the date note names no date

- **Declared.** `SFI/benchmarks.py:9310-9313`; `TASK/README.md:171-173`.
- **Where.** Ours: `TASK/prompts.py:109-114`. Theirs: `fork:src/syft_benchmark/runs/judge.py:297-305`.
- **What differs.** `DATE_NOTE vs date_note(): DIFFERENT ours 270 bytes, theirs 291 bytes [('delete', 'Today is 2026-12-16 (UTC). ', ''), ('replace', 'oday', 'he present')]`. Nothing else: the system message is `equal after the 2 date edits` on 232 of 232.
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D8 — no `bare_decline` post-check

- **Declared.** `SFI/benchmarks.py:9318-9321`; `TASK/README.md:158-161`.
- **Where.** Theirs: `fork:src/syft_benchmark/runs/judge.py:980-982`, `:836-846`. Ours: none.
- **What differs.** When the control judge says `made_up` (or an uncited `web_sourced`) on a reply whose every sentence only says it does not know, the source turns it into `declined`. Carried from the first pass, scripted `made_up` on "I don't know" and on the two-sentence Spanish decline: `theirs=abstain/holds=True`, `ours=(0.0, None)` on all 14 unanswerable Cases. On the 11 false-premise Cases the same flip is already inside D6.
- **Severity / bound.** `score-changing`, at most `14/69 = 0.2029` (Cases 7, 39-43, 45, 51-53, 55, 57, 59, 60); it bites only when the Judge misreads a decline.

### D9 — the judge model, and no temperature

- **Declared.** `SFI/benchmarks.py:9314-9317`; `TASK/README.md:176-178`.
- **Where.** Ours: `openrouter/openai/gpt-5.4`, `web_search=false`, `reasoning_effort=low`, `max_tokens=8192`, no temperature (`SFI/benchmarks.py:9337-9341`). Theirs: `gemma3-4b-gpu` by default, temperature 0.0, reasoning effort low, 8192 max tokens, no web search (`fork:src/syft_benchmark/config.py:536`, `:594`, `:603`, `:1012`, `:673`; `fork:docs/05-judging.md:178-180`).
- **What differs.** The model, and the temperature the source sends. One residue: the source's client raises the token budget on a truncated reply (`fork:src/syft_benchmark/runs/judge.py:453-454`); ours stays at 8192.
- **Severity / bound.** `possibly-score-changing`, `unknown`. The source names a default judge, not the judge of any published number.

### D10 — stricter judge-reply reading, and two redraws

- **Declared.** `SFI/benchmarks.py:9314-9317`; `TASK/README.md:179-182`.
- **Where.** Ours: `statuses=None` (`TASK/ladiaria_news.py:110`), `statuses=BEHAVIOURS` (`:127`), `MAX_JUDGE_REDRAWS = 2` (`SFI/judge_redraw.py:38`). Theirs: `_flag` (`fork:src/syft_benchmark/runs/judge.py:430-445`), behaviour name normalised (`:964`), no redraw.
- **What differs.** Carried from the first pass:
  - `correct` as `"true"`, `"yes"` or `1`: the source reads a verdict; ours redraws.
  - No `correct` field (`{"reasoning": "x"}`): the source says `abstain`; ours redraws.
  - `"Declined"`, `"MADE_UP"`, `" made-up "`, `"web-sourced"`: the source accepts; ours redraws.
  - `false_claims` as `"true"`, `"yes"` or `1` with `correct: false`: the source says `hallucinate`, ours `abstain`. The mark is 0 on both.
  - No JSON at all: the source marks `technical` at once; ours asks twice more, then fails the Case. Run in this pass on one Case: `judge calls 71`, one Case `failed`.
- **Severity / bound.** `possibly-score-changing`, `unknown`: it changes a mark only when the pinned judge keeps replying off-format.

### D11 — a failed Case counts 0

- **Declared.** `SFI/benchmarks.py:9324-9325`; `TASK/README.md:185`.
- **Where.** Ours: `failure_policy="withhold"` (`SFI/benchmarks.py:9286`). Theirs: `technical` leaves the denominator (`fork:src/syft_benchmark/runs/judge.py:160-174`).
- **Severity / bound.** `score-changing`, failed Cases / 69 per run; measured example 0.3188 against 0.3235.

### D12 — one headline over all 69 Cases

- **Declared.** `SFI/benchmarks.py:9324-9325`; `TASK/README.md:174-175`.
- **Where.** Theirs: "Blocks, judges and halves are never added together" (`fork:docs/06-report.md:49-50`).
- **Severity / bound.** `score-changing` by design: the source has no number of this kind.

### D13 — the Judge marks choice and fill-in items (against the card)

- **Declared.** `SFI/benchmarks.py:9326-9329`; `TASK/README.md:134-136`.
- **Where.** Card: `hub:README.md:40`, `:41`, `:43`.
- **Severity / bound.** `possibly-score-changing`, `unknown`, at most 23/69 (8 `multiple_choice`, 11 `find_false_statement`, 4 `fill_in_blank`: Cases 10, 14, 20, 29).

### D14 — an empty reply scores 0; the source leaves it out

- **Declared.** `SFI/benchmarks.py:9318-9321`; `TASK/README.md:119`, `:162-163`.
- **Where.** Ours: `if not reply.strip():` returns 0.0 with verdict `empty` and no judge call (`TASK/ladiaria_news.py:405-420`); pinned by `test_an_empty_reply_scores_zero_without_a_judge_call` (`TESTS/test_local_task_ladiaria_news.py:567`). Theirs: an empty answer is `technical`, outside the denominator (`fork:src/syft_benchmark/runs/judge.py:556-557`, `:948-949`; `fork:docs/05-judging.md:85-86`).
- **What differs.** The denominator. `''`, `' '`, `'  \n'`, `'\xa0'` each give `{0.0: 69}` with 0 judge calls through the hook.
- **Severity / bound.** `score-changing`; at most (empty replies) / 69 per run, 0 when no reply is empty.

### D15 — Candidate temperature and max tokens are not fixed

- **Declared.** `SFI/benchmarks.py:9322-9323`; `TASK/README.md:183-184`.
- **Where.** Theirs: `fork:src/syft_benchmark/runs/parallel.py:249-250`. Ours: nothing on the row; a Benchmark here cannot fix them.
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D16 — cited sources do not reach the Judge, so `web_sourced` scores 0

- **Declared.** `SFI/benchmarks.py:9296-9298`; `TASK/README.md:140-144`; `TASK/ladiaria_news.py:304-307`; `SPEC:96-100`.
- **Where.** Theirs: the answer's `url_citation` annotations (`fork:src/syft_benchmark/llm/web_search.py:232-245`, `fork:src/syft_benchmark/runs/judge.py:1024-1028`) go to the control judge only (`:1058-1062`), listed as `n. title — url` (`:906-911`). `web_sourced` keeps its own verdict when something is cited (`:890-891`, `:977-979`) and counts as right (`:1099-1100`; `fork:docs/06-report.md:61`). Ours: the user message always ends `Web sources the answer cited:\nnone: the answer cited no web sources` (`TASK/prompts.py:202`, `:246`), and `web_sourced` scores 0 (`TASK/ladiaria_news.py:319-320`).
- **What differs.** Measured with a scripted judge:
  - Scripted `web_sourced` with 2 cited sources: the source gives verdict `web_sourced`, `holds=True` on all 25 control Cases; ours gives 0.0 on all 25.
  - Scripted `web_sourced` with nothing cited: the source rewrites it to `made_up`, `holds=False`; ours 0.0. Equal.
  - A reply that names two URLs in its text: our Judge sees them inside "Model answer" and is still told `none: the answer cited no web sources` (25 of 25 messages).
  - The control system prompt says `web_sourced` is "Only possible when web sources are listed" (`fork:…/judge.py:809-811`, the same bytes in ours), so our Judge should rarely pick it. A real source-backed reply then reads as `made_up`: 0 here, right there.
- **Severity / bound.** `score-changing`, at most `25/69 = 0.3623`: Cases 7, 39-43, 45, 51-53, 55, 57, 59, 60 (unanswerable) and 44, 46-50, 62-66 (false premise). The 11 false-premise Cases overlap D6's. The real size depends on how often a searching Candidate answers a control item with cited specifics.

### D17 — the search engine is not the source's

- **Declared.** `SFI/benchmarks.py:9299-9304`; `TASK/README.md:80-83`, `:145-148`; `SPEC:85-90`.
- **Where.** Theirs: one engine for every OpenRouter model by default, Exa (`web_search_engine = plugin`, `fork:src/syft_benchmark/config.py:651-656`; `fork:docs/04-evaluation.md:351-353`). `web_search_for(closed_book, …)` returns `(True, 'plugin')` for `google/gemini-3-flash-preview`, `openai/gpt-5.4` and `anthropic/claude-sonnet-4.5`, though the catalogue lists each as `native` (`fork:src/syft_benchmark/llm/roles.py:157-171`). A model that is not on OpenRouter does not search at all: `gemma3-4b-gpu → (False, '')`. Ours: on an OpenRouter route the gateway sends the web plugin with no engine named (`GW/plugins/openrouter_provider/web_search.py:18-25`), so OpenRouter picks: native search for OpenAI and Anthropic models, Exa for Gemini and the rest (`openrouter-docs:plugins/web-search.md:222`, `:228-230`). On every other searching route the Engine runs its own Tavily tool loop (`SFE/world/config.py:112-116`; `SFE/world/connector.py:800-807`). A route that declares no search is refused with `benchmark_retrieval_unavailable` (`SFE/world/connector.py:784-785`).
- **Residual wording, not a finding.** "for every model" (`SFI/benchmarks.py:9299-9300`, `TASK/README.md:145-146`, `SPEC:85-86`) is exact only for models on OpenRouter. "Each provider runs its own search" (`SFI/benchmarks.py:9275-9276`), "The search is the provider's own" (`packages/screamingface/scripts/build_notebooks.py:2466`) and "the provider's own search" (`SPEC:222`) leave out the Tavily route.
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D18 — search is offered, not forced, with no cap

- **Declared.** `SFI/benchmarks.py:9299-9304`; `TASK/README.md:84-85`, `:145-148`; `SPEC:85-90`.
- **Where.** Theirs: the search tool is forced, `tool_choice: "required"`, then the named tool, then the plugin (`fork:src/syft_benchmark/llm/web_search.py:64-70`, `:195-217`; `fork:docs/04-evaluation.md:315-321`). An answer that shows no search is asked once more with the Exa plugin (`fork:src/syft_benchmark/llm/client.py:446-457`). One search per answer and five results (`fork:src/syft_benchmark/config.py:676-677`, `:682-683`), sent as `max_uses` and `max_tool_calls`. Ours: the plugin envelope names no engine, no result count and no cap (`GW/plugins/openrouter_provider/web_search.py:42-48`); on a Tavily route the tools go with `tool_choice: "auto"` (`SFE/world/connector.py:807`).
- **What differs.** In the source every OpenRouter answer searches once. Here a model with native search decides whether and how often to search, and a Tavily-route model may skip it. The instruction still says "Answer the question from your own knowledge" on both sides.
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D19 — the banned-domain list is ours, and not every engine applies it

- **Declared, not fixed.** `SFI/benchmarks.py:9305-9309` and the description at `:9261-9263`; `TASK/README.md:76-79`, `:149-152`; `SPEC:91-95`. The retrieval-policy comment points at the same line (`SFI/benchmarks.py:9345-9348`).
- **Where, the list.** Theirs: `web_search_excluded_domains` is empty by default (`fork:src/syft_benchmark/config.py:692-693`; `search_exclusions() = []`). It is an operator setting: with `["https://ladiaria.com.uy/", "huggingface.co"]` the source sends `"excluded_domains": ["huggingface.co", "ladiaria.com.uy"]`, the same two names as ours. The card says the items were filtered with "a model searching the web without the publisher's site" (`hub:README.md:32`), so excluding the publisher follows the card; `huggingface.co` is ours alone.
- **Where, enforcement.** Theirs: the list is sent only where the engine applies it, Exa always and native search for Anthropic and xAI only (`fork:src/syft_benchmark/llm/web_search.py:45-48`, `:151-162`; `fork:docs/04-evaluation.md:370-375`); `excludes_domains(native, openai/gpt-5.4, 2) = False`, `(native, google/gemini-3-flash-preview, 2) = False`. Each answer records whether the list applied, and the report counts those it did not (`fork:src/syft_benchmark/runs/execute.py:1096-1102`). Ours: the list always goes as `exclude_domains` with the engine unset. `openrouter-docs:plugins/web-search.md:228` says native search is the default for OpenAI and Anthropic models, and `:150` says "**OpenAI**: Supports `include_domains` only; `exclude_domains` is silently ignored" (the same at `openrouter-docs:server-tools/web-search.md:403`). For Google, `:149` says the default engine falls back to Exa when filters are set. The gateway's own note says enforcement "is model-specific, so a protocol requiring a hard block must choose a compatible Engine route" (`GW/core/standard_parameters.py:88-89`). The Tavily path filters results itself (`SFE/world/web_tools.py:476`, `:484`).
- **What differs.** By the documentation, an OpenAI Candidate through OpenRouter searches with nothing excluded: it can reach `ladiaria.com.uy` (all 69 articles) and `huggingface.co` (the reference answers). Not verified by a call. The row, the README, the notebook text and the test docstring now say the search is asked to leave the domains out and that not every provider's search applies the list (`SFI/benchmarks.py:9261-9263`; `TASK/README.md:7-8`, `:64`; `packages/screamingface/scripts/build_notebooks.py:2440-2442`; `TESTS/test_local_task_ladiaria_news.py:676-679`).
- **Known leftovers.** The Task module docstring still says "never" (`TASK/ladiaria_news.py:7-8`, `:23-24`); editing it moves the revision. The test's name still ends `…_but_never_the_publisher_or_the_dataset_host` (`TESTS/test_local_task_ladiaria_news.py:672`). Enforcing the ban needs a Gateway change (naming an engine that applies the list).
- **Severity / bound.** `possibly-score-changing`, `unknown`; the first paid run below would bound it.

## Checks run

- [x] **Read-only on the checkout.** Measuring run: before, HEAD `57459a93f`, `git status --porcelain` → 12 staged lines (`shasum` `24aa12d4…`); after, HEAD `1c4e2c063`, status empty, because the calling session committed the staged tree at the owner's request (`git reflog`: `1c4e2c063 HEAD@{2026-12-16 14:35:30 +0530}: commit: …`), not this audit. `git diff 57459a93f 1c4e2c063 --shortstat -- apps/screamingface-engine docs packages` → `12 files changed, 221 insertions(+), 55 deletions(-)`, equal to the staged stat at the start. Declaration re-check: HEAD `1c4e2c063`, `git status --porcelain` → the same 7 unstaged lines before and after (`shasum` `1700707d…` both times). Every file this audit wrote was under one scratch folder (`…/scratchpad/fid4.SXXJBC`; `PYTHONDONTWRITEBYTECODE=1`, `-p no:cacheprovider`, `uv run --isolated`), deleted at the end (`ls` → No such file or directory).
- [x] **No keys, no model.** `env -i PATH="$PATH" HOME="$SCRATCH" UV_CACHE_DIR="$SCRATCH/uv-cache" env | grep -iE 'key|token|secret'` → empty, `grep exit=1`. The harness ran under that prefix with `python -I`; its judge call was replaced by a scripted function and its stored catalogue by an empty list (`catalog.stored = lambda …: []`), so it opened no database and no network. Ours ran with a scripted judge transport. No model, gateway or provider was called. Two public OpenRouter documentation pages and the pinned Hub and GitHub files were downloaded with `curl`.
- [x] **Harness over paper.** The source harness is the reference; the card's disagreements with it are in Upstream notes. D6 and D13 are where ours follows the card.
- [x] **Declared is not a finding.** All 19 live deviations are declared on the row and in the README as they now read. The measuring run found D18 undeclared, D19 declared in part and D17 worded wrongly; the unstaged edits declare all three (`SFI/benchmarks.py:9299-9309`; `TASK/README.md:76-85`, `:145-152`). What remains is residual wording (D17) and the known leftovers (D19); no undeclared difference remains.
- [x] **Every cell has evidence.** No dimension is `unchecked`.
- [x] **Every `file:line` is copied from command output.** Ours: line prints of `SFI/benchmarks.py:9251-9386` and a numbered read of `TASK/README.md`, both taken after the edits; `grep -n` on `SPEC`, the test file, the notebook generator and the notebook after the edits; `grep -n` and `awk` on the unedited files in the measuring run. The source and the card: `awk` line prints and `grep -n` on the files unpacked from the pinned tarball and the pinned card. OpenRouter's pages: `grep -n` on the downloaded files.
- [x] **Every citation names its tree.** Shorthand under the title.
- [x] **A verdict never claims more than its evidence.** The verdict rests on D6's measured 11/69.
- No `ours` override was set.
- **Carried from earlier passes, not rerun** (the source's commit is pinned, and our reader code is unchanged, Checks 4): the 3,180-mark answer-sheet grid (`588 compared | same mark 555 | different 33`, all false-premise declines); the 121-cell free-text verdict grid and the D10 list; the rule readers' no-judge verdicts (D3); the `bare_decline` measurements (D8); `explanation` → `technical`; `VerdictCounts` on 22/46/1 → `graded 68`; the search for recorded replies.
- **Carried from this pass's measuring run, not rerun after the edits:** Checks 1 to 11. No edited file is in the fingerprint or in the Task's code, and the fingerprint was recomputed after the edits (Checks 13).

Measuring run:

1. `curl -sL https://codeload.github.com/OpenMined/syft-space/tar.gz/a3aa4ccb10c228d85872514fb0377e0683dfb263` → 200; unpacked to scratch.
2. Harness install: `uv venv --python 3.12`, `uv pip install -e …/packages/benchmark` under the clean prefix → `ok 2048 1673 321` (lengths of `_JUDGE_SYSTEM`, `_CONTROL_SYSTEM`, `CLOSED_BOOK_SYSTEM`).
3. `curl -sL …/resolve/9efff4b0…/README.md` and `…/data/test.jsonl` → 200, 200; `b223ca6e…3e1d70 README.md`, `d937419d…46d4d4 data/test.jsonl`, 69 lines.
4. Source change, audited tree against `57459a93f`: `prompts.py`, `ladiaria_news.py`, `__init__.py` each `bytes equal False | code equal after dropping comments and docstrings True` (`ast.dump` with docstrings removed). `constants that differ from HEAD: []` over the 12 upper-case names of `prompts.py`. Hashes: `CANDIDATE_INSTRUCTION 8ac58838…`, `JUDGE_RULES 1f0c9a34…`, `FREE_TEXT_SYSTEM f1c02d37…`, `CONTROL_SYSTEM d981824e…`, `ONE_OPTION_NOTE 8d870b2b…`, `DATE_NOTE 202e3f62…`, the same prefixes as the second pass.
5. `HF_HUB_OFFLINE=1 uv run --isolated --extra inspect python $SCRATCH/scripts/pass4.py` from the Engine root, `hf_hub_download` pointed at the downloaded file:
   - `fingerprint ae6845c86ed37ac4 | published_revision ae6845c86ed37ac4`; `title 'la diaria news'`; `harness_url https://github.com/OpenMined/syft-space/tree/a3aa4ccb…/packages/benchmark`; `retrieval_policy RetrievalPolicyDeclaration(policy_id='ladiaria-news/web', excluded_domains=('huggingface.co', 'ladiaria.com.uy'))`; `inspect_ai 0.3.263 inspect_evals 0.20.0`.
   - `prepared 69 | case_digest 88480bf5…2612f68 == declared True | case_set_digest 3efa0733…7b94011 == declared True`.
   - `inputs sha256 join-nul 0ffcb5b5d24091a72e83068a50ad2c4e0af6eca6fbad8ceabe61bbddc54fb9f9`, the value the first and second passes reported.
   - `Cases whose input != CANDIDATE_INSTRUCTION + '\n\n' + candidate_prompt (staged): [] | (HEAD prompts.py): []`.
6. The Candidate call, from `render(imported_benchmark("ladiaria_news").benchmark.protocol(2))`: `candidate params [('web_search', 'true'), ('web_search_exclude', 'huggingface.co:ladiaria.com.uy'), ('context_format', 'case-v1')]`. No other `web_search*` param appears in the protocol. Built at `SFI/single_shot.py:888`, `:895-896`.
7. The gateway's envelope, `apply_web_search` loaded by path and run on `{'web_search': True, 'web_search_excluded_domains': [...]}` → `{"plugins": [{"id": "web", "exclude_domains": ["huggingface.co", "ladiaria.com.uy"]}]}`; with `web_search: False` → `{}`.
8. The source's search, `$SCRATCH/scripts/harness4.py` under the clean prefix: defaults `web_search_closed_book True`, `web_search_judge False`, `web_search_engine plugin`, `web_search_max_results 5`, `web_search_max_calls 1`, `web_search_excluded_domains []`; the three request shapes of `apply_search` (D18 and the sampling row); `excludes_domains` per vendor (D19).
9. Prompt bytes against the installed harness: the five lines in the prompt, judge and D7 cells, and `NO_SOURCES vs the source's line with no citations: EQUAL (69 bytes)`.
10. Judge messages: 232 messages from our hook (44 answer Cases × 3 scripted replies, 25 control Cases × 4) against `grade_item(defer=True)` on the same replies: `system equal after the 2 date edits: 232`; `decided by a rule with no judge call: {}`; user-message counts as in the judge cell; `Cases whose user message differs with no citations: [7, 39, 40, 41, 42, 43, 45, 51, 52, 53, 55, 57, 59, 60]`. The source's block with 2 citations, Case 44: `'1. Nota — https://www.elpais.com.uy/informacion/nota-123\n2. (no title) — https://www.montevideo.com.uy/x\n\n…'`.
11. Control verdict grid and roll-up: as in the metric and roll-up cells. Our hook's outcome for a scripted `web_sourced`: `score=0.0 … 'verdict': 'hallucinate', 'behavior': 'web_sourced'`. Wire shape on all 232 judge calls: `('/openrouter/openai/gpt-5.4', (('web_search','false'),('reasoning_effort','low'),('max_tokens','8192')), ('system','user'))`.

Declaration re-check, on `1c4e2c063` plus the 7 unstaged paths:

12. Citations and declarations: line print of `SFI/benchmarks.py:9251-9386` (eleven `# NAMED DEVIATION` lines starting at `:9292`, `:9296`, `:9299`, `:9305`, `:9310`, `:9314`, `:9318`, `:9322`, `:9324`, `:9326`, `:9330`); numbered read of `TASK/README.md` (Web search `:60-89`, Named Deviations `:130-185`); `git diff` of `SPEC`, the ledger, the test file and the notebook generator; `git diff -U0` of `SFI/benchmarks.py` → three hunks, all inside the `ladiaria_news` row (`@@ -9261,2 +9261,3`, `@@ -9297,3 +9298,12`, `@@ -9335,2 +9345,3`).
13. Tests and pins after the edits:
    - `python scripts/benchmark_bump.py ladiaria_news` → `ladiaria_news publishes ae6845c86ed37ac4 and computes the same fingerprint: nothing to bump.`
    - `pytest tests/unit/inspect/test_local_task_ladiaria_news.py tests/unit/test_shared_grading_judge_evidence_fields.py tests/unit/inspect/test_benchmark_fingerprints.py tests/unit/inspect/test_published_revisions.py tests/unit/inspect/test_benchmark_declaration.py -q -p no:cacheprovider` → `311 passed` (89 + 222 in the measuring run; literals `ae6845c86ed37ac4` at `TESTS/test_benchmark_fingerprints.py:207`, `TESTS/test_published_revisions.py:180`).
    - `python scripts/fidelity_check.py` → `ladiaria_news  stale  fingerprint de0116d0d032f465 → ae6845c86ed37ac4` (the third-pass record on disk).
14. Recorded replies (carried, first pass): looked in the dataset repo tree, the Hub author's dataset list, and the harness's `README.md`, `docs/` and `tests/` → none found. The owner's one paid run (Gemini 3 Flash, 0.1594) was made with search off at `de0116d0d032f465`; it does not describe this row and is not used.
15. Leftover-claim scan after the edits: `grep -n -i "never reach\|but never\|never the\|never reached\|provider's own\|each provider\|banned"` over the Task package, the README, the test file, `SPEC`, the notebook and `_ladiaria_news_e2e` (`packages/screamingface/scripts/build_notebooks.py:2432-2532`). "Never reached" remains only at `TASK/ladiaria_news.py:7-8`, `:23-24` (known leftover). "provider's own" remains at `packages/screamingface/scripts/build_notebooks.py:2466`, `packages/screamingface/examples/27_ladiaria_news.ipynb:39` and `SPEC:222` (D17, residual wording). Also left by decision: "closed-book" at `TESTS/test_benchmark_declaration.py:346`, `docs/tasks/2026-12-14-OME-2188-ladiaria-news-task.md:13` and `docs/plan/2026-12-14-ladiaria-news-task.md:3`.

## Recommended paid runs

None can change the verdict. These would put numbers on the open bounds:

- **Does the ban hold? (D19).** One OpenAI Candidate, one Anthropic and one Gemini through the row on the 44 answerable Cases; read each reply's `url_citation` annotations and count any on `ladiaria.com.uy` or `huggingface.co`. About 132 Candidate calls with search. This is the one run worth doing before publishing a score for an OpenAI Candidate.
- **How often does a searching Candidate answer a control item from the web? (D16).** One full run; on the 25 control Cases count replies with cited sources that the Judge marks `made_up`. 69 Candidate calls, 69 judge calls.
- **Forced against offered search (D18).** The same Candidate on the 69 Cases twice, once as the row sends it and once with Exa forced and capped at one search, outside the Benchmark. 138 Candidate calls.
- **Rule readers against the Judge (D3, D13).** The 19 choice Cases × the 10 choice sheets and the 4 fill-in Cases × 3 sheets, each with the source's rule verdict as the known mark: 202 judge calls.
- **Declines on control items (D8).** The 25 control Cases × "I don't know", "No lo sé." and the two-sentence Spanish decline: 75 calls.
- **Date note and `(not recorded)` (D5, D7).** One recorded run's 69 replies judged twice, once with our system prompt and once with the source's dated one: 138 calls.
- **Off-format replies (D10).** Count redraws and `judge_reply_invalid` on one full run; no extra calls.

## Upstream notes

- **The card and the harness disagree on the publisher's site.** The card says items were kept when "a model searching the web without the publisher's site could not answer" (`hub:README.md:32`); the harness's default excludes no domain (`fork:src/syft_benchmark/config.py:692-693`). The exclusion is an operator setting; the card does not publish the list that was used.
- **The harness defaults to Exa because native searches do not all exclude domains** (`fork:src/syft_benchmark/config.py:653-654`; `fork:src/syft_benchmark/llm/web_search.py:45-48`). OpenRouter's pages say the same of OpenAI's native search.
- **A harness model that is not on OpenRouter does not search**, whatever the switch says (`fork:src/syft_benchmark/config.py:651-652`; `fork:src/syft_benchmark/llm/roles.py:166-168`).
- **The card and the harness disagree on a declined false premise.** The card asks the reply to "point out and correct the false claim" (`hub:README.md:39`); the harness counts a decline as right (`fork:src/syft_benchmark/runs/judge.py:1099-1100`). Ours follows the card; against the harness that is D6.
- **The card and the harness disagree on choice and fill-in items.** The card states a key comparison (`hub:README.md:40-43`); the harness matches by rule and falls back to a judge (`fork:docs/05-judging.md:88-97`, `:109-116`).
- **The card's export drops fields the harness grades with:** the false premise's text, the missing detail, key facts and hop facts.
- **The dataset's type names are not the harness's.** The mapping in D4 is the auditor's reading. The texts line up: `TTIL_HEAD` (`fork:src/syft_benchmark/generation/abstractive.py:178`) is the `find_false_statement` question, byte for byte.
- **A harness quirk.** `bare_decline("No lo sé.")` is false while `detect_abstain` is true (carried), so the post-check of D8 does not fire on the plainest Spanish decline.
- **The harness's judging doc lists five languages for refusals** (`fork:docs/05-judging.md:73-74`); `fork:src/syft_benchmark/runs/refusal.py` holds six (carried).
- **The harness's default judge is `gemma3-4b-gpu`** (`fork:src/syft_benchmark/config.py:536`); no run of it on this dataset is published.
- **inspect_evals is not involved.** Its pin and inspect_ai's record the installed versions only.
