# BRIGHT reranking Task — Implementation Plan

**Goal:** `bright_rerank` is a Benchmark whose Case score equals `pytrec_eval`'s `ndcg_cut_10`.
**Spec:** `docs/spec/2026-11-20-bright-rerank-task.md`
**Ledger:** `docs/work/2026-11-20-bright-rerank-task.md`
**Stack:** python (`apps/screamingface-engine`), uv, pytest (inspect extra), ruff, pyright.
**Worktree:** `.claude/worktrees/bright-rerank-task` (branch `OME-2012-bright-rerank-task`, first named `bright-rerank-task`, from `origin/main` 5f72fe333).

## Global constraints

- Prior tests are append-only. No existing fingerprint or published revision moves.
- No network in tests. No new Engine dependency.
- `scoring.py` imports nothing from `inspect_ai`, so its tests run in the extra-less lane.

## Review focus

1. Every expected nDCG value in the scoring tests is a `pytrec_eval` output, not a hand sum.
2. A reply with no ranking scores 0 and says so; it never inherits BM25's order.
3. The ideal DCG counts gold ids that are not among the candidates.

### Task 1 — scoring (no data needed)

**Files:** new `local_tasks/bright_rerank/__init__.py`, `local_tasks/bright_rerank/scoring.py`,
`tests/unit/inspect/test_local_task_bright_rerank_scoring.py`.

- [x] RED: `ndcg_at_10` against nine `pytrec_eval` values (perfect, gold at rank 3, partial,
  gold outside the candidates, none found, empty ranking, gold at rank 11, twelve gold ids,
  gold at rank 10); refuses an empty gold set.
- [x] RED: `parse_ranking`: fenced list; reasoning before the fence; last of two fences;
  out-of-range, repeated, float and boolean entries dropped; digit strings read
  (changed on 2026-12-02, see the ledger); no fence, bare list,
  broken JSON and a JSON object all give `None`; an empty list is a ranking of nothing.
- [x] GREEN, then `uv run pytest tests/unit/inspect/test_local_task_bright_rerank_scoring.py -q`.

### Task 2 — the Task (blocked on the published dataset)

- [x] Pin the dataset commit and sha256; fetch `rerank.py`'s prompt bytes and pin them by test.
- [x] `bright_rerank.py`: loader (FRAMES' `pinned()` pattern), `record_to_sample`,
  `bright_ndcg10` scorer, `bright_task_mean` metric, `@task`; README.
- [x] `tests/unit/inspect/test_local_task_bright_rerank.py`: row mapping, sha256 refusal, prompt
  bytes, scorer on right / wrong / unparseable replies, the metric on a two-subject stand-in.
- [x] Importer: `--key bright_rerank --whole-run-metric honour`; fill the `BenchmarkSpec`
  (`keep_sample_metadata=True`, `failure_policy=coverage_declare`, Named Deviation D5).
- [x] `STAND_IN_METADATA`, fingerprint and published-revision literals, notebook.
- [x] Fidelity Record.

### Task 3 — gates

- [x] `uv run .claude/scripts/run_gates.py screamingface-engine` from the repo root.
