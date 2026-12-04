---
ticket: OME-2119
stack: screamingface
status: in_progress
started: 2026-12-04
finished:
---

# Decode the inline Router answer in the SDK

## Intent

Add a private reader for `router-answer.v1` so the SDK can validate the result before exposing it through the public inline call.

## Changes

- Validate the envelope and reuse the existing Router decision validator. Preserve empty answers, abstentions, and failure evidence.
- Add tests for malformed results and their billing indicators. The public API and dependencies stay unchanged.

## Verification

- The reader's 65 tests passed on Python 3.12 and 3.13.
- The full SDK gate passed on Python 3.12.9.
