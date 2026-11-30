---
ticket: OME-2070
stack: screamingface-engine
status: done
started: 2026-11-30
finished: 2026-11-30
---

# engine-router-member — dormant Engine Router member read (C18 member slot)

## Intent

Add the dormant Engine half of the Unit 7 member slot (C18): a Router step route
`/ensemble/router/v1/member?binding=router_N`, whose context is the lexical `$router_N_block`
result and whose intent is empty. It reads the one completed C5 record the occurrence's JOIN
published in the innermost live operation capture and projects it as a member list: an answered
record gives compact JSON `[answer]` (`[""]` included), an abstention gives `[]`, and a failed
record re-raises its recorded failure code as a transient error. Every invalid invocation, identity
or context is a permanent `benchmark_contract_error`, never a successful empty list. The read makes
no provider call and writes no operation, provenance, attempt, usage or accounting record.

The read fails closed on a malformed scope: a call whose record field holds anything but a
completed C5 record (a DECIDE draft, a mapping, any other object, a look-alike with the same
attributes), a JOIN whose params repeat the binding key, and a record whose status is none of the
three C5 statuses are each a permanent `benchmark_contract_error`, refused before any field of
such a value is read.

Dormant means unadvertised and reachable: no capability, SDK writer, placement admission or report
change. The route only answers a request that names it.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/world/router_member.py` (new, url4-free):
  the pure `member(StepCall) -> str` read. It reuses `step_binding` and `benchmark_contract_error`
  and adds the empty-intent and live-scope checks. It refuses a scope in which any call's record
  field is set to something other than a completed C5 record. It selects, in the innermost scope
  only, the union of calls whose path is JOIN and whose params contain the pair
  `binding=router_N` (extra or repeated params included) or whose completed record names
  `router_N`, and requires exactly one. That call must
  have the JOIN path, exactly the param `binding=router_N`, a record with the same binding and no
  provider accounting, signal accounting, reply logprobs, combine, Gate decision or pending
  evidence. The context must equal the recorded output byte for byte, with no size cap of its own.
  An abstained or failed record must carry the output `""`; a failed one re-raises
  `RunnerRequestError(code=<recorded code>, permanent=False)`; any other status is refused.
- `apps/screamingface-engine/src/screamingface_engine/world/router_steps.py`: the
  `ROUTER_MEMBER_ROUTE` constant, its export and module prose.
- `apps/screamingface-engine/src/screamingface_engine/world/gateway_endpoints.py`: the member
  row in the existing Router `steps` tuple, so it shares the taken-route check and the
  `RunnerRequestError` conversion; module and function docstrings.
- `apps/screamingface-engine/tests/unit/test_router_member.py` (new).
- This ledger.

No prior test, test support module, fixture, manifest, url4, dependency, lock, capability, report,
SDK, activation or deployment change. `tests/unit/test_url4_executor.py` stays unchanged: the new
module imports no url4 module.

## Test plan

RED first on the base, where the route answers `endpoint_not_found` and the module does not
import.

- **Route.** The real world answers the member route; on the base it is permanent
  `endpoint_not_found` with zero Gateway requests. The route is served once, beside the Router
  steps and not as a direct mount; a declared model at its path fails composition naming it.
- **Real blocks.** Hand-authored C4 blocks run on the real url4 executor: scoring fixed, regex
  select-one, regex default, regex `no_selection`, LLM select-one and an answered `""`. A member
  read in the same capture returns `[answer]` or `[]` and leaves every sink unchanged. In the
  rendered form `router_1_member:0.0:/ensemble/router/v1/member?binding=router_1&q=(...)!''`,
  over `$router_1_block`, it adds no Gateway request and no operation call. A JOIN that failed on
  a classifier 403 or a candidate 403 propagates before the read; read directly in the same scope,
  its record re-raises the stored code with `permanent=False`.
- **Synthetic records.** Answered `Paris`, `""`, whitespace, JSON-looking, newline and Unicode
  text and a text over 1 MiB each give `[text]`. Abstained `no_selection` and an abstained subset
  vote give `[]`. Failed records at `input`, `admit`, `classify`, `decide`, `generate`, `default`
  and `synthesize` re-raise their code with `permanent=False`.
- **Refusals** (`benchmark_contract_error`, permanent): no capture scope; a missing, extra or
  malformed binding (`router_0`, `router_01`, `router_`, `model_1`, `ROUTER_1`, `""`); a
  nonempty intent (`go`, a space); no record; a record for another Router only; two JOINs; a valid
  JOIN beside a wrong-path record, an extra-param JOIN, a JOIN with no record or a JOIN whose
  record names another Router; a sole call with the wrong path, extra params or a wrong record
  binding; each of the six evidence fields set; a nonempty abstained or failed output; a context
  that differs from the output (`Lyon` for `Paris`, `""` for `Paris`, a space for `""`).
- **Malformed scope** (`benchmark_contract_error`, permanent, never an `AttributeError` and never
  an answer): a DECIDE draft, a mapping, a plain object or a look-alike with `router` and `status`
  attributes as the record of the JOIN call, or as the record of an unrelated call beside a valid
  JOIN; a JOIN whose params repeat `binding` with another Router after this one, beside a valid
  JOIN; a sole JOIN that repeats its binding; a record copied with an unknown status and a
  failure.
- **Scope.** A JOIN in an outer scope is invisible from a nested isolated or non-isolated scope;
  a read after the scope ended is refused; a late task from an ended nested scope is refused; two
  concurrent tasks each read only their own record.
- **No effects.** Every read leaves the Gateway requests, the innermost operation calls, attempt
  facts, request accounting and the innermost provenance channel (facts, call outcomes, ambiguity,
  step documents, claims) unchanged.

## Acceptance

- The focused suite is green, and the unchanged Router suites (`test_router_*.py`,
  `test_url4_executor.py`) stay green.
- `run_gates.py screamingface-engine` and `run_gates.py repo` are green on Python 3.13 and 3.12.
- Each new file is at most 450 lines.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, five paths: the new `world/router_member.py` (109 lines),
  `world/router_steps.py` (the route constant, its export and module prose),
  `world/gateway_endpoints.py` (the member row in the Router `steps` tuple and the docstrings),
  the new `tests/unit/test_router_member.py` (448 lines, 83 cases) and this ledger. No other file
  changed.
- **Commits:** none yet; the change is an uncommitted candidate for review.
- **Gates:** RED first: on the base the test module does not import
  (`screamingface_engine.world.router_member` is missing), and the base world answers the member
  route with a permanent `endpoint_not_found` and zero Gateway requests. The fail-closed rows were
  then RED against the first version of the read: a draft, a mapping or a plain object as a record
  raised `AttributeError`, a look-alike record and a valid JOIN beside a repeated binding returned
  `["Paris"]`, and an unknown status re-raised a transient failure. GREEN: 83 of 83 on Python
  3.12.9 and 3.13.11; the unchanged Router suites with the new file give 1280 passed. Each of 26
  broken variants of the read fails at least one case: always `[]`, always `[""]`, no context
  check, a lookup by fingerprint only, by record only or by binding param without the JOIN route,
  the latest call, each of the six evidence fields ignored, a nonempty abstention or failure
  accepted, a permanent re-raise, the outer recorder, a recorded operation, a claimed provenance
  step, no intent check, no failure check, an unregistered route, no record type check, a type
  check on the JOIN call only, the binding read through a mapping and no status check.
  `run_gates.py screamingface-engine` green on Python 3.13.11 (the same commands: 13790 passed,
  577 skipped, coverage 96.62%); the same gate commands green on Python 3.12.9 (13789 passed, 578
  skipped, coverage 96.62%; ruff, format, pyright and layering clean). `run_gates.py repo` green.
- **Deviations:** none in scope. The no-effect test reads the innermost provenance channel through
  its private name, because no public reader lists a scope's call outcomes, step documents or
  claims.
