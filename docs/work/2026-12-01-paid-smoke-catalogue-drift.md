---
ticket: OME-2096
stack: screamingface
status: done
started: 2026-12-01
finished: 2026-12-01
---

# paid-smoke-catalogue-drift — get the paid smoke green again after OpenRouter's catalogue started listing two more parameters

## Intent

The paid Benchmark smoke fails on `main` (run 46635339913, 2026-12-01) with no code change on
our side since the last green press (2026-11-25, `e4272b1d5`). OpenRouter's public model
catalogue now lists `reasoning_effort` (249 of 472 models) and `logprobs` (161) as per-model
parameter names. The Gateway reads the catalogue closed-world: once any model lists a name,
a model that omits it is marked `unsupported`, and the SDK's free parameter check refuses
the call before any spend.

Two things in the paid lane relied on the catalogue saying nothing about those names:

1. The Fusion panel's reasoning member, `openrouter/qwen/qwen3.7-flash`, sends
   `reasoning_effort="low"`. Its catalogue row lists `reasoning` only, so every board is
   refused with `Parameter 'reasoning_effort' is not supported by the provider`.
2. `test_uncatalogued_refusing_model_fails_logprobs_unsupported` needs a model the catalogue
   does not mark as refusing `logprobs` but which refuses them when called (it used
   `openrouter/anthropic/claude-haiku-4.5`). The catalogue now marks haiku `unsupported`, so
   the SDK refuses first and the run never starts.

## Planned changes

- `packages/screamingface/tests/paid/_panel.py`: the reasoning member becomes
  `openrouter/deepseek/deepseek-v4-flash` (owner's choice; already a Gateway seed; its
  catalogue row lists `reasoning_effort`). It keeps `reasoning_effort="low"` and the 65536 cap.
- `packages/screamingface/tests/paid/test_panel_models.py`: the two pin tests follow the new
  member and are renamed from "qwen" to "reasoning member".
- `packages/screamingface/tests/paid/test_signal_sources_paid.py`: delete the live refusal
  test and its model constant (owner's decision, 2026-12-01).

## Test plan

- No new test: this unit re-pins a roster and removes one test.
- `tests/paid/test_panel_models.py` (free, no key, no model call) must pass with the new
  member: seeded in the Gateway, the only call with `reasoning_effort`, the only call at 65536.

## Acceptance

- The free pin tests pass.
- One paid smoke press on this branch is green (owner's press).

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned.
- **Commits:** `7c8915af7` fix(screamingface): re-pin the paid smoke's reasoning member and drop the live logprobs refusal test, plus the docs commit that closes this ledger.
- **Gates:** `tests/paid/test_panel_models.py` 5 passed (free, run with the paid fence open on that one file); ruff check, ruff format and pyright clean on the three touched files.
- **Owner-verify:** one paid smoke press on this branch.
- **Deviations:**
  - Two pre-existing tests were renamed and edited, and one was deleted. Owner approved both
    on 2026-12-01 ("use deepseek/deepseek-v4-flash", "logprobs test -- delete it then").
  - What the deleted test covered that nothing else does: that OpenRouter's real refusal
    still has the shape the Gateway detector expects. The mapping itself stays covered for free
    by `apps/screamingface-engine/tests/unit/test_logprobs_unsupported_mapping.py` and
    `apps/aigateway/tests/unit/openrouter/test_openrouter_parameter_refusal_code.py`.
  - Not verified: that `reasoning_effort="low"` bounds deepseek-v4-flash's thinking on the
    lab_bench cloning Cases. Two uncapped deepseek-v4-flash members ran out of tokens on 4 of
    48 Cases in an earlier press; only a paid press shows whether "low" plus 65536 holds.
