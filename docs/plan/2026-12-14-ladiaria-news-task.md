# la diaria news Task — Implementation Plan

**Goal:** `ladiaria_news` is a Benchmark of 69 closed-book Cases whose score is the house Judge's CORRECT / INCORRECT on each reply.
**Spec:** `docs/spec/2026-12-14-ladiaria-news-task.md`
**Ledger:** `docs/work/2026-12-14-ladiaria-news-task.md`
**Stack:** python (`apps/screamingface-engine`), uv, pytest (inspect extra), ruff, pyright.
**Worktree:** `.claude/worktrees/ladiaria-news-task` (branch `OME-2188-ladiaria-news-task`, first named `ladiaria-news-task`, from `origin/main` 19f8e9f0f).

## Global constraints

- Prior tests are append-only. No existing fingerprint or published revision moves.
- No network in tests. No new Engine dependency.
- The Candidate prompt is provisional (spec §3). Every catalogue row must carry a
  `published_revision`, so the row pins today's fingerprint; the id is re-pinned when the
  owner's exact prompt lands, before the row is merged (changed on 2026-12-14, see the ledger).

## Review focus

1. The Judge is told the right answer; it never answers the question itself.
2. An abstain Case is CORRECT only for a reply that declines; a reject-premise Case only for
   a reply that corrects the claim.
3. A damaged row or a Sample without metadata raises. Nothing defaults to a value that grades.

### Task 1 — prompts and row mapping (no network)

**Files:** new `local_tasks/ladiaria_news/__init__.py`, `prompts.py`, `ladiaria_news.py`;
`tests/unit/inspect/test_local_task_ladiaria_news.py`.

- [x] RED: `record_to_sample` for one row of each of the eight types: prompt bytes (open:
  the question; choice: question, blank line, lettered options), target, metadata.
- [x] RED: refusals: unknown `type`, unknown `expected_behavior`, choice item with
  `answer_index` null or out of range, answerable item with an empty reference.
- [x] RED: `judge_user_text` per rule (choice, answer, reject the premise, abstain); the
  right option is marked on a choice item; bytes pinned.
- [x] RED: `parse_decision`: CORRECT, INCORRECT, decorated labels, last decision wins, no
  decision gives `None`; "INCORRECT" is never read as CORRECT. (Built as `parse_verdict`
  over the shared JSON judge-reply parser, see the ledger.)
- [x] GREEN.

### Task 2 — loader, scorer, Task

- [x] RED: the loader refuses a wrong sha256; 69 Samples with distinct ids from the pinned
  file (read from a fixture copy, no network).
- [x] RED: `ladiaria_judge` through a stub judge: CORRECT scores 1.0, INCORRECT 0.0, an
  unparseable reply is redrawn then raises `JudgeReplyUnparseable`; Score metadata carries
  `type`, `expected_behavior`, `judge_redraws`; a Sample without metadata raises `KeyError`.
- [x] GREEN: `load_ladiaria_news()` (FRAMES' `pinned()` pattern), the scorer, the `@task`.
- [x] README: dataset, prompt, the four judge rules, the 0.20 floor, how to run.

### Task 3 — import and the catalogue row

- [x] Importer: `--key ladiaria_news --no-answer-key` (changed on 2026-12-14: 14 Cases have
  no reference, and a judged row cannot mix keyed and key-less Cases, see the ledger); 69
  Cases sealed.
- [x] Fill the `BenchmarkSpec`: `keep_sample_metadata=True`, `failure_policy="withhold"`,
  `scorer_kwargs` and `JudgeSpec` as FRAMES, `with_check_surface=False`,
  `origin="screamingface"`, `license=NotPublished(...)` until the owner supplies the terms,
  `NotPublished` for paper, human baseline and frontier score.
- [x] `STAND_IN_METADATA`, the fingerprint literal, the notebook.
- [x] Fidelity Record from the `sf-benchmark-fidelity` agent (two passes; `not-comparable`).

### Task 4 — gates

- [ ] `uv run .claude/scripts/run_gates.py screamingface-engine` from the repo root (needs the
  owner's approval of the prior-test table rows first).

### Before the PR opens (owner)

- [ ] The exact Candidate prompt, then `published_revision` and its literal.
- [x] The licence: Apache-2.0 for now (owner decision 2026-12-14).
- [x] Linear issue `OME-2188` under epic `OME-2161` (filed 2026-12-14 at the owner's request).
- [ ] One small paid run.
