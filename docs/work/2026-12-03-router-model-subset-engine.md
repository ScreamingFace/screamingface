---
ticket: OME-2115
stack: screamingface-engine
status: in_progress
started: 2026-12-03
finished:
---

# Execute Model synthesis for a Router subset

## Changes

- Run only the selected Models. Verify their response panel and quorum before dispatching the admitted Model synthesizer.
- Publish one Router decision when the synthesis outcome and attempt evidence agree. Preserve existing single-selection and default outcomes.
- Keep the canonical URL4 fixtures byte-for-byte and check their digests in the Engine tests.

## Verification

- The Engine gate passed on CPython 3.12.9.
- Focused tests cover direct and inline execution, refusal before synthesis, and preservation of attempt evidence.
