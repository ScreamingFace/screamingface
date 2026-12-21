---
ticket: OME-2188
stack: screamingface-engine
status: in_progress
started: 2026-12-14
finished:
---

# ladiaria-news-task — the la diaria news benchmark as a local inspect Task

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

## Second iteration (2026-12-15): the source harness's prompts and verdicts

The owner shared the judging document of the harness that wrote the dataset
(`OpenMined/syft-space` at `a3aa4ccb`, `packages/benchmark/docs/05-judging.md`) and asked for
scoring as close to it as the dataset allows. Owner decisions, 2026-12-15:

- the Candidate's instruction and both judge prompts are that harness's, as listed to the
  owner and approved before implementation;
- the headline stays right behaviour over all 69 Cases;
- a bare decline on a false-premise item scores 0, as the dataset card asks;
- no web search for the Candidate for now;
- the shared judge-reply parser is extended to carry `false_claims`.

Planned changes: `local_tasks/ladiaria_news/prompts.py` and `ladiaria_news.py` (two judges,
three verdicts, the system message), `benchmarks/shared_grading/judge_evidence.py` (a named
explanation field, yes/no flags), the Task tests, a new
`tests/unit/test_shared_grading_judge_evidence_fields.py`, the two rows, the README, the
spec, the Fidelity Record and the two revision literals.

Test plan: prompt constants pinned by hash against the source's bytes; the judge messages per
item type; each verdict and its score per item type; a reply with no verdict redrawn, then the
Case failing by name; the parser's new reads, and that a dialect naming neither is unchanged.

### After the fidelity audit (2026-12-15)

The audit ran the source harness offline beside ours and found five undeclared differences
and six stale texts. Owner decisions: an empty reply scores 0 with no judge call; the judge
takes that harness's settings where a row can set them (low reasoning effort, 8,192 max
tokens; no temperature, which `gpt-5.4` refuses); the missing refusal post-check and the
other differences are declared on the row and in the README; `harness_url` points at the
source harness. Revision `de0116d0d032f465`.

### First paid run; the date note considered and dropped (2026-12-15 / 16)

The owner ran all 69 Cases on a VM with Gemini 3 Flash at revision `de0116d0d032f465`:
headline 0.1594, 0 failed, 0 judge re-asks, Candidate cost $0.29. Read Case by Case:

- About half the replies took "December 2026" for the future and "corrected" the date.
- The judge knew the key on every `find_false_statement` item (0 of 11 was the model's doing).
- Cases 22 and 67 picked the keyed option and scored 0 for an added wrong claim.
- Cases 40 and 57 gave near-identical "2026 is the future" replies; one was `made_up`, one
  `declined`.
- 7 of the 8 credited false-premise replies rejected a premise other than the false one.

A date note for the Candidate's instruction was built and audited (revision
`9ab17db81d2f8c7a`), then dropped before commit. Owner decision 2026-12-16: the instruction
stays the source harness's text unchanged: a model that answers from stale data is failing
fairly. The run's report and a patch of the dropped batch are kept outside the repo.

### Web search on (2026-12-16)

A second Benchmark with search on was specified, then set aside: the owner chose ONE
Benchmark, `ladiaria_news`, with web search on for the Candidate, and gave the blocked
domains `ladiaria.com.uy` and `huggingface.co`. The row declares the retrieval policy
`ladiaria-news/web`; the prompt, the judges and the Cases do not change (same Case Digest).
The title drops "(closed-book)". New Named Deviations: a `web_sourced` reply is not credited
(cited sources do not reach the scorer), and the search tool is each provider's own.
Revision `ae6845c86ed37ac4`. The Gemini run above was made with search off at
`de0116d0d032f465` and stays an informal reference only.

Fidelity audit, fourth pass (2026-12-16), on the search-on row: verdict `not-comparable`,
unchanged. It found the search differences under-declared, now declared on the row and in
the README: the source forces one capped Exa search per answer and ours is offered, uncapped
and engine-unnamed; the banned domains are ours; and the ban is not enforced on every path
(by OpenRouter's documentation an OpenAI model's built-in search ignores excluded domains;
not verified by a call). Enforcing the ban needs a Gateway change and is left open. Two stale
lines remain because fixing them needs a new revision or a new test-change approval: the
Task module docstring's "never reached", and the "closed-book" comment in
`test_benchmark_declaration.py`.

Known limits left open: the control rows are noisy while a model rejects the date (the
false-premise credit and the Case 40 / 57 inconsistency above); the judge-side fixes (credit
a correction only when it matches the reference; the chosen option alone deciding a choice
item) are deferred.

### Key renamed to `privatebench_news` (2026-12-21)

Owner decisions, 2026-12-21:

- The key follows the title: `ladiaria_news` → `privatebench_news`. Renamed with it: the Task
  package and module, the Task function, the scorer (`privatebench_judge`), the two judge-reply
  schema names, the retrieval policy id (`privatebench-news/web`), the Cases row, the test
  file, the notebook (`27_privatebench_news`) and the Fidelity Record file.
- "No cap on searches or results" stays as declared: a limit belongs to the provider.
- Sourced web answers on control items keep scoring 0 in this unit. The source harness reads
  the provider's `url_citation` annotations; the Gateway passes them through
  (`openrouter_provider/plugin.py`, `response.model_dump()`), and the Engine drops them in
  `world/model_response.py` (`parse_choice`). Carrying them to a scorer is a separate Engine
  unit under `OME-2161`; links are not read out of the reply text.

Done in the same pass, since the revision moved anyway: the Task docstrings no longer say the
excluded sites are "never" reached (the exclusion is a request), one test renamed to match,
the "closed-book" comment in `test_benchmark_declaration.py` corrected.

- Cases: unchanged. Case digest `88480bf5…2f68` recomputed by `screamingface prepare
  privatebench_news` and equal to the sealed one, so no re-import was needed.
- Revision: `ae6845c86ed37ac4` → `e2428a9494a5f27d` (Task ref and package source changed).
  Nothing was published under the old key. Runs made under `ladiaria_news` are informal
  references.
- Prior test tables touched (key and literal only): `replayed_cases_helpers.py`,
  `test_benchmark_declaration.py`, `test_benchmark_fingerprints.py`,
  `test_failure_policy_rows.py`, `test_inspect_imported_benchmarks.py`,
  `test_published_revisions.py`.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, plus four tables the plan did not name
  (`answer_formats/_judged.py`, `test_failure_policy_rows.py`, `test_benchmark_declaration.py`,
  `test_inspect_imported_benchmarks.py`), `packages/screamingface/README.md`, the notebook
  `examples/27_ladiaria_news.ipynb` and the mirror `docs/tasks/2026-12-14-OME-2188-ladiaria-news-task.md`.
- **Commits:** `7ecf4affb` (first iteration, 2026-12-14); the second iteration follows it on
  the same branch (2026-12-15), with the refreshed Fidelity Record in a commit of its own.
- **Gates, second iteration:** `run_gates.py screamingface-engine --base 19f8e9f0f` all green:
  inspect lane 4,359 passed, 4 skipped; full gate 15,295 passed, 772 skipped, coverage
  96.76%; notebook check clean. Revision `5d9b60c92d965e82`. The owner re-approved the
  re-pinned literal in the two revision tables on 2026-12-15.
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
