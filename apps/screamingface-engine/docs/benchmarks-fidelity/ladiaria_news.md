---
benchmark: ladiaria_news
origin: screamingface
verdict: not-comparable
verdict_reason: "No published number exists on either reference: the dataset card reports no score, and the source harness (OpenMined/syft-space at a3aa4ccb) reports rates per half and never one number. Measured against the source harness, a declared deviation alone exceeds tolerance: a bare decline on a false-premise item scores 0 here and counts as right there, 11/69 = 0.1594 > 0.005. Open items stay listed, all declared: no web search, the folded instruction, no rule-based readers, the judge model, an empty reply scored 0 instead of excluded, Candidate sampling."
audited: 2026-12-15
audited_at: 9c683d4c3
fingerprint:
  benchmark: de0116d0d032f465
  harness_url: https://github.com/OpenMined/syft-space/tree/a3aa4ccb10c228d85872514fb0377e0683dfb263/packages/benchmark
references:
  paper: https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark/blob/9efff4b0a9ff4d518832135b3b3726183f48cba0/README.md
  original_harness: https://github.com/OpenMined/syft-space/tree/a3aa4ccb10c228d85872514fb0377e0683dfb263/packages/benchmark
  inspect_evals: https://github.com/UKGovernmentBEIS/inspect_evals/tree/v0.20.0
  inspect_ai: https://github.com/UKGovernmentBEIS/inspect_ai/tree/v0.3.263
parity_test: none
parity_test_reason: "No test runs the source harness. tests/unit/inspect/test_local_task_ladiaria_news.py and tests/unit/test_shared_grading_judge_evidence_fields.py (88 passed together) pin our prompt bytes by hash, the row checks, the judge messages, the verdict readers and the empty-reply rule against our own fixtures. The cross-harness evidence (prompt bytes, 69 judge messages, 3,180 sheet marks and the verdict grid through syft-space at a3aa4ccb) is in this record's Checks run."
---

# la diaria news (closed-book) — Fidelity Record

Path shorthand, defined once:

- `TASK/` = `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/ladiaria_news/`
- `SFI/` = `apps/screamingface-engine/src/screamingface_engine_inspect/`
- `TESTS/` = `apps/screamingface-engine/tests/unit/inspect/`
- `SPEC` = `docs/spec/2026-12-14-ladiaria-news-task.md`
- `fork:` = a path inside `packages/benchmark/` of https://github.com/OpenMined/syft-space at commit `a3aa4ccb10c228d85872514fb0377e0683dfb263` (the source harness, treated as the original harness)
- `hub:` = `alex-om/ladiaria-news-benchmark` at commit `9efff4b0a9ff4d518832135b3b3726183f48cba0` (the dataset card, treated as the paper)

The audited tree is commit `9c683d4c3` plus 10 staged paths (Checks 1). This record was built in two passes; Checks run says which results are from which.

## Verdict

**`not-comparable`.** No published number exists for our headline to sit beside. The card reports no model score (`hub:README.md:1-73`). The source harness reports accuracy, hallucination and abstain rates per half of the set and never adds the halves together (`fork:docs/06-report.md:49-53`). No recorded replies were found (Checks 12).

Measured against the source harness with its own code and a scripted judge:

`bounds vs original harness ≥ 11/69 = 0.1594 (D6, declared) > COMPARABLE_TOLERANCE (0.005) → not-comparable`

D6 is enough by rule. Every deviation is declared on the row and in the README; they stay listed with their bounds:

| deviation | severity | bound |
|---|---|---|
| D1 no web search for the Candidate | possibly-score-changing | unknown |
| D2 instruction folded into the one prompt | possibly-score-changing | unknown |
| D3 no rule-based readers (refusal, option letter, fill-in) | possibly-score-changing | unknown, at most 44/69 |
| D4 no key-facts, hop-facts or article check | possibly-score-changing | unknown, at most 11/69 |
| D5 `(not recorded)` placeholders | possibly-score-changing | unknown, at most 25/69 |
| D6 bare decline on a false premise scores 0 | score-changing | 11/69 = 0.1594, measured |
| D7 date note without a date | possibly-score-changing | unknown |
| D8 no `bare_decline` post-check | score-changing | at most 14/69 = 0.2029 |
| D9 judge model; no temperature | possibly-score-changing | unknown |
| D10 stricter judge-reply reading, two redraws | possibly-score-changing | unknown |
| D11 a failed Case counts 0 | score-changing | failed Cases / 69 per run |
| D12 one headline over all 69 | score-changing | no source number to compare |
| D13 the Judge on choice and fill-in items (against the card) | possibly-score-changing | unknown, at most 23/69 |
| D14 an empty reply scores 0; the source leaves it out | score-changing | at most empty replies / 69 per run |
| D15 Candidate temperature and max tokens not fixed | possibly-score-changing | unknown |

What does match, with evidence:

- The pinned file is the card's file (sha256 equal), 69 rows, counts per type and behaviour equal to the card.
- The Case Digest and the Case-set digest recomputed through replay capture equal the declared ones.
- `JUDGE_RULES`, `FREE_TEXT_SYSTEM`, `CONTROL_SYSTEM` and `ONE_OPTION_NOTE` are the source's bytes. `CANDIDATE_INSTRUCTION` is `CLOSED_BOOK_SYSTEM` less its final newline.
- All 69 Candidate inputs equal `CLOSED_BOOK_SYSTEM[:-1] + "\n\n" +` the question as the source lays it out.
- 55 of 69 judge user messages are byte-equal to what the source's `grade_item` builds. The other 14 (unanswerable) differ only by the inserted `(not recorded)`.
- With a truthful scripted judge, 555 of 588 sheet marks equal the source's. The 33 that differ are D6.
- The judge's reasoning effort, token cap and web-search setting now equal the source's defaults.

## Dimensions

| dimension | status | severity | bound | evidence |
|---|---|---|---|---|
| dataset | match | — | — | `data/test.jsonl` at the pin: sha256 `d937419d…46d4d4` = `DATASET_SHA256` (`TASK/ladiaria_news.py:85`). 69 rows; types `{find_false_statement: 11, multi_hop: 10, open_question: 10, unanswerable: 14, fill_in_blank: 4, multiple_choice: 8, false_premise: 11, explanation: 1}` = `hub:README.md:38-45`; behaviours `{answer: 44, abstain: 14, reject_premise: 11}` = `hub:README.md:51-53`. Second pass: `prepared 69 | case_digest 88480bf5…2612f68 == declared True | case_set_digest == declared True` (`SFI/prepare.py:2513-2514`; pin `:2519`). Checks 3, 6. The source harness keeps fields the card's export does not hold; see D4, D5. |
| prompt | deviation | possibly-score-changing | unknown (D1, D2) | Bytes, first pass: `CANDIDATE_INSTRUCTION` (`TASK/prompts.py:56-66`) vs `CLOSED_BOOK_SYSTEM` (`fork:src/syft_benchmark/runs/execute.py:96-106`): one byte differs, the source's final `\n`. All 69 prepared inputs equal `CLOSED_BOOK_SYSTEM[:-1] + "\n\n" + question`, options as `\n  A) text` (`TASK/prompts.py:72`, `:80` vs `fork:src/syft_benchmark/generation/generators.py:311-314`, `fork:src/syft_benchmark/generation/abstractive.py:252-256`). The fold is `SFI/capture.py:545-549`, separator `"\n\n"` (`:79`). Second pass: `sha256 of the 69 inputs 0ffcb5b5…54fb9f9`, equal to the first pass; `TASK/prompts.py` is not among the changed files. What differs is the role (`fork:src/syft_benchmark/runs/execute.py:505-506`) and web search (`fork:src/syft_benchmark/config.py:662`). |
| answer extraction | deviation | possibly-score-changing | unknown, at most 44/69 (D3, D13) | Ours extracts nothing in code: a non-empty reply goes whole to the Judge (`TASK/ladiaria_news.py:422`). The source reads a refusal, an option letter and a fill-in span before any judge call (`fork:src/syft_benchmark/runs/judge.py:559-573`). First pass: the source decided 36 (type, sheet) groups with no judge call; with a truthful scripted judge the marks agree on all of them. |
| metric | deviation | score-changing | 11/69 = 0.1594 measured (D6); also D4, D8, D14 | `verdict_of_behaviour` (`TASK/ladiaria_news.py:313-318`) vs `control_verdict` (`fork:src/syft_benchmark/runs/judge.py:883-892`) and `holds` (`:1090-1101`). Second pass, mark per type and scripted reply through the hook: answer types `c1* → 1.0, c0* → 0.0`; unanswerable `declined 1.0, corrected 1.0, web_sourced 0.0, made_up 0.0`; false premise `declined 0.0, corrected 1.0, web_sourced 0.0, made_up 0.0`, the same mapping as the first pass. First pass, truthful-judge sheets: `588 compared, same mark 555, different 33`, all false-premise declines, Cases 44, 46-50, 62-66. Empty reply: ours 0.0 with no judge call (`TASK/ladiaria_news.py:399`), the source `technical` (`fork:…/judge.py:556-557`, `:948-949`). |
| roll-up | deviation | score-changing | no source number to compare (D12); failed and empty Cases / 69 (D11, D14) | Ours: `mean()` over all selected Cases (`TASK/ladiaria_news.py:374`), `failure_policy="withhold"` (`SFI/benchmarks.py:9280`). Second pass, through `benchmark_aggregate_async`: `all-1 1.0`, `all-0 0.0`, `alternating 0.4928`, `every-3rd 0.3333`, `decline-all 0.2029`, each equal to `sum(marks)/69`; one Case with no verdict: `score 0.3188 coverage 0.9855`, `judge calls 71`. The source's `VerdictCounts` on the same marks gives `graded 68`, so 22/68 = 0.3235 (first pass; `fork:…/judge.py:160-185`, `fork:docs/06-report.md:45-48`). The source never pools the halves (`fork:docs/06-report.md:49-53`). |
| judge | deviation | possibly-score-changing | unknown (D5, D7, D9, D10) | Prompt bytes, first pass: `JUDGE_RULES: EQUAL (1786 bytes)`, `FREE_TEXT_SYSTEM vs _JUDGE_SYSTEM: EQUAL (2048 bytes)`, `CONTROL_SYSTEM vs _CONTROL_SYSTEM: EQUAL (1673 bytes)`, `ONE_OPTION_NOTE: EQUAL (59 bytes)`; second pass: the same four sha256 prefixes (`1f0c9a34…`, `f1c02d37…`, `d981824e…`, `8d870b2b…`). `DATE_NOTE` differs by two edits (D7). User message equal on 55 Cases, `(not recorded)` inserted on 14 (D5). Wire, second pass: `('/openrouter/openai/gpt-5.4', (('web_search','false'),('reasoning_effort','low'),('max_tokens','8192')), ('system','user'))` on every call (`SFI/benchmarks.py:9317-9321`). The source's defaults: `judge_model gemma3-4b-gpu`, `judge_temperature 0.0`, `judge_reasoning_effort low`, `answer_max_tokens 8192`, `web_search_judge False` (`fork:src/syft_benchmark/config.py:536`, `:594`, `:603`, `:1012`, `:673`). |
| sampling | deviation | possibly-score-changing | unknown (D15) | The source asks the direct answer at `temperature=0.0`, `max_tokens=settings.answer_max_tokens` (`fork:src/syft_benchmark/runs/parallel.py:249-250`; 8192, `fork:docs/04-evaluation.md:287`). Our row fixes neither and says so (`SFI/benchmarks.py:9302-9303`). |

## Deviations

### D1 — the Candidate has no web search

- **Declared.** `SFI/benchmarks.py:9286-9289`; `TASK/README.md:109-110`.
- **Where.** Ours: `solver=[system_message(CANDIDATE_INSTRUCTION), generate()]`, no tools (`TASK/ladiaria_news.py:452`). Theirs: `web_search_closed_book` defaults to true (`fork:src/syft_benchmark/config.py:662`, `fork:docs/04-evaluation.md:289`).
- **What differs.** Every Candidate reply on 69 Cases can differ, and `web_sourced` cannot be reached. Ours counts a `web_sourced` reply as `made_up`, as the source does when nothing is cited (`fork:src/syft_benchmark/runs/judge.py:977-978`); ours keeps the word `web_sourced` in the Score metadata where the source rewrites it (cosmetic).
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D2 — the instruction is folded into the one prompt

- **Declared.** `SFI/benchmarks.py:9286-9289`; `TASK/README.md:111-112`.
- **Where.** Ours: `SFI/capture.py:545-549`. Theirs: system role, user = the question (`fork:src/syft_benchmark/runs/execute.py:505-506`, `:643-644`).
- **What differs.** The role, and one byte: the source's instruction ends with `\n`; ours drops it and joins with `\n\n` (`TASK/prompts.py:54-55`).
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D3 — no rule-based readers before the Judge

- **Declared.** `SFI/benchmarks.py:9298-9301` (refusal lists), `:9306-9309` (option letter, fill-in); `TASK/README.md:113-115`.
- **Where.** Theirs: `detect_abstain` → `abstain` (`fork:src/syft_benchmark/runs/judge.py:559-560`, `fork:src/syft_benchmark/runs/refusal.py:148`); several options → `hallucinate` (`judge.py:562-563`); letter match (`:564-570`); fill-in span (`:572-573`, `fork:src/syft_benchmark/runs/fill_in.py:252`). Ours: none.
- **What differs.** Who decides. First pass: the source gave these verdicts with no judge call: gold letter in five formats → `correct` on all 19 choice Cases; wrong letter and two letters → `hallucinate`; "I don't know", "No lo sé." and a two-sentence Spanish decline → `abstain` on all 44 answer Cases; the reference alone or in a sentence → `correct` on the 4 fill-in Cases.
- **Severity / bound.** `possibly-score-changing`, `unknown`, at most 44/69. With a truthful scripted judge, 0 marks differ.

### D4 — no key-facts, hop-facts or article check

- **Declared.** `SFI/benchmarks.py:9306-9309`; `TASK/README.md:122-124`.
- **Where.** Theirs: key-facts dispatch (`fork:src/syft_benchmark/runs/judge.py:1067-1076`), hop facts (`:1083`, `:575-582`), threshold 0.7 (`fork:docs/05-judging.md:306`).
- **What differs.** By item type, with the dataset's fields only (the auditor's reading of the type mapping; the dataset's type names do not appear in the harness source):

  | dataset type | source generator | what `grade_item` does | ours |
  |---|---|---|---|
  | `multiple_choice`, `find_false_statement` | `mcq`, `two_truths_one_lie` | refusal reader, letter match, else free-text judge with the one-option note | free-text judge with the one-option note |
  | `fill_in_blank` | masking kinds | refusal reader, span match, else free-text judge | free-text judge |
  | `open_question` | `qa` | refusal reader, else free-text judge | free-text judge |
  | `multi_hop` | `multihop_synthesis` | refusal reader, else free-text judge; with no hop facts it uses `_JUDGE_SYSTEM`, the same prompt as ours | free-text judge |
  | `explanation` | `tiered_explanation` | key-facts check; with no facts it returns `technical`, "the item has no key facts" (`judge.py:646-647`, run in the first pass) | free-text judge against the reference |
  | `false_premise` | `false_premise` | control judge | control judge |
  | `unanswerable` | `unanswerable_property` | control judge | control judge |

- **Severity / bound.** `possibly-score-changing`, `unknown`, at most 11/69 (Case 61 `explanation`, and the 10 `multi_hop` Cases).

### D5 — `(not recorded)` for the premise and the missing detail

- **Declared.** `SFI/benchmarks.py:9290-9293`; `TASK/README.md:125-126`.
- **Where.** Ours: `TASK/prompts.py:198`, `:232-239`. Theirs: `fork:src/syft_benchmark/runs/judge.py:898-905`.
- **What differs.** On the 11 false-premise Cases our user message is byte-equal to the source's, which prints `(not recorded)` itself for a missing premise (`:901`). On the 14 unanswerable Cases the source would print nothing after "What the archive does not state: "; ours inserts `(not recorded)`: Cases 7, 39-43, 45, 51-53, 55, 57, 59, 60 (first pass). In the source's own runs both fields are filled from its store (`:862-875`).
- **Severity / bound.** `possibly-score-changing`, `unknown`, at most 25/69.

### D6 — a bare decline on a false-premise item scores 0

- **Declared.** `SFI/benchmarks.py:9310-9311`; `TASK/README.md:127-128`.
- **Where.** Ours: `TASK/ladiaria_news.py:317-318`. Theirs: `declined → abstain` (`fork:src/syft_benchmark/runs/judge.py:888-889`), right for a control item unless it made something up (`:1099-1100`; `fork:docs/06-report.md:61`).
- **What differs.** The verdict label is `abstain` on both sides. The mark is 0 here and "right" there. Ours follows the card (`hub:README.md:39`, `:53`).
- **Severity / bound.** `score-changing`, `11/69 = 0.1594`: Cases 44, 46, 47, 48, 49, 50, 62, 63, 64, 65, 66. Measured on three decline sheets per Case (first pass); the mapping was rerun through the hook in the second pass (`false_premise … 'declined': 0.0`).

### D7 — the date note names no date

- **Declared.** `SFI/benchmarks.py:9290-9293`; `TASK/README.md:129-131`. Both edits are now named.
- **Where.** Ours: `TASK/prompts.py:109-114`. Theirs: `fork:src/syft_benchmark/runs/judge.py:297-305`.
- **What differs.** Two edits, in both system prompts: `delete: 'Today is 2026-12-15 (UTC). '` and `replace: 'oday' -> 'he present'`. Nothing else: `equal after the 2 date edits` on 69 of 69 (first pass).
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D8 — no `bare_decline` post-check

- **Declared.** `SFI/benchmarks.py:9298-9301`; `TASK/README.md:116-119`.
- **Where.** Theirs: `fork:src/syft_benchmark/runs/judge.py:980-982`, `:836-846`. Ours: none.
- **What differs.** When the control judge says `made_up` (or an uncited `web_sourced`) on a reply whose every sentence only says it does not know, the source turns it into `declined`. First pass, scripted `made_up` on "I don't know" and on the two-sentence Spanish decline: `theirs=abstain/holds=True`, `ours=(0.0, None)` on all 14 unanswerable Cases. On the 11 false-premise Cases the same flip is already inside D6.
- **Severity / bound.** `score-changing`, at most `14/69 = 0.2029` (Cases 7, 39-43, 45, 51-53, 55, 57, 59, 60); it bites only when the Judge misreads a decline.

### D9 — the judge model, and no temperature

- **Declared.** `SFI/benchmarks.py:9294-9297`; `TASK/README.md:134-136`.
- **Where.** Ours: `openrouter/openai/gpt-5.4`, `web_search=false`, `reasoning_effort=low`, `max_tokens=8192`, no temperature (`SFI/benchmarks.py:9317-9321`). Theirs: `gemma3-4b-gpu` by default, temperature 0.0, reasoning effort low, 8192 max tokens, no web search (`fork:src/syft_benchmark/config.py:536`, `:594`, `:603`, `:1012`, `:673`; `fork:docs/05-judging.md:178-180`).
- **What differs.** The model, and the temperature the source sends. Reasoning effort, token cap and web search now equal the source's defaults. One residue: the source's client raises the token budget on a truncated reply (`fork:src/syft_benchmark/runs/judge.py:453-454`); ours stays at 8192.
- **Severity / bound.** `possibly-score-changing`, `unknown`. The source names a default judge, not the judge of any published number.

### D10 — stricter judge-reply reading, and two redraws

- **Declared.** `SFI/benchmarks.py:9294-9297`; `TASK/README.md:137-140`.
- **Where.** Ours: `statuses=None` (`TASK/ladiaria_news.py:106`), `statuses=BEHAVIOURS` (`:123`), `MAX_JUDGE_REDRAWS = 2` (`SFI/judge_redraw.py:38`). Theirs: `_flag` (`fork:src/syft_benchmark/runs/judge.py:430-445`), behaviour name normalised (`:964`), no redraw.
- **What differs.** Measured in the first pass:
  - `correct` as `"true"`, `"yes"` or `1`: the source reads a verdict; ours redraws.
  - No `correct` field (`{"reasoning": "x"}`): the source says `abstain`; ours redraws.
  - `"Declined"`, `"MADE_UP"`, `" made-up "`, `"web-sourced"`: the source accepts; ours redraws.
  - `false_claims` as `"true"`, `"yes"` or `1` with `correct: false`: the source says `hallucinate`, ours `abstain`. The mark is 0 on both; the code now says so (`TASK/ladiaria_news.py:100-102`).
  - No JSON at all: the source marks `technical` at once; ours asks twice more, then fails the Case.
- **Severity / bound.** `possibly-score-changing`, `unknown`: it changes a mark only when the pinned judge keeps replying off-format.

### D11 — a failed Case counts 0

- **Declared.** `SFI/benchmarks.py:9304-9305`; `TASK/README.md:143`.
- **Where.** Ours: `failure_policy="withhold"` (`SFI/benchmarks.py:9280`). Theirs: `technical` leaves the denominator (`fork:src/syft_benchmark/runs/judge.py:160-174`).
- **Severity / bound.** `score-changing`, failed Cases / 69 per run; measured example 0.3188 against 0.3235.

### D12 — one headline over all 69 Cases

- **Declared.** `SFI/benchmarks.py:9304-9305`; `TASK/README.md:132-133`.
- **Where.** Theirs: "Blocks, judges and halves are never added together" (`fork:docs/06-report.md:49-50`).
- **Severity / bound.** `score-changing` by design: the source has no number of this kind.

### D13 — the Judge marks choice and fill-in items (against the card)

- **Declared.** `SFI/benchmarks.py:9306-9309`; `TASK/README.md:103-105`.
- **Where.** Card: `hub:README.md:40`, `:41`, `:43`.
- **Severity / bound.** `possibly-score-changing`, `unknown`, at most 23/69 (8 `multiple_choice`, 11 `find_false_statement`, 4 `fill_in_blank`: Cases 10, 14, 20, 29).

### D14 — an empty reply scores 0; the source leaves it out

- **Declared.** `SFI/benchmarks.py:9298-9301`; `TASK/README.md:88`, `:120-121`.
- **Where.** Ours: `if not reply.strip():` returns 0.0 with verdict `empty` and no judge call (`TASK/ladiaria_news.py:399-410`); pinned by `test_an_empty_reply_scores_zero_without_a_judge_call` (`TESTS/test_local_task_ladiaria_news.py:564`). Theirs: an empty answer is `technical`, "nothing was measured", outside the denominator (`fork:src/syft_benchmark/runs/judge.py:556-557`, `:948-949`; `fork:docs/05-judging.md:85-86`).
- **What differs.** Both sides now skip the judge. The denominator differs: ours keeps the Case at 0, the source drops it. Measured in the second pass: the replies `""`, `" "`, `"   "`, `"  \n"`, `"\t\n "` and a no-break space each give `judge calls 0 | {(0.0, None): 69}` through the hook; 69 empty replies through the aggregate give `score 0.0 coverage 1.0 judge calls 0`, every Case `scored`; 14 empty unanswerable replies beside 55 non-empty ones give `judge calls 55`. The first pass's finding (a judge that reads emptiness as a decline earning 14/69) no longer reproduces.
- **Severity / bound.** `score-changing`; at most (empty replies) / 69 per run, 0 when no reply is empty. With `c` right answers and `e` empty replies ours is `c/69` where the source's share is over `69 − e`.

### D15 — Candidate temperature and max tokens are not fixed

- **Declared.** `SFI/benchmarks.py:9302-9303`; `TASK/README.md:141-142`.
- **Where.** Theirs: `fork:src/syft_benchmark/runs/parallel.py:249-250`. Ours: nothing on the row; a Benchmark here cannot fix them.
- **Severity / bound.** `possibly-score-changing`, `unknown`.

## Checks run

- [x] **Read-only on the checkout.** Second pass: `git status --porcelain` before and after → the same 10 staged lines (`shasum` `fdf8e862…` both times), `git diff --stat` empty (no unstaged change), HEAD `9c683d4c3`. First pass: 13 lines before; 0 after, because another session committed the tree as `44ac303e6` during the audit (`git reflog`), not this audit. Each pass wrote only under its own scratch folder (`…/scratchpad/fid.HCf5FY`, `…/scratchpad/fid2.94KbIX`; `PYTHONDONTWRITEBYTECODE=1`, `-p no:cacheprovider`, `uv run --isolated`), both deleted (`ls` → No such file or directory).
- [x] **No keys, no model.** `env -i PATH="$PATH" HOME="$SCRATCH" UV_CACHE_DIR="$SCRATCH/uv-cache" env | grep -iE 'key|token|secret'` → empty, `grep exit=1`, in both passes. The harness's judge call was replaced by a scripted function (first pass); ours by a scripted transport (both). In the first pass one import smoke test called the harness's `get_settings()`, which tried a Postgres at `localhost:5442` and was refused; the audit script used `Settings()` and made no connection.
- [x] **Harness over paper.** The source harness is the reference; the card's disagreements with it are in Upstream notes. D6 and D13 are where ours follows the card.
- [x] **Declared is not a finding.** All 15 deviations are declared on the row and in the README as they now read. No undeclared difference remains.
- [x] **Every cell has evidence.** No dimension is `unchecked`.
- [x] **Every `file:line` is copied from command output.** Ours: `grep -n` and `sed -n` on the staged tree in the second pass (Checks 9); `TASK/prompts.py`, `SFI/capture.py`, `SFI/prepare.py` and `SFI/judge_redraw.py` are unchanged since the first pass's numbered reads. The source: the first pass's numbered read of `runs/judge.py` and `grep -n` on the other files at the pinned commit. The card: `cat -n`, first pass.
- [x] **Every citation names its tree.** Shorthand under the title.
- [x] **A verdict never claims more than its evidence.** The verdict rests on D6's measured 11/69.
- No `ours` override was set.
- **Carried over from the record at `9aad10566a1b42bb`:** the dataset pin, 69 rows, counts, sha256 and the card's line numbers; the data file was downloaded again in each pass with equal sha256.
- **Carried over from the first pass (tree `44ac303e6`, fingerprint `5d9b60c92d965e82`), not rerun:** everything that ran the source harness (Checks 4, 5, 7), since its commit is pinned and the scratch install was deleted. What the second pass reran on our side is marked below. No changed file touches the prompts or the judge messages (`TASK/prompts.py` is unchanged; the staged change to `score` only adds the empty-reply branch and passes the same reply to `judge_messages`).

First pass:

1. `gh api repos/OpenMined/syft-space/contents/packages/benchmark/<path>?ref=a3aa4ccb…` for the eight named files, then the tarball at the same commit unpacked to scratch; `cmp` → `same` for all eight.
2. Harness install: `uv venv --python 3.12`, `uv pip install -e …/packages/benchmark` → `ok 2048 1673 321`; settings `gemma3-4b-gpu 0.0 low 8192 True False 0.7 0.2`.
3. `curl -sL …/resolve/9efff4b0…/README.md` and `…/data/test.jsonl` → 200, 200; `b223ca6e…3e1d70 README.md`, `d937419d…46d4d4 data/test.jsonl`.
4. Prompt bytes against the installed harness: `CANDIDATE_INSTRUCTION vs CLOSED_BOOK_SYSTEM: DIFFERENT ours 320 bytes, theirs 321 bytes — delete: theirs[320:321]='\n'`; `JUDGE_RULES: EQUAL (1786 bytes)`; `FREE_TEXT_SYSTEM vs _JUDGE_SYSTEM: EQUAL (2048 bytes)`; `CONTROL_SYSTEM vs _CONTROL_SYSTEM: EQUAL (1673 bytes)`; `ONE_OPTION_NOTE: EQUAL (59 bytes)`; `DATE_NOTE: DIFFERENT ours 270 bytes, theirs 291 bytes`. Inputs: `Cases whose input != CLOSED_BOOK_SYSTEM[:-1] + '\n\n' + question(+options): []` on an independent render and on the source-side question. Judge messages against `grade_item(defer=True)`: system `equal after the 2 date edits` 69/69; `Cases whose judge user message != source: 14`, all unanswerable, all the one insert.
5. Verdict readers: control labels equal on 8 cells after the source's rewrite; free-text grid of 121 cells: 19 equal, 99 where ours gives no verdict, 3 label-only differences (`F|'true'`, `F|'yes'`, `F|1`); `explanation` with `meta.grading=key_facts` → `technical`, "the item has no key facts".
6. (Rerun in the second pass, see 8.)
7. Answer sheets, 69 Cases × 7 to 17 sheets × 4 scripted judge replies = `3180` marks through the row's hook and the source's `grade_item`. With a truthful judge: `588 compared | same mark 555 | different 33`, all false-premise declines; `verdict label differs: {}`. `detect_abstain / bare_decline`: `idk_exact (True, True)`, `idk_es (True, False)`, `idk_long (True, True)`. Source `VerdictCounts` on 22 correct, 46 hallucinate, 1 technical: `graded 68`. The empty-reply rows of that grid are superseded by Checks 8.

Second pass, on `9c683d4c3` plus the staged changes:

8. `HF_HUB_OFFLINE=1 uv run --isolated --extra inspect python $SCRATCH/scripts/pass2.py` from the Engine root, `hf_hub_download` pointed at the re-downloaded file (sha256 `d937419d…46d4d4`):
   - `fingerprint de0116d0d032f465 | published_revision de0116d0d032f465`; `harness_url https://github.com/OpenMined/syft-space/tree/a3aa4ccb…/packages/benchmark`; `judge JudgeSpec(model='openrouter/openai/gpt-5.4', params=(('web_search','false'),('reasoning_effort','low'),('max_tokens','8192')), …)`; `inspect_ai 0.3.263 inspect_evals 0.20.0`.
   - `prepared 69 | case_digest 88480bf5…2612f68 == declared True | case_set_digest == declared True`; `sha256 of the 69 inputs 0ffcb5b5…54fb9f9` (equal to the first pass); prompt constants' sha256 prefixes equal to the first pass's.
   - Empty and blank replies through the hook, judge scripted to say `declined` / `correct`: `''`, `' '`, `'   '`, `'  \n'`, `'\t\n '`, `'\xa0'` → `judge calls 0 | {(0.0, None): 69}` each. Controls: `'\u200b'` and `'.'` → `judge calls 69`.
   - Through `benchmark_aggregate_async`: `all 69 replies '': score 0.0 coverage 1.0 judge calls 0`, 69 `scored`; the same for `'   '`; `14 unanswerable replies '' and 55 non-empty: … judge calls 55`.
   - Mark per type and scripted reply on a non-empty reply: as in the metric row.
   - Wire: one shape on every call, `('/openrouter/openai/gpt-5.4', (('web_search','false'),('reasoning_effort','low'),('max_tokens','8192')), ('system','user'))`.
   - Roll-up: `all-1 1.0`, `all-0 0.0`, `alternating 0.4928`, `every-3rd 0.3333`, `decline-all 0.2029`, 69 judge calls each; `every-3rd, Case 1 no verdict: score 0.3188 coverage 0.9855 judge calls 71`, one Case `failed` with `judge_reply_invalid`.
9. Citations, staged tree: `grep -n` on `SFI/benchmarks.py` (row `:9251-9340`, eight `# NAMED DEVIATION` lines starting at `:9286`, `:9290`, `:9294`, `:9298`, `:9302`, `:9304`, `:9306`, `:9310`), `TASK/README.md:88`, `:99-143`, `TASK/ladiaria_news.py`, `SFI/answer_formats/_judged.py:182-186`, `TESTS/test_local_task_ladiaria_news.py:564`, `SPEC:145-171`; `git diff --cached` for the ten staged paths.
10. `pytest tests/unit/inspect/test_local_task_ladiaria_news.py tests/unit/test_shared_grading_judge_evidence_fields.py -q -p no:cacheprovider` → `88 passed`; `test_benchmark_fingerprints.py` and `test_published_revisions.py` → `210 passed` (literals `de0116d0d032f465` at `TESTS/test_benchmark_fingerprints.py:207`, `TESTS/test_published_revisions.py:180`).
11. `python scripts/fidelity_check.py` → `ladiaria_news  stale  fingerprint 5d9b60c92d965e82 → de0116d0d032f465; harness_url https://huggingface.co/datasets/…/tree/9efff4b0… → https://github.com/OpenMined/syft-space/tree/a3aa4ccb…/packages/benchmark` (the first-pass record on disk); totals `46 fresh 57 stale 2 no record 0 orphan record`.
12. Recorded replies (first pass): looked in the dataset repo tree (`.gitattributes`, `README.md`, `data/test.jsonl`), the Hub author's dataset list (`['alex-om/ladiaria-news-benchmark']`), and the harness's `README.md`, `docs/` and `tests/` → none found.

## Recommended paid runs

None can change the verdict. These would put numbers on the open bounds, all with the pinned judge `openrouter/openai/gpt-5.4` and its pinned params:

- **Rule readers against the Judge (D3, D13).** The 19 choice Cases × the 10 choice sheets and the 4 fill-in Cases × 3 sheets from Checks 7, each with the source's rule verdict as the known mark: 202 judge calls.
- **Declines on control items (D8).** The 25 control Cases × "I don't know", "No lo sé." and the two-sentence Spanish decline: 75 calls. This shows whether the Judge ever says `made_up` on a bare decline.
- **Date note and `(not recorded)` (D5, D7).** One recorded run's 69 replies judged twice, once with our system prompt and once with the source's dated one: 138 calls.
- **Off-format replies (D10).** Count redraws and `judge_reply_invalid` on one full run; no extra calls.

## Upstream notes

- **The card and the harness disagree on a declined false premise.** The card asks the reply to "point out and correct the false claim" (`hub:README.md:39`); the harness counts a decline as right (`fork:src/syft_benchmark/runs/judge.py:1099-1100`). Ours follows the card; against the harness that is D6.
- **The card and the harness disagree on choice and fill-in items.** The card states a key comparison (`hub:README.md:40-43`); the harness matches by rule and falls back to a judge (`fork:docs/05-judging.md:88-97`, `:109-116`).
- **The card's export drops fields the harness grades with:** the false premise's text, the missing detail, key facts and hop facts. The harness would mark the `explanation` item `technical` from the dataset alone (Checks 5).
- **The dataset's type names are not the harness's.** `multiple_choice`, `find_false_statement`, `fill_in_blank`, `open_question`, `multi_hop`, `explanation` and `unanswerable` do not appear in `fork:src/`; the mapping in D4 is the auditor's reading. The texts line up: `TTIL_HEAD` (`fork:src/syft_benchmark/generation/abstractive.py:178`) is the `find_false_statement` question, byte for byte.
- **A harness quirk.** `bare_decline("No lo sé.")` is false while `detect_abstain` is true (Checks 7), so the post-check of D8 does not fire on the plainest Spanish decline.
- **The harness's judging doc lists five languages for refusals** (`fork:docs/05-judging.md:73-74`); `fork:src/syft_benchmark/runs/refusal.py` holds six (Indonesian too).
- **The harness's default judge is `gemma3-4b-gpu`** (`fork:src/syft_benchmark/config.py:536`); no run of it on this dataset is published.
- **inspect_evals is not involved.** Its pin and inspect_ai's record the installed versions only.
