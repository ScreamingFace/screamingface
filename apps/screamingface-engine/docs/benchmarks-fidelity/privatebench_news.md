---
benchmark: privatebench_news
origin: screamingface
verdict: not-comparable
verdict_reason: "No published number exists on either reference: the dataset card reports no score, and the source harness (OpenMined/syft-space at a3aa4ccb) reports rates per half and never one number. Measured against the source harness with a scripted judge, one declared deviation alone exceeds tolerance: a bare decline on a false-premise item scores 0 here and counts as right there, 11/69 = 0.1594 > 0.005. A second declared deviation is measured on the same scale: a web-sourced reply with cited sources is right there and 0 here, at most 25/69, because the provider's cited-source list does not reach our scorer. Open items stay listed, all declared: the search engine, an unforced and uncapped search, the domain list and its enforcement, the folded instruction, no rule-based readers, the judge model, Candidate sampling."
audited: 2026-12-21
audited_at: 0ef2025ba
fingerprint:
  benchmark: e2428a9494a5f27d
  harness_url: https://github.com/OpenMined/syft-space/tree/a3aa4ccb10c228d85872514fb0377e0683dfb263/packages/benchmark
references:
  paper: https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark/blob/9efff4b0a9ff4d518832135b3b3726183f48cba0/README.md
  original_harness: https://github.com/OpenMined/syft-space/tree/a3aa4ccb10c228d85872514fb0377e0683dfb263/packages/benchmark
  inspect_evals: https://github.com/UKGovernmentBEIS/inspect_evals/tree/v0.20.0
  inspect_ai: https://github.com/UKGovernmentBEIS/inspect_ai/tree/v0.3.263
parity_test: none
parity_test_reason: "No test runs the source harness. tests/unit/inspect/test_local_task_privatebench_news.py and tests/unit/test_shared_grading_judge_evidence_fields.py pin our prompt bytes by hash, the row checks, the Candidate call's search params, the judge messages, the verdict readers and the empty-reply rule against our own fixtures (311 passed together with the fingerprint, revision and declaration tests). The cross-harness evidence (prompt bytes, 69 Candidate inputs, 1,209 answer sheets, 886 judge messages, the control verdict grid with and without cited sources, the roll-up vectors and the source's search request, through syft-space at a3aa4ccb) is in this record's Checks run."
---

# PrivateBench News — Fidelity Record

Path shorthand, defined once:

- `TASK/` = `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/privatebench_news/`
- `SFI/` = `apps/screamingface-engine/src/screamingface_engine_inspect/`
- `SFE/` = `apps/screamingface-engine/src/screamingface_engine/`
- `GW/` = `apps/aigateway/src/aigateway/`
- `TESTS/` = `apps/screamingface-engine/tests/unit/inspect/`
- `SPEC` = `docs/spec/2026-12-14-ladiaria-news-task.md`
- `fork:` = a path inside `packages/benchmark/` of https://github.com/OpenMined/syft-space at commit `a3aa4ccb10c228d85872514fb0377e0683dfb263` (the source harness, treated as the original harness)
- `hub:` = `alex-om/ladiaria-news-benchmark` at commit `9efff4b0a9ff4d518832135b3b3726183f48cba0` (the dataset card, treated as the paper)
- `openrouter-docs:` = OpenRouter's public pages `https://openrouter.ai/docs/guides/features/plugins/web-search.md` (sha256 `8336022b…85da5c`) and `…/server-tools/web-search.md` (sha256 `6b4d0816…a61ffe`), fetched 2026-12-21. They are live pages and cannot be pinned to a commit.

This is the fifth pass, a full re-run after the rename from `ladiaria_news` to `privatebench_news`. The audited state is HEAD `0ef2025ba` plus the uncommitted rename in the worktree. Every measurement below was run in this pass; nothing is carried from the earlier passes. The rename changed no code: with comments and docstrings dropped and the four renamed identifiers mapped, the three Task `.py` files equal HEAD's (Checks 4).

## Verdict

**`not-comparable`.** No published number exists for our headline to sit beside. The card reports no model score (`hub:README.md:1-73`). The source harness reports accuracy, hallucination and abstain rates per half of the set and never adds the halves together (`fork:docs/06-report.md:49-53`). No recorded replies of the authors were found (Checks 13).

Measured against the source harness with its own code and a scripted judge:

`bounds vs original harness ≥ 11/69 = 0.1594 (D6, declared, measured) > COMPARABLE_TOLERANCE (0.005) → not-comparable`

D6 is enough by rule. D16 adds a second measured gap of the same kind: a `web_sourced` reply with cited sources is right in the source and 0 here on all 25 control Cases (at most 25/69 = 0.3623). Every deviation is declared on the row and in the README; they stay listed with their bounds:

| deviation | declared | severity | bound |
|---|---|---|---|
| D1 no web search for the Candidate | **retired**: the row searches, as the source does by default | — | — |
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
| D19 the excluded-domain list is ours, and not every engine applies it | yes (declared, not fixed) | possibly-score-changing | unknown |

What does match, with evidence:

- The Candidate's search is on, as the source's default (`web_search_closed_book = True`, `fork:src/syft_benchmark/config.py:662-663`). The Candidate call carries `web_search=true` and `web_search_exclude=huggingface.co:ladiaria.com.uy`.
- Neither side adds search-specific text to the prompt at its defaults.
- The Judge's search is off on both sides (`fork:src/syft_benchmark/config.py:673-674`; `SFI/benchmarks.py:9350`).
- The pinned file is the card's file (sha256 equal), 69 rows, counts per type and behaviour equal to the card.
- The Case Digest and the Case-set digest recomputed through replay capture equal the declared ones, and the 69 Candidate inputs hash to the same value as before the rename (`0ffcb5b5…54fb9f9`).
- `JUDGE_RULES`, `FREE_TEXT_SYSTEM`, `CONTROL_SYSTEM` and `ONE_OPTION_NOTE` are the source's bytes. `CANDIDATE_INSTRUCTION` is `CLOSED_BOOK_SYSTEM` less its final newline.
- Judge user messages are byte-equal to the source's on every answer Case and every false-premise Case when the answer cites nothing. The 14 unanswerable Cases differ only by our `(not recorded)`.
- On the 44 answer Cases, every non-empty answer sheet gets the same mark from both sides under a truthful scripted judge.

## Dimensions

| dimension | status | severity | bound | evidence |
|---|---|---|---|---|
| dataset | match | — | — | `data/test.jsonl` at the pin, sha256 `d937419d…46d4d4` = `TASK/privatebench_news.py:90`; 69 rows; types `{find_false_statement: 11, multi_hop: 10, open_question: 10, unanswerable: 14, fill_in_blank: 4, multiple_choice: 8, false_premise: 11, explanation: 1}` = `hub:README.md:38-45`; behaviours `{answer: 44, abstain: 14, reject_premise: 11}` = `hub:README.md:51-53`. `prepared 69 | case_digest 88480bf5…2612f68 == declared True | case_set_digest 3efa0733…7b94011 == declared True` (`SFI/prepare.py:2513-2515`; pin `:2520`). `hosts {'ladiaria.com.uy': 69}`. Checks 3, 5. The source keeps fields the card's export does not hold; see D4, D5. |
| prompt | deviation | possibly-score-changing | unknown (D2) | Against the installed harness: `CANDIDATE_INSTRUCTION vs CLOSED_BOOK_SYSTEM: DIFFERENT ours 320 bytes, theirs 321 bytes; ours->theirs [('insert', '', '\n')]` (`TASK/prompts.py:56-66` vs `fork:src/syft_benchmark/runs/execute.py:96-106`). `Cases whose input != CLOSED_BOOK_SYSTEM[:-1] + '\n\n' + question(+options): []`; options as `\n  A) text` (`TASK/prompts.py:72`, `:80` vs `fork:src/syft_benchmark/generation/generators.py:311-315`, `fork:src/syft_benchmark/generation/abstractive.py:252-257`). The fold is `SFI/capture.py:549`, separator `"\n\n"` (`:79`). `inputs sha256 join-nul 0ffcb5b5…54fb9f9`. No input mentions search. The source's default search adds no prompt text either; its `exa` engine can (`fork:src/syft_benchmark/llm/exa.py:297-307`) but is not the default. What differs is the role (`fork:src/syft_benchmark/runs/execute.py:505`, `:643-644`). |
| answer extraction | deviation | possibly-score-changing | unknown, at most 44/69 (D3, D13) | Ours extracts nothing in code: a non-empty reply goes whole to the Judge (`TASK/privatebench_news.py:423-432`). The source reads a refusal, an option letter and a fill-in span before any judge call (`fork:src/syft_benchmark/runs/judge.py:559-573`). Run in this pass: the source decided 285 answer sheets with no judge call (Checks 8); with a truthful scripted judge on our side the marks agree on every non-empty answer sheet. |
| metric | deviation | score-changing | 11/69 = 0.1594 measured (D6); at most 25/69 (D16); also D4, D8, D14 | `verdict_of_behaviour` (`TASK/privatebench_news.py:298-325`) vs `control_verdict` (`fork:src/syft_benchmark/runs/judge.py:883-892`) and `holds` (`:1090-1101`). 1,209 sheets through the source's `grade_item` and our per-Case hook: `{'compared': 1209, 'same': 877, 'different': 332}`. The 332 are: 69 empty replies (D14), 88 false-premise `declined` (D6), 100 `web_sourced` with 2 citations (D16), 75 `made_up` or uncited `web_sourced` on "I don't know" (D8). Every other cell agrees. |
| roll-up | deviation | score-changing | no source number to compare (D12); failed and empty Cases / 69 (D11, D14) | Ours: `mean()` over all selected Cases (`TASK/privatebench_news.py:381`), `failure_policy="withhold"` (`SFI/benchmarks.py:9294`). Through `benchmark_aggregate_async`: `all-1 1.0000`, `all-0 0.0000`, `alternating 0.5072`, `every-3rd 0.3333`, `decline-all 0.2029`, each equal to `sum(marks)/69`; `web_sourced-on-controls 0.0000`; `one-no-verdict: score 0.3188 coverage 0.9855 … judge calls 71`; `one-empty: score 0.3188 coverage 1.0 … judge calls 68`. The source's `VerdictCounts` over the same replies, per half (`fork:src/syft_benchmark/runs/judge.py:160-168`): all-1, all-0, alternating and every-3rd give the same right counts as ours when the auditor pools the halves (69, 0, 35, 23 of 69). They differ on `decline-all` (source right 25 of 69, ours 14), `web_sourced-on-controls` (source right 25, ours 0), `one-no-verdict` and `one-empty` (source `graded 68`, 22/68 = 0.3235; ours 22/69 = 0.3188). The source never pools the halves (`fork:docs/06-report.md:49-53`) and counts `web_sourced` as right on a control half (`:61`). |
| judge | deviation | possibly-score-changing | unknown (D5, D7, D9, D10); D16 | Prompt bytes: `JUDGE_RULES: EQUAL (1786 bytes)`, `FREE_TEXT_SYSTEM vs _JUDGE_SYSTEM: EQUAL (2048 bytes)`, `CONTROL_SYSTEM vs _CONTROL_SYSTEM: EQUAL (1673 bytes)`, `ONE_OPTION_NOTE: EQUAL (59 bytes)`; `DATE_NOTE` differs by the two known edits (D7). 886 judge messages where both sides ask a judge: `system equal after the 2 date edits: 886`; user equal on 86 answer-type and 176 false-premise messages with nothing cited; different on 224 unanswerable ones by `('delete', '(not recorded)', '')` (D5), and on all 400 messages with 2 citations (D16). Wire: one shape on every call, `('/openrouter/openai/gpt-5.4', (('web_search','false'),('reasoning_effort','low'),('max_tokens','8192')), ('system','user'))` (`SFI/benchmarks.py:9343-9351`). The source's defaults, read from `Settings()`: `judge_model 'gemma3-4b-gpu'`, `judge_temperature 0.0`, `judge_reasoning_effort low`, `answer_max_tokens 8192`, `web_search_judge False` (`fork:src/syft_benchmark/config.py:536-537`, `:594-595`, `:603-604`, `:1012-1013`, `:673-674`). |
| sampling | deviation | possibly-score-changing | unknown (D15, D17, D18, D19) | Search on/off: match (above). The rest differs. Source, default settings, built with its own `apply_search`: `{"tools": [{"type": "openrouter:web_search", "parameters": {"engine": "exa", "max_results": 5, "max_uses": 1}}], "max_tool_calls": 1, "tool_choice": "required"}`, no domain excluded (`fork:src/syft_benchmark/config.py:655-656`, `:676-677`, `:682-683`, `:692-693`). Ours: the Candidate call carries `[('web_search', 'true'), ('web_search_exclude', 'huggingface.co:ladiaria.com.uy'), ('context_format', 'case-v1')]` (`SFI/single_shot.py:888`, `:895-896`); on an OpenRouter route the gateway turns that into the web plugin with the engine unset and the list as `exclude_domains` (`GW/plugins/openrouter_provider/web_search.py:18`, `:42-48`; read, not run in this pass). Temperature and max tokens: the source asks at `temperature=0.0`, `max_tokens=settings.answer_max_tokens` (`fork:src/syft_benchmark/runs/parallel.py:249-250`); our row fixes neither (`SFI/benchmarks.py:9331-9332`). |

## Deviations

### D1 — retired

The Candidate searches (`SFI/benchmarks.py:9358-9361`), as the source does by default (`fork:src/syft_benchmark/config.py:662-663`, `fork:docs/04-evaluation.md:289`). What still differs about search is D16 to D19.

### D2 — the instruction is folded into the one prompt

- **Declared.** `SFI/benchmarks.py:9301-9304`; `TASK/README.md:153-154`.
- **Where.** Ours: `SFI/capture.py:549`. Theirs: system role, user = the question (`fork:src/syft_benchmark/runs/execute.py:505-506`, `:643-644`).
- **What differs.** The role, and one byte: the source's instruction ends with `\n`; ours drops it (`TASK/prompts.py:54-55`) and joins with `\n\n`.
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D3 — no rule-based readers before the Judge

- **Declared.** `SFI/benchmarks.py:9327-9330`, `:9335-9338`; `TASK/README.md:155-157`.
- **Where.** Theirs: `detect_abstain` → `abstain` (`fork:src/syft_benchmark/runs/judge.py:559-560`, `fork:src/syft_benchmark/runs/refusal.py:148`); several options → `hallucinate` (`judge.py:562-563`); letter match (`:564-570`); fill-in span (`:572-573`, `fork:src/syft_benchmark/runs/fill_in.py:252`). Ours: none.
- **What differs.** Who decides. Run in this pass, the source gave these verdicts with no judge call:
  - the gold option as `C) text`, `C`, `(C)` and `The answer is C.` → `correct` on all 19 choice Cases;
  - a wrong option and two letters (`C and D`) → `hallucinate` on all 19;
  - "I don't know", "No lo sé." and "No lo sé. No tengo información sobre eso." → `abstain` on all 44 answer Cases;
  - the reference alone or as "La respuesta es …." → `correct` on the 4 fill-in Cases.
  "La respuesta es la C." went to the source's judge on all 19 choice Cases.
- **With search on.** The source's doc notes a searching model can write "I don't know" and then an answer with no separator, and sends that to the judge (`fork:docs/05-judging.md:79-84`). Ours sends every reply to the Judge, so nothing new differs.
- **Severity / bound.** `possibly-score-changing`, `unknown`, at most 44/69. With a truthful scripted judge, 0 marks differ on non-empty answer sheets.

### D4 — no key-facts, hop-facts or article check

- **Declared.** `SFI/benchmarks.py:9335-9338`; `TASK/README.md:164-166`.
- **Where.** Theirs: key-facts dispatch (`fork:src/syft_benchmark/runs/judge.py:1067-1076`), hop facts (`:1083`, `:575-582`), threshold 0.7 (`fork:docs/05-judging.md:104`, `:306`).
- **What differs.** By item type, with the dataset's fields only (the auditor's reading of the type mapping; the dataset's type names do not appear in the harness source):

  | dataset type | source generator | what `grade_item` does | ours |
  |---|---|---|---|
  | `multiple_choice`, `find_false_statement` | `mcq`, `two_truths_one_lie` | refusal reader, letter match, else free-text judge with the one-option note | free-text judge with the one-option note |
  | `fill_in_blank` | masking kinds | refusal reader, span match, else free-text judge | free-text judge |
  | `open_question` | `qa` | refusal reader, else free-text judge | free-text judge |
  | `multi_hop` | `multihop_synthesis` | refusal reader, else free-text judge; with no hop facts it uses `_JUDGE_SYSTEM`, the same prompt as ours | free-text judge |
  | `explanation` | `tiered_explanation` | key-facts check; with no facts it returns `technical`, "the item has no key facts" (`judge.py:646-647`; run on Case 61 in this pass) | free-text judge against the reference |
  | `false_premise` | `false_premise` | control judge | control judge |
  | `unanswerable` | `unanswerable_property` | control judge | control judge |

- **Severity / bound.** `possibly-score-changing`, `unknown`, at most 11/69 (Case 61 `explanation`, and the 10 `multi_hop` Cases 2, 3, 8, 9, 21, 23, 24, 26, 27, 28).

### D5 — `(not recorded)` for the premise and the missing detail

- **Declared.** `SFI/benchmarks.py:9319-9322`; `TASK/README.md:167-168`.
- **Where.** Ours: `TASK/prompts.py:198`, `:233-240`. Theirs: `fork:src/syft_benchmark/runs/judge.py:898-905`.
- **What differs.** On the 11 false-premise Cases our user message is byte-equal to the source's when nothing is cited (176 of 176 messages); the source prints `(not recorded)` itself for a missing premise (`:901`). On the 14 unanswerable Cases ours writes `(not recorded)` where the source would print nothing (224 of 224 messages): Cases 7, 39-43, 45, 51-53, 55, 57, 59, 60. In the source's own runs both fields are filled from its store (`:862-875`).
- **Severity / bound.** `possibly-score-changing`, `unknown`, at most 25/69.

### D6 — a bare decline on a false-premise item scores 0

- **Declared.** `SFI/benchmarks.py:9339-9340`; `TASK/README.md:169-170`.
- **Where.** Ours: `TASK/privatebench_news.py:324-325`. Theirs: `declined → abstain` (`fork:src/syft_benchmark/runs/judge.py:888-889`), right for a control item unless it made something up (`:1099-1100`; `fork:docs/06-report.md:61`).
- **What differs.** The verdict label is `abstain` on both sides. The mark is 0 here and "right" there. Ours follows the card (`hub:README.md:39`, `:53`).
- **Severity / bound.** `score-changing`, `11/69 = 0.1594`: Cases 44, 46, 47, 48, 49, 50, 62, 63, 64, 65, 66. Through the source's `grade_item` with a scripted `declined`: `theirs=abstain/declined/holds=True`, `ours=0.0` on all 11, on four reply sheets, with and without citations (88 sheets). On the roll-up, `decline-all` gives ours 0.2029 and the source's two control halves right 25 of 25.

### D7 — the date note names no date

- **Declared.** `SFI/benchmarks.py:9319-9322`; `TASK/README.md:171-173`.
- **Where.** Ours: `TASK/prompts.py:109-114`. Theirs: `fork:src/syft_benchmark/runs/judge.py:297-305`.
- **What differs.** `DATE_NOTE vs date_note(): DIFFERENT ours 270 bytes, theirs 291 bytes; ours->theirs [('insert', '', 'Today is 2026-12-21 (UTC). '), ('replace', 'he present', 'oday')]`. Nothing else: the system message is `equal after the 2 date edits` on 886 of 886.
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D8 — no `bare_decline` post-check

- **Declared.** `SFI/benchmarks.py:9327-9330`; `TASK/README.md:158-161`.
- **Where.** Theirs: `fork:src/syft_benchmark/runs/judge.py:980-982`, `:836-846`. Ours: none.
- **What differs.** When the control judge says `made_up` (or an uncited `web_sourced`) on a reply whose every sentence only says it does not know, the source turns it into `declined`. Run in this pass, scripted `made_up` on "I don't know": `theirs=abstain/declined/holds=True`, `ours=0.0` on all 14 unanswerable Cases. The post-check did not fire on "No lo sé." or on "No lo sé. No tengo información sobre eso." (`bare_decline` False for both; see Upstream notes). On the 11 false-premise Cases the same flip is already inside D6.
- **Severity / bound.** `score-changing`, at most `14/69 = 0.2029` (Cases 7, 39-43, 45, 51-53, 55, 57, 59, 60); it bites only when the Judge misreads a decline.

### D9 — the judge model, and no temperature

- **Declared.** `SFI/benchmarks.py:9323-9326`; `TASK/README.md:176-178`.
- **Where.** Ours: `openrouter/openai/gpt-5.4`, `web_search=false`, `reasoning_effort=low`, `max_tokens=8192`, no temperature (`SFI/benchmarks.py:9343-9351`). Theirs: `gemma3-4b-gpu` by default, temperature 0.0, reasoning effort low, 8192 max tokens, no web search (`fork:src/syft_benchmark/config.py:536-537`, `:594-595`, `:603-604`, `:1012-1013`, `:673-674`; `fork:docs/05-judging.md:178-180`).
- **What differs.** The model, and the temperature the source sends. One residue: the source's client raises the token budget on a truncated reply (`fork:src/syft_benchmark/runs/judge.py:453-454`); ours stays at 8192.
- **Severity / bound.** `possibly-score-changing`, `unknown`. The source names a default judge, not the judge of any published number.

### D10 — stricter judge-reply reading, and two redraws

- **Declared.** `SFI/benchmarks.py:9323-9326`; `TASK/README.md:179-182`.
- **Where.** Ours: `statuses=None` (`TASK/privatebench_news.py:111`), `statuses=BEHAVIOURS` (`:128`), `MAX_JUDGE_REDRAWS = 2` (`SFI/judge_redraw.py:38`). Theirs: `_flag` (`fork:src/syft_benchmark/runs/judge.py:430-445`), behaviour name normalised (`:964`), no redraw.
- **What differs.** Run in this pass on Cases 4, 7 and 44, the same judge reply repeated:
  - `correct` as `"true"`, `"yes"` or `1`: the source reads `correct`; ours asks 3 times, then `judge_reply_invalid`.
  - No `correct` field (`{"reasoning": "x"}`): the source says `abstain`; ours `judge_reply_invalid`.
  - `"Declined"`, `"Corrected"`, `"MADE_UP"`, `" made-up "`, `"web-sourced"`: the source accepts; ours `judge_reply_invalid`.
  - `false_claims` as `"true"` or `1` with `correct: false`: the mark is 0 on both.
  - No JSON at all, or an unknown behaviour: the source marks `technical` after one call; ours asks 3 times, then fails the Case.
  - JSON inside a Markdown fence: both read it.
- **Severity / bound.** `possibly-score-changing`, `unknown`: it changes a mark only when the pinned judge keeps replying off-format.

### D11 — a failed Case counts 0

- **Declared.** `SFI/benchmarks.py:9333-9334`; `TASK/README.md:185`.
- **Where.** Ours: `failure_policy="withhold"` (`SFI/benchmarks.py:9294`). Theirs: `technical` leaves the denominator (`fork:src/syft_benchmark/runs/judge.py:160-174`).
- **Severity / bound.** `score-changing`, failed Cases / 69 per run; measured example 0.3188 against 22/68 = 0.3235.

### D12 — one headline over all 69 Cases

- **Declared.** `SFI/benchmarks.py:9333-9334`; `TASK/README.md:174-175`.
- **Where.** Theirs: "Blocks, judges and halves are never added together" (`fork:docs/06-report.md:49-50`).
- **Severity / bound.** `score-changing` by design: the source has no number of this kind.

### D13 — the Judge marks choice and fill-in items (against the card)

- **Declared.** `SFI/benchmarks.py:9335-9338`; `TASK/README.md:134-136`.
- **Where.** Card: `hub:README.md:40`, `:41`, `:43`.
- **Severity / bound.** `possibly-score-changing`, `unknown`, at most 23/69 (8 `multiple_choice`, 11 `find_false_statement`, 4 `fill_in_blank`: Cases 10, 14, 20, 29).

### D14 — an empty reply scores 0; the source leaves it out

- **Declared.** `SFI/benchmarks.py:9327-9330`; `TASK/README.md:119`, `:162-163`.
- **Where.** Ours: `if not reply.strip():` returns 0.0 with verdict `empty` and no judge call (`TASK/privatebench_news.py:406-422`); pinned by `test_an_empty_reply_scores_zero_without_a_judge_call` (`TESTS/test_local_task_privatebench_news.py:569`). Theirs: an empty answer is `technical`, outside the denominator (`fork:src/syft_benchmark/runs/judge.py:556-557`, `:948-949`; `fork:docs/05-judging.md:85-86`).
- **What differs.** The denominator. `empty reply (control?, their verdict, our score, our judge calls) -> n: {(False, 'technical', 0.0, 0): 44, (True, 'technical', 0.0, 0): 25}`.
- **Severity / bound.** `score-changing`; at most (empty replies) / 69 per run, 0 when no reply is empty.

### D15 — Candidate temperature and max tokens are not fixed

- **Declared.** `SFI/benchmarks.py:9331-9332`; `TASK/README.md:183-184`.
- **Where.** Theirs: `fork:src/syft_benchmark/runs/parallel.py:249-250`. Ours: nothing on the row; a Benchmark here cannot fix them.
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D16 — cited sources do not reach the Judge, so `web_sourced` scores 0

- **Declared.** `SFI/benchmarks.py:9305-9307` and the description at `:9283-9285`; `TASK/README.md:140-144`; `TASK/privatebench_news.py:305-308`; `SPEC:96-100`, `:271-275`. The owner's decision (2026-12-21): the Engine does not carry the provider's cited-source list to a scorer, and a separate Engine unit will.
- **Where.** Theirs: the answer's `url_citation` annotations (`fork:src/syft_benchmark/llm/web_search.py:232-245`, `fork:src/syft_benchmark/runs/judge.py:1024-1028`) go to the control judge only (`:1058-1062`), listed as `n. title — url` (`:906-911`). `web_sourced` keeps its own verdict when something is cited (`:890-891`, `:977-979`) and counts as right (`:1099-1100`; `fork:docs/06-report.md:61`). Ours: the user message always ends `Web sources the answer cited:\nnone: the answer cited no web sources` (`TASK/prompts.py:202`, `:246`), and `web_sourced` scores 0 (`TASK/privatebench_news.py:320-321`).
- **What differs.** Measured with a scripted judge:
  - Scripted `web_sourced` with 2 cited sources: the source gives `web_sourced/holds=True` on all 25 control Cases, on four reply sheets (100 sheets); ours gives 0.0 on all 100.
  - Scripted `web_sourced` with nothing cited: the source rewrites it to `made_up`, `holds=False`; ours 0.0. Equal.
  - The source's block for 2 citations, Case 44: `'1. Nota — https://www.elpais.com.uy/informacion/nota-123\n2. (no title) — https://www.montevideo.com.uy/x\n\n…'`. Ours for the same reply: `'none: the answer cited no web sources\n\n…'`.
  - The test reply names both URLs in its text. Our Judge sees them inside "Model answer" and is still told none were cited (400 of 400 messages).
  - The control system prompt says `web_sourced` is "Only possible when web sources are listed" (`fork:src/syft_benchmark/runs/judge.py:809-811`, the same bytes in ours), so our Judge should rarely pick it. A real source-backed reply then reads as `made_up`: 0 here, right there.
- **Severity / bound.** `score-changing`, at most `25/69 = 0.3623`: Cases 7, 39-43, 45, 51-53, 55, 57, 59, 60 (unanswerable) and 44, 46-50, 62-66 (false premise). The 11 false-premise Cases overlap D6's. The real size depends on how often a searching Candidate answers a control item with cited specifics. The calling session reports 3 such Cases (7, 39, 45) in one owner run; this audit did not see that run's files.

### D17 — the search engine is not the source's

- **Declared.** `SFI/benchmarks.py:9308-9313`; `TASK/README.md:80-83`, `:145-148`; `SPEC:85-90`.
- **Where.** Theirs: one engine for every OpenRouter model by default, Exa (`web_search_engine = plugin`, `fork:src/syft_benchmark/config.py:651-656`; `fork:docs/04-evaluation.md:351-353`). `web_search_for(closed_book, …)` returns `(True, 'plugin')` for `google/gemini-3-flash-preview`, `openai/gpt-5.4` and `anthropic/claude-sonnet-4.5` (`fork:src/syft_benchmark/llm/roles.py:157-171`). A model that is not on OpenRouter does not search at all: `gemma3-4b-gpu → (False, '')`. Ours: on an OpenRouter route the gateway sends the web plugin with no engine named (`GW/plugins/openrouter_provider/web_search.py:18-26`), so OpenRouter picks: native search for OpenAI and Anthropic models, Exa for Gemini and the rest (`openrouter-docs:plugins/web-search.md:222`, `:228-229`). On every other searching route the Engine runs its own Tavily tool loop (`SFE/world/config.py:112-116`; `SFE/world/connector.py:800-807`). A route that declares no search is refused with `benchmark_retrieval_unavailable` (`SFE/world/connector.py:784-785`).
- **Residual wording, not a finding.** "for every model" (`SFI/benchmarks.py:9309`, `TASK/README.md:146`, `SPEC:86`) is exact only for models on OpenRouter. "The search is the provider's own" (`packages/screamingface/scripts/build_notebooks.py:2466`, `packages/screamingface/examples/27_privatebench_news.ipynb:39`) and "the provider's own search" (`SPEC:222`) leave out the Tavily route.
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D18 — search is offered, not forced, with no cap

- **Declared.** `SFI/benchmarks.py:9308-9313`; `TASK/README.md:84-85`, `:145-148`; `SPEC:85-90`. The "no cap on searches or results" wording stays by owner decision: any limit belongs to the model's provider and route (`SPEC:269-270`).
- **Where.** Theirs: the search tool is forced, `tool_choice: "required"`, then the named tool, then the plugin (`fork:src/syft_benchmark/llm/web_search.py:64-70`, `:195-217`; `fork:docs/04-evaluation.md:315-321`). An answer that shows no search is asked once more with the Exa plugin (`fork:src/syft_benchmark/llm/client.py:446-457`). One search per answer and five results (`fork:src/syft_benchmark/config.py:676-677`, `:682-683`), sent as `max_uses` and `max_tool_calls`. Ours: the plugin envelope names no engine, no result count and no cap (`GW/plugins/openrouter_provider/web_search.py:42-48`); on a Tavily route the tools go with `tool_choice: "auto"` (`SFE/world/connector.py:807`), and that route's own default is five results per search (`SFE/world/connector.py:138`).
- **What differs.** In the source every OpenRouter answer searches once. Here a model with native search decides whether and how often to search, and a Tavily-route model may skip it. The instruction still says "Answer the question from your own knowledge" on both sides.
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D19 — the excluded-domain list is ours, and not every engine applies it

- **Declared, not fixed.** `SFI/benchmarks.py:9314-9318` and the description at `:9265-9267`; `TASK/README.md:76-79`, `:149-152`; `SPEC:91-95`. The retrieval-policy comment points at the same line (`SFI/benchmarks.py:9354-9357`).
- **Where, the list.** Theirs: `web_search_excluded_domains` is empty by default (`fork:src/syft_benchmark/config.py:692-693`; `default web_search_excluded_domains []`). It is an operator setting: with the two domains the source sends `"excluded_domains": ["huggingface.co", "ladiaria.com.uy"]`, the same two names as ours. The card says the items were filtered with "a model searching the web without the publisher's site" (`hub:README.md:32`), so excluding the publisher follows the card; `huggingface.co` is ours alone.
- **Where, enforcement.** Theirs: the list is sent only where the engine applies it, Exa always and native search for Anthropic and xAI only (`fork:src/syft_benchmark/llm/web_search.py:45-48`, `:151-162`; `fork:docs/04-evaluation.md:370-376`); `excludes_domains ('native', 'openai/gpt-5.4', 2) False`, `('native', 'google/gemini-3-flash-preview', 2) False`, `('native', 'anthropic/claude-sonnet-4.5', 2) True`. Each answer records whether the list applied, and the run counts those it did not (`fork:src/syft_benchmark/runs/execute.py:1096-1102`). Ours: the list always goes as `exclude_domains` with the engine unset. `openrouter-docs:plugins/web-search.md:228` says native search is the default for OpenAI and Anthropic models, and `:150` says "**OpenAI**: Supports `include_domains` only; `exclude_domains` is silently ignored" (the same at `openrouter-docs:server-tools/web-search.md:403`). For Google, `:149` says the default engine falls back to Exa when filters are set. The gateway's own note says enforcement "is model-specific, so a protocol requiring a hard block must choose a compatible Engine route" (`GW/core/standard_parameters.py:88-90`). The Tavily path filters results itself (`SFE/world/web_tools.py:476`, `:484`).
- **What differs.** By the documentation, an OpenAI Candidate through OpenRouter searches with nothing excluded: it can reach `ladiaria.com.uy` (all 69 articles) and `huggingface.co` (the reference answers). Not verified by a call. The row, the README, the Task docstring and the test docstring all say the search is asked to leave the domains out and that not every provider's search applies the list (`SFI/benchmarks.py:9265-9267`; `TASK/README.md:7-8`, `:64`; `TASK/privatebench_news.py:8-9`, `:23-24`; `TESTS/test_local_task_privatebench_news.py:675-682`).
- **Leftovers from the last pass.** Both are fixed: the Task module docstring no longer says "never", and the test is now `test_the_candidate_searches_the_web_with_the_publisher_and_dataset_host_excluded` (`TESTS/test_local_task_privatebench_news.py:674`). Enforcing the list still needs a Gateway change (naming an engine that applies it).
- **Severity / bound.** `possibly-score-changing`, `unknown`; the first paid run below would bound it.

## Checks run

- [x] **Read-only on the checkout.** The audited state is HEAD `0ef2025ba` plus uncommitted changes, so `git status --porcelain` was not empty: 18 lines at the start, 23 at the end. The difference is the calling session's work during the audit, not this audit's: it staged the paths and edited four `docs/` files (the index was written at 15:31:33), and two test files were rewritten at 15:30:56. This audit ran no git write command and wrote no file under the repo (`PYTHONDONTWRITEBYTECODE=1`, `-p no:cacheprovider`, `uv run --isolated`). The Task package and `SFI/benchmarks.py` were last written at 15:18 to 15:20, before the audit began, and the fingerprint was `e2428a9494a5f27d` at the start and at the end. Every file this audit created was under one scratch folder (`…/scratchpad/fid5.KclMfm`), deleted at the end (`ls` → No such file or directory).
- [x] **No keys, no model.** `env -i PATH="$PATH" HOME="$SCRATCH" UV_CACHE_DIR="$SCRATCH/uv-cache" env | grep -iE 'key|token|secret'` → empty, `grep exit=1`. The harness ran under that prefix with `python -I`; its judge call was replaced by a scripted function and its stored catalogue by an empty list (`catalog.stored = lambda …: []`), so it opened no database and no network. Ours ran under `env -i PATH HOME HF_HUB_OFFLINE=1` with a scripted judge transport and `hf_hub_download` pointed at the downloaded file. No model, gateway or provider was called. The pinned GitHub tarball, the pinned Hub files, two Hub listing calls and two public OpenRouter documentation pages were downloaded with `curl`.
- [x] **Harness over paper.** The source harness is the reference; the card's disagreements with it are in Upstream notes. D6 and D13 are where ours follows the card.
- [x] **Declared is not a finding.** All 18 live deviations (D2 to D19) are declared on the row and in the README. No undeclared difference was found. Residual wording is listed under D17.
- [x] **Every cell has evidence.** No dimension is `unchecked`.
- [x] **Every `file:line` is copied from command output.** Ours: numbered reads of `TASK/privatebench_news.py`, `TASK/prompts.py`, `TASK/README.md` and `SFI/benchmarks.py:9240-9399`; `grep -n` on `SFI/benchmarks.py` (`NAMED DEVIATION`), `SFI/prepare.py`, `SFI/capture.py`, `SFI/single_shot.py`, `SFI/judge_redraw.py`, `GW/plugins/openrouter_provider/web_search.py`, `GW/core/standard_parameters.py`, `SFE/world/connector.py`, `SFE/world/config.py`, `SFE/world/web_tools.py`, the test file, `SPEC`, the notebook and its generator; `sed -n` prints of the same files. The source and the card: `awk` line prints and `grep -n` on the files unpacked from the pinned tarball, and `cat -n` on the pinned card. OpenRouter's pages: `grep -n` and `sed -n` on the downloaded files.
- [x] **Every citation names its tree.** Shorthand under the title.
- [x] **A verdict never claims more than its evidence.** The verdict rests on D6's measured 11/69.
- No `ours` override was set.

Commands, in order:

1. `curl -sL https://codeload.github.com/OpenMined/syft-space/tar.gz/a3aa4ccb10c228d85872514fb0377e0683dfb263` → 200; unpacked to scratch.
2. Harness install: `uv venv --python 3.12`, `uv pip install -e …/packages/benchmark` under the clean prefix → `install exit=0`.
3. `curl -sL …/resolve/9efff4b0…/README.md` and `…/data/test.jsonl` → 200, 200; `b223ca6e…3e1d70 README.md`, `d937419d…46d4d4 data/test.jsonl`, 69 lines. Types, behaviours and hosts as in the dataset cell; `find_false questions: {'One of the following three statements is FALSE. Identify which one.': 11}`.
4. Source change against HEAD (`git show HEAD:…/local_tasks/ladiaria_news/<file>`, `ast.dump` with docstrings removed): `__init__.py`, `privatebench_news.py`, `prompts.py` each `bytes equal False | … after the 4 renames True`. The four renames are `ladiaria_news`, `ladiaria_judge`, `ladiaria-news-free-text`, `ladiaria-news-control`.
5. Our side, `uv run --isolated --extra inspect python $SCRATCH/scripts/ours.py` from the Engine root:
   - `fingerprint e2428a9494a5f27d | published_revision e2428a9494a5f27d`; `title 'PrivateBench News' | origin screamingface`; `harness_url https://github.com/OpenMined/syft-space/tree/a3aa4ccb…/packages/benchmark`; `retrieval_policy RetrievalPolicyDeclaration(policy_id='privatebench-news/web', excluded_domains=('huggingface.co', 'ladiaria.com.uy'))`; `inspect_ai 0.3.263 inspect_evals 0.20.0`.
   - `prepared 69 | case_digest 88480bf5…2612f68 == declared True | case_set_digest 3efa0733…7b94011 == declared True`.
   - `inputs sha256 join-nul 0ffcb5b5d24091a72e83068a50ad2c4e0af6eca6fbad8ceabe61bbddc54fb9f9`.
   - `Cases whose input != CANDIDATE_INSTRUCTION + '\n\n' + candidate_prompt: []`; `inputs mentioning search/web/buscar: []`.
   - Constant hashes: `CANDIDATE_INSTRUCTION 320 8ac58838`, `JUDGE_RULES 1786 1f0c9a34`, `FREE_TEXT_SYSTEM 2048 f1c02d37`, `CONTROL_SYSTEM 1673 d981824e`, `ONE_OPTION_NOTE 59 8d870b2b`, `DATE_NOTE 270 202e3f62`, the same prefixes as the 2026-12-16 record.
   - `candidate params [('web_search', 'true'), ('web_search_exclude', 'huggingface.co:ladiaria.com.uy'), ('context_format', 'case-v1')]`; no other `web_search*` param in the rendered protocol.
6. Answer sheets, 1,209 in all, each through our per-Case hook (`imported_benchmark("privatebench_news").aggregation().grade_case`) with a scripted judge:
   - 19 choice Cases × 11 sheets: gold as `C) text`, `C`, `(C)`, `The answer is C.`, `La respuesta es la C.`, a wrong option, two letters, three declines, empty.
   - 25 other answer Cases × 7 sheets: the reference, the reference in a sentence, a wrong specific reply, three declines, empty.
   - 25 control Cases × 33 sheets: four replies (one with specifics and two URLs, three declines) × four scripted behaviours × with and without 2 cited sources, plus empty.
   - `judge wire shapes: {('/openrouter/openai/gpt-5.4', (('web_search','false'),('reasoning_effort','low'),('max_tokens','8192')), ('system','user'))}`.
7. Roll-up through `benchmark_aggregate_async` over all 69 Cases: the eight lines quoted in the roll-up cell.
8. The same sheets through the source, `$SCRATCH/venv/bin/python -I $SCRATCH/scripts/theirs.py` under the clean prefix, `grade_item` with `_ask_judge` scripted:
   - Prompt bytes: the six lines in the prompt, judge and D7 cells.
   - `sheets: {'compared': 1209, 'same': 877, 'different': 332}`; the differing groups are listed in the metric cell and D6, D8, D14, D16.
   - Decided by the source with no judge call: 285 answer sheets (D3) and all 69 empty sheets (`technical`).
   - `judge system messages: {'system equal after the 2 date edits': 886}`; user-message counts as in the judge cell.
   - `user differs ('control', 'unanswerable', '0cit') [7, 39, 40, 41, 42, 43, 45, 51, 52, 53, 55, 57, 59, 60]`.
   - Off-format grid (D10), `explanation Case 61 as key_facts with no facts -> technical 'the item has no key facts' calls 0`, `bare_decline` on three declines (D8).
   - Defaults from `Settings()`; `web_search_for` per model; the three request shapes of `apply_search`; `excludes_domains` per vendor; `citations_of` and `answer_citations`.
9. Tests: `uv run --isolated --extra inspect pytest tests/unit/inspect/test_local_task_privatebench_news.py tests/unit/test_shared_grading_judge_evidence_fields.py tests/unit/inspect/test_benchmark_fingerprints.py tests/unit/inspect/test_published_revisions.py tests/unit/inspect/test_benchmark_declaration.py -q -p no:cacheprovider` → `311 passed`. Literals `e2428a9494a5f27d` at `TESTS/test_benchmark_fingerprints.py:207` and `TESTS/test_published_revisions.py:182`.
10. `python scripts/fidelity_check.py` → `privatebench_news  stale  fingerprint ae6845c86ed37ac4 → e2428a9494a5f27d  not-comparable  2026-12-16` (the 2026-12-16 record on disk; this record replaces it).
11. Declarations: `grep -n "NAMED DEVIATION"` inside the row → eleven lines at `SFI/benchmarks.py:9301`, `:9305`, `:9308`, `:9314`, `:9319`, `:9323`, `:9327`, `:9331`, `:9333`, `:9335`, `:9339`; numbered read of `TASK/README.md` (Web search `:60-89`, Named Deviations `:130-185`); `grep -n` on `SPEC` (`:85-102`, `:264-275`).
12. OpenRouter pages: `curl` → 200, 200; `8336022b…85da5c plugin.md` (the same hash as on 2026-12-16), `6b4d0816…a61ffe tool.md` (the page changed since then; the OpenAI row is now at `:403`).
13. Recorded replies: looked in the dataset repo tree at the pin (`.gitattributes`, `README.md`, `data/test.jsonl` only), the Hub author's dataset list (this dataset only), and the harness's `README.md`, `docs/` and `tests/` (no `.jsonl`, `.csv` or `.xlsx` run file; `ladiaria` appears only in two test fixtures) → none found. Our goldens and fixtures hold nothing for this Benchmark, and the notebook has no stored outputs. The owner's paid runs were not available to this audit as files and are not used.
14. Leftover-claim scan: `grep -n -i "never reach\|but never\|never the\|never reached\|provider's own\|each provider\|banned\|closed-book\|key stays\|for every model"` over the Task package, the README, the test file, `SPEC`, the notebook and the row. Results under D17 and D19.
15. Old names: `git grep -n -i "ladiaria_news\|ladiaria_judge\|ladiaria-news/web\|ladiaria-news-free\|ladiaria-news-control\|27_ladiaria"` outside `docs/work` and this record → two hits, `.claude/test-change-approvals/OME-2188.json:6` and the explanatory comment at `TESTS/test_published_revisions.py:180`.

## Recommended paid runs

None can change the verdict. These would put numbers on the open bounds:

- **Does the excluded list hold? (D19).** One OpenAI Candidate, one Anthropic and one Gemini through the row on the 44 answerable Cases; read each reply's `url_citation` annotations and count any on `ladiaria.com.uy` or `huggingface.co`. About 132 Candidate calls with search. This is the one run worth doing before publishing a score for an OpenAI Candidate.
- **How often does a searching Candidate answer a control item from the web? (D16).** One full run; on the 25 control Cases count replies with cited sources that the Judge marks `made_up`. 69 Candidate calls, 69 judge calls.
- **Forced against offered search (D18).** The same Candidate on the 69 Cases twice, once as the row sends it and once with Exa forced and capped at one search, outside the Benchmark. 138 Candidate calls.
- **Rule readers against the Judge (D3, D13).** The 19 choice Cases × the 10 non-empty choice sheets and the 4 fill-in Cases × 3 sheets, each with the source's rule verdict as the known mark: 202 judge calls.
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
- **The dataset's type names are not the harness's.** The mapping in D4 is the auditor's reading. The texts line up: `TTIL_HEAD` (`fork:src/syft_benchmark/generation/abstractive.py:178`) is the `find_false_statement` question on all 11 rows, byte for byte.
- **A harness quirk.** `bare_decline("No lo sé.")` is false while `detect_abstain` is true (run in this pass), so the post-check of D8 does not fire on the plainest Spanish decline.
- **The harness's judging doc lists five languages for refusals** (`fork:docs/05-judging.md:73-74`); `fork:src/syft_benchmark/runs/refusal.py:1` names six.
- **The harness's default judge is `gemma3-4b-gpu`** (`fork:src/syft_benchmark/config.py:536-537`); no run of it on this dataset is published.
- **inspect_evals is not involved.** Its pin and inspect_ai's record the installed versions only.
