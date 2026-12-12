---
ticket: OME-2185
stack: screamingface-engine
status: done
started: 2026-12-10
finished: 2026-12-10
---

# Failed Router Case provenance

## Intent

Retain the completed Router decision and recorded operation outputs when its JOIN
ends a benchmark Case or Attempt. Keep the existing failure, refusal, and scoring
semantics. This implements the C11/C15 report behavior planned for Unit 6.

## Planned changes

Paths are relative to `apps/screamingface-engine/`.

- `src/screamingface_engine/benchmarks/failed_router_operations.py`
- `src/screamingface_engine/benchmarks/invocation.py`
- `src/screamingface_engine/benchmarks/result_builder.py`
- `src/screamingface_engine/runner/operation_capture.py`
- `src/screamingface_engine/world/candidate_adapter.py`
- `src/screamingface_engine/world/gateway_endpoints.py`
- `src/screamingface_engine/world/router_error_origin.py`
- `tests/unit/test_failed_router_operations_carrier.py`
- `tests/unit/test_router_failed_case_evidence.py`
- `tests/unit/test_router_failed_case_provenance.py`
- `tests/unit/test_router_error_origin.py`

## Test plan

- Reproduce missing failed-Case evidence before wiring the carrier.
- Check exact JOIN exception identity, Case and Attempt isolation, lost evidence
  on attribution error, and refusal without a model outcome.
- Exercise the weak registry's lifetime, unsupported keys and rebuilt errors.
- Re-run chat, inline Router and declaration regressions, and the attribution
  tests for recorded subset members, including failed-subset composition.
- Run the Engine gates offline on Python 3.12 and 3.13 and verify the
  regression suite detects each targeted mutation.

## Acceptance

- A failed terminal JOIN retains its completed record and eligible operations
  without changing the prior error. An absorbed optional JOIN or later
  equal-code error cannot cause retention.
- The same report includes recorded member calls and omits unopened members.
- The landed member writer, chat behavior, and URL4 import boundary retain
  their existing contracts.

## Outcome

- **Actual files:** the eleven Engine paths listed above on base
  `a8934038e8b270d43bbbb11b7dd968d70a8ab111`, and this ledger. All seven
  carried source and test files match their reviewed postimages. The new
  origin registry has one writer and two readers; the landed attribution
  code and existing tests keep their base bytes.
- **Commits:** none; the verified change remains local and unstaged.
- **Gates:** the original failed-Case evidence check showed 12 expected
  failures and 12 passing controls before wiring. After implementation,
  469 focused tests passed on each of Python 3.12.9 and 3.13.3. All
  23 mutation controls per interpreter produced the expected failures.
  The dependency lock check and full no-extras Engine quality gates
  passed on both interpreters.
- **Deviations:** none in source or test scope. The four exact subset
  membership checks ran in the private verification export alongside
  the committed member-report tests; the probe is not part of this patch.
