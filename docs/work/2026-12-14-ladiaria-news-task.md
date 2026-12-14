---
ticket: OME-2188
stack: screamingface-engine
status: in_progress
started: 2026-12-14
finished:
---

# ladiaria-news-task — the la diaria news benchmark as a local inspect Task (closed-book QA)

## Intent

Add `alex-om/ladiaria-news-benchmark` (69 Spanish questions written from la diaria articles)
as the Benchmark `ladiaria_news`, so a Candidate can be scored on it without the publisher's
data. The Candidate sees the question and its options only; the house Judge compares every reply
with the reference answer. Spec:
`docs/spec/2026-12-14-ladiaria-news-task.md`.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine_inspect/local_tasks/ladiaria_news/`
  (`__init__.py`, `ladiaria_news.py`, `prompts.py`, `README.md`)
- `apps/screamingface-engine/src/screamingface_engine_inspect/prepare.py` and `benchmarks.py`
  (the two rows the importer writes, then filled by hand)
- `apps/screamingface-engine/tests/unit/inspect/test_local_task_ladiaria_news.py`
- `tests/unit/inspect/replayed_cases_helpers.py`, `test_benchmark_fingerprints.py`,
  `test_published_revisions.py` (literals)
- `apps/screamingface-engine/docs/benchmarks-fidelity/ladiaria_news.md`
- one example notebook via `packages/screamingface/scripts/build_notebooks.py`

## Test plan

- Row mapping per item type: prompt bytes, target, metadata; a damaged row is refused
  (choice item without a valid `answer_index`, unknown `type` or `expected_behavior`,
  an answerable item with an empty reference).
- sha256 refusal on a wrong data file; all 69 ids distinct.
- Judge prompt per rule (choice, answer, reject the premise, abstain): the right option is
  marked for a choice item; the bytes are pinned.
- Judge path: CORRECT scores 1, INCORRECT 0, the last decision wins, an unparseable judge
  reply is redrawn and then fails the Case, never scored.
- A Sample without its metadata raises, never grades.

## Acceptance

- The importer seals 69 Cases; `run_gates.py screamingface-engine` is green.
- A two-Case paid run by the owner returns a Report with a headline accuracy.

## Decisions (owner, 2026-12-14)

- The Judge grades every item, choice items included.
- A provisional plain Candidate prompt now; the owner's exact prompt replaces it before merge.
- `origin="screamingface"`; licence Apache-2.0 for now (the card says `other`).
- Filed as `OME-2188` under epic `OME-2161` at the owner's request, before PR-open.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, plus four tables the plan did not name
  (`answer_formats/_judged.py`, `test_failure_policy_rows.py`, `test_benchmark_declaration.py`,
  `test_inspect_imported_benchmarks.py`), `packages/screamingface/README.md`, the notebook
  `examples/27_ladiaria_news.ipynb` and the mirror `docs/tasks/2026-12-14-OME-2188-ladiaria-news-task.md`.
- **Commits:** none yet (waiting for the owner's word).
- **Gates:** on the final state: ruff check and format clean; pyright 0 errors; layering OK;
  inspect lane 4,336 passed, 4 skipped; full gate 15,275 passed, 772 skipped, coverage
  96.76%; notebook check clean; Fidelity Record fresh, verdict `not-comparable`, at
  revision `9aad10566a1b42bb`. The owner approved the prior-test table rows on 2026-12-14
  (`.claude/test-change-approvals/OME-2188.json`).
- **Deviations from the plan:**
  - The importer ran with `--no-answer-key` and `target` is empty: 14 Cases have no
    reference, and assembly refuses a judged row that mixes keyed and key-less Cases. The
    reference rides the metadata.
  - The Judge replies with a JSON boolean read by the shared judge-reply parser
    (`parse_verdict`), not a `Decision:` line with our own regex.
  - `fill_in_blank` has its own stricter rule (the filled-in text must match the reference),
    after the owner restated the scoring rules and that the Judge applies them.
  - Six judge rules, not four: the fidelity audit found the one `explanation` item judged by
    "every fact" where the card says "key facts"; it now has its own `key_facts` rule.
  - `published_revision` is pinned now (every row must carry one) and re-pinned when the
    owner's prompt lands.
  - `failure_policy="withhold"` although declining is right on 14 Cases: the rewarded reply
    says the information is not available; a textless provider refusal counts 0.
- **Open:** the exact Candidate prompt; the publisher's licence terms; one small paid run;
  the epic's "about three judge options" against this Task's two verdicts.
