---
benchmark: zebralogic
origin: screamingface
verdict: unverified
verdict_reason: "Every deterministic check matches the authors' harness (WildEval/ZeroEval at 8c1485ed). The user turn equals the authors' builder and the prompt they actually sent on 1,000/1,000 Cases. The reply cleaning, the JSON reader and the prompt template are the authors' code. Per-Case marks equal the authors' clean-then-mark pipeline on 42,000/42,000 answer sheets (14,000 of them carrying the three special-token strings the authors clean) and on 4,000/4,000 recorded replies (four models). All seven summary columns equal the published rows for all four models, two of which are the paper's Table 1 (Llama-3.1-8B 12.8, Phi-3.5 6.4). The one measured deviation (D3, replies the authors' code crashes on) is bounded at 0/1000. Three declared, reply-dependent differences stay open, and only a run can size them: D1 the Candidate's own sampling, D2 no system message, D4 a failed call leaves the denominator. D4 is the one to watch: the authors' grok-3-mini-fast-beta-high run holds 9 empty replies. If the Engine files them as failed Cases, the headline moves from 0.9260 to 926/991 = 0.9344 (+0.0084 > 0.005)."
audited: 2026-12-07
audited_at: 0571d967d
fingerprint:
  benchmark: 8cc99e8c65cf0b35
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

> Audited against the **uncommitted (staged) working tree** of branch
> `OME-2123-zebralogic-grid-local-task` at HEAD `0571d967d` (OME-2123, not yet merged). This is
> the second pass, on the final tree. The first pass found the reply cleaning missing (then D5,
> undeclared). The Task now applies it, so D5 is closed below. File sha256 prefixes, identical at
> the start (16:43) and end (16:46) of the run:
> - `zebralogic.py` `9f71d46cf2859e72`
> - `vendor/zeroeval.py` `23d3dcbae0cbe185`
> - `README.md` `b7c8a62a0feb7190` at audit; `b05c1eb545c06a0f` after the one post-audit edit, which
>   adds the vLLM sentence to the system-message bullet (README `:59-61`, line count unchanged)
> - `benchmarks.py` `b1814816bf770692`
> - `prepare.py` `9a81ebc5a12b7c73`
> - `test_local_task_zebralogic.py` `1c4e6f7a8828b338`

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

`measured bounds vs original harness = D3 0/1000 = 0.0000 ≤ COMPARABLE_TOLERANCE (0.005); open: D1, D2, D4 (unknown) → unverified`

Not `not-comparable`: no measured bound exceeds tolerance, and the authors' number comes from the
same deterministic marking, with no vendor or judge.

**Headlines over the authors' recorded replies** (ours = this Task's scorer and whole-run metric;
theirs = their `clear_output` and unchanged `eval_model`, run here; published = `fork:result_dirs/zebra-grid.summary.json`):

| model (authors' run) | ours puzzle / cell / no answer | theirs (run here) | published | per-Case marks equal |
|---|---|---|---|---|
| grok-3-fast-beta | 0.5790 / 0.6773 / 0.0000 | 57.90 / 67.73 / 0.00 | 57.90 / 67.73 / 0.00 (`fork:result_dirs/zebra-grid.summary.json:173`) | 1000/1000 |
| grok-3-mini-fast-beta-high | 0.9260 / 0.9463 / 0.0100 | 92.60 / 94.63 / 1.00 | 92.60 / 94.63 / 1.00 (`:3`) | 1000/1000 |
| Phi-3.5-mini-instruct | 0.0640 / 0.0598 / 0.8060 | 6.40 / 5.98 / 80.60 | 6.40 / 5.98 / 80.60 (`:1108`); paper Table 1 "Phi-3.5-4B 6.4 … 6.0" | 1000/1000 |
| Meta-Llama-3.1-8B-Instruct | 0.1280 / 0.1368 / 0.6150 | 12.80 / 13.68 / 61.50 | 12.80 / 13.68 / 61.50 (`:887`); paper Table 1 "Llama-3.1-8B 12.8 … 13.7" | 1000/1000 |

The four size-bucket accuracies are equal to two decimals on all four rows (Checks run 9).

## Dimensions

| dimension | status | severity | bound | evidence |
|---|---|---|---|---|
| dataset | match | — | 0 | **Ours:** `allenai/ZebraLogicBench-private`, `grid_mode`, `test`, revision `9f39ef49…`, 1,000 rows, refusing any other count (`apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/zebralogic/zebralogic.py:59-67, 97-111`). **Read here:** 1,000 rows, 1,000 unique ids, 25 sizes × 40, buckets small 320 / medium 280 / large 200 / xl 200 (Checks run 4). **Seal:** Case Digest `bbd6df94…` and case-set digest `9043104e…`, recomputed through the real capture path (`apps/screamingface-engine/src/screamingface_engine_inspect/capture.py:274`); both equal the row (`apps/screamingface-engine/src/screamingface_engine_inspect/prepare.py:2449-2450`). **Theirs:** puzzles from the public `allenai/ZebraLogicBench` (`fork:src/task_configs.py:14`); grids by id from the private set (`fork:src/evaluation/zebra_grid_eval.py:16`), both unpinned. **Compared:** each recorded run's id order equals ours row for row, and every `size` is equal. Each run's 1,000 marks reproduce with our pinned grids (Checks run 4, 9). Row on one side only: none. |
| prompt | deviation | possibly-score-changing | unknown (D2, declared) | **User turn, ours:** the copied `apply_lgp_grid_template` (`apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/zebralogic/vendor/zeroeval.py:98-109`) over `ZEBRA_GRID` (`:44-95`), called at `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/zebralogic/zebralogic.py:133`. **Theirs:** `fork:src/_TEMPLATES.py:32-43` over `fork:src/templates/ZEBRA_GRID.py:1-45`. **Compared:** `diff` of the two builder functions is empty. `ZEBRA_GRID` is equal, sha256 `dd4b8c12…` (Checks run 7). Each captured Case input equals the authors' builder run from the pinned clone (1000/1000), and equals `chat_history[0]`, the prompt the authors actually sent, in each of the four recorded runs (4 × 1000/1000) (Checks run 4, 5). One-prompt capture shape: `capture.py:512`. **System message:** ours sends none. The authors' OpenAI-style engine adds "You are a helpful AI assistant." (`fork:src/unified_infer.py:287`) → D2. |
| answer extraction | match | — | 0 | **Cleaning (closed D5):** ours runs the copied `clear_output` (`apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/zebralogic/vendor/zeroeval.py:141-153`) first, at `zebralogic.py:241`. Theirs runs it on every reply as it is saved (`fork:src/unified_utils.py:110-122`, applied at `:134`), before marking. `diff` of the two functions is empty. The sha256 of the right-stripped body is `fbb26521…`, equal to the value pinned at `tests/unit/inspect/test_local_task_zebralogic.py:66` (Checks run 7). **Reader:** `extract_last_complete_json` (`vendor/zeroeval.py:112-138`) equals `fork:src/evaluation/eval_utils.py:111-137` after per-line rstrip (sha256 `63145f97…`). `diff` shows only the three whitespace-only lines. It is called on the cleaned reply at `zebralogic.py:251`. **"Is an answer" rule:** ours `zebralogic.py:252`; theirs `fork:src/evaluation/zebra_grid_eval.py:69`. **Sheets:** 42 kinds × 1,000 Cases through their clean-then-mark pipeline, 0 marks differ. That includes 14 marker kinds (14,000 sheets): each of the three markers at a cell's end, between JSON tokens, inside a word, and around the reply; all three in every cell; and a marker that breaks the last object. **Control:** without their cleaning, 7,000 of those 14,000 sheets mark differently from ours (Checks run 8). |
| metric | deviation | score-changing | 0/1000 (D3, declared) | **Ours:** key and total cells (`zebralogic.py:242-249`); cell compare `_cell_matches` (`:265-277`): null or empty skipped `:271`, a list read by its first item `:275`, lower + strip, exact `:277`; missing house or trait `_cell_value` (`:280-286`). **Theirs:** `fork:src/evaluation/zebra_grid_eval.py:63` (key), `:222-237` (cell loop), `:241` (solved). **Answer sheets:** 42,000, 0 marks differ (gold as written, upper-case and padded, list cells, fenced after prose with stray braces, gold-then-wrong and wrong-then-gold, a newline in a cell, a missing house, null, empty, `[]` and whitespace cells, an extra house or column, lower-case house keys, non-crashing non-object `solution` and house shapes, the no-answer kinds, the marker kinds) (Checks run 8). **Recorded replies:** 4,000/4,000 equal (Checks run 9). **Crash shapes:** 12 shapes × 20 Cases; theirs raises, ours counts those cells wrong → D3. |
| roll-up | deviation | possibly-score-changing | unknown (D4, declared; 0 at full coverage) | **Ours:** `zebralogic_summary` (`zebralogic.py:291-348`; compute `:317-346`): puzzle `:337`, pooled cells `:338`, no answer `:339`, buckets `:341-345` from `SIZE_BUCKETS` `:75`. **Theirs:** `fork:src/evaluation/zebra_grid_eval.py:284-292`, denominator `len(data)` `:40`, buckets `:258-261`. **Vectors** (ours vs theirs, puzzle / cell / no answer): all solved `100/100/0` = `100.00/100.00/0.00`; alternating `50.0000/96.8750/0` = `50.00/96.88/0.00`; every 3rd no answer `66.6000/66.0500/33.4000` = `66.60/66.05/33.40`; first 100 solved, rest a missing house `10.0000/77.5438/0` = `10.00/77.54/0.00`. All no answer: ours `0/0/100`, theirs raises `ZeroDivisionError` (Upstream notes). The four recorded runs: 7/7 columns equal the published rows. **Failed Cases:** a failed call leaves both fractions under `coverage_declare` (`apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py:8977-8981`; `apps/screamingface-engine/src/screamingface_engine_inspect/single_shot.py:1706-1709`). The authors keep it as a no-answer puzzle → D4. An abstained Case counts as no answer with 0 cells (`zebralogic.py:327`, `:331-332`), as the authors count an empty reply (`fork:src/evaluation/zebra_grid_eval.py:72-82`). |
| judge | not applicable | — | — | `imported_benchmark("zebralogic").judge` → `None` (Checks run 3). The authors mark with plain Python (`fork:src/evaluation/zebra_grid_eval.py:25-298`). |
| sampling | deviation | possibly-score-changing | unknown (D1, declared) | **Ours:** one `generate()` (`zebralogic.py:396`); `BenchmarkDeclaration(failure_policy='coverage_declare', interaction='single_shot', difficulty='medium', attempts=1)`; no `params` on the row (Checks run 3). **Theirs:** the scripts set temperature 0, top_p 1.0, max_tokens 4096 (`fork:zero_eval_api.sh:16-20`, `fork:zero_eval_local.sh:12-20`), and all four recorded files carry those `configs`. The xAI branch sends `temperature=0.7` and no cap (`fork:src/unified_utils.py:422-439`, the value at `:437`). o1/o3 send no temperature (`:462`, commented out). The paper says greedy, except o1 as the best of three runs (paper v2 §3). One output per Case on both sides (`fork:src/evaluation/zebra_grid_eval.py:93`, `:357`). |

## Deviations

### D1 — the Candidate runs at its own sampling settings (declared)

- **Declared.**
  - Row description `apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py:8959-8963`;
  - README `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/zebralogic/README.md:55-58`;
  - module docstring `zebralogic.py:22`.
- **What differs.** The authors' scripts ask for temperature 0, top_p 1.0 and max_tokens 4096 (`fork:zero_eval_api.sh:16-20`). Their xAI runs, including the 0.926 frontier score (`benchmarks.py:9026`), were sent temperature 0.7 and no cap (`fork:src/unified_utils.py:437`). Here the Candidate's own settings stand.
- **Wording.** The row and README now state the xAI exception, which matches the code above.
- **Severity and bound.** Possibly-score-changing, `unknown`. Recommended paid run 1.

### D2 — the authors' system message is not sent (declared)

- **Declared.** Row `benchmarks.py:8963-8965`; README `README.md:59-61`.
- **What differs.** The OpenAI-style engine prepends "You are a helpful AI assistant." (`fork:src/unified_infer.py:287`; Mistral `:423`). Here no system message is sent; the user turn is the authors' bytes.
- **Severity and bound.** Possibly-score-changing, `unknown`. The reference itself varies (Upstream notes). Recommended paid run 2.

### D3 — replies the authors' code crashes on count those cells wrong (declared)

- **Declared.**
  - `zebralogic.py:232-237` (docstring) and `:276` (`# NAMED DEVIATION`);
  - row `benchmarks.py:8965-8966` ("a number in a cell, a grid or a house that is not an object");
  - README `README.md:62-64`.
- **Where.** Ours: `zebralogic.py:269-286`. Theirs: `fork:src/evaluation/zebra_grid_eval.py:226-235` (`raise ValueError` at `:235`).
- **Measured.** 12 shapes × 20 Cases (every 50th), one Case per call:

  | shape | theirs | ours |
  |---|---|---|
  | cell a number, `true` | `TypeError` | that cell wrong (29/30 on a 5×6) |
  | cell an object | `ValueError` | that cell wrong |
  | cell list with a number or `null` first | `AttributeError` | that cell wrong |
  | `solution` a number, `false`, text containing `House 1`, a list containing `"House 1"` | `TypeError` | all cells wrong (0/30) |
  | house `null`, a number, text containing the column | `TypeError` | that house wrong (24/30) |

  The same shapes without their trigger are marked, not crashed, with equal marks on both sides (Checks run 8).
- **Severity and bound.** Score-changing, `0/1000` against every number the authors' harness can produce. A crash stops `eval_model` before any summary row is written. Measured: 0 crashes on 4,000/4,000 recorded replies.

### D4 — a failed call leaves the score (declared)

- **Declared.**
  - `failure_policy="coverage_declare"` and its reason (`benchmarks.py:8977-8981`);
  - the row description (`:8966-8967`, "A failed call leaves the score, where the authors count it as no answer");
  - README `README.md:65-67`.
- **What differs.** Here a failed Case leaves both fractions (`single_shot.py:1706-1709`). The authors keep it in `len(data)` as no answer (`fork:src/evaluation/zebra_grid_eval.py:40, 72-82`). Three shapes the authors mark as no-answer puzzles are failed calls in the Engine:
  - `finish_reason == "length"` with no text → `model_token_cap` (`apps/screamingface-engine/src/screamingface_engine/world/model_response.py:68-77`);
  - content `None` with reasoning → `model_empty_content` (`:86-91`);
  - a content filter → `provider_refusal` (`:56`). The authors store "Error: content filtered…" for it, a no-answer (`fork:src/unified_utils.py:488-490`).
- **Size, from the authors' own run.** grok-3-mini-fast-beta-high holds 9 empty replies, all XL grids: `lgp-test-6x6-33`, `-6x6-7`, `-6x6-39`, `-6x5-5`, `-5x6-2`, `-6x6-32`, `-5x6-34`, `-6x6-18`, `-6x4-2`.
  - If the Engine files them as failed, the headline is 926/991 = **0.9344** against 0.9260 (+0.0084 > 0.005).
  - If the provider returned `""` with `stop`, they are graded as no answer, and the headline is equal.
  - The recorded file keeps only the text, so which case applies is `unknown`.
- **Severity and bound.** Possibly-score-changing, `unknown` (0 on a run whose Report shows no failed Case). The Report settles it: `solved/1000`, with failed Cases counted unsolved, is the authors' number.

### D5 — reply cleaning (closed on this tree)

The first pass found the authors' `clear_output` (`fork:src/unified_utils.py:110-122`) undeclared and not applied. It is now copied (`vendor/zeroeval.py:141-153`, blob link at `:12`) and applied first in `mark_reply` (`zebralogic.py:241`). The row (`benchmarks.py:8951-8952`) and README (`README.md:37-38`) describe it. The match evidence is in the answer extraction row. It is no longer a deviation.

## Checks run

- [x] **Read-only on the checkout.** `git status --porcelain` showed the same 22 staged or modified paths at 16:43 and 16:46. All six audited files kept identical sha256 prefixes across the run. Every Python run here set `PYTHONDONTWRITEBYTECODE=1`, and pytest ran with `-p no:cacheprovider`. Everything I wrote lived in one `mktemp -d` folder under the session scratchpad, removed at the end.
- [x] **No keys, no model.** `env -i PATH="$PATH" HOME="$SCRATCH" UV_CACHE_DIR="$SCRATCH/uv-cache" env | grep -iE 'key|token|secret'` printed nothing (exit 1). The authors' code ran only under that `env -i` prefix with `HF_HUB_OFFLINE=1` and `python3 -I`, reading local JSON. No model, gateway or provider was called.
- [x] **Harness over paper.** Where they differ, it goes to Upstream notes.
- [x] **Declared is not a finding.** D1-D4 are declared (row text, `# NAMED DEVIATION`, README, `failure_policy`). There are no undeclared deviations on this tree.
- [x] **Every cell has evidence.** Each match names the compared locations and the check below.
- [x] **Every `file:line` copied from command output.** Re-taken on this tree with:
  - `grep -n` on the clone's `src/evaluation/zebra_grid_eval.py`, `src/task_configs.py`, `src/unified_utils.py`, `src/unified_infer.py`, `zero_eval_api.sh`, `zero_eval_local.sh`, `result_dirs/zebra-grid.summary.json`;
  - `grep -n` on our `zebralogic.py`, `vendor/zeroeval.py`, `README.md`, `benchmarks.py`, `prepare.py`, `single_shot.py`, `model_response.py`, `scorer_adapter.py`, `capture.py`, `test_local_task_zebralogic.py`;
  - `sed -n` for the row (`benchmarks.py` from `key="zebralogic"` at 8940) and for the `diff`s in Checks run 7.
- [x] **Every citation names its tree.**
  - `fork:` = [WildEval/ZeroEval at `8c1485ed`](https://github.com/WildEval/ZeroEval/tree/8c1485edf12c6efb5f69135a562927c5ad484059) (the authors' harness, which also holds their recorded replies under `result_dirs/zebra-grid/`);
  - `paper v2 §n` = [arXiv 2502.01100v2](https://arxiv.org/abs/2502.01100v2);
  - our files use repo-relative paths. Short `zebralogic.py:`, `vendor/zeroeval.py:`, `README.md:` and `benchmarks.py:` mean the paths given in full in the first row that cites each.
- [x] **The verdict claims no more than its evidence.** No marking dimension is `unchecked`; the open items are reply-dependent.

**Gated dataset:** option 2, the cached Hub login in the calling session's environment. Only our Engine env used it, through `load_rows()` at revision `9f39ef49…`. The pin is proved by the Case Digest recomputing equal. The grids went to a scratch `cases.json`, which the authors' code read offline.

1. **Clone.** `git clone --filter=blob:none --no-checkout https://github.com/WildEval/ZeroEval.git`, sparse (`src/*`, `zero_eval_*`, `README.md`, `LICENSE`, `result_dirs/zebra-grid.summary.json`), checkout `8c1485edf12c6efb5f69135a562927c5ad484059` → `rev-parse HEAD` = the pin.
2. **Reply files.** The four reply files are the session's downloads (`result_dirs/zebra-grid/<model>.json`). Their byte equality with the pin was not checked here. Their replay reproduces the pinned summary rows on all 7 columns. Each holds 1,000 items with one output, and the recorded `configs` say temperature 0.0, top_p 1.0, max_tokens 4096. None of the 4,000 replies holds any of the three cleaned strings (Checks run 4).
3. **Identity.** From `apps/screamingface-engine`: `PYTHONDONTWRITEBYTECODE=1 HF_HUB_DISABLE_XET=1 uv run --isolated --extra inspect python ours_side.py` →
   - `fingerprint 8cc99e8c65cf0b35` (equal to `published_revision`, `benchmarks.py:8942`);
   - `judge None`;
   - `declaration BenchmarkDeclaration(failure_policy='coverage_declare', interaction='single_shot', difficulty='medium', attempts=1)`;
   - `params <absent>`;
   - `origin screamingface`;
   - `harness_url https://github.com/WildEval/ZeroEval/tree/8c1485edf12c6efb5f69135a562927c5ad484059`;
   - `paper_url https://arxiv.org/abs/2502.01100`.
   - Installed versions (first pass, same env lock): `inspect_ai 0.3.263`, `inspect_evals 0.20.0`.
4. **Dataset and Cases (same run).**
   - `rows 1000 unique ids 1000`; sizes 25 × 40; buckets `xl 200, medium 280, small 320, large 200`.
   - `cases 1000`; `case_digest equal True bbd6df94…`; `case_set_digest equal True 9043104e…`.
   - Grading Material `['metadata', 'target']` / `['size', 'solution']`.
   - Per recorded run: `order equal True sizes equal True prompt == chat_history[0] 1000 replies holding a marker 0`.
5. **Authors' builder.** `env -i … python3 -I theirs_side.py` → `authors' builder == our Case input: 1000 of 1000`.
6. **Test file.** `PYTHONDONTWRITEBYTECODE=1 uv run --isolated --extra inspect pytest -p no:cacheprovider tests/unit/inspect/test_local_task_zebralogic.py -q` → `48 passed, 1 warning`. The file includes `test_the_authors_reply_cleaning_runs_before_marking` (`:382`).
7. **Vendored code against the clone** (`env -i … python3 -I vendor_check.py`, plus `diff`s).
   - `apply_lgp_grid_template` equal (sha `94f14ec6…`); `diff vendor/zeroeval.py:98-109` vs `fork:src/_TEMPLATES.py:32-43` is empty.
   - `extract_last_complete_json` equal (sha `63145f97…`); `diff` vs `fork:src/evaluation/eval_utils.py:111-137` shows only whitespace-only lines 6, 19, 26.
   - `clear_output` equal (sha `fbb2652112f137554335b964fbba65e19d81de5c6da5de31b9e7f7ee1652c50b`); `diff vendor/zeroeval.py:141-153` vs `fork:src/unified_utils.py:110-122` is empty.
   - The vendor holds exactly those three functions.
   - `ZEBRA_GRID equal: True dd4b8c12…`.
   - (First pass, unchanged code: lower+strip is idempotent over all code points.)
8. **Answer sheets.** Ours: the scorer builds the TaskState as the Engine's adapter does (completion via `ModelOutput.from_content`, Case metadata; `apps/screamingface-engine/src/screamingface_engine_inspect/scorer_adapter.py:610-649`). Theirs: their `clear_output` on each reply, then their `eval_model(…, mode="single")` over the same 1,000 Cases.
   - `SHEETS 42 kinds; TOTAL 42000 differ 0`.
   - Seven all-no-answer kinds crashed their summary (`ZeroDivisionError`); their per-Case marks were read with one parsed filler per bucket, and all equal.
   - Control (`control.py`, theirs without cleaning): marker sheets differing from ours `1000/1000` on at-cell-end × 3, between-tokens × 3 and all-markers-every-cell; `0/1000` on inside-word × 3, around-reply × 3 and marker-breaks-last-object → `TOTAL differ without cleaning 7000`.
   - Crash shapes: `TypeError` on 9, `ValueError` on 1, `AttributeError` on 2.
   - Vectors: 4 equal; all-no-answer theirs `ZeroDivisionError`.
9. **Recorded replies** (`compare.py`): each of the four models `marks differ 0/1000`, `7/7 equal published True`.
10. **Paper (first pass).** "last revised 15 Jul 2025 (this version, v2)". §3: "same greedy decoding … except for O1 … we run it three times and take the best result". Table 1 equals summary rows at the pin; the §2.3 buckets equal `fork:src/evaluation/zebra_grid_eval.py:258-261` and `zebralogic.py:75`.

## Recommended paid runs

All grading is code; no judge. Each run is one Candidate over all 1,000 Cases.

1. **D1 + D4:** Meta-Llama-3.1-8B-Instruct at temperature 0, `max_tokens` 4096, on a host serving those weights.
   - Compare per-Case marks with `fork:result_dirs/zebra-grid/Meta-Llama-3.1-8B-Instruct.json` and the headline with 0.1280 (paper Table 1: 12.8).
   - The authors' vLLM run sent no "helpful assistant" text, so D2 is not in play.
   - Count the Report's failed Cases by code.
2. **D2:** gpt-4o-mini-2024-07-18 at temperature 0, `max_tokens` 4096, against the authors' row (paper Table 1: GPT-4o-mini 20.1), once as served and once with the authors' system text set on the Candidate.

## Upstream notes

- **The authors' system message is not uniform.**
  - OpenAI-style and Mistral engines send it (`fork:src/unified_infer.py:287`, `:423`).
  - The NVIDIA and o1/o3 paths drop it (`fork:src/unified_utils.py:410`, `:444`).
  - vLLM runs use the model's chat template. The recorded `model_input` shows Llama-3.1's default "Cutting Knowledge Date" header, and no system turn for Phi-3.5. So the two paper rows replayed here never got the "helpful assistant" text.
  - README `:59-61` now says this (the post-audit edit named in the banner).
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
