---
ticket: OME-2180
stack: screamingface-engine
status: in_progress
started: 2026-12-10
finished:
---

# Standalone Router chat completions

## Intent

Allow a canonical standalone Router to run through `/v1/chat/completions` when `router-v1` is available. Preserve ordinary chat and tool handling and align CC-S13 with Engine admission.

## Planned changes

- Update Engine chat root validation, dispatch, and Router declaration admission.
- Add focused tests for canonical Router forms, ordinary chat, streaming, and refused submissions.
- Update the chat completion specification and add the issue mirror.

## Test plan

- Verify single-select, Model-synthesized subsets, and numeric-quorum Vote.
- Verify answered, abstained, failed, and streamed completions with a fake Gateway.
- Verify invalid roots, unavailable capabilities, multiple declarations, and tool requests are refused before work starts.
- Run the Engine formatting, lint, type, layering, append-only, and test checks.

## Acceptance

One valid standalone Router declaration runs without tools where the capability is advertised. Withdrawing the capability prevents standalone Router admission. Ordinary final forms and deployment configuration remain unchanged.

## Outcome

- Actual files: four Engine source files, three new Engine test files, the chat completion specification, and the issue mirror.
- The standalone cases exercised a loopback Engine with a fake Gateway. A withdrawn capability did not write inputs or send provider requests.
- The standard Engine lint, format, type, and layering checks passed. The Python 3.12 and 3.13 suites passed 15,077 and 15,078 tests respectively, with zero failures. The focused chat suite passed 304 tests.
- No dependencies or lockfiles changed. The optional Inspect suite was outside the local test configuration.
