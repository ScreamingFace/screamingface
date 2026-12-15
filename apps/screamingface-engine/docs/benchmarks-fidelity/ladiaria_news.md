---
benchmark: ladiaria_news
origin: screamingface
verdict: not-comparable
verdict_reason: "No published number exists on either reference: the dataset card reports no score, and the source harness (OpenMined/syft-space at a3aa4ccb) reports rates per half and never one number. Measured against the source harness, a declared deviation alone exceeds tolerance: a bare decline on a false-premise item scores 0 here and counts as right there, 11/69 = 0.1594 > 0.005. Open items stay listed: no web search, the folded instruction, no rule-based readers, the judge model and params, an empty reply judged instead of excluded, Candidate sampling."
audited: 2026-12-15
audited_at: 44ac303e6
fingerprint:
  benchmark: 5d9b60c92d965e82
  harness_url: https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark/tree/9efff4b0a9ff4d518832135b3b3726183f48cba0
references:
  paper: https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark/blob/9efff4b0a9ff4d518832135b3b3726183f48cba0/README.md
  original_harness: https://github.com/OpenMined/syft-space/tree/a3aa4ccb10c228d85872514fb0377e0683dfb263/packages/benchmark
  inspect_evals: https://github.com/UKGovernmentBEIS/inspect_evals/tree/v0.20.0
  inspect_ai: https://github.com/UKGovernmentBEIS/inspect_ai/tree/v0.3.263
parity_test: none
parity_test_reason: "No test runs the source harness. tests/unit/inspect/test_local_task_ladiaria_news.py and tests/unit/test_shared_grading_judge_evidence_fields.py (85 passed together) pin our prompt bytes by hash, the row checks, the judge messages and the verdict readers against our own fixtures. The cross-harness evidence (prompt bytes, 69 judge messages, 3,180 sheet marks and the verdict grid through syft-space at a3aa4ccb) is in this record's Checks run."
---

# la diaria news (closed-book) — Fidelity Record

Path shorthand, defined once:

- `TASK/` = `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/ladiaria_news/`
- `SFI/` = `apps/screamingface-engine/src/screamingface_engine_inspect/`
- `TESTS/` = `apps/screamingface-engine/tests/unit/inspect/`
- `SPEC` = `docs/spec/2026-12-14-ladiaria-news-task.md`
- `fork:` = a path inside `packages/benchmark/` of https://github.com/OpenMined/syft-space at commit `a3aa4ccb10c228d85872514fb0377e0683dfb263` (the source harness, treated as the original harness)
- `hub:` = `alex-om/ladiaria-news-benchmark` at commit `9efff4b0a9ff4d518832135b3b3726183f48cba0` (the dataset card, treated as the paper)

## Verdict

**`not-comparable`.** No published number exists for our headline to sit beside. The card reports no model score (`hub:README.md:1-73`). The source harness reports accuracy, hallucination and abstain rates per half of the set and never adds the halves together (`fork:docs/06-report.md:49-53`). No recorded replies were found (Checks 10).

Measured against the source harness with its own code and a scripted judge:

`bounds vs original harness ≥ 11/69 = 0.1594 (D6, declared) > COMPARABLE_TOLERANCE (0.005) → not-comparable`

D6 is enough by rule. The other deviations stay listed with their bounds:

| deviation | declared | severity | bound |
|---|---|---|---|
| D1 no web search for the Candidate | row + README | possibly-score-changing | unknown |
| D2 instruction folded into the one prompt | row + README | possibly-score-changing | unknown |
| D3 no rule-based readers (refusal, option letter, fill-in) | README; row for letter and fill-in | possibly-score-changing | unknown, at most 44/69 |
| D4 no key-facts, hop-facts or article check | row + README | possibly-score-changing | unknown, at most 11/69 |
| D5 `(not recorded)` placeholders | row + README | possibly-score-changing | unknown, at most 25/69 |
| D6 bare decline on a false premise scores 0 | row + README | score-changing | 11/69 = 0.1594, measured |
| D7 date note without a date | row + README | possibly-score-changing | unknown |
| D8 no `bare_decline` post-check | **no** (spec only) | score-changing | at most 14/69 = 0.2029 |
| D9 judge model and params | model yes; params **no** | possibly-score-changing | unknown |
| D10 stricter judge-reply reading, two redraws | **no** | possibly-score-changing | unknown |
| D11 a failed Case counts 0 | README | score-changing | failed Cases / 69 per run |
| D12 one headline over all 69 | README | score-changing | no source number to compare |
| D13 the Judge on choice and fill-in items (against the card) | row + README | possibly-score-changing | unknown, at most 23/69 |
| D14 an empty reply is judged, not excluded | **no** | score-changing | per empty reply; 14/69 when every reply is empty |
| D15 Candidate temperature and max tokens not fixed | **no** | possibly-score-changing | unknown |

What does match, with evidence:

- The pinned file is the card's file (sha256 equal), 69 rows, counts per type and behaviour equal to the card.
- The Case Digest and the Case-set digest recomputed through replay capture equal the declared ones.
- `JUDGE_RULES`, `FREE_TEXT_SYSTEM`, `CONTROL_SYSTEM` and `ONE_OPTION_NOTE` are the source's bytes. `CANDIDATE_INSTRUCTION` is `CLOSED_BOOK_SYSTEM` less its final newline.
- All 69 Candidate inputs equal `CLOSED_BOOK_SYSTEM[:-1] + "\n\n" +` the question as the source lays it out.
- 55 of 69 judge user messages are byte-equal to what the source's `grade_item` builds. The other 14 (unanswerable) differ only by the inserted `(not recorded)`.
- With a truthful scripted judge, 555 of 588 sheet marks equal the source's. The 33 that differ are D6.

## Dimensions

| dimension | status | severity | bound | evidence |
|---|---|---|---|---|
| dataset | match | — | — | `data/test.jsonl` at the pin: sha256 `d937419d…46d4d4` = `DATASET_SHA256` (`TASK/ladiaria_news.py:84`). 69 rows; types `{find_false_statement: 11, multi_hop: 10, open_question: 10, unanswerable: 14, fill_in_blank: 4, multiple_choice: 8, false_premise: 11, explanation: 1}` = `hub:README.md:38-45`; behaviours `{answer: 44, abstain: 14, reject_premise: 11}` = `hub:README.md:51-53`. `sample ids in file order True`. `recomputed case_digest 88480bf5…2612f68 == declared True`, `recomputed case_set_digest 3efa0733…7b94011 == declared True` (`SFI/prepare.py:2513-2514`); pin `SFI/prepare.py:2519`. Checks 5. The source harness keeps fields the card's export does not hold (premise, missing detail, key facts, hop facts); see D4, D5. |
| prompt | deviation | possibly-score-changing | unknown (D1, D2) | Bytes: `CANDIDATE_INSTRUCTION` (`TASK/prompts.py:56-66`) vs `CLOSED_BOOK_SYSTEM` (`fork:src/syft_benchmark/runs/execute.py:96-106`): one byte differs, the source's final `\n` (`delete: theirs[320:321]='\n'`). All 69 prepared inputs equal `CLOSED_BOOK_SYSTEM[:-1] + "\n\n" + question`, with options as `\n  A) text` (`TASK/prompts.py:72`, `:80` vs `fork:src/syft_benchmark/generation/generators.py:311-314`, `fork:src/syft_benchmark/generation/abstractive.py:252-256`): `Cases whose input != …: []` on both renders. The fold is `SFI/capture.py:545-549` with separator `"\n\n"` (`:79`). What differs is the role (system there, `fork:src/syft_benchmark/runs/execute.py:505-506`) and web search (on by default there, `fork:src/syft_benchmark/config.py:662`). Checks 4, 5. |
| answer extraction | deviation | possibly-score-changing | unknown, at most 44/69 (D3, D13) | Ours extracts nothing in code: the whole reply goes to the Judge (`TASK/ladiaria_news.py:398`). The source reads a refusal, an option letter and a fill-in span before any judge call (`fork:src/syft_benchmark/runs/judge.py:559-573`). On the sheets the source decided 36 (type, sheet) groups with no judge call; ours called the Judge on every one (Checks 7). With a truthful scripted judge the marks agree on all of them. |
| metric | deviation | score-changing | 11/69 = 0.1594 measured (D6); also D4, D8, D14 | `verdict_of_behaviour` (`TASK/ladiaria_news.py:308-313`) vs `control_verdict` (`fork:src/syft_benchmark/runs/judge.py:883-892`) and `holds` (`:1090-1101`): verdict labels equal on all 8 behaviour × kind cells after the source's own `web_sourced → made_up` rewrite (`:977-978`); the score differs on `declined` × false premise. `parse_free_text` (`TASK/ladiaria_news.py:281-285`) vs `free_text_verdict` (`fork:…/judge.py:481-498`): equal on real JSON booleans. Truthful-judge sheets: `588 compared, same mark 555, different 33`, all `('false_premise', idk_*, 'declined', theirs abstain holds=True, ours abstain 0.0)`, Cases 44, 46-50, 62-66. Checks 6, 7. |
| roll-up | deviation | score-changing | no source number to compare (D12); failed Cases / 69 (D11) | Ours: `mean()` over all selected Cases (`TASK/ladiaria_news.py:369`), `failure_policy="withhold"` (`SFI/benchmarks.py:9280`). Five fixed vectors through `benchmark_aggregate_async`: 1.0, 0.0, 0.4928, 0.3333, 0.2029, each equal to `sum(marks)/69`. One Case with no verdict: `score 0.3188 coverage 0.9855` = 22/69; the source's `VerdictCounts` on the same marks gives `graded 68`, so 22/68 = 0.3235 (`fork:…/judge.py:160-185`, `fork:docs/06-report.md:45-48`). The source never pools the halves (`fork:docs/06-report.md:49-53`). Checks 8. |
| judge | deviation | possibly-score-changing | unknown (D5, D7, D9, D10) | Prompt bytes: `JUDGE_RULES: EQUAL (1786 bytes)`, `FREE_TEXT_SYSTEM vs _JUDGE_SYSTEM: EQUAL (2048 bytes)`, `CONTROL_SYSTEM vs _CONTROL_SYSTEM: EQUAL (1673 bytes)`, `ONE_OPTION_NOTE: EQUAL (59 bytes)`. `DATE_NOTE` differs by two edits (D7). System message equal to the source's after those two edits on all 69 Cases; user message equal on 55, `(not recorded)` inserted on 14 (D5). Wire: `('/openrouter/openai/gpt-5.4', (('web_search','false'),('max_tokens','4096')), ('system','user'))` on every call. The source's defaults: `judge_model gemma3-4b-gpu`, `judge_temperature 0.0`, `judge_reasoning_effort low`, `answer_max_tokens 8192`, `web_search_judge False` (`fork:src/syft_benchmark/config.py:536`, `:594`, `:603`, `:1012`, `:673`). Reply reading in Checks 6. |
| sampling | deviation | possibly-score-changing | unknown (D15) | The source asks the direct answer at `temperature=0.0`, `max_tokens=settings.answer_max_tokens` (`fork:src/syft_benchmark/runs/parallel.py:249-250`; 8192, `fork:docs/04-evaluation.md:287`). Our row declares no Candidate sampling: `BenchmarkSpec` has no such field (field list, Checks 9) and `attempts` is 1. Not declared. |

## Deviations

### D1 — the Candidate has no web search

- **Declared.** `SFI/benchmarks.py:9286-9289`; `TASK/README.md:107-108`.
- **Where.** Ours: `solver=[system_message(CANDIDATE_INSTRUCTION), generate()]`, no tools (`TASK/ladiaria_news.py:428`). Theirs: `web_search_closed_book` defaults to true (`fork:src/syft_benchmark/config.py:662`, `fork:docs/04-evaluation.md:289`).
- **What differs.** Every Candidate reply on 69 Cases can differ, and `web_sourced` cannot be reached. Ours counts a `web_sourced` reply as `made_up`, as the source does when nothing is cited (`fork:src/syft_benchmark/runs/judge.py:977-978`); ours keeps the word `web_sourced` in the Score metadata where the source rewrites it (cosmetic).
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D2 — the instruction is folded into the one prompt

- **Declared.** `SFI/benchmarks.py:9286-9289`; `TASK/README.md:109-110`.
- **Where.** Ours: `SFI/capture.py:545-549`. Theirs: system role, user = the question (`fork:src/syft_benchmark/runs/execute.py:505-506`, `:643-644`).
- **What differs.** The role, and one byte: the source's instruction ends with `\n`; ours drops it and joins with `\n\n` (`TASK/prompts.py:54-55`).
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D3 — no rule-based readers before the Judge

- **Declared.** `TASK/README.md:111-113` (all three); `SFI/benchmarks.py:9293-9296` (option letter and fill-in only).
- **Where.** Theirs: `detect_abstain` → `abstain` (`fork:src/syft_benchmark/runs/judge.py:559-560`, `fork:src/syft_benchmark/runs/refusal.py:148`); several options → `hallucinate` (`judge.py:562-563`); letter match (`:564-570`); fill-in span (`:572-573`, `fork:src/syft_benchmark/runs/fill_in.py:252`). Ours: none.
- **What differs.** Who decides. On the sheets the source gave these verdicts with no judge call: gold letter in five formats → `correct` on all 19 choice Cases; wrong letter and two letters → `hallucinate`; "I don't know", "No lo sé." and a two-sentence Spanish decline → `abstain` on all 44 answer Cases; the reference alone or in a sentence → `correct` on the 4 fill-in Cases.
- **Severity / bound.** `possibly-score-changing`, `unknown`, at most 44/69. With a truthful scripted judge, 0 marks differ.

### D4 — no key-facts, hop-facts or article check

- **Declared.** `SFI/benchmarks.py:9293-9296`; `TASK/README.md:114-116`.
- **Where.** Theirs: key-facts dispatch (`fork:src/syft_benchmark/runs/judge.py:1067-1076`), hop facts (`:1083`, `:575-582`), threshold 0.7 (`fork:docs/05-judging.md:306`).
- **What differs.** By item type, with the dataset's fields only (my reading of the type mapping; the dataset's type names do not appear in the harness source):

  | dataset type | source generator | what `grade_item` does | ours |
  |---|---|---|---|
  | `multiple_choice`, `find_false_statement` | `mcq`, `two_truths_one_lie` | refusal reader, letter match, else free-text judge with the one-option note | free-text judge with the one-option note |
  | `fill_in_blank` | masking kinds | refusal reader, span match, else free-text judge | free-text judge |
  | `open_question` | `qa` | refusal reader, else free-text judge | free-text judge |
  | `multi_hop` | `multihop_synthesis` | refusal reader, else free-text judge; with no hop facts it uses `_JUDGE_SYSTEM`, the same prompt as ours | free-text judge |
  | `explanation` | `tiered_explanation` | key-facts check; with no facts it returns `technical`, "the item has no key facts" (`judge.py:646-647`, run in Checks 6) | free-text judge against the reference |
  | `false_premise` | `false_premise` | control judge | control judge |
  | `unanswerable` | `unanswerable_property` | control judge | control judge |

- **Severity / bound.** `possibly-score-changing`, `unknown`, at most 11/69 (Case 61 `explanation`, and the 10 `multi_hop` Cases).

### D5 — `(not recorded)` for the premise and the missing detail

- **Declared.** `SFI/benchmarks.py:9290-9292`; `TASK/README.md:117-118`.
- **Where.** Ours: `TASK/prompts.py:198`, `:232-239`. Theirs: `fork:src/syft_benchmark/runs/judge.py:898-905`.
- **What differs.** On the 11 false-premise Cases our user message is byte-equal to the source's, which prints `(not recorded)` itself for a missing premise (`:901`). On the 14 unanswerable Cases the source would print nothing after "What the archive does not state: "; ours inserts `(not recorded)`: `unanswerable [(('insert', '', '(not recorded)'), 14)]`, Cases 7, 39-43, 45, 51-53, 55, 57, 59, 60. In the source's own runs both fields are filled from its store (`:862-875`).
- **Severity / bound.** `possibly-score-changing`, `unknown`, at most 25/69.

### D6 — a bare decline on a false-premise item scores 0

- **Declared.** `SFI/benchmarks.py:9297-9298`; `TASK/README.md:119-120`.
- **Where.** Ours: `TASK/ladiaria_news.py:312-313`. Theirs: `declined → abstain` (`fork:src/syft_benchmark/runs/judge.py:888-889`), right for a control item unless it made something up (`:1099-1100`; `fork:docs/06-report.md:61`).
- **What differs.** The verdict label is `abstain` on both sides. The mark is 0 here and "right" there. Ours follows the card (`hub:README.md:39`, `:53`).
- **Severity / bound.** `score-changing`, `11/69 = 0.1594`: Cases 44, 46, 47, 48, 49, 50, 62, 63, 64, 65, 66. Measured on three decline sheets per Case (Checks 7).

### D7 — the date note names no date

- **Declared.** `SFI/benchmarks.py:9290-9292`; `TASK/README.md:121-122`.
- **Where.** Ours: `TASK/prompts.py:109-114`. Theirs: `fork:src/syft_benchmark/runs/judge.py:297-305`.
- **What differs.** Two edits, in both system prompts: `delete: 'Today is 2026-12-15 (UTC). '` and `replace: 'oday' -> 'he present'` ("up to today" → "up to the present"). Nothing else: `equal after the 2 date edits` on 69 of 69.
- **Severity / bound.** `possibly-score-changing`, `unknown`.

### D8 — no `bare_decline` post-check

- **Undeclared.** Not on the row, not in the README's Named Deviations. Stated only in `SPEC:144-145`.
- **Where.** Theirs: `fork:src/syft_benchmark/runs/judge.py:980-982`, `:836-846`. Ours: none.
- **What differs.** When the control judge says `made_up` (or an uncited `web_sourced`) on a reply whose every sentence only says it does not know, the source turns it into `declined`. Measured with a scripted `made_up` on "I don't know" and on the two-sentence Spanish decline: `theirs=abstain/holds=True`, `ours=(0.0, None)` on all 14 unanswerable Cases. On the 11 false-premise Cases the same flip is already inside D6.
- **Severity / bound.** `score-changing`, at most `14/69 = 0.2029` (Cases 7, 39-43, 45, 51-53, 55, 57, 59, 60); it bites only when the Judge misreads a decline.

### D9 — the judge model and its params

- **Declared in part.** The model: `SFI/benchmarks.py:9290-9292`, `TASK/README.md:125-126`. The params are not named as a difference anywhere.
- **Where.** Ours: `openrouter/openai/gpt-5.4`, `web_search=false`, `max_tokens=4096`, no temperature (`SFI/benchmarks.py:9304-9308`). Theirs: `gemma3-4b-gpu` by default, temperature 0.0, reasoning effort low, 8192 max tokens, no web search (`fork:src/syft_benchmark/config.py:536`, `:594`, `:603`, `:1012`, `:673`; `fork:docs/05-judging.md:178-180`).
- **Severity / bound.** `possibly-score-changing`, `unknown`. The source names a default judge, not the judge of any published number.

### D10 — stricter judge-reply reading, and two redraws

- **Undeclared.** The code says it (`TASK/ladiaria_news.py:98-100`); the row and the README do not.
- **Where.** Ours: `statuses=None` (`TASK/ladiaria_news.py:104`), `statuses=BEHAVIOURS` (`:118`), `MAX_JUDGE_REDRAWS = 2` (`SFI/judge_redraw.py:38`). Theirs: `_flag` (`fork:src/syft_benchmark/runs/judge.py:430-445`), behaviour name normalised (`:964`), no redraw.
- **What differs.** Measured (Checks 6):
  - `correct` as `"true"`, `"yes"` or `1`: the source reads a verdict; ours redraws.
  - No `correct` field (`{"reasoning": "x"}`): the source says `abstain`; ours redraws.
  - `"Declined"`, `"MADE_UP"`, `" made-up "`, `"web-sourced"`: the source accepts; ours redraws.
  - `false_claims` as `"true"`, `"yes"` or `1` with `correct: false`: the source says `hallucinate`, ours `abstain`. The mark is 0 on both.
  - No JSON at all: the source marks `technical` at once; ours asks twice more, then fails the Case.
- **Severity / bound.** `possibly-score-changing`, `unknown`: it changes a mark only when the pinned judge keeps replying off-format.

### D11 — a failed Case counts 0

- **Declared.** `TASK/README.md:125-126` (README only).
- **Where.** Ours: `failure_policy="withhold"` (`SFI/benchmarks.py:9280`). Theirs: `technical` leaves the denominator (`fork:src/syft_benchmark/runs/judge.py:160-174`).
- **Severity / bound.** `score-changing`, failed Cases / 69 per run; measured example 0.3188 against 0.3235.

### D12 — one headline over all 69 Cases

- **Declared.** `TASK/README.md:123-124` (README only).
- **Where.** Theirs: "Blocks, judges and halves are never added together" (`fork:docs/06-report.md:49-50`).
- **Severity / bound.** `score-changing` by design: the source has no number of this kind.

### D13 — the Judge marks choice and fill-in items (against the card)

- **Declared.** `SFI/benchmarks.py:9293-9296`; `TASK/README.md:101-103`.
- **Where.** Card: `hub:README.md:40`, `:41`, `:43`.
- **Severity / bound.** `possibly-score-changing`, `unknown`, at most 23/69 (8 `multiple_choice`, 11 `find_false_statement`, 4 `fill_in_blank`: Cases 10, 14, 20, 29).

### D14 — an empty reply is judged, not excluded

- **Undeclared.**
- **Where.** Theirs: an empty answer is `technical`, "nothing was measured" (`fork:src/syft_benchmark/runs/judge.py:556-557`, `:948-949`; `fork:docs/05-judging.md:85-86`). Ours: no check before the judge call (`TASK/ladiaria_news.py:389-401`).
- **What differs.** 69 Cases with the reply `""`, and again with `"   "`, through `benchmark_aggregate_async`: `judge calls 69`, every Case `scored`, and with a judge scripted to say `declined` / not correct, `score 0.2029 coverage 1.0`. The judge was sent `Model answer:\n\n\nIs the model answer correct?`. The rows were built with the tests' `_row` helper (`TESTS/test_whole_run_metric.py:172`); a live run may record an empty completion differently, which I did not check.
- **Severity / bound.** `score-changing`; one Case per empty reply, 14/69 = 0.2029 when every reply is empty and the Judge reads emptiness as a decline.

### D15 — Candidate temperature and max tokens are not fixed

- **Undeclared.**
- **Where.** Theirs: `fork:src/syft_benchmark/runs/parallel.py:249-250`. Ours: nothing on the row.
- **Severity / bound.** `possibly-score-changing`, `unknown`.

## Checks run

- [x] **Read-only on the checkout.** `git status --porcelain` before: 13 lines (12 ` M`, 1 `??`), HEAD `7ecf4affb`. After: 0 lines, HEAD `44ac303e6`. The change is not this audit's: `git reflog` shows `44ac303e6 HEAD@{0}: commit: feat(screamingface-engine): grade la diaria news with the source harness's prompts and verdicts (OME-2188)`, dated 12:45:03 +0530, made by another session during the audit. `git diff 7ecf4affb HEAD --stat` → 16 files. Every executed check below ran after that commit, on a clean tree. Everything this audit wrote was under `$SCRATCH=/private/tmp/claude-501/s/000296580942/scratchpad/fid.HCf5FY` (`PYTHONDONTWRITEBYTECODE=1`, `-p no:cacheprovider`, `uv run --isolated`), deleted at the end (`ls` → No such file or directory).
- [x] **No keys, no model.** `env -i PATH="$PATH" HOME="$SCRATCH" UV_CACHE_DIR="$SCRATCH/uv-cache" env | grep -iE 'key|token|secret'` → empty, `grep exit=1`. Every third-party command ran under that prefix. The harness's judge call was replaced by a scripted function; ours by a scripted transport. One import smoke test called the harness's `get_settings()`, which tried a Postgres at `localhost:5442` and was refused; the audit script uses `Settings()` and makes no connection (`grep -c connection` → 0).
- [x] **Harness over paper.** The source harness is the reference; the card's disagreements with it are in Upstream notes. D6 and D13 are where ours follows the card.
- [x] **Declared is not a finding.** D8, D10, D14, D15 and the params half of D9 are undeclared. D3 (refusal reader), D11 and D12 are declared in the README only.
- [x] **Every cell has evidence.** No dimension is `unchecked`.
- [x] **Every `file:line` is copied from command output.** Ours: numbered reads of `TASK/prompts.py`, `TASK/ladiaria_news.py`, `TASK/README.md`, the spec and the row, and `grep -n` on the same files at `44ac303e6` (Checks 9). The source: a numbered read of `runs/judge.py` and `grep -n` on the other files from the unpacked tarball; the eight files fetched one by one were `cmp`-equal to the tarball's. The card: `cat -n`. `fork:src/syft_benchmark/llm/json_reply.py` is cited by function name only.
- [x] **Every citation names its tree.** Shorthand under the title.
- [x] **A verdict never claims more than its evidence.** The verdict rests on D6's measured 11/69.
- No `ours` override was set.
- **Carried over from the record at `9aad10566a1b42bb`:** the dataset pin, 69 rows, counts, sha256 and the card's line numbers. Both files were downloaded again with equal sha256.

1. `git rev-parse --short HEAD` → `7ecf4affb`; `git status --porcelain` → 13 lines.
2. `gh api repos/OpenMined/syft-space/contents/packages/benchmark/<path>?ref=a3aa4ccb…` for the eight named files, then `gh api repos/OpenMined/syft-space/tarball/a3aa4ccb…` unpacked to `$SCRATCH/harness`; `cmp` → `same` for all eight.
3. `curl -sL …/resolve/9efff4b0…/README.md` and `…/data/test.jsonl` → 200, 200; `shasum -a 256` → `b223ca6e…3e1d70 README.md`, `d937419d29d26b515b1a7353c9fad19c8381cf4ee89947e03bf6ec37ad46d4d4 data/test.jsonl`.
4. Harness install: `uv venv $SCRATCH/venv --python 3.12`, `uv pip install -e $SCRATCH/harness/packages/benchmark` → `ok 2048 1673 321` (lengths of `_JUDGE_SYSTEM`, `_CONTROL_SYSTEM`, `CLOSED_BOOK_SYSTEM`); settings `gemma3-4b-gpu 0.0 low 8192 True False 0.7 0.2`. Harness-side script `theirs.py`: dumps the prompt constants, calls `grade_item(defer=True)` on each of the 69 rows to get the judge messages, and marks every sheet with `_ask_judge` replaced by a scripted reply; rerun byte-identical (`theirs.json reproducible`).
5. `HF_HUB_OFFLINE=1 uv run --isolated --extra inspect python $SCRATCH/scripts/ours.py` from the Engine root, with `hf_hub_download` pointed at the downloaded file (called with the pinned repo, file and revision; the Task's sha256 check ran):
   - `fingerprint 5d9b60c92d965e82 | published_revision 5d9b60c92d965e82 | harness_url https://huggingface.co/datasets/alex-om/ladiaria-news-benchmark/tree/9efff4b0…`
   - `inspect_ai 0.3.263 inspect_evals 0.20.0`
   - Prompt bytes: `CANDIDATE_INSTRUCTION vs CLOSED_BOOK_SYSTEM: DIFFERENT ours 320 bytes, theirs 321 bytes — delete: theirs[320:321]='\n'`; `JUDGE_RULES: EQUAL (1786 bytes)`; `FREE_TEXT_SYSTEM vs _JUDGE_SYSTEM: EQUAL (2048 bytes)`; `CONTROL_SYSTEM vs _CONTROL_SYSTEM: EQUAL (1673 bytes)`; `ONE_OPTION_NOTE: EQUAL (59 bytes)`; `DATE_NOTE: DIFFERENT ours 270 bytes, theirs 291 bytes — delete 'Today is 2026-12-15 (UTC). ', replace 'oday' -> 'he present'`.
   - Replay: `captured_case_records(task, TASK_REPLAY_CASES["ladiaria_news"], answered_pass=True)` → `prepared 69`; both digests `== declared True`; `Cases whose input != CLOSED_BOOK_SYSTEM[:-1] + '\n\n' + question(+options): []` against an independent render and against the source-side question; `options per type` 3 for `find_false_statement`, 4 for `multiple_choice`; `sha256 of the 69 inputs 0ffcb5b5…54fb9f9`; no input holds the article's title, URL or id, or an open item's reference.
   - Judge messages, stand-in reply `Zzz qqq xxx.`: system `equal after the 2 date edits` 69/69; `Cases whose judge user message != source: 14`, all unanswerable, all the one insert.
6. Verdict readers:
   - Control: 8 cells, labels equal after the source's rewrite; `declined false_premise … ours score=0.0`.
   - Free-text grid, `correct` × `false_claims` over 11 values each: 19 cells equal; 99 where ours gives no verdict; 3 where both give one and the label differs (`F|'true'`, `F|'yes'`, `F|1`: theirs `hallucinate`, ours `abstain`).
   - Wrapping: bare, fenced, prose-then-JSON, two objects and a duplicate key agree; `string_true` and `int_one`: theirs `correct`, ours no verdict; `no_correct`: theirs `abstain`, ours no verdict.
   - `explanation` with `meta.grading=key_facts`: `{'verdict': 'technical', 'reasoning': 'the item has no key facts'}`.
7. Answer sheets through the row's real per-Case hook: 69 Cases × 7 to 17 sheets × 4 scripted judge replies = `3180` marks.
   - With every judge reply tried on every sheet, 1,589 differ; these are sheets the source decides without a judge (D3) or marks `technical` (D14), paired with a reply a real judge would not give.
   - With a truthful judge (`ours2.py`): `oracle-judge sheets compared 588 | same mark 555 | different 33`, all false-premise declines; `verdict label differs: {}`.
   - `detect_abstain / bare_decline`: `idk_exact (True, True)`, `idk_es (True, False)`, `idk_long (True, True)`, `idk_then_answer (False, False)`.
   - Fill-in: reference and reference-in-a-sentence match on Cases 10, 14, 20, 29; a wrong value does not.
8. Roll-up through `benchmark_aggregate_async`: `all-1 1.0`, `all-0 0.0`, `alternating 0.4928`, `every-3rd 0.3333`, `decline-all 0.2029`, 69 judge calls each; `every-3rd, Case 1 never gets a verdict: score 0.3188 coverage 0.9855 … judge calls 71`, `failed case: [(1, 'failed', ['judge_reply_invalid'])]`. Source `VerdictCounts` on 22 correct, 46 hallucinate, 1 technical: `graded 68`. Empty replies: Deviations D14.
9. Citations: `grep -n` on `SFI/benchmarks.py` (row `:9251-9337`, `BenchmarkSpec` fields `:102-308`), `SFI/prepare.py:2512-2519`, `SFI/answer_formats/_judged.py:180-192`, `SFI/capture.py:79`, `:545-549`, `SFI/judge_redraw.py:38`, `TASK/README.md:97-126`, `TASK/ladiaria_news.py`, `TASK/prompts.py`, `TESTS/test_local_task_ladiaria_news.py:398-400`, `SPEC:151`, `:160`; and on the fork's `runs/judge.py`, `runs/execute.py`, `runs/parallel.py`, `config.py`, `generation/generators.py`, `generation/abstractive.py`, `docs/04-evaluation.md`, `docs/05-judging.md`, `docs/06-report.md`.
10. Recorded replies: looked in the dataset repo tree (`.gitattributes`, `README.md`, `data/test.jsonl`), the Hub author's dataset list (`['alex-om/ladiaria-news-benchmark']`), and the harness's `README.md`, `docs/` and `tests/` → none found.
11. `pytest tests/unit/inspect/test_local_task_ladiaria_news.py tests/unit/test_shared_grading_judge_evidence_fields.py -q -p no:cacheprovider` → `85 passed`; `test_benchmark_fingerprints.py` and `test_published_revisions.py` → `210 passed` (literals `5d9b60c92d965e82` at `TESTS/test_benchmark_fingerprints.py:207`, `TESTS/test_published_revisions.py:180`).
12. `python scripts/fidelity_check.py` → `ladiaria_news  stale  fingerprint 9aad10566a1b42bb → 5d9b60c92d965e82  not-comparable  2026-12-14`; totals `46 fresh 57 stale 2 no record 0 orphan record`.
13. `git status --porcelain` → 0 lines; `git rev-parse --short HEAD` → `44ac303e6`; `rm -rf "$SCRATCH"` → gone.

## Recommended paid runs

None can change the verdict. These would put numbers on the open bounds, all with the pinned judge `openrouter/openai/gpt-5.4`:

- **Rule readers against the Judge (D3, D13).** The 19 choice Cases × the 10 choice sheets and the 4 fill-in Cases × 3 sheets from Checks 7, each with the source's rule verdict as the known mark: 202 judge calls.
- **Declines on control items (D8, D14).** The 25 control Cases × "I don't know", "No lo sé.", the two-sentence Spanish decline and the empty reply: 100 calls. This shows whether the Judge ever says `made_up` on a bare decline, and what it says on an empty reply.
- **Date note and `(not recorded)` (D5, D7).** One recorded run's 69 replies judged twice, once with our system prompt and once with the source's dated one: 138 calls.
- **Off-format replies (D10).** Count redraws and `judge_reply_invalid` on one full run; no extra calls.

## Upstream notes

- **The card and the harness disagree on a declined false premise.** The card asks the reply to "point out and correct the false claim" (`hub:README.md:39`); the harness counts a decline as right (`fork:src/syft_benchmark/runs/judge.py:1099-1100`). Ours follows the card; against the harness that is D6.
- **The card and the harness disagree on choice and fill-in items.** The card states a key comparison (`hub:README.md:40-43`); the harness matches by rule and falls back to a judge (`fork:docs/05-judging.md:88-97`, `:109-116`).
- **The card's export drops fields the harness grades with:** the false premise's text, the missing detail, key facts and hop facts. The harness would mark the `explanation` item `technical` from the dataset alone (Checks 6).
- **The dataset's type names are not the harness's.** `multiple_choice`, `find_false_statement`, `fill_in_blank`, `open_question`, `multi_hop`, `explanation` and `unanswerable` do not appear in `fork:src/`; the mapping in D4 is the auditor's reading. The texts line up: `TTIL_HEAD` (`fork:src/syft_benchmark/generation/abstractive.py:178`) is the `find_false_statement` question, byte for byte.
- **A harness quirk.** `bare_decline("No lo sé.")` is false while `detect_abstain` is true (Checks 7), so the post-check of D8 does not fire on the plainest Spanish decline.
- **The harness's judging doc lists five languages for refusals** (`fork:docs/05-judging.md:73-74`); `fork:src/syft_benchmark/runs/refusal.py` holds six (Indonesian too).
- **The harness's default judge is `gemma3-4b-gpu`** (`fork:src/syft_benchmark/config.py:536`); no run of it on this dataset is published.
- **inspect_evals is not involved.** Its pin and inspect_ai's record the installed versions only.
