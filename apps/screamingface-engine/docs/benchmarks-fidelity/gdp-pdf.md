---
benchmark: gdp-pdf
origin: screamingface
verdict: not-comparable
verdict_reason: "Two declared changes to what the Candidate sees exceed tolerance against Surge's harness (surge-ai/gdp-pdf@7a72a514). First, the 8 PDFs over the per-PDF floor are re-encoded before sealing (README D7), so 8 of 100 Cases carry different PDF bytes (bound 8/100 = 0.08). Second, task efb22c1d gets its real prompt in place of the reviewer placeholder at the pinned revision (README D2, bound 1/100 = 0.01). Sum with rounding: 0.0901 > 0.005. Everything else checked without a model matches Surge's code. On 92/92 unshrunk Cases the question text, PDF bytes, file name and criteria equal what Surge's own loader builds (99/100 texts; the one difference is efb22c1d). Through the row's own grade hook, 2,400/2,400 scripted-judge answer sheets mark identically to Surge's scorer, and 39,001/39,001 judge prompts are byte-identical. The headline roll-up equals inspect 0.3.244's --epochs 5 --epochs-reducer mean on 7/7 mark vectors. Five possibly-score-changing items stay open, all declared: the judge reached through OpenRouter; failed Cases and Attempts left out under coverage_declare; a try whose judge never parsed also drops out of mean_criteria; an empty Candidate answer counts 0 with no judge call; and the PDF reaches the model through the gateway, not each provider's own SDK. The last three were declared after the audit (README D8-D10, owner, 8 Dec)."
audited: 2026-12-08
audited_at: 9dba6ba18a57f1f1f51b33da901b9baa34bcaa3a
fingerprint:
  benchmark: 05ff01c2906bc8f0
  harness_url: https://github.com/surge-ai/gdp-pdf/tree/7a72a514a6ab19c90babb00adc817e4ae86b9c1b
references:
  paper: https://arxiv.org/abs/2607.11192v3
  original_harness: https://github.com/surge-ai/gdp-pdf/tree/7a72a514a6ab19c90babb00adc817e4ae86b9c1b
  inspect_evals: https://github.com/UKGovernmentBEIS/inspect_evals/tree/v0.20.0
  inspect_ai: https://github.com/UKGovernmentBEIS/inspect_ai/tree/v0.3.263
parity_test: tests/unit/inspect/test_local_task_gdp_pdf.py
parity_test_reason: ""
---

# GDP.pdf — Fidelity Record

## Verdict

**`not-comparable`.** The published numbers this row sits beside come from Surge AI's GDP.pdf:
- the paper's Table 1: strict pass rate, mean pass@1 over five runs, judge Gemini 3.5 Flash. The top row is GPT-5.6 Sol at 30.7% ([Garre et al., 2026, arXiv 2607.11192v3](https://arxiv.org/abs/2607.11192v3), `paper:camera_ready.tex:295`, `:302`, `:309`);
- the live [board](https://surgehq.ai/benchmarks/gdp-pdf) the row's Frontier Score cites: 56.4, "Gemini 4 Carbon (High)" (`apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py:9025-9030`).

The reference is Surge's harness, [surge-ai/gdp-pdf@7a72a514](https://github.com/surge-ai/gdp-pdf/tree/7a72a514a6ab19c90babb00adc817e4ae86b9c1b), the code the paper says it released (`paper:camera_ready.tex:295`). Its grading arrives intact. The vendored scorer is Surge's code after its docstring. 2,400 of 2,400 answer sheets, run through the row's own grade hook with a scripted judge, mark exactly as Surge's scorer does. All 39,001 judge prompts are byte-identical, and the headline roll-up equals inspect's `mean` reducer on 7 of 7 vectors.

**What the Candidate sees is not Surge's exam on 9 of the 100 Cases, and both changes are declared:**
- **D1:** the 8 PDFs over the per-PDF floor have their pictures re-encoded (README D7);
- **D2:** task `efb22c1d` gets its real prompt where the pinned data carries a reviewer's placeholder (README D2).

Both can change marks, so each Case counts fully in the bound:

`sum of bounds against the original harness = 8/100 (D1) + 1/100 (D2) + ≤0.0001 (D3, rounding) = 0.0901 > COMPARABLE_TOLERANCE (0.005) → not-comparable`.

Five items stay open, bound `unknown`, all declared:
- **D4:** the judge is reached through OpenRouter;
- **D6:** a failed Case or Attempt leaves the mean under `coverage_declare`;
- **D5:** a try whose judge never parsed also leaves `mean_criteria`, where Surge keeps its scored criteria (README D8);
- **D7:** an empty Candidate answer counts 0 with no judge call (README D9);
- **D8:** the PDF reaches the model through our gateway, not each provider's own API, and the paper makes "each provider's own document handling" part of the measurement (`paper:camera_ready.tex:302`) (README D10).

The audit found D5, D7 and D8 undeclared; the owner declared all three on 8 Dec, after the audit (Check 19).

Every `file:line` below is at `audited_at`, `9dba6ba18`. What moved after it, and why no dimension changes, is Check 19.

None can bring the verdict back: D1 alone is 16× the tolerance.

## Dimensions

| dimension | status | severity | bound | evidence |
|---|---|---|---|---|
| dataset | deviation | score-changing | `1/100 = 0.01` (D2, Case `efb22c1d`) | **Ours:** `sleepyheeler/GDP.pdf@22254fb4`, split `test` (`apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/gdp_pdf/gdp_pdf.py:84-90`, `:131`). The loader refuses a row count other than 100 (`:133-137`) and criteria not numbered 1..N (`:316-318`). At the pin (Checks 7-8): `rows 100`, `criteria total 1275`, `rows with a numbering gap []`, 100 unique task ids, 100 unique PDFs, 10 domains, 3-30 criteria per task. `main` is the pin (one commit, "Duplicate from surgeai/GDP.pdf", 2026-06-10). **Theirs:** `load_dataset("surgeai/GDP.pdf", split="test")` with **no revision** (`fork:src/gdp_pdf/task.py:11`, `fork:src/gdp_pdf/dataset.py:98`); that repo now answers `401 RepositoryNotFoundError` (Checks 9). **Cross-check:** the later public duplicate `cloudybean/GDP.pdf@1b73b865` (2026-09-08) differs from the pin in exactly one cell, `efb22c1d`'s `prompt`. All 100 PDFs are equal: 98 by LFS sha256, 2 non-LFS files by downloaded bytes (Checks 9). **Order and criteria:** Case order equals file order on 100/100. Our sealed targets equal Surge's `_rubrics_from_row` lists on 100/100 Cases (1,275 = 1,275, Checks 12). README D1 (criteria in the target, not the metadata) is cosmetic, see D9. D2 is the one mark-changing difference. |
| prompt | deviation | score-changing | `8/100 = 0.08` (D1) + D8 `unknown` | **Method:** all 100 Cases rendered both ways. Ours runs the importer's own `captured_case_records(gdp_pdf(), TASK_REPLAY_CASES["gdp-pdf"])` (Checks 11). Theirs runs Surge's `_samples_from_hf` under inspect 0.3.244 on the same downloaded files (Checks 12). **Matches:** one user message, `[text, file]`, no system message, on 100/100 (ours `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/gdp_pdf/vendor/dataset.py:36-52` = `fork:src/gdp_pdf/dataset.py:59-75`). File name (the Hugging Face name) and `application/pdf` match on 100/100. Text matches on 99/100; the one difference is `efb22c1d` (D2). **PDF bytes:** equal on 92/100. The 8 that differ are exactly `SHRUNK_TO_THE_PDF_FLOOR` (`apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/gdp_pdf/gdp_pdf.py:159-197`). Of the 92, 90 also equal the Hub's LFS sha256 and 2 are non-LFS. **Isolation:** the sealed Case holds only `case_id, id, input`, and the criteria ride `grading_material.target`. **Digest:** recomputed on arm64 it is `3ba2110d…`, not the sealed `9389a7ca…`: PDF `cbbbf202` is almost all JPEG 2000 pictures, which OpenJPEG decodes differently on arm64. Rebuilt from the pin on linux/amd64 it is `9389a7ca…`, the sealed digest (Check 19). **D8 (unchecked):** past the gateway, what the provider route does with the file part was not checked; no model was called. |
| answer extraction | match | — | — | Both sides read `answer = state.output.completion` (`apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/gdp_pdf/vendor/scorer.py:112` = `fork:src/gdp_pdf/scorer.py:112`; vendored code after the docstring is equal, Checks 6). Ours builds `state.output` from the Candidate's answer text (`apps/screamingface-engine/src/screamingface_engine_inspect/scorer_adapter.py:637`, `:664`). Three answers were sent on all 100 Cases under the all-met policy: an ordinary reply, an empty one, and one containing both template placeholders, quotes and Unicode. Result: 300/300 equal marks, and every judge prompt's sha256 equals Surge's (Checks 13-14). |
| metric | deviation | possibly-score-changing | `unknown` (D7) | **Answer sheets.** 22 scripted-judge policies × 100 Cases (+2 extra answers on one policy) = 2,400 sheets, 39,001 judge calls per side, Checks 13-14. Ours goes through `imported_benchmark("gdp-pdf").aggregation().grade_case` on the sealed targets; theirs through `fork:src/gdp_pdf/scorer.py:100` under inspect 0.3.244. **Policies:** all met; all unmet; alternating; last unmet; numeric `1`; fenced JSON; `"0.99995"` (passes, half-up to 4 places, `:209`); `"0.99994"` (fails); `"2"` (passes); boolean score, word score, missing rationale and a JSON array (each unscored); one criterion never parsing; parsing on the 5th try, met and unmet; all garbage; five seeded mixes. **Result:** `marks differing 0`. Every NaN `all_pass` of theirs is `judge_reply_invalid` on ours, which is the row's rule (`apps/screamingface-engine/src/screamingface_engine_inspect/scorer_adapter.py:257`, `apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py:8991-8993`). The structured-output schema `individual_criteria_score` is sent on 39,001/39,001 calls. **Open, D7:** an empty Candidate answer is a 0 try with no judge call (`apps/screamingface-engine/src/screamingface_engine/benchmarks/shared_grading/attempt_fold.py:110-112`, `:162`). Surge's harness would judge the empty completion. |
| roll-up | deviation | score-changing (`mean_criteria` only) + possibly-score-changing | headline: `0`; D3 `≤0.0001`; D5, D6 `unknown` (0 when the run reports no failed Case and no left-out Attempt) | **Method:** the same 100×5 marks were fed to both sides (Checks 15). Ours: the Engine's fold (`mean_score` at the audit, renamed `mean` since, Check 19; `apps/screamingface-engine/src/screamingface_engine/benchmarks/shared_grading/attempt_fold.py:204-208`), then `_accuracy` over `policy_cases(…, "coverage_declare")` (`apps/screamingface-engine/src/screamingface_engine_inspect/single_shot.py:1454`, `:1489`, `:1496`). Theirs: inspect 0.3.244 `eval_results(reducers=[mean_score()])` (`inspect_ai@0.3.244:scorer/_reducer/reducer.py:41-42`, `:353`, `:375`; `inspect_ai@0.3.244:_eval/task/results.py:467`, `:502-516`). **Headline `all_pass`:** equal on 7/7 vectors to four decimals (table in Checks 15). The scored-sample count agrees too (97 vs 97 when 3 Cases never parse). **`mean_criteria`:** equal on 5/7, different on the 2 vectors with NaN tries: `0.6355` vs `0.6084`, and `0.6334` vs `0.6324` (D5). **D6:** declared (`apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py:8966-8968`). **D3:** per-Case and run scores rounded to 4 places (`attempt_fold.py:182`, `single_shot.py:1489`). |
| judge | deviation | possibly-score-changing | `unknown` (D4) | **Model:** Gemini 3.5 Flash on all three sides: paper `paper:camera_ready.tex:295`; Surge `fork:src/gdp_pdf/task.py:12`; ours `JudgeSpec(model='openrouter/google/gemini-3.5-flash', params=(('web_search','false'),), redraw_repeats=True)` (`apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py:8975-8984`, Checks 5). Not "a judge model other than the paper's". **Equal:** prompt bytes (39,001 calls); schema (`vendor/scorer.py:65-83` = `fork:src/gdp_pdf/scorer.py:65`); parser and pass rule (`:177-211`); 5 tries (`:42`, `:160`); fresh draws on each re-ask (`redraw_repeats`, `benchmarks.py:8980-8983`); temperature and token cap unset on both sides (`benchmarks.py:8977`). **Different (D4, declared at `benchmarks.py:8976-8977`):** the route. Surge calls Google's `generateContent` through inspect's Google provider. Ours sends OpenAI `response_format` json_schema through the gateway to OpenRouter (`apps/screamingface-engine/src/screamingface_engine_inspect/judge_provider.py:466`, `:488`). OpenRouter's default reasoning level and output cap for this judge were not checked. |
| sampling | match | — | — | **Attempts:** 5, folded by inspect's `mean` reducer (`apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py:8985-8990`; `attempt_fold mean_score` at the audit, `mean` since the rename, Checks 5). That is Surge's leaderboard configuration, `--epochs 5 --epochs-reducer "mean,…"` (`fork:README.md:51-62`), and the paper's "Each item is run five times … mean pass@1" (`paper:camera_ready.tex:302`). **Fresh draws:** every Attempt after the first is numbered on every Candidate call, so the 5 tries are separate requests (`apps/screamingface-engine/src/screamingface_engine/benchmarks/protocol.py:179-182`). **Candidate decoding:** neither side fixes any. The row sets no Candidate params (Checks 5). Surge's task sets no `GenerateConfig` (`fork:src/gdp_pdf/task.py:58-67`), and reasoning effort is optional per model (`fork:README.md:64-65`). The paper lists each model's own effort (`paper:camera_ready.tex:302`), a property of the Candidate. No tools on either side. |

## Deviations

### D1 — the 8 largest PDFs are re-encoded before sealing

- **Declared.** README D7 (`apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/gdp_pdf/README.md:66`), the `# NAMED DEVIATION` block (`apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/gdp_pdf/gdp_pdf.py:159-197`), and the row description (`apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py:8957-8959`). Each shrunk Case also records `pdf_shrink` in its metadata (`gdp_pdf.py:151-154`, `:266-273`).
- **Where.** Ours `gdp_pdf.py:204-273`, floor `MAX_PDF_BASE64_BYTES = 20_000_000` (`apps/screamingface-engine/src/screamingface_engine_inspect/picture_input.py:103`). Theirs sends every PDF inline with no size cutoff (`fork:src/gdp_pdf/google_inline_pdf.py:20-23`).
- **What differs.** The listed set equals the set over the floor, 8 = 8, with every declared file name equal (Checks 8). Each shrunk Case records how in its `pdf_shrink` metadata. Read from the linux/amd64 bundle, the bytes every image ships (Check 19):

  | task | PDF | original bytes | sealed bytes | dpi | JPEG quality | mode |
  |---|---|---|---|---|---|---|
  | `14b56b44` | `cbbbf202` | 34,267,973 | 5,283,525 | 300 | 90 | strict |
  | `f8e8f09e` | `65993c56` | 34,255,289 | 12,520,588 | 300 | 90 | strict |
  | `f3537e1f` | `d8f1db78` | 29,481,462 | 13,247,298 | 175 | 75 | strict |
  | `0227c280` | `9aa846c0` | 27,158,470 | 12,996,613 | 300 | 90 | strict |
  | `4d221f2f` | `3f1222b4` | 25,255,708 | 14,712,798 | 125 | 75 | strict |
  | `9cf542c7` | `778c5b52` | 21,150,655 | 14,093,781 | 300 | 85 | recode |
  | `fa00520d` | `83c1f39c` | 17,354,635 | 7,313,992 | 300 | 90 | recode |
  | `957eb1d3` | `05ee64b5` | 15,114,283 | 11,122,426 | 300 | 90 | recode |

  Each sealed file is ≤ 20,000,000 bytes as base64. The largest unshrunk PDF is 13,756,753 bytes. The audit's own arm64 capture (Check 12) gave the same sizes except `cbbbf202`, 5,283,690 there.
- **Cases.** `14b56b44`, `f8e8f09e`, `f3537e1f`, `0227c280`, `4d221f2f`, `9cf542c7`, `fa00520d`, `957eb1d3`.
- **Severity / bound.** `score-changing`, `8/100 = 0.08`. Re-encoded pictures can change what a model reads off a scan, chart or floor plan.

### D2 — `efb22c1d`'s real prompt in place of a reviewer's placeholder

- **Declared.** README D2 (`apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/gdp_pdf/README.md:61`), and the restore and its check (`apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/gdp_pdf/gdp_pdf.py:95-118`, `:325-340`).
- **Where.** Ours `gdp_pdf.py:314`. Theirs `fork:src/gdp_pdf/dataset.py:117`, which passes `row["prompt"]` as read.
- **What differs.** At the pin the prompt is the placeholder (`prompt == placeholder True`, 26 criteria). The later duplicate (2026-09-08) carries the real prompt, and its sha256 `52ea8131…` equals our `RESTORED_PROMPT` (Checks 8-9). Surge's harness reads `surgeai/GDP.pdf` at whatever `main` was at run time. A run on the June revision saw the placeholder; a run on the September or later revision saw ours. Which revision produced the paper's July table or the board is not recorded.
- **Severity / bound.** `score-changing`, `1/100 = 0.01`, Case `efb22c1d`. The bound is `0` against a run on the September or later revision.

### D3 — Case and run scores rounded to four places

- **Undeclared on this row.** This is the Engine's general rule: `attempt_fold.py:182`, `single_shot.py:1489`. inspect does not round.
- **What differs.** A Case's `all_pass` is k/m for m ≤ 5 scored tries, and only m = 3 does not terminate. Per-Case error ≤ 0.00005, and run rounding ≤ 0.00005.
- **Severity / bound.** `score-changing`, `≤ 0.0001`.

### D4 — the judge is reached through OpenRouter, not Google's API

- **Declared.** The row comment (`apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py:8976-8977`) and the `DECLARED DEVIATION` note in `apps/screamingface-engine/src/screamingface_engine_inspect/judge_provider.py:488`.
- **What differs.** Same model name, prompt bytes, schema name, parser, try count and unset temperature (judge row). The transport differs: OpenAI `response_format` json_schema to OpenRouter, which the gateway restricts to hosts honouring it, instead of inspect's Google provider. OpenRouter's default reasoning and output-token cap for this judge are unknown here. Surge gets Google's defaults through inspect.
- **Severity / bound.** `possibly-score-changing`, `unknown`. Recommended paid run 1.

### D5 — a try whose judge never parsed leaves `mean_criteria` too

- **Declared after the audit** as README D8 (owner, 8 Dec). At the audit it was partly declared: the row says "that try leaves the mean" (`apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py:8991-8992`). The README describes Surge's rule only: the criterion leaves `mean_criteria`'s denominator and the reply leaves `all_pass` (`apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/gdp_pdf/README.md:45-47`).
- **Where.** Ours: a NaN headline fails the whole Attempt as `judge_reply_invalid` (`scorer_adapter.py:257`, `:998`, `:1015`). The fold then drops it from every column (`attempt_fold.py:253`). Theirs: inspect's `mean` reducer skips NaN per key, so that epoch's `mean_criteria` still counts (`inspect_ai@0.3.244:scorer/_reducer/reducer.py:375`). A Case whose 5 tries all never parse leaves `all_pass` but keeps `mean_criteria` (`inspect_ai@0.3.244:_eval/task/results.py:502-516`).
- **Measured.** Headline equal on both NaN vectors (`0.335`/`0.335`, `0.334`/`0.334`). `mean_criteria`: `0.6355` vs `0.6084`, and `0.6334` vs `0.6324` (Checks 15).
- **Severity / bound.** `score-changing` on the Named Score `mean_criteria`. Its size per run is the share of tries reported as `attempts_left_out_judge_reply_invalid`. Headline bound `0`.

### D6 — a failed Case or Attempt leaves the mean

- **Declared.** `failure_policy="coverage_declare"` with its comment (`apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py:8966-8968`), and README `:50-51`.
- **What differs.** Ours: a judge call that raises fails that try. It is left out and counted per code, and a Case with no graded try leaves the run, shown in coverage. Theirs: the scorer raises, the sample errors, and inspect's default fails the eval until it is retried.
- **Severity / bound.** `possibly-score-changing`, `unknown`. It is `0` for a run with full coverage and no `attempts_left_out_*` key. This follows the DRACO record's handling of the same rule.

### D7 — an empty Candidate answer is a 0 try with no judge call

- **Declared after the audit** as README D9 (owner, 8 Dec). It is the Engine's general rule, `EMPTY_ANSWER_CODES` (`apps/screamingface-engine/src/screamingface_engine/benchmarks/shared_grading/attempt_fold.py:98-112`). Its stated reason, "inspect's scorer grades that empty completion 0", holds for string-match scorers. GDP.pdf's scorer would send the empty reply to the judge, one call per criterion.
- **What differs.** Each criterion of that try counts 0 on ours. On Surge's side the judge may pass criteria that an empty reply satisfies, such as "does not claim …".
- **Severity / bound.** `possibly-score-changing`, `unknown`. On `all_pass` it bites only if an empty reply passes every criterion of its task. On `mean_criteria` it bites whenever any criterion passes.

### D8 — the PDF reaches the model through the gateway

- **Declared after the audit** as README D10 (owner, 8 Dec), still not checked. The Case seals the PDF as a `file` part, `data:application/pdf;base64,…` plus the file name. The gateway forwards it to the Candidate's route. Surge's run sent each provider its native document input. For Gemini it patched inspect to inline the bytes instead of the Files API (`fork:src/gdp_pdf/google_inline_pdf.py:1-13`). The paper names "each provider's own document handling" as part of what is measured (`paper:camera_ready.tex:302`).
- **Not checked.** No model was called, so it is unverified whether a route (OpenRouter for a model without native PDF input) parses the file before the model sees it.
- **Severity / bound.** `possibly-score-changing`, `unknown`. Recommended paid run 2.

### D9 — cosmetic: README D1, D3, D4, D5, D6

- **README D1** (criteria in the target, rebuilt as `r1..rN` at grading, `gdp_pdf.py:406-410`) and **README D4** (judge resolved at the first Case graded, `:396-404`): 2,400/2,400 equal marks.
- **README D3** (PDF download folder): bytes equal on the 92 unshrunk.
- **README D5** (no Google-provider patch, `judge_model` the only argument): the judge row shows the route difference under D4; the Candidate side is D8.
- **README D6** (sibling judge calls cancelled once one raises, `gdp_pdf.py:417-426`): the Case fails either way. It was not exercised by the sheets.
- **Severity / bound.** `cosmetic`, `0`.

## Checks run

- [x] **Read-only on the checkout.** `git status --porcelain` was empty before (Check 1) and after (Check 18). Every file lived under `$SCRATCH=/private/tmp/claude-501/…/scratchpad/fidelity-gdp-pdf`, deleted at the end. No `ours` override was set. Python on our side ran with `PYTHONDONTWRITEBYTECODE=1`, so no `__pycache__` was written into the worktree.
- [x] **No keys, no model.** `env -i PATH="$PATH" HOME="$SCRATCH" UV_CACHE_DIR="$SCRATCH/uv-cache" env | grep -iE 'key|token|secret'` printed nothing (`grep-exit=1`). Every command ran under that prefix, plus scratch `HF_HOME`/`TMPDIR` where needed. Hub reads were unauthenticated. No model, gateway or provider was called; each judge reply came from a scripted stand-in that never reads the reply.
- [x] **Harness over paper.** The reference is the declared harness at `7a72a514`. Paper-vs-harness differences, and an earlier harness branch, are in Upstream notes.
- [x] **Declared is not a finding.** Declared at the audit: D1, D2, D4, D6, D9; D5 half-declared; D3, D7 and D8 were findings. Since then D5, D7 and D8 are declared (README D8-D10); D3 is the Engine's general rounding rule, bound ≤0.0001.
- [x] **Every cell has evidence.** The two `match` cells cite both source locations and the sheet or vector counts.
- [x] **Every `file:line` copied from command output.** Ours: `cat -n` on `gdp_pdf.py`, `vendor/scorer.py`, `vendor/dataset.py`, `attempt_fold.py`. `grep -n` on `benchmarks.py` (`'key="gdp-pdf"\|not byte-identical…\|attempts=5,…'`, filtered to rows 8940-9040), `prepare.py`, the local README (`"^| D[1-7]\|…"`), `scorer_adapter.py`, `single_shot.py`, `judge_provider.py`, `protocol.py`, `picture_input.py`. Theirs: `cat -n` on `fork:` files, and `grep -n` on `fork:src/gdp_pdf/scorer.py`, `inspect_ai@0.3.244:` reducer/results/mean, and `paper:camera_ready.tex`.
- [x] **Every citation names its tree.** Prefixes:
  - `fork:` = [surge-ai/gdp-pdf@7a72a514](https://github.com/surge-ai/gdp-pdf/tree/7a72a514a6ab19c90babb00adc817e4ae86b9c1b);
  - `fork-jul:` = [the same repo's `inspect-ai` branch @ec3c4873](https://github.com/surge-ai/gdp-pdf/tree/ec3c487373796711782475cc8e0d1691ac65eda5);
  - `inspect_ai@0.3.244:` = the inspect_ai package as `fork:uv.lock:1039-1040` locks it;
  - `paper:` = the arXiv 2607.11192v3 source; `paper-v1:` = v1;
  - `hub:` = [sleepyheeler/GDP.pdf@22254fb4](https://huggingface.co/datasets/sleepyheeler/GDP.pdf/tree/22254fb435bb1ebad7eb555dfd613274de61b9f6);
  - ours = repo-relative paths.
- [x] **A verdict never claims more than its evidence.** Prompt, answer extraction, metric and roll-up are all checked. The open items are bounded `unknown` and cannot undo D1.

1. `git status --porcelain` → empty. `git rev-parse HEAD` → `9dba6ba18a57f1f1f51b33da901b9baa34bcaa3a`.
2. The no-keys line above → empty, `grep-exit=1`.
3. Cloned the harness at `7a72a514` ("Initial commit", 2026-08-14) into scratch. `git ls-remote` shows `main` = `7a72a514` and a second branch `inspect-ai` = `ec3c4873`.
4. `uv export --frozen` from `fork:uv.lock` (362 requirement lines) → `uv venv` + `uv pip install` into `$SCRATCH/venv` → `inspect-ai 0.3.244` (`fork:uv.lock:1039-1040`; `fork:pyproject.toml:11` allows ≥0.3.244). Surge's side ran there. Ours ran in the Engine's `apps/screamingface-engine/.venv` (`inspect-ai 0.3.263`, `inspect-evals 0.20.0`, `datasets 5.1.0`), not synced.
5. `ours.py`:
   - `fingerprint 2269469fd658f305`, `revision 2269469fd658f305`;
   - `origin screamingface`, `harness_url https://github.com/surge-ai/gdp-pdf/tree/7a72a514…`;
   - `judge JudgeSpec(model='openrouter/google/gemini-3.5-flash', params=(('web_search','false'),), model_role=None, seed_per_pass=False, redraw_repeats=True)`;
   - `declaration BenchmarkDeclaration(failure_policy='coverage_declare', interaction='single_shot', difficulty='hard', attempts=5)`;
   - `named_scores ('all_pass','mean_criteria') attempt_fold mean_score nan_headline True whole_run_metric None`;
   - cases spec: `case_count 100`, `case_digest 9389a7ca…`, `keep_sample_metadata True`, `keep_sample_input True`, `excluded_sample_ids None`, `source_pins {'sleepyheeler/GDP.pdf': '22254fb4…'}`;
   - row: `scorer_kwargs {'judge_model': 'screamingface/openrouter/google/gemini-3.5-flash'}`, `unlisted True`, no Candidate params.
6. `vendor.py` (AST: code after the module docstring, and each top-level piece):
   - `scorer.py after docstring equal True`;
   - `_IMAGE_SUFFIXES`, `_RUBRIC_RE`, `_make_sample`, `_attachment_content`, `_rubrics_from_row` → `equal True` each;
   - not copied: `PDF_CACHE_DIR`, `_samples_from_hf`, `_samples_from_task_pack`, `load_samples`.
7. `HfApi.list_repo_tree(…, revision=22254fb4, expand=True)` → `files 103 pdfs 100 total pdf bytes 467442541`. `data.parquet` sha256 is `2ba18b4f…`, which `shasum` confirmed on the download. There is also a `README.md` of 14,593 bytes: a dataset card with `license: cc-by-4.0` (`hub:README.md:2`, licensing `:289-306`).
8. `dataset.py`, through our loader pieces on the parquet:
   - `rows 100`, `criteria total 1275`, `rows with a numbering gap []`, `criteria per row min/max 3 30`;
   - `MAX_PDF_BASE64_BYTES 20000000`, `over the floor 8`, each `declared-name-equal True`, `over set == SHRUNK_TO_THE_PDF_FLOOR keys True`;
   - `unshrunk rows 92 largest unshrunk bytes 13756753`;
   - `efb22c1d … prompt == placeholder True criteria 26`, `restored prompt sha256 52ea8131…`.
9. `dupdiff.py` / `pdfdiff.py`:
   - `surgeai/GDP.pdf: RepositoryNotFoundError 401`;
   - `cloudybean sha 1b73b865…`, `rows 100 100 same columns True`, `differing cells [(8, 'efb22c1d-…', 'prompt')]`, `pdf paths equal True`;
   - the 2 sha differences (`44e7026e…`, `65b402a1…`) are non-LFS files in the pin; downloaded from both repos → `equal True` (45,973 and 61,358 bytes);
   - `main sha 22254fb4…`, one commit.
10. Paper: `curl -sL https://arxiv.org/abs/2607.11192` → versions v1, v2, v3 (current). `curl -sL https://arxiv.org/e-print/2607.11192v{1,3}` → `camera_ready.tex`. `diff` v1/v3: v1 is a 7-model pilot "frozen snapshot taken at … April 14, 2026" (`paper-v1:camera_ready.tex:302`); v3 is 17 models, five runs, mean pass@1 (`paper:camera_ready.tex:302`, `:309`). `grep -n` on v3 gave:
    - `:105-111` rubric score (1/K_i, 1/N);
    - `:123` PassRate = (1/N) Σ p_i;
    - `:295` "graded by an LLM judge (Gemini 3.5 Flash) … Each criterion is passed to the judge separately … neither the source PDF nor the gold answer";
    - `:302` base64 file input, provider document handling, five runs.
11. Our capture: `apps/screamingface-engine/.venv/bin/python $SCRATCH/scripts/capture_ours.py`, under `replay_environment($SCRATCH/cache, …)` (the import child's env) → `captured 100 in 811 s`, `case_digest recomputed 3ba2110d… sealed 9389a7ca…` (arm64; expected difference, the amd64 check is the calling session's), `sha256 of all case inputs fa49d19f…`.
12. Surge's render (`render_theirs.py`, `fork:src/gdp_pdf/dataset.py:_samples_from_hf` on the duplicate's `main` = pin, same downloaded files), then `compare_prompt.py`:
    - `order 0`, `shape 0`, `text 1 ['efb22c1d-…']`, `filename 0`, `mime 0`, `criteria 0`;
    - `bytes 8 […]`, `byte-differing set == SHRUNK True`;
    - `unshrunk PDFs whose bytes differ from the Hub's LFS sha256 [] non-LFS (no Hub sha): 2`;
    - `case keys ['case_id','id','input'] gm keys ['metadata','target']`, `total criteria ours 1275 theirs 1275`;
    - shrunk files (arm64): originals 15,114,283-34,267,973 → sealed 5,283,690-14,712,798 bytes, each base64 ≤ 20,000,000, each equal to the file written under `INSPECT_EVALS_CACHE_DIR/gdp_pdf/shrunk`. The amd64 sizes are in D1.
13. Surge's sheets, `sheets_theirs.py` (stand-in grader patched in as `gdp_pdf.scorer.get_model`) → `theirs sheets 2400 judge calls 39001`. One task (`88fb71c4`) repeats a criterion verbatim; both sides key the scripted reply by first occurrence.
14. Our sheets, `sheets_ours.py` (`imported_benchmark("gdp-pdf").aggregation().grade_case`, the vendored module's `get_model` returning the same stand-in, targets from Check 11) → `ours sheets 2400 judge calls 39001`. `compare_sheets.py` → `marks differing 0`, `sheets whose (criterion, try, prompt sha256) lists differ 0`, `schema names sent {'individual_criteria_score': 39001}`. Theirs gives `round_0.99995 {'1.0'}`, `round_0.99994 {'0.0'}`, `score_2 {'1.0'}`, `bool_score {'nan'}`; every theirs-NaN sheet (600) is `judge_reply_invalid` on ours.
15. Roll-up, `rollup_theirs.py` (inspect 0.3.244 `eval_results(…, reducers=[mean_score()])`) and `rollup_ours.py` (`scored_case_result` / `failed_case_result(judge_reply_invalid)` per try → `fold_case_attempts(…, "mean_score")` → `policy_cases(…, "coverage_declare")` → `_accuracy`):

    | vector (100 Cases × 5 tries) | `all_pass` theirs | `all_pass` ours | `mean_criteria` theirs | `mean_criteria` ours | scored |
    |---|---|---|---|---|---|
    | all pass | 1.0 | 1.0 | 1.0 | 1.0 | 100 / 100 |
    | all fail | 0.0 | 0.0 | 0.0 | 0.0 | 100 / 100 |
    | odd Cases pass, even 0 / 0.5 | 0.5 | 0.5 | 0.75 | 0.75 | 100 / 100 |
    | mixed | 0.334 | 0.334 | 0.6338 | 0.6338 | 100 / 100 |
    | mixed, try 1 NaN everywhere | 0.335 | 0.335 | **0.6084** | **0.6355** | 100 / 100; ours `attempts_left_out_judge_reply_invalid 100` |
    | mixed, Cases 1-3 NaN on all tries | 0.334 | 0.334 | **0.6324** | **0.6334** | theirs 97 scored + 3 unscored; ours `scored_cases 97` |
    | Check 13's seeded sheets 1-5 as the 5 tries | 0.14 | 0.14 | 0.803 | 0.803 | 100 / 100 |

16. Earlier harness: `git fetch origin inspect-ai` → `ec3c487 2026-07-01 Reimplement GDP.pdf benchmark on Inspect AI` (no common history with `main`). It has one judge call for the whole rubric with the question included (`fork-jul:src/gdp_pdf/scorer.py:26-63`, `:66-82`), default judge `google/gemini-2.5-flash` (`fork-jul:src/gdp_pdf/task.py:22`), tolerant parsing and pass at ≥ 0.5 (`:119-124`), and no NaN.
17. Authors' recorded replies, searched for:
    - the paper (v3), Surge's README, `git ls-remote`, the `surgeai` Hugging Face organisation (10 datasets, no GDP.pdf runs) and a Hub search for "GDP.pdf";
    - **none found from the authors**;
    - `PranavVashistha/gdp-pdf-parity-experiments@16d636f0` is a third-party Harbor-adapter parity study: agentic Claude Code with tools, 30 of 99 tasks. It is not the authors' run and was not used;
    - the board page shows 56.4 for "Gemini 4 Carbon (High)", consistent with the row's 0.564.
18. After: `git status --porcelain` → empty, HEAD unchanged. `rm -rf "$SCRATCH"` (1.3 GB: clone, venv, PDFs, scripts) → folder gone.
19. Re-check by the calling session after the review round (8 Dec), at `41ee61b929658bdbc66ebbc3574fb636cf0b9fc5`:
    - **What moved.** `git diff 9dba6ba18 41ee61b92 -- apps/screamingface-engine/src` touches 8 files, 64 lines added and 17 removed. The fingerprint moved `2269469fd658f305` → `05ff01c2906bc8f0` (`scripts/benchmark_bump.py gdp-pdf`: "nothing to bump" once the row's first id was set). Line by line:
      - the loader now refuses a `SHRUNK_TO_THE_PDF_FLOOR` task that no dataset row has (`gdp_pdf.py`): a refusal only, no Case byte changes;
      - the importer writes a dict Score's declared columns as the row's Named Scores (`importer.py`, `scorer_metrics.py`): `('all_pass', 'mean_criteria')`, the same pair Check 5 read off the row;
      - licence fields (`benchmarks.py`, `prepare.py`), README deviations D8-D10 and two README paragraphs, a comment in `judge_provider.py`, and a docstring in `attempt_fold.py`;
      - after it, the folds were renamed to the reducer a row writes (`mean_score` → `mean`, the old `mean` → `pass_at_1`): a rename only, and the fingerprint stays `05ff01c2906bc8f0`, since the revision hashes the row's `epoch_reducer`, not the fold's name. Check 5's output above is as printed at the audit.

      None changes a dimension above: Cases, judge prompts, marks and the fold are as audited.
    - **Bytes on linux/amd64.** The bundle rebuilt from the pin with `python -m screamingface_engine.benchmarks.prepare --bundle gdp-pdf` in the linux/amd64 Engine image: `samples yielded 100 kept 100`, `case_digest 9389a7ca155c57dc…`, the sealed digest. The `pdf_shrink` records of its 8 Grading Material files are the D1 table.

## Recommended paid runs

1. **D4, the judge route.** Take one Candidate's recorded replies on all 100 Cases × 1 try. Grade them twice:
   - with Surge's harness, judge `google/gemini-3.5-flash` through Google's API (`inspect eval … -T judge_model=google/gemini-3.5-flash`, scoring only);
   - with ours, through the gateway.

   Compare the 1,275 per-criterion verdicts and the two `all_pass` means. That is 2 × 1,275 Flash calls plus re-asks.
2. **D8, the PDF path.** Run one Candidate reached through OpenRouter on the 92 unshrunk Cases, once through the gateway and once through its native API with Surge's harness (5 tries each). Or, more cheaply, read the gateway's outbound request for one Case to confirm what file handling OpenRouter applies.
3. **D1, the shrink.** On a Vertex-backed Gemini Candidate, which accepts the original 34 MB files (`fork:src/gdp_pdf/google_inline_pdf.py:20-23`), compare the 8 Cases with original and with shrunk PDFs, 5 tries each. This measures the effect; the bound stays 8/100 by rule.

## Upstream notes

- **The paper's denominators vs the harness's.** The paper defines both scores over all N = 100 items and all K_i criteria (`paper:camera_ready.tex:105-111`, `:123`). The harness drops a reply with any unscored criterion from `all_pass` and an unscored criterion from `mean_criteria`'s denominator (`fork:src/gdp_pdf/scorer.py:137-146`). inspect then leaves NaN samples out of the mean (`inspect_ai@0.3.244:_eval/task/results.py:502-516`). The harness wins. Bound `unknown`: the paper does not say how many replies were unscored.
- **The harness reads an unpinned, now-private dataset.** It calls `load_dataset("surgeai/GDP.pdf")` with no revision (`fork:src/gdp_pdf/dataset.py:98`). The public copies show the data changed in one cell between 2026-06-10 and 2026-09-08 (D2). A run's dataset revision is not recorded in the paper or on the board.
- **The largest PDFs and provider limits.** Surge inlines PDFs with no size cutoff and notes that the ~33 MB files exceed AI Studio's ~20 MB inline limit "but are accepted by Vertex-backed endpoints" (`fork:src/gdp_pdf/google_inline_pdf.py:20-23`). For a provider that refuses them, those 8 samples error in the harness. How the published pass rates counted them is not stated.
- **An earlier harness on the same repo.** The `inspect-ai` branch (`fork-jul:`, 2026-07-01) graded the whole rubric in one call with a Gemini 2.5 Flash default (Check 16). The paper's v3 text (2026-07-15) describes per-criterion grading with Gemini 3.5 Flash (`paper:camera_ready.tex:295`), which is the pinned `main` (2026-08-14). This record follows the declared `main`. Which code produced the July table is not stated.
- **The paper's versions.** v1 (`paper-v1:camera_ready.tex:302`) is a single-run pilot of 7 models with Wilson intervals. v3 (`paper:camera_ready.tex:302`, `:309`) is 17 models, mean pass@1 over five runs. The board says it is re-run as new models ship (`paper:camera_ready.tex:336`, the footnote after Table 1). The row's `paper_url` is unversioned (`apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py:8997`); this record pins v3.
