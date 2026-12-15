---
ticket: OME-2012
stack: screamingface-engine
status: done
started: 2026-11-20
finished: 2026-12-09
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
- `parse_ranking` reads the last fenced JSON block (a list, or no ranking), drops entries that are not whole numbers in
  1..K or are repeats, and returns `None` (never a default order) when no list is found.
- Task tests as listed in the plan, once the dataset exists.

## Acceptance

- For any reply, the Case score equals what `pytrec_eval` gives for the same order.
- The BM25 order fed through the scorer reproduces the builder's self-check numbers.
- Gates green; no existing Benchmark's Revision moves.

## Outcome (fill at the end — required before COMMIT)

State at merge on 2026-12-09; the dated entries below say how it got here.

- **Actual files:**
  - Task package `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/bright_rerank/`:
    `__init__.py`, `scoring.py`, `bright_rerank.py`, `README.md`.
  - Rows: `prepare.py` (Cases), `benchmarks.py` (catalogue), `answer_formats/_exact.py`.
  - Tests: `tests/unit/inspect/test_local_task_bright_rerank.py` and
    `test_local_task_bright_rerank_scoring.py`, `STAND_IN_METADATA`, and a row in
    seven by-name test tables (approved in `.claude/test-change-approvals/OME-2012.json`).
  - SDK: `packages/screamingface/scripts/build_notebooks.py` and
    `examples/26_bright_rerank.ipynb`.
  - Docs: the spec, the plan, this ledger, the mirror in `docs/tasks/`, and the Fidelity
    Record `apps/screamingface-engine/docs/benchmarks-fidelity/bright_rerank.md`.
- **Commits:** PR #2177, merged to main on 2026-12-09 as `48ee6ff34` (branch head `4740b4bd4`).
- **Gates:** on `4740b4bd4`, `run_gates.py screamingface-engine` all green; inspect unit tests
  4,268 passed, 4 skipped; CI 19 passed, 2 skipped. Published revision `38457929649529a4`;
  Fidelity Record fresh at that revision, verdict `not-comparable`.
- **Builder check (outside this repo, `~/Repos/OpenMined/bright-bm25-candidates/`):** full
  build at K=100 on `xlangai/BRIGHT@c12d4458`: 1,384 questions, 246 MB, BM25 nDCG@10 mean over
  subjects 14.6 (the paper's Table 2 prints 14.5; its reranking Table 3 starts from 14.3). The same file through this Task's loader
  and `ndcg_at_10` gives the same twelve subject numbers as `pytrec_eval`. 543 questions have
  no gold document among the 100 candidates. Prompts: median 145k characters, largest 778k.
- **Deviations from the plan:** the Task shows all 100 candidates (the plan started at 30);
  digit strings are read as passage numbers; the loader reads the file a line at a time. The
  prompt asks for 10 ids (`topk`); the paper's own `--k` is not stated in its repo.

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
  `23_bright_rerank` (renamed `24_bright_rerank` later; 23 was taken by btf3), rows in the
  by-name test tables.
- Gates: `run_gates.py screamingface-engine --skip-append-only` all green (10,391 passed).
  With the inspect extra, `tests/unit/inspect`: 3,864 passed, 2 failed, both naming
  `enigmaeval` only (no answer format on main; not this unit).
- The append-only check rejected the seven prior test files that gained a row. Resolved at
  PR-open with the approval file `.claude/test-change-approvals/OME-2012.json` (approver: the
  requester).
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
- 2026-12-03, first run at 100 candidates (requester, VM with swap added, local stack,
  `gemini-3-flash-preview`, the first 20 Cases of each subject, revision `bd0184b8a241a4aa`):
  240 of 240 scored, headline 28.11 against BM25's 12.18 on the same Cases (best possible from
  these candidates: 43.15), $6.05, 27 minutes, largest prompt 155,794 tokens. One reply gave
  no list and scored 0. The same Cases at 30 candidates scored 22.04. This is a sample, so it
  does not sit beside the paper's 17.0; the full set is estimated at $35 and 2.5 hours.
- 2026-12-03, review of the branch (`sf-code-review`): the notebook's "30 shown" and "73M
  characters" lines, the spec header, this ledger's Outcome and the plan's checkboxes
  described earlier states and were corrected; the Task card was laid out like its siblings
  (Dataset, The prompt, Scoring, Baselines, Identity, Running it locally); the whole-file test
  now also checks what the loader hands on.
- 2026-12-03, Fidelity Record written (`sf-benchmark-fidelity`, audited at `550fefc25`):
  verdict `not-comparable`. The metric, the roll-up, the prompt text and the candidates agree
  with the authors' harness. The verdict rests on how replies are read (digit strings read,
  no fallback to BM25's order) and on the paper's 17.0 coming from an unpublished BM25 run.
  It lists eleven deviations; four were not declared on the card at that commit (repeats,
  floats, the system message arriving as user text, failed Cases).
  Gates after the review fixes and the record: `run_gates.py screamingface-engine --base
  <merge-base>` all green; the two BRIGHT test files give 52 passed with the inspect extra;
  `scripts/fidelity_check.py` lists `bright_rerank` as fresh.
- 2026-12-07, PR #2177 review (khoaguin, five comments), decided by the requester:
  - Run memory, measured: a full-set Run (1,384 Cases, one model behind the stub gateway, kind
    with the chart's default 2,560 Mi budget, images from `f896a0e4c`) peaks at 1,237 MiB
    (`VmHWM` of the run process, two Runs agree) and holds about 605 MiB while answering.
    The benchmark image held only the `bright_rerank` bundle. Posted on the PR.
  - The reply reader now reads ONLY the last fenced json block; a last block that is not a
    list scores 0 and an earlier block is never graded. Approved prior-test change:
    `test_skips_a_later_fence_that_is_not_a_list` became
    `test_a_last_fence_that_is_not_a_list_is_no_ranking` and asserts the opposite.
  - The reader never raises on a reply: a number past Python's 4,300-digit limit and a list
    nested past the recursion limit are "no ranking"; digit strings are read up to nine digits.
  - A Case with no `task` is refused by the scorer and by the headline; the fallback that made
    each such Case its own subject is gone. Approved prior-test change:
    `test_cases_without_metadata_score_as_the_plain_mean` became
    `test_a_case_without_its_subject_stops_the_headline`.
  - The description says a failed Case is left out of its subject's mean and that the Run
    reports coverage.
  - The revision moved from `bd0184b8a241a4aa` to `75f011db271a7f5d` (grading changed, before
    first publication); the two literal test files were re-pinned in the approval file.
  - The Fidelity Record was audited at `bd0184b8a241a4aa`. Its D3 text was corrected by hand
    for the last-block rule; its sheets were not re-run at the new revision.
- 2026-12-07, Fidelity Record audited again (`sf-benchmark-fidelity`, at `62a8e9cca`, revision
  `75f011db271a7f5d`): verdict `not-comparable`, unchanged. The last-block rule changes 0 of
  the 240 real marks; the nine-digit cap and the never-raises rule add no deviation. The four
  deviations the earlier record listed as undeclared are on the Task card. One new undeclared
  deviation, D12: three backticks inside a JSON string end the block early here, where
  `rerank.py` reads the list (constructed only; no real reply has it).
  `scripts/fidelity_check.py` lists `bright_rerank` as fresh.
- 2026-12-07, after the audit, decided by the requester: D12 is declared on the Task card; the
  comment on the reader's pattern in `scoring.py` states it; one test pins it. No grade
  changed. The revision moved from `75f011db271a7f5d` to `6de5f00f29a931fa` (a comment in the Task package
  moves the fingerprint), the two literal tests were re-pinned in the approval file, and the
  Fidelity Record's fingerprint was moved by hand with a note saying it was not re-audited.
- 2026-12-08, second review of PR #2177 (khoaguin, sergio-bershadsky), decided by the
  requester: a `json` fence opened after the last closed block and never closed means no
  ranking, so a reply cut off while writing its corrected list no longer grades the draft
  before it. Three tests added. The revision moved from `6de5f00f29a931fa` to `4ab9b40177cba589` (grading
  changed) and the two literal tests were re-pinned in the approval file. The Fidelity
  Record still pins `6de5f00f29a931fa` and is stale; it was not moved by hand this time
  because a grade changed.
- 2026-12-08, decided by the requester: the prompt stays the paper's, byte for byte, and a
  list outside a `json` fence stays unread. The Task card no longer says the prompt asks for
  a fenced list; it says the reader requires one and points to the Answer Format.
- 2026-12-08, second review, decided by the requester: the headline metric returns
  `{"subject_mean", "subjects", "cases"}` and the row names `subject_mean` its
  `whole_run_headline`, so a Run over fewer than 12 subjects says so (the lighter of the
  reviewer's two options; a partial Run still gets a headline). A test pins that a repeated
  number keeps its first place. The comments that called the requester's decisions "owner
  decision" now say "requester's decision, for the owner to confirm". The spec's sentence on
  the paper's parser and the plan's Fidelity Record box were corrected. The revision moved
  from `4ab9b40177cba589` to `0e9f3f4aaea9c5cc`; the two literal tests were re-pinned in the approval file.
- 2026-12-08, rebased onto main (110 commits, no conflicts). Main had changed other
  Benchmarks' literals in the two revision test files, so their base and approved blobs were
  re-pinned in the approval file; `bright_rerank`'s rows and revision did not change.
- 2026-12-08, Fidelity Record audited at `f6acb790d` (revision `0e9f3f4aaea9c5cc`): verdict
  `not-comparable`, unchanged; 0 of 240 real marks changed. It found D13: the cut-off rule
  looked for the fence's text anywhere after the last block, so a complete final list scored
  0 when a closing remark named the fence. Decided by the requester: only a `json` fence at
  the start of a line counts as an opened block. Tests added for the remark and for an
  indented opener. The revision moved to `38457929649529a4`; the record written from that audit is stale
  again and a further audit follows.
- 2026-12-08, Fidelity Record audited again at `f6acb790d` plus the working tree (revision
  `38457929649529a4`): verdict `not-comparable`, unchanged; no real reply is affected (in all
  479 closed blocks of both recorded sets the opener starts its line and nothing follows the
  last block). D13 is narrowed to the cut-off rule's two limits, both on the Task card. Not on
  the card: a cut-off final block goes uncaught with bare `\r` line ends, a four-backtick
  opener, a no-break-space indent, or after U+2028 or a form feed. Known and left: the
  INVARIANT comment in `scoring.py` says an earlier block is never graded, which the mid-line
  cut-off case contradicts; fixing the comment would move the revision.
- 2026-12-08, rebased onto main again (`e90ed7ad7`, 27 commits). Main had added `gdp-pdf`
  (OME-1875) to the same tables, so eight files conflicted; both Benchmarks' rows are kept,
  `bright_rerank`'s after `gdp-pdf`'s. The row counts in `test_failure_policy_rows.py` are now
  102 and 21. The example notebook moved from 24 to 25 because `gdp-pdf` took 24. The approval
  file's blobs were re-pinned. The revision did not move and the Fidelity Record is still fresh.
- 2026-12-09, rebased onto main again (`4ff82463f`, 18 commits). Main had added `zebralogic`
  (OME-2123) to the same tables, so ten files conflicted; both Benchmarks' rows are kept,
  `bright_rerank`'s after `zebralogic`'s. The row counts in `test_failure_policy_rows.py` are
  now 103 and 22. The example notebook moved from 25 to 26 because `zebralogic` took 25. The
  approval file's blobs were re-pinned. The revision did not move and the Fidelity Record is
  still fresh, so it was not re-audited.
- 2026-12-09, PR #2177 merged to main as `48ee6ff34`. CI on the head `4740b4bd4`: 19 passed,
  2 skipped. The PR merged with comment-only reviews: no approval was recorded, the owner's
  four rulings were not given on the PR, and one review thread (the cut-off rule) was still
  unresolved; its reply names a commit from before the rule was narrowed to a fence at the
  start of a line.
- OPEN after merge: a full-set paid run; the owner's rulings asked for on the PR (whole-run
  metric opt-in, added test rows, revision moves before publication, the last-block rule); a
  review of the Named Deviations once a second reviewer is added; an
  organisation mirror for the candidates dataset; whether dev or prod override the chart's
  default run memory budget.
