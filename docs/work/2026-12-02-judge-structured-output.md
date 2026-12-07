---
ticket: OME-1875
stack: screamingface-engine
status: done
started: 2026-12-02
finished: 2026-12-02
---

# judge-structured-output — GDP.pdf's judge asks for structured output; a never-parsed reply leaves the average

## Intent

Surge's GDP.pdf scorer sends `response_schema` on every judge call, and the Engine's gateway
judge refused it, so every GDP.pdf Case would fail as a scorer error (OME-1875 decision 11). The
judge now carries the schema to the gateway as OpenAI's `response_format`, exactly as inspect's
own OpenAI provider writes it. The url4 param grammar admits no JSON, so it crosses as
`response_format_b64` (base64url) and the connector's param projection decodes it (owner, 2 Dec,
option A). Second half (decision 6, made precise 2 Dec): a GDP.pdf reply whose headline is NaN
(a criterion never parsed after Surge's 5 tries) fails that Attempt as `judge_reply_invalid`,
opt-in per row, so the mean over Attempts leaves it out; every other Benchmark keeps
`invalid_score_value`.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine_inspect/judge_provider.py`: admit
  `response_schema`, send it as `response_format_b64`.
- `apps/screamingface-engine/src/screamingface_engine/world/request_parameters.py`:
  `model_params` decodes `response_format_b64` into the body's `response_format`.
- `apps/screamingface-engine/src/screamingface_engine_inspect/scorer_adapter.py`,
  `single_shot.py`, `benchmarks.py`: the row switch `nan_headline_is_unparsed_judge`.
- Tests: `tests/unit/inspect/test_judge_structured_output.py`,
  `tests/unit/test_request_parameters_response_format.py`,
  `tests/unit/inspect/test_nan_headline_unparsed_judge.py`.

## Test plan

- A judge call with Surge's `RESPONSE_SCHEMA` puts inspect's own `response_format` in the
  gateway body; a call without a schema sends the same target as before; `reasoning_effort` is
  still refused.
- `model_params` decodes the param; a malformed value is refused by name; no param, no change.
- NaN headline with the switch → `judge_reply_invalid`; without → `invalid_score_value`; a
  5-Attempt mean fold with one such Attempt averages the other 4; all 5 → a failed Case.

## Acceptance

- New tests red on PR 3 (`c8b6c1601`), green here; existing judge/request-parameter tests green.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, plus `benchmarks.py`'s `_nan_headline_pins` (identity only when
  set). No gateway change: the gateway already accepts `response_format` for OpenRouter (OME-584)
  and forces `provider.require_parameters = true` on every OpenRouter call (OME-651), so the
  routing half of decision 11 needed no code; it is a declared deviation in the PR body.
- **Commits:** `70d7ca638` structured output; `c33b3b7e3` NaN headline; this ledger and one added
  test case in the closing commit.
- **Gates:** 3 new test files red on PR 3 (15 of 17 fail; the 2 that pass are the
  byte-identical guards, green on both by design), green here; 24 test files (the new 3 plus the
  judge, request-parameter, connector, Attempt-fold, scorer-adapter, single-shot, fingerprint and
  GDP.pdf Task suites) 614 passed; ruff, ruff format, pyright clean on the 8 touched files;
  12 of 12 hand mutants on the touched lines killed.
- **Deviations:** the mean over Attempts already left any failed Attempt out (only an empty
  answer counts as a wrong try), so the NaN half only names the failure; no new result state.
  Two things PR 5 must settle: GDP.pdf's dict Score needs Named Scores, and the mean fold
  refuses Named Scores today (`attempt_fold._first_partial_check` raises); and "an all-NaN
  Case is left out of the headline" holds only on a `coverage_declare` row (under `withhold` it
  counts 0, like any failed Case).

Owner-verify: a live GDP.pdf judge call through OpenRouter (paid) is not run; the gateway side is
pinned by the aigateway's own `response_format` and strict-routing tests.

## Review round, 7 Dec (PR #2220)

Ten review findings, all settled in commit `149c64686`:

- **Attempts the mean leaves out are counted.** `fold_case_attempts` writes
  `attempts_left_out_<failure code>` on the folded grade's metrics (mean fold only, never an empty
  answer, no key when the count is 0), and the run's tally adds them up over its graded Cases.
  A Case whose every Attempt failed carries no count: it has no grade, and the run already shows
  it as a failed Case in `failures` and coverage. Counting it too would need the shared result
  builder to hand the tally failed Cases and their Attempts, which the parked path drops.
- **A blank judge reply is the judge's failure.** `_raise_code` maps `JudgeReplyBlank` to
  `judge_reply_invalid` (owner, 7 Dec). This holds for every inspect-scored Benchmark, so the
  pre-existing `test_an_empty_judge_reply_fails_the_case_by_name` now asserts the new code.
  Still a deviation from Surge: the first blank ends a criterion's calls, where Surge would ask
  again; declared in `_raise_code`.
- **Strict decode.** `response_format_b64` is read with `strict_json`: deep nesting, `NaN` and a
  repeated key are refused by name.
- **The decode is not the judge's alone.** `model_params` is shared, so a Candidate expression
  can send `response_format_b64` too. Kept, said in the docstring, pinned by a connector test.
- **Which criterion never parsed.** The unparsed-judge failure keeps the scorer's own Score
  metadata on its evidence (Surge's `rubric_grades`).
- One name for the code (`JUDGE_REPLY_INVALID_CODE`); tests for a NaN outside the headline, the
  schema on a pass-seeded call, and Surge's 5 tries with and without `redraw_repeats`.

- **Gates:** on the previous head (`d1f80fbf0`) 8 of the new assertions fail and
  `test_attempt_fold.py` fails at import (its 5 new tests need `run_attempts_left_out`); 6 new
  tests pass on both by design (they pin behaviour that was untested), each killed by a mutant.
  Here: 489 passed across 26 test files (the 5 touched plus the mean-fold, judge, redraw, GDP.pdf
  Task, verdict-count, whole-run, parked-result, seed, egress, aggregation and router-parameter
  suites); ruff, ruff format, pyright clean on the 9 touched files; 12 of 12 hand mutants killed.
- **For PR 5:** the GDP.pdf row must set `JudgeSpec.redraw_repeats=True`, or Surge's tries 2 to
  5 read try 1's cached reply (`test_without_redraws_surges_five_tries_are_one_draw_read_five_times`).
