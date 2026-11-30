---
ticket: OME-2066
stack: screamingface-engine
status: done
started: 2026-11-29
finished: 2026-11-29
---

# router-run-file-admission — Router ADMIT admits the run's files for its own Models

## Intent

A url4 run's files are admitted once per run, before any model call (OME-1809): the run check
reads the model routes the run's url4 text names and refuses a file a reached model cannot take.
A Router occurrence whose block is not literal in that text — composed at run time from text
parts, or reached through an encoded subrequest — names no route the check can see, so its
selector, candidates, default or Model synthesizer could receive a file they cannot read. This is
reachable today through `/benchmarks/candidate` with a recipe built from `$p1$p2`.

Router ADMIT already parses the definition and knows every chat Model the occurrence can call.
After the run's own check, ADMIT hands those Model IDs to the same run-file admission, which
checks any the run check did not cover, against the same one model-list read. A refusal is the
run check's permanent `intent_error`, before any classifier or model POST, accounting or JOIN.
A scoring classifier is not a chat recipient and is not checked.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/world/router_admit.py`: `admit` takes an
  optional `model_files(models)` port, awaited after `files()` with the canonical IDs of
  `_models(definition)` (selector, candidates, default, Model synthesizer).
- `apps/screamingface-engine/src/screamingface_engine/world/gateway_endpoints.py`: the ADMIT
  adapter passes a `model_files` closure over `admit_run_files(..., models)`.
- `apps/screamingface-engine/src/screamingface_engine/world/connector.py`: `admit_run_files`
  forwards an optional `models` set.
- `apps/screamingface-engine/src/screamingface_engine/benchmarks/picture_admission.py`: the run
  holder keeps the routes its check covered and one shared, shielded model-list read;
  `admit_run_attachments(..., models=)` checks the named routes the run check did not cover.
- New `apps/screamingface-engine/tests/unit/test_router_run_files.py`.
- This ledger.

No schema, migration, dependency, lockfile, capability or wire change. Prior tests unchanged;
the three direct `admit(ports, call, files)` call sites keep their arity.

## Test plan

RED first, on a real Gateway world with the Router runtime and a scripted Gateway:

- `/benchmarks/candidate` with a Router block composed from `$p1$p2`, a PNG and a text-only
  model list: answered today with an image chat POST; must refuse permanent `intent_error`
  with 0 POST, 0 accounting, 0 JOIN.
- At the ADMIT seam (a run whose url4 text names no model route): fixed, LLM and regex
  definitions refuse the same way.
- Each chat role alone text-only (LLM selector, one candidate, the default, a Model synthesizer
  on an admitted subset definition) refuses; a text-only scoring classifier with vision chat
  Models answers.
- PDF with a Model lacking `pdf`: the PDF sentence, 0 POST.
- One model-list read: a hidden Router; a visible model route plus a hidden Router; two
  concurrent hidden Routers; cancelling one waiter keeps the shared read for the other.
- A canonical `:` Model ID is matched through its `~` route.
- The run check's refusal stays first: the same exception object reaches every waiter.
- Controls: no files and a text attachment read no list; vision-capable roles answer unchanged.

## Acceptance

- Every row above passes on Python 3.12 and 3.13; the prior run-attachment, Router ADMIT and
  Router runtime tests pass unchanged.
- `run_gates.py screamingface-engine` and `run_gates.py repo` are green.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, six paths: `world/router_admit.py`, `world/gateway_endpoints.py`,
  `world/connector.py`, `benchmarks/picture_admission.py`, the new
  `tests/unit/test_router_run_files.py` (24 cases) and this ledger. No other file changed.
- **Commits:** none yet; the change is an uncommitted candidate for review.
- **Gates:** RED first: on the unchanged code 21 of the 24 new cases failed (the composed
  Candidate and every hidden-Router row answered with an image chat POST; the new ports did not
  exist) and the 3 controls passed. GREEN: 24 of 24. `run_gates.py screamingface-engine` green on
  Python 3.13.11 (full suite 13599 passed, 577 skipped, coverage 96.59%); the same gate commands
  green on Python 3.12.9 (13598 passed, 578 skipped, coverage 96.58%; ruff, format, pyright and
  layering clean). `run_gates.py repo` green on Python 3.13; its six scripts also pass on 3.12.
- **Deviations:** the test file is 353 lines (within the 450-line limit). `picture_admission.py`
  was already over 450 lines (535) and grows to 546 within its own responsibility, the run's one
  file admission. The Router answer route is not on this base, so its source, subrequest and
  split entry forms are covered here by the Candidate split form and by the ADMIT seam (a run text
  that names no model); they are re-checked when that route lands on top of this change. Not
  changed here: a recipe composed at run time with plain model steps and no Router is still left
  to the Gateway's own refusal, as the run check documents.
