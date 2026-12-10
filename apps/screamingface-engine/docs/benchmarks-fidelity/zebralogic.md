---
benchmark: zebralogic
origin: screamingface
verdict: unverified
verdict_reason: "Every deterministic check matches the authors' harness (WildEval/ZeroEval at 8c1485ed). The user turn equals the authors' builder and the prompt they actually sent on 1,000/1,000 Cases. The reply cleaning, the JSON reader and the prompt template are the authors' code. Per-Case marks equal the authors' clean-then-mark pipeline on 44,000/44,000 answer sheets and on 4,000/4,000 recorded replies (four models). All seven summary columns equal the published rows for all four models, two of which are the paper's Table 1 (Llama-3.1-8B 12.8, Phi-3.5 6.4). The measured deviations are bounded at 0: D3 (replies the authors' code crashes on, including a reasoning that is not text; 0 of 2,569 answered recorded replies have one) and D6 (a bare abstain stays in the headline and no-answer rate but leaves cell accuracy and the bucket accuracies, as declared). Three declared, reply-dependent differences stay open, and only a run can size them: D1 the Candidate's own sampling, D2 no system message, D4 a failed call leaves the denominator. D4 is the one to watch: the authors' grok-3-mini-fast-beta-high run holds 9 empty replies. If the Engine files them as failed Cases, the headline moves from 0.9260 to 926/991 = 0.9344 (+0.0084 > 0.005)."
audited: 2026-12-08
audited_at: 0820867fe
fingerprint:
  benchmark: 7e3edc5ed31a9683
  harness_url: https://github.com/WildEval/ZeroEval/tree/8c1485edf12c6efb5f69135a562927c5ad484059
references:
  paper: https://arxiv.org/abs/2502.01100v2
  original_harness: https://github.com/WildEval/ZeroEval/tree/8c1485edf12c6efb5f69135a562927c5ad484059
  inspect_evals: https://github.com/UKGovernmentBEIS/inspect_evals/tree/v0.20.0
  inspect_ai: https://github.com/UKGovernmentBEIS/inspect_ai/tree/v0.3.263
parity_test: tests/unit/inspect/test_local_task_zebralogic.py
parity_test_reason: ""
---

# ZebraLogic (grid mode) — Fidelity Record

> Audited against branch `OME-2123-zebralogic-grid-local-task` at HEAD `0820867fe` plus the
> owner-review edits of PR #2289, uncommitted. This is the third pass: it re-checks the bare
> abstain and the non-text reasoning, and re-runs the vectors, crash shapes and recorded replies
> (everything, in fact). File sha256 prefixes, identical at the start (11:47) and end (11:50) of
> the run:
> - `zebralogic.py` `0219fc1ccc3afb7c`
> - `vendor/zeroeval.py` `23d3dcbae0cbe185` (unchanged since pass 2)
> - `README.md` `afcf279dbd8bb426`
> - `benchmarks.py` `274d9434b21ed491`
> - `prepare.py` `9a81ebc5a12b7c73`
> - `test_local_task_zebralogic.py` `8300334370af7778`

## Verdict

**`unverified`.** The comparison target is the authors' own summary rows. The paper's Table 1
([arXiv 2502.01100v2](https://arxiv.org/abs/2502.01100v2) §3) is a subset of
`fork:result_dirs/zebra-grid.summary.json` at the pin (o1-full 81.0, Llama-3.1-8B 12.8 and
Phi-3.5 6.4 appear there unchanged).

Every deterministic part of the exam is the authors':
- **Prompt:** the user turn is their prompt, byte for byte.
- **Cleaning and reader:** the reply is cleaned by their `clear_output` and read by their JSON reader.
- **Marking:** the restated cell marking gives their mark on every reply their code can mark.
- **Summary:** the summary row gives their numbers on every mark vector their code can summarise.

The verdict is not `comparable-to-paper` because three declared differences depend on what a real
Candidate replies, and no free check can size them: D1 sampling, D2 system message, and D4 failed
calls leave the denominator.

`measured bounds vs original harness = D3 0/1000 + D6 0/1000 = 0.0000 ≤ COMPARABLE_TOLERANCE (0.005); open: D1, D2, D4 (unknown) → unverified`

Not `not-comparable`: no measured bound exceeds tolerance, and the authors' number comes from the
same deterministic marking, with no vendor or judge.

**Headlines over the authors' recorded replies** (ours = this Task's scorer and whole-run metric;
theirs = their `clear_output` and unchanged `eval_model`, run here; published = `fork:result_dirs/zebra-grid.summary.json`):

| model (authors' run) | ours puzzle / cell / no answer (missing from cell acc.) | theirs (run here) | published | per-Case marks equal |
|---|---|---|---|---|
| grok-3-fast-beta | 0.5790 / 0.6773 / 0.0000 (0) | 57.90 / 67.73 / 0.00 | 57.90 / 67.73 / 0.00 (`fork:result_dirs/zebra-grid.summary.json:173`) | 1000/1000 |
| grok-3-mini-fast-beta-high | 0.9260 / 0.9463 / 0.0100 (0) | 92.60 / 94.63 / 1.00 | 92.60 / 94.63 / 1.00 (`:3`) | 1000/1000 |
| Phi-3.5-mini-instruct | 0.0640 / 0.0598 / 0.8060 (0) | 6.40 / 5.98 / 80.60 | 6.40 / 5.98 / 80.60 (`:1108`); paper Table 1 "Phi-3.5-4B 6.4 … 6.0" | 1000/1000 |
| Meta-Llama-3.1-8B-Instruct | 0.1280 / 0.1368 / 0.6150 (0) | 12.80 / 13.68 / 61.50 | 12.80 / 13.68 / 61.50 (`:887`); paper Table 1 "Llama-3.1-8B 12.8 … 13.7" | 1000/1000 |

The four size-bucket accuracies are equal to two decimals on all four rows (Checks run 9).

## Dimensions

| dimension | status | severity | bound | evidence |
|---|---|---|---|---|
| dataset | match | — | 0 | **Ours:** `allenai/ZebraLogicBench-private`, `grid_mode`, `test`, revision `9f39ef49…`, 1,000 rows, refusing any other count (`apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/zebralogic/zebralogic.py:59-67, 99`). **Read here:** 1,000 rows, 1,000 unique ids, 25 sizes × 40 (Checks run 4). **Seal:** Case Digest `bbd6df94…` and case-set digest `9043104e…`, recomputed through the real capture path (`apps/screamingface-engine/src/screamingface_engine_inspect/capture.py:274`); both equal the row (`apps/screamingface-engine/src/screamingface_engine_inspect/prepare.py:2449-2450`). **Theirs:** puzzles from the public `allenai/ZebraLogicBench` (`fork:src/task_configs.py:14`); grids by id from the private set (`fork:src/evaluation/zebra_grid_eval.py:16`), both unpinned. **Compared:** each recorded run's id order equals ours row for row. Each run's 1,000 marks reproduce with our pinned grids (Checks run 4, 9). Row on one side only: none. |
| prompt | deviation | possibly-score-changing | unknown (D2, declared) | **User turn, ours:** the copied `apply_lgp_grid_template` (`apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/zebralogic/vendor/zeroeval.py:98-109`) over `ZEBRA_GRID` (`:44-95`), called at `zebralogic.py:135`. **Theirs:** `fork:src/_TEMPLATES.py:32-43` over `fork:src/templates/ZEBRA_GRID.py:1-45`. **Compared:** the builder and `ZEBRA_GRID` are equal (sha256 `dd4b8c12…`; pass 2, vendor unchanged). Each captured Case input equals the authors' builder run from the pinned clone (1000/1000), and equals `chat_history[0]`, the prompt the authors sent, in each of the four recorded runs (4 × 1000/1000) (Checks run 4, 5). One-prompt capture shape: `capture.py:512`. **System message:** ours sends none. The authors' OpenAI-style engine adds "You are a helpful AI assistant." (`fork:src/unified_infer.py:287`) → D2. |
| answer extraction | match | — | 0 | **Cleaning:** ours runs the copied `clear_output` (`vendor/zeroeval.py:141-153`) first, at `zebralogic.py:245`. Theirs runs it on every reply as it is saved (`fork:src/unified_utils.py:110-122`, applied at `:134`). `diff` is empty, and the body's sha256 `fbb26521…` equals the pin at `tests/unit/inspect/test_local_task_zebralogic.py:68` (pass 2, vendor unchanged). **Reader:** `extract_last_complete_json` (`vendor/zeroeval.py:112-138`) equals `fork:src/evaluation/eval_utils.py:111-137` up to three whitespace-only lines (pass 2). It is called on the cleaned reply at `zebralogic.py:255`. **"Is an answer" rule:** ours `zebralogic.py:256`; theirs `fork:src/evaluation/zebra_grid_eval.py:69`. **Sheets:** 44 kinds × 1,000 Cases through their clean-then-mark pipeline, 0 marks differ, including 14 marker kinds (14,000 sheets). In the pass 2 control, 7,000 of those mark differently without the cleaning (Checks run 8). |
| metric | deviation | score-changing | 0/1000 (D3, declared) | **Ours:** key and total cells (`zebralogic.py:247-253`); `_cell_matches` (`:269-281`): null or empty skipped `:275`, a list read by its first item `:279`, lower + strip, exact `:281`; missing house or trait `_cell_value` (`:284`). **Theirs:** `fork:src/evaluation/zebra_grid_eval.py:63` (key), `:222-237` (cells), `:241` (solved). **Sheets:** 44,000, 0 marks differ, including `reasoning_list` and `reasoning_object` (2,000 sheets; their `len(reason)` works on both, and the right grid is solved on both sides). **Recorded replies:** 4,000/4,000 equal (Checks run 9). **Crash shapes:** 16 shapes × 20 Cases; theirs raises, ours marks as D3 describes. |
| roll-up | deviation | possibly-score-changing | unknown (D4, declared; 0 at full coverage) | **Ours:** `zebralogic_summary` (`zebralogic.py:295`; compute `:328`): puzzle `:354`, pooled cells `:355`, no answer `:356`, `puzzles_missing_from_cell_accuracy` `:357` (key at `:91`, always published), buckets `_bucket_accuracies` (`:359`, `:365`) from `SIZE_BUCKETS` `:75`. **Theirs:** `fork:src/evaluation/zebra_grid_eval.py:284-292`, denominator `len(data)` `:40`, buckets `:258-261`. **Vectors** (all 7 columns compared to 2 decimals): all solved, alternating, every 3rd no answer, and first 100 solved / rest a missing house are all equal, e.g. alternating `50.0000/96.8750/0.0000` = `50.00/96.88/0.00`. All no answer: ours `0/0/100`, theirs raises `ZeroDivisionError`. **Bare abstain** (D6, declared): headline and no-answer rate equal, cell and bucket accuracies differ as declared (Checks run 8). The four recorded runs: 7/7 columns equal the published rows, missing-from-cell-accuracy 0. **Failed Cases:** under `coverage_declare` a failed call leaves both fractions (`apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py:8988-8992`; `apps/screamingface-engine/src/screamingface_engine_inspect/single_shot.py:1729`). The authors keep it as a no-answer puzzle → D4. |
| judge | not applicable | — | — | `imported_benchmark("zebralogic").judge` → `None` (Checks run 3). The authors mark with plain Python (`fork:src/evaluation/zebra_grid_eval.py:25-298`). |
| sampling | deviation | possibly-score-changing | unknown (D1, declared) | **Ours:** one `generate()` (`zebralogic.py:421`); `BenchmarkDeclaration(failure_policy='coverage_declare', interaction='single_shot', difficulty='medium', attempts=1)`; no `params` on the row (Checks run 3). **Theirs:** the scripts set temperature 0, top_p 1.0, max_tokens 4096 (`fork:zero_eval_api.sh:16-20`, `fork:zero_eval_local.sh:12-20`), and all four recorded files carry those `configs`. The xAI branch sends `temperature=0.7` and no cap (`fork:src/unified_utils.py:422-439`, value at `:437`). o1/o3 send no temperature (`:462`, commented out). The paper says greedy, except o1 as the best of three runs (paper v2 §3). One output per Case on both sides (`fork:src/evaluation/zebra_grid_eval.py:93`, `:357`). |

## Deviations

### D1 — the Candidate runs at its own sampling settings (declared)

- **Declared.**
  - Row `benchmarks.py:8969-8972`;
  - README `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/zebralogic/README.md:58-61`;
  - module docstring `zebralogic.py:22`.
- **What differs.** The authors' scripts ask for temperature 0, top_p 1.0 and max_tokens 4096 (`fork:zero_eval_api.sh:16-20`). Their xAI runs, including the 0.926 frontier score (`benchmarks.py:9037`), were sent temperature 0.7 and no cap (`fork:src/unified_utils.py:437`). Here the Candidate's own settings stand. The declaration states both facts.
- **Severity and bound.** Possibly-score-changing, `unknown`. Recommended paid run 1.

### D2 — the authors' system message is not sent (declared)

- **Declared.** Row `benchmarks.py:8972-8974`; README `README.md:62-64`, which also says the authors' vLLM runs never got it.
- **What differs.** The OpenAI-style engine prepends "You are a helpful AI assistant." (`fork:src/unified_infer.py:287`; Mistral `:423`). Here no system message is sent; the user turn is the authors' bytes.
- **Severity and bound.** Possibly-score-changing, `unknown`. Recommended paid run 2.

### D3 — replies the authors' code crashes on (declared)

- **Declared.**
  - `zebralogic.py:234-241` (docstring) and `:280` (`# NAMED DEVIATION`);
  - row `benchmarks.py:8974-8977`;
  - README `README.md:65-69`;
  - pinned by `test_a_reasoning_that_is_not_text_is_ignored_and_the_grid_is_marked` (`tests/unit/inspect/test_local_task_zebralogic.py:396`).
- **What differs.** Where the authors' loop crashes on a cell, grid or house shape, those cells count wrong. A reasoning that is not text also crashes the authors' code; here it is ignored and the grid is marked as usual.
- **Where.** Ours: `zebralogic.py:269-286`, with the reasoning never read. Theirs: the cell loop at `fork:src/evaluation/zebra_grid_eval.py:226-235` (`raise ValueError` at `:235`), and `reason = predictions[0].get("reasoning", "")` (`:97`) then `reason_lens.append(len(reason))` (`:220`), before any cell is marked.
- **Measured.** 16 shapes × 20 Cases (every 50th), one Case per call:

  | shape | theirs | ours |
  |---|---|---|
  | cell a number, `true` | `TypeError` | that cell wrong (e.g. 14/15) |
  | cell an object | `ValueError` | that cell wrong |
  | cell list with a number or `null` first | `AttributeError` | that cell wrong |
  | `solution` a number, `false`, text containing `House 1`, a list containing `"House 1"` | `TypeError` | all cells wrong (e.g. 0/15) |
  | house `null`, a number, text containing the column | `TypeError` | that house wrong (e.g. 12/15) |
  | `reasoning` `null`, a number, `true`, with the right grid | `TypeError` | the grid marked as usual: solved, 20/20 |
  | `reasoning` `null` with one cell wrong | `TypeError` | the grid marked as usual: unsolved, 0/20 |

  A `reasoning` that is a list or an object does not crash their code (`len` works), and marks are equal on both sides (2,000 sheets). The same text shapes without their trigger are marked, not crashed, with equal marks (Checks run 8).
- **In the recorded replies.** All 2,569 answered replies have text reasoning: grok-3-fast-beta 1,000, grok-3-mini-fast-beta-high 990, Phi-3.5 194, Llama-3.1-8B 385. Both our reader and theirs give the same counts. The 1,431 unanswered replies never reach `:220`. 0 crash shapes in 4,000.
- **Severity and bound.** Score-changing, `0/1000` against every number the authors' harness can produce: a crash stops `eval_model` before any summary row is written.

### D4 — a failed call leaves the score (declared)

- **Declared.**
  - `failure_policy="coverage_declare"` and its reason (`benchmarks.py:8988-8992`);
  - the row description (`:8977-8978`);
  - README `README.md:70-72`.
- **What differs.** Here a failed Case leaves both fractions (`single_shot.py:1729`). The authors keep it in `len(data)` as no answer (`fork:src/evaluation/zebra_grid_eval.py:40, 72-82`). Three shapes the authors mark as no-answer puzzles are failed calls in the Engine:
  - `finish_reason == "length"` with no text → `model_token_cap` (`apps/screamingface-engine/src/screamingface_engine/world/model_response.py:68-77`);
  - content `None` with reasoning → `model_empty_content` (`:86-91`);
  - a content filter → `provider_refusal` (`:56-59`). The authors store "Error: content filtered…" for it, a no-answer (`fork:src/unified_utils.py:488-490`).
- **Size, from the authors' own run.** grok-3-mini-fast-beta-high holds 9 empty replies, all XL grids: `lgp-test-6x6-33`, `-6x6-7`, `-6x6-39`, `-6x5-5`, `-5x6-2`, `-6x6-32`, `-5x6-34`, `-6x6-18`, `-6x4-2`.
  - If the Engine files them as failed, the headline is 926/991 = **0.9344** against 0.9260 (+0.0084 > 0.005).
  - If the provider returned `""` with `stop`, they are graded as no answer, and the headline is equal.
  - The recorded file keeps only the text, so which case applies is `unknown`.
- **Severity and bound.** Possibly-score-changing, `unknown` (0 on a run whose Report shows no failed Case). The Report settles it: `solved/1000`, with failed Cases counted unsolved, is the authors' number.

### D5 — reply cleaning (closed since pass 2)

The authors' `clear_output` (`fork:src/unified_utils.py:110-122`) is copied (`vendor/zeroeval.py:141-153`) and applied first in `mark_reply` (`zebralogic.py:245`). It is described in the row (`benchmarks.py:8958-8959`) and README (`README.md:37-38`). The evidence is in the answer extraction row. It is not a deviation.

### D6 — a bare abstain leaves cell accuracy and the size buckets (declared)

- **Declared.**
  - Row `benchmarks.py:8965-8966` ("plus the count of puzzles missing from cell accuracy");
  - README `README.md:49-51`;
  - docstring `zebralogic.py:315-326`;
  - pinned by `test_a_bare_abstained_case_is_an_unsolved_puzzle_missing_from_cell_accuracy` (`tests/unit/inspect/test_local_task_zebralogic.py:566`).
- **When.** A Case the Candidate abstained on and whose Score was never filed reaches the metric as `zero_sample_score(None, n)` (`single_shot.py:1726-1727`), a Score carrying only `{candidate_abstained: True}` (`apps/screamingface-engine/src/screamingface_engine_inspect/scorer_metrics.py:196, 219`). Ours (`zebralogic.py:340-344`): one unsolved, no-answer puzzle, no cells, no bucket, counted in `puzzles_missing_from_cell_accuracy` (`:357`). The authors' nearest shape, an empty reply, keeps the puzzle's cells in the cell denominator and the puzzle in its bucket (`fork:src/evaluation/zebra_grid_eval.py:72-82`, `:53`).
- **Measured** (ours, bare abstains vs theirs, empty replies at the same positions):

  | vector | puzzle | no answer | cell | small / medium / large / xl | missing |
  |---|---|---|---|---|---|
  | every 3rd bare abstain, rest solved | 66.60 = 66.60 | 33.40 = 33.40 | 100.00 vs 66.05 | 100/100/100/100 vs 67.19/67.86/66.50/64.00 | 334 |
  | 9 bare abstains, rest alternating | 49.60 = 49.60 | 0.90 = 0.90 | 96.88 vs 96.18 | 47.63/48.20/53.30/53.27 vs 47.19/47.86/52.50/53.00 | 9 |

- **Severity and bound.** Cosmetic, `0`: no Case's mark changes, and the headline (puzzle accuracy) and the no-answer rate equal the authors'. Cell accuracy and the bucket accuracies are run metrics, not the headline. They differ only on a run whose `puzzles_missing_from_cell_accuracy` is above 0, which the Report shows. It is 0 on all four recorded runs.

## Checks run

- [x] **Read-only on the checkout.** `git status --porcelain` showed the same 11 paths at 11:47 and 11:50. All six audited files kept the sha256 prefixes in the banner. Every Python run set `PYTHONDONTWRITEBYTECODE=1`, and pytest ran with `-p no:cacheprovider`. Everything I wrote lived in one `mktemp -d` folder under the session scratchpad, removed at the end.
- [x] **No keys, no model.** `env -i PATH="$PATH" HOME="$SCRATCH" UV_CACHE_DIR="$SCRATCH/uv-cache" env | grep -iE 'key|token|secret'` printed nothing (exit 1). The authors' code ran only under that `env -i` prefix with `HF_HUB_OFFLINE=1` and `python3 -I`, reading local JSON. No model, gateway or provider was called.
- [x] **Harness over paper.** Where they differ, it goes to Upstream notes.
- [x] **Declared is not a finding.** D1-D4 and D6 are declared (row text, `# NAMED DEVIATION`, docstrings, README, `failure_policy`). There are no undeclared deviations on this tree.
- [x] **Every cell has evidence.** Each match names the compared locations and the check below.
- [x] **Every `file:line` copied from command output.** Re-taken this pass with:
  - `grep -n` on our `zebralogic.py`, `README.md`, `prepare.py`, `single_shot.py`, `scorer_metrics.py`, `model_response.py`, `scorer_adapter.py`, `capture.py`, `test_local_task_zebralogic.py`;
  - `sed -n` on `benchmarks.py` from `key="zebralogic"` (line 8947) and on `README.md:45-75`;
  - `grep -n` and `sed -n '215,221p'` on the clone's `src/evaluation/zebra_grid_eval.py` (lines 97, 155, 220).
  - The authors' other lines and `vendor/zeroeval.py`'s come from pass 2's `grep -n` on the same pin and on an unchanged vendor file (sha256 `23d3dcba…`).
- [x] **Every citation names its tree.**
  - `fork:` = [WildEval/ZeroEval at `8c1485ed`](https://github.com/WildEval/ZeroEval/tree/8c1485edf12c6efb5f69135a562927c5ad484059) (the authors' harness, which also holds their recorded replies under `result_dirs/zebra-grid/`);
  - `paper v2 §n` = [arXiv 2502.01100v2](https://arxiv.org/abs/2502.01100v2);
  - our files use repo-relative paths. Short `zebralogic.py:`, `vendor/zeroeval.py:`, `README.md:`, `benchmarks.py:`, `single_shot.py:`, `capture.py:` and `prepare.py:` mean the paths given in full at their first citation.
- [x] **The verdict claims no more than its evidence.** No marking dimension is `unchecked`; the open items are reply-dependent.

**Gated dataset:** option 2, the cached Hub login in the calling session's environment. Only our Engine env used it, through `load_rows()` at revision `9f39ef49…`. The pin is proved by the Case Digest recomputing equal. The grids went to a scratch `cases.json`, which the authors' code read offline.

1. **Clone.** `git clone --filter=blob:none --no-checkout https://github.com/WildEval/ZeroEval.git`, sparse (`src/*`, `zero_eval_*`, `result_dirs/zebra-grid.summary.json`), checkout `8c1485edf12c6efb5f69135a562927c5ad484059` → `rev-parse HEAD` = the pin.
2. **Reply files.** The four reply files are the session's downloads (`result_dirs/zebra-grid/<model>.json`). Their byte equality with the pin was not checked. Their replay reproduces the pinned summary rows on all 7 columns. The recorded `configs` say temperature 0.0, top_p 1.0, max_tokens 4096.
3. **Identity.** From `apps/screamingface-engine`: `PYTHONDONTWRITEBYTECODE=1 HF_HUB_DISABLE_XET=1 uv run --isolated --extra inspect python ours_side.py` →
   - `fingerprint 7e3edc5ed31a9683` (= `published_revision`, `benchmarks.py:8949`);
   - `judge None`;
   - `declaration BenchmarkDeclaration(failure_policy='coverage_declare', interaction='single_shot', difficulty='medium', attempts=1)`;
   - `params <absent>`;
   - `origin screamingface`;
   - `harness_url https://github.com/WildEval/ZeroEval/tree/8c1485edf12c6efb5f69135a562927c5ad484059`;
   - `paper_url https://arxiv.org/abs/2502.01100`.
   - Versions (pass 1, same lock): `inspect_ai 0.3.263`, `inspect_evals 0.20.0`.
4. **Dataset and Cases (same run).**
   - `rows 1000 unique ids 1000 sizes 25x40 True`; `cases 1000 case_digest equal True case_set_digest equal True`.
   - Per recorded run: `order equal True prompt == chat_history[0] 1000`, and answered replies by reasoning type `{'str': 1000}`, `{'str': 990}`, `{'str': 194}`, `{'str': 385}`.
5. **Authors' builder.** `env -i … python3 -I theirs_side.py` → `authors' builder == our Case input: 1000`. The same reasoning-type counts come from their own reader after their `clear_output`.
6. **Test file.** `PYTHONDONTWRITEBYTECODE=1 uv run --isolated --extra inspect pytest -p no:cacheprovider tests/unit/inspect/test_local_task_zebralogic.py -q` → `50 passed, 1 warning`.
7. **Vendored code** (pass 2, `vendor/zeroeval.py` unchanged): three functions, each equal to the pinned function after per-line rstrip; `clear_output` sha256 `fbb26521…`; `ZEBRA_GRID` sha256 `dd4b8c12…`.
8. **Answer sheets and vectors.** Ours: the scorer builds the TaskState as the Engine's adapter does (completion via `ModelOutput.from_content`, Case metadata; `apps/screamingface-engine/src/screamingface_engine_inspect/scorer_adapter.py:633-672`). Theirs: their `clear_output` on each reply, then their `eval_model(…, mode="single")`.
   - `SHEETS 44 kinds; TOTAL 44000 differ 0`. The all-no-answer kinds crash their summary (`ZeroDivisionError`) and were read with one parsed filler per bucket.
   - Crash shapes: 16 × 20, theirs `TypeError` / `ValueError` / `AttributeError` as tabled in D3; ours solved 20/20 on the three right-grid reasoning shapes, 0/20 elsewhere.
   - Vectors: 4 equal on all 7 columns; all-no-answer theirs `ZeroDivisionError`. Two bare-abstain vectors are built from `zero_sample_score(None, n)` on our side and from empty replies on theirs: the puzzle and no-answer columns are equal, and the cell and bucket columns differ (D6).
   - The first comparison script compared values against column names. It was fixed (`def eq` reads the authors' value), and only the comparison was re-run over the saved outputs. The figures above are from the fixed run.
9. **Recorded replies.** Each of the four models: `marks differ 0/1000`, `7/7 equal published True`, `miss 0.0`.
10. **Paper (pass 1).** "last revised 15 Jul 2025 (this version, v2)". §3: "same greedy decoding … except for O1 … we run it three times and take the best result". Table 1 equals summary rows at the pin; §2.3 buckets equal `fork:src/evaluation/zebra_grid_eval.py:258-261` and `zebralogic.py:75`.

## Recommended paid runs

All grading is code; no judge. Each run is one Candidate over all 1,000 Cases.

1. **D1 + D4:** Meta-Llama-3.1-8B-Instruct at temperature 0, `max_tokens` 4096, on a host serving those weights.
   - Compare per-Case marks with `fork:result_dirs/zebra-grid/Meta-Llama-3.1-8B-Instruct.json` and the headline with 0.1280 (paper Table 1: 12.8).
   - The authors' vLLM run sent no system message, so D2 is not in play.
   - Count the Report's failed Cases by code, and read `puzzles_missing_from_cell_accuracy`.
2. **D2:** gpt-4o-mini-2024-07-18 at temperature 0, `max_tokens` 4096, against the authors' row (paper Table 1: GPT-4o-mini 20.1), once as served and once with the authors' system text set on the Candidate.

## Upstream notes

- **The authors' system message is not uniform.**
  - OpenAI-style and Mistral engines send it (`fork:src/unified_infer.py:287`, `:423`).
  - The NVIDIA and o1/o3 paths drop it (`fork:src/unified_utils.py:410`, `:444`).
  - vLLM runs use the model's chat template. The recorded `model_input` shows Llama-3.1's default "Cutting Knowledge Date" header, and no system turn for Phi-3.5.
  - The README now says so (`README.md:62-63`).
- **The xAI and o1/o3 runs ignore the recorded sampling.** The xAI branch: temperature 0.7, no cap (`fork:src/unified_utils.py:437`); o1/o3: no temperature (`:462`). The recorded `configs` say 0 and 4096. The paper's o1 figures are the best of three runs (o1-mini 59.7 is the `-v3` row; `-v1` 52.6, `-v2` 56.8).
- **Token cap default.** `fork:src/unified_infer.py:35` defaults to 7,500. The scripts pass 4,096 (`fork:zero_eval_api.sh:20`, `fork:zero_eval_local.sh:20`).
- **Unpinned data.** The harness reads both datasets at HEAD (`fork:src/task_configs.py:14`, `fork:src/evaluation/zebra_grid_eval.py:16`). At our pin, all four recorded runs reproduce exactly.
- **The authors' summary cannot report some runs.**
  - Nothing parsed: `ZeroDivisionError` at `fork:src/evaluation/zebra_grid_eval.py:294`; `n_size` unbound at `:296`.
  - An empty bucket: division by zero at `:287-292`.
  - Ours reports both. No reference number exists for such runs, so this is not counted.
- **Columns not published here.** `summary.json` also carries Easy / Hard and Reason Lens. The leaderboard table (`fork:src/evaluation/zebra_grid_eval.py:323`) and the paper's Table 1 omit them. Not counted.
- **Paper-internal inconsistency.** §2.3 bounds Large at |S| < 10^10, while the Table 1 header says 10^6∼10^9. The sizes listed are the harness's either way.
- **inspect_evals** 0.20.0 has no ZebraLogic (README `:8`), so `comparable-to-inspect` does not apply.
