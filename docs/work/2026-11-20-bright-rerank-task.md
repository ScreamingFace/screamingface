---
ticket: OME-2012   # slug-named ledger; set to OME-N when the issue is filed at PR-open
stack: screamingface-engine
status: in_progress
started: 2026-11-20
finished:
---

# bright-rerank-task — BRIGHT reranking as a local inspect Task scored by nDCG@10

## Intent

Researchers want to compare chat models and Fusions as rerankers on BRIGHT. The Engine has no
retriever seat, so a fixed BM25 first stage runs offline and the Candidate only reorders its
candidates; a deterministic scorer computes the paper's nDCG@10. Spec:
`docs/spec/2026-11-20-bright-rerank-task.md`; plan: `docs/plan/2026-11-20-bright-rerank-task.md`.
Feasibility report: https://claude.ai/artifact/YSu8KdhALZuEsHjsFJUjFB.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/bright_rerank/__init__.py` — new
- `.../local_tasks/bright_rerank/scoring.py` — new: `parse_ranking`, `ndcg_at_10`
- `.../local_tasks/bright_rerank/bright_rerank.py` — new (after the dataset is published)
- `.../local_tasks/bright_rerank/README.md` — new (with the Task)
- `apps/screamingface-engine/tests/unit/inspect/test_local_task_bright_rerank_scoring.py` — new
- `apps/screamingface-engine/tests/unit/inspect/test_local_task_bright_rerank.py` — new (with the Task)
- `prepare.py`, `benchmarks.py` rows via the importer; fingerprint literals (with the Task)
- `docs/spec/`, `docs/plan/` artifacts above

## Test plan

- `ndcg_at_10` equals `pytrec_eval`'s `ndcg_cut_10` on nine rankings, including a gold id
  outside the candidates and a gold id at rank 11; an empty gold set is refused.
- `parse_ranking` reads the last fenced JSON list, drops entries that are not whole numbers in
  1..K or are repeats, and returns `None` (never a default order) when no list is found.
- Task tests as listed in the plan, once the dataset exists.

## Acceptance

- For any reply, the Case score equals what `pytrec_eval` gives for the same order.
- The BM25 order fed through the scorer reproduces the builder's self-check numbers.
- Gates green; no existing Benchmark's Revision moves.

## Outcome (fill at the end — required before COMMIT)

- **Actual files (so far):** `local_tasks/bright_rerank/` (`__init__.py`, `scoring.py`,
  `bright_rerank.py`, `README.md`), `tests/unit/inspect/test_local_task_bright_rerank.py`,
  `tests/unit/inspect/test_local_task_bright_rerank_scoring.py`, the spec and the plan.
- **Commits:** on branch `bright-rerank-task`; see the PR.
- **Gates:** 2026-11-20, `run_gates.py screamingface-engine`: ALL GATES GREEN in the default
  (extra-less) environment. With the `inspect` extra installed the two new test files give 44
  passed. In that environment pyright reports 16 errors in the untouched
  `tests/unit/inspect/test_whole_run_metric.py`; the gate is defined against the extra-less
  install, so this is noted, not fixed here.
- **Builder check (outside this repo, `~/Repos/OpenMined/bright-bm25-candidates/`):** full
  build at K=100 on `xlangai/BRIGHT@c12d4458`: 1,384 questions, 246 MB, BM25 nDCG@10 mean over
  subjects 14.6 (paper 14.5). The same file through this Task's loader and `ndcg_at_10` gives
  the same twelve subject numbers as `pytrec_eval`. 543 questions have no gold document among
  the 100 candidates. Prompts: median 65k to 338k characters by subject, largest 778k.
- **Deviations:** the pins in `bright_rerank.py` are empty and the loader refuses to run until
  the dataset is published, so the importer rows, catalogue entry, stand-in metadata,
  fingerprint literals, notebook and Fidelity Record are not done. K (spec D4) was settled by
  the requester on 2026-11-20: the file keeps 100, the Task shows `CANDIDATES_SHOWN = 30`
  (47 tests with the inspect extra). The prompt asks for 10 ids (`topk`); the paper's own `--k` is not
  stated in its repo.

## Update 2026-11-24

- Dataset published by the requester: `shubham3121/bright-bm25-top100`, commit
  `9c43d743859d706f448e87fed9ca6550eeb86da7`, `candidates.jsonl` sha256 `96680ec9…878ea`
  (matches the local build). A later card-only commit (`e4c0b9b0`) removed a link; the pin
  stays on `9c43d743`.
- Pins filled; the "not published yet" guard and its test removed (both were written in this
  unit, never committed).
- Importer run (`--whole-run-metric honour`): 1,384 Cases, Case Digest `0afb5ddc06b9…`.
  Row filled; `published_revision` and fingerprint `0b7197401119990f`.
- Added: answer format (`answer_formats/_exact.py`), `STAND_IN_METADATA`, example notebook
  `23_bright_rerank`, rows in the by-name test tables.
- Gates: `run_gates.py screamingface-engine --skip-append-only` all green (10,391 passed).
  With the inspect extra, `tests/unit/inspect`: 3,864 passed, 2 failed, both naming
  `enigmaeval` only (no answer format on main; not this unit).
- RESOLVED 2026-11-24 (approval file `.claude/test-change-approvals/OME-2012.json`, approver: the requester): the append-only check rejected the seven prior test files that gained a row. It needs
  an approval manifest (`.claude/test-change-approvals/OME-N.json`), which needs the issue
  number and a named approver, so it waits for PR-open.
- 2026-12-02, first real run (requester, local stack, `gemini-3-flash-preview`, the first 20
  Cases of each subject): 240 of 240 scored, headline 17.56 against BM25's 12.18, $2.31,
  23.7 minutes. Finding: 35 replies listed passage numbers as digit strings (`["3", "4"]`);
  the reader dropped them and each Case scored 0 (earth_science fell to 13.34 under BM25's
  25.56). Rescored offline with digit strings read: headline 22.04, earth_science 44.89, the
  other 205 Cases unchanged.
- 2026-12-02, requester's decision: read digit strings (a Named Deviation; `rerank.py` drops
  them, checked against upstream `rerank.py` the same day). `scoring.py`, its tests, the row
  description, README and spec §2 changed. Grading changed, so the id moved before first
  publication: `0b7197401119990f` -> `3dafd65f977c7d99`. The two literal test files were
  re-pinned in the approval file.
- 2026-12-02: the stack on the VM re-graded the same 240 cached replies on revision
  `3dafd65f977c7d99`: headline 22.04, no reply lost, $0.
- 2026-12-02, requester's decision: show all 100 candidates (spec D4), the paper's top-100
  setting. `CANDIDATES_SHOWN = 100`; digests re-sealed by importing under a throwaway key and
  copying the two values (the importer refuses an existing key): Case Digest
  `e7b45d42fc12…`. The "top 30" Named Deviation is gone, and `frontier_score` now carries the
  paper's Table 3 value for GPT-4 on BM25's top 100, 17.0 (read from arXiv v4 the same day).
  Row description, README, notebook and mirror updated. Revision `3dafd65f977c7d99` -> `9fec35465a58ec5b`.
- 2026-12-03: Case Preparation was killed (exit -9) on the requester's 3.3 GB VM. Measured on
  macOS: `prepare bright_rerank` peaked at 5.5 GB, of which the Task's loader was 2.97 GB (the
  file held as bytes, as text and as a list of lines at once). Requester's decision: the
  loader hashes the file in chunks and reads rows one line at a time; `samples_from` also
  takes an iterable of lines, and only a newline ends a row. No Case changed (same Case
  Digest). Code in the Task package changed, so the id moved: `9fec35465a58ec5b` ->
  `bd0184b8a241a4aa`. The two literal test files were re-pinned in the approval file.
  Measured after the change: loader 2.97 GB -> 0.81 GB; the replay child's peak 2.65 GB
  (0.82 task built, 1.45 captured, 2.36 JSON text, 2.65 written). The whole `prepare` still
  peaks at 5.5 GB: that peak is the parent, which reads the 239 MB result back and seals it
  through several whole copies (`case_digest` in `prepare.py`). Shared code, not this unit;
  a 3.3 GB machine still needs swap to prepare this Benchmark.
  Gates: `run_gates.py screamingface-engine --base <merge-base>` all green; with the inspect
  extra, `tests/unit/inspect`: 3,965 passed, 2 failed, both naming `enigmaeval` (not this unit).
- OPEN: Fidelity Record; a paid run at 100 candidates.
