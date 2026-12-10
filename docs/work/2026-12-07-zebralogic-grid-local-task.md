---
ticket: OME-2123
stack: screamingface-engine
status: done
started: 2026-12-07
finished: 2026-12-07
---

# zebralogic-grid-local-task — host ZebraLogic's grid puzzles as a local Task, scored the authors' way

## Intent

A research team on the OpenMined Winter 2026 Research Grant studies logical reasoning with
[ZebraLogic](https://arxiv.org/abs/2502.01100) and asked us to host it, so they can score single
models, Fusions and Routers through `sf.evaluate()`. It is not in `inspect_evals` 0.20.0, so it
lands as a local Task (`local_tasks/zebralogic/`) and one Benchmark, `zebralogic`: the 1,000
`grid_mode` puzzles of the gated `allenai/ZebraLogicBench-private`, the authors' prompt from
[ZeroEval](https://github.com/WildEval/ZeroEval/tree/8c1485edf12c6efb5f69135a562927c5ad484059)
byte for byte, and the authors' parser and cell comparison. Owner go-ahead 2026-12-07 (OME-2123
leaves Blocked).

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/zebralogic/`:
  `zebralogic.py` (pinned loader, prompt, scorer, whole-run metric, Task), `vendor/zeroeval.py`
  (the authors' prompt template, prompt builder and JSON reader), `vendor/LICENSE` (Apache-2.0),
  `README.md`, `__init__.py`s.
- `prepare.py` + `benchmarks.py`: the importer's generated rows, prose and provenance filled.
- Registry tables: `test_benchmark_declaration.py`, `test_benchmark_fingerprints.py`,
  `test_failure_policy_rows.py`, `test_inspect_imported_benchmarks.py`,
  `test_published_revisions.py`, `replayed_cases_helpers.py` (stand-in metadata), with a
  `.claude/test-change-approvals/OME-2123.json`.
- `pyproject.toml`: the vendor directory joins the ruff / pyright / coverage excludes.
- New test: `tests/unit/inspect/test_local_task_zebralogic.py`.
- Fidelity Record `docs/benchmarks-fidelity/zebralogic.md`; example notebook.
- `docs/tasks/2026-12-05-OME-2123-zebralogic.md` mirror.

## Test plan

- The copied functions hash to the authors' (trailing whitespace stripped); the restated template
  hashes to the authors' constant.
- The prompt for real puzzles equals the authors' `apply_lgp_grid_template` output.
- The Case carries the answer grid only as its target, never in its input.
- The scorer marks stand-in replies exactly as the authors' single-mode loop does: a full match,
  a partial grid, case and space differences, a list cell, an empty cell, no JSON, JSON without a
  `solution`, two JSON objects (the last one counts).
- The whole-run metric pools cells and splits sizes as the authors' summary does, on a worked
  example; an empty size bucket is left out, never published as 0.
- A dataset of the wrong size is refused.
- Outside the suite, at $0: replay ZeroEval's published grok-3-fast-beta replies through our
  scorer and metric; the summary must equal the authors' row (57.90 / 67.73 / 0.00).

## Acceptance

- Our scorer reproduces the authors' grok-3-fast-beta summary row exactly, at $0.
- The prompt is byte-identical to the authors' for every one of the 1,000 Cases.
- The answer grids appear in no Case input.

## Outcome

- **Actual files:** as planned, plus `.claude/test-change-approvals/OME-2123.json`,
  `test_whole_run_metric.py` (zebralogic joins the owner-decision list of whole-run headlines)
  and the copied `clear_output` in `vendor/zeroeval.py` (added after the Fidelity audit).
- **Commits:** one commit on `OME-2123-zebralogic-grid-local-task`,
  `feat(screamingface-engine): host ZebraLogic's grid puzzles as a local Task, scored the
  authors' way (OME-2123)`.
- **Gates:** relevant tests only: 933 passed (`test_local_task_zebralogic.py`, the six registry
  tables, and the zebralogic rows of `test_inspect_task_replay_benchmarks.py` and
  `test_imported_catalogue_activity.py`). The new file is red on `main` (`ModuleNotFoundError`).
  ruff and pyright clean on the touched files; the SDK notebook build and check pass. No
  mutation tool in the Engine; a hand mutation removing the reply cleaning fails its 3 tests.
- **Acceptance:** met. The $0 replay of ZeroEval's recorded replies for four models
  (grok-3-fast-beta, grok-3-mini-fast-beta-high, Phi-3.5-mini-instruct,
  Meta-Llama-3.1-8B-Instruct) gives the authors' per-puzzle marks on 4,000 of 4,000 replies and
  their published summary rows on every column; 1,000 of 1,000 prompts equal what they sent;
  no grid value appears in a Case input.
- **Deviations:** (1) The Fidelity audit found the authors clean three special-token strings
  out of every reply before marking; the cleaning was copied and applied rather than declared.
  (2) The same audit showed the authors' xAI runs used temperature 0.7 and no cap, not greedy
  4,096; the row and README now say so. (3) Lint-, audit- and review-driven source edits moved the
  fingerprint three times before publication (0e1be44c → 99a91abd → 8cc99e8c → 7e3edc5e); the
  first revision is the last. (4) The authors' older Easy / Hard split is not published: their leaderboard table
  no longer shows it.
- **Review (2026-12-08, owner decisions on PR 2289):** the run's summary now takes the Engine's
  bare abstained Score (an unsolved, no-answer puzzle in no bucket) instead of raising, and
  publishes `puzzles_missing_from_cell_accuracy` so the smaller cell denominator shows in the
  Report; a reasoning that is not text, which crashes the authors' code, is named in the
  deviation and pinned by its own test; the notebook's sampling sentence now matches the card.
  CI then asked for the row's answer format (now on the page, its four quoted replies graded
  through the real scorer) and dropped the page's draft-feedback sentence. The row stays
  `origin="screamingface"` (the code was written in-house) and ships listed: a local paid
  smoke run (2026-12-09, Claude Haiku 4.5, 8 Cases, two per size bucket, $0.15) graded all 8
  with no failure, and the authors' unchanged grader gave the same 8 marks and the same summary
  row (puzzle 0.875, cell 0.9866), so the owner listed it before merge.
- **Owner-verify:** the Hub account behind the CI `HF_TOKEN_BENCHMARKS` secret accepts the
  terms of `allenai/ZebraLogicBench-private`; the test-change approval record.
