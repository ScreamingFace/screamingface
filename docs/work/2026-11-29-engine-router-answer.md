---
ticket: OME-2061
stack: screamingface-engine
status: in_progress
started: 2026-11-29
finished:
---

# engine-router-answer — dormant Engine C13 inline Router answer

## Intent

Add the dormant Engine half of Unit 6 C13: an inline entry route `/ensemble/router/v1/answer` that
binds the strict C4 input document `{"input": <question>}`, evaluates the Router block it receives
as its intent in an isolated operation capture, reads the one completed C5 record its JOIN
published, and returns the closed six-key answer envelope (`contract`, `status`, `answer`,
`abstain_reason`, `failure`, `decision`). It refuses an ambient Benchmark Case or Attempt before any
I/O. No capability, SDK writer, replay or capture behavior changes: replay stays with the C9 reader
and its existing tests, and a scoring Router under a capture scope stays refused by ADMIT.

This change sits on OME-2066, where Router ADMIT admits the run's files for every chat Model of
its occurrence. Every form of the inline entry therefore gets the same file admission: the C13
source shape, an exact url4 subrequest whose block is percent-encoded, and an intent composed at
run time from text parts.

Dormant means unadvertised and reachable, but fully admitted: a capability is a client
compatibility signal, not authorization.

## Scope

- `apps/screamingface-engine/src/screamingface_engine/world/router_answer.py` (new, url4-free):
  pre-checks V1-V5, the isolated capture, the JOIN record cardinality/path/binding/output
  agreement, and the envelope projection (`may_have_billed`, abstain reason).
- `apps/screamingface-engine/src/screamingface_engine/world/router_steps.py`: the
  `ROUTER_ANSWER_ROUTE` constant and its export only.
- `apps/screamingface-engine/src/screamingface_engine/world/gateway_endpoints.py`: the evaluate
  port over the world node and the sixth Router route under the same taken-route check, beside the
  ADMIT handler and its `model_files` port. The port turns into data, holding the original error,
  only the non-control-plane `ResolutionError` that the block's JOIN raised; everything else
  propagates. The proof is the error's identity: the existing Router step conversion seam records
  the route of each error it raises, so an equal failure code is never taken as the JOIN's.
- `apps/screamingface-engine/tests/unit/test_router_answer.py` (new).
- This ledger.

No prior test, test support module, config, capability, factory, executor, admission, dependency,
lock, SDK or Gateway change.

## Test plan

RED first on the base, where the route is `endpoint_not_found` and the module does not import.

- **Route.** Served beside the five steps and not a direct mount; a declared `[data]` mount at the
  path fails composition naming it.
- **Answers.** The C13 source shape through `url4_run`; fixed, LLM, regex default, regex
  `no_selection` and answered `""` (answered, not abstained); only the selected model chats.
- **Failures.** Admit, classify 403 and generate 403 give failed envelopes with
  `may_have_billed` false/true/true; a real capture scope refuses a scoring Router at admit with
  zero Gateway requests.
- **Pre-checks.** Non-JSON, array, duplicate key, extra key, non-string input, the inline
  `{"failed":...}`, oversize context, any param and a blank intent; an ambient Case key, grading
  Case or Attempt. Each is `benchmark_contract_error` with zero requests.
- **Run files.** A PNG with a text-only model list, for the fixed, LLM and regex definitions, through
  three forms: the C13 source shape, an exact subrequest and a split intent composed at run time.
  Each is a permanent `intent_error` whose full text is equal across the three forms, after GET
  reads only (one of them the model list), with no POST, no accounting and no JOIN record. With a
  vision-capable list, each form answers after exactly one model-list read, its last POST carries
  the picture, and the three forms end alike to the byte.
- **Exits.** A zero-record failure re-raises the same error object; a selected subset is refused
  after exactly one selector POST and one accounting entry, with no JOIN; a control-plane ending
  propagates unchanged; a non-Router block, a text/path/binding mismatch, two records or a
  disagreeing record is `benchmark_contract_error`.
- **JOIN origin.** After an `;optional` Router JOIN has failed with a 403, a later endpoint ends the
  block with a different error of the same code: in all three forms the call ends with that later
  error itself, after one chat, and the JOIN record keeps its classify failure. At the port, only
  the error the JOIN route's conversion raised becomes data; an unmarked error and one raised at
  another Router route, both with the same code, propagate.
- **Isolation and projection.** An outer operation capture sees no call while run accounting still
  does; exact document binding; exact envelopes for input/admit/classify/synthesize/subset
  abstention records.

## Acceptance

- Focused suite green; the unchanged Router suites (`test_router_*.py`, `test_url4_executor.py`,
  `test_classification_world.py`, `test_routing_world.py`, `test_direct_mount_descriptors.py`)
  green.
- `run_gates.py screamingface-engine` green on Python 3.13 and 3.12; `run_gates.py repo` green;
  append-only check against the base green.
- `router_answer.py` at most 200 lines; the test at most 450 lines.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, five paths: the new `world/router_answer.py`, `world/router_steps.py`
  (the route constant and its export), `world/gateway_endpoints.py`, the new
  `tests/unit/test_router_answer.py` (450 lines, 72 cases) and this ledger. No other file changed.
- **Commits:** none yet; the change is an uncommitted candidate for review.
- **Gates:** RED first: on the base the test module does not import
  (`screamingface_engine.world.router_answer` is missing). Against the same change without the
  OME-2066 file admission, the six run-file cases fail (the exact subrequest and the split form
  answer and send the picture in a chat POST; with a vision list they read the model list zero
  times) and the other 61 pass. JOIN origin: under the earlier port rule (every non-control-plane
  `ResolutionError` became data), the equal-code case returns the classify failed envelope instead
  of the later error in all three forms, and the `unmarked` and `other-route` port rows become
  data: 5 failed, 67 passed. A port that accepted any recorded route fails `other-route` alone.
  GREEN: 72 of 72 on Python 3.12.9 and 3.13.11, and the unchanged Router suites green on both
  (1197 passed, the OME-2066 run-file tests among them). `run_gates.py screamingface-engine` green
  on Python 3.13.11 (the same commands: 13671 passed, 577 skipped, coverage 96.61%); the same gate
  commands green on Python 3.12.9 (13670 passed, 578 skipped, coverage 96.61%; ruff, format,
  pyright and layering clean). `run_gates.py repo` green.
- **Deviations:** the product code is the reviewed change plus the JOIN-origin proof: the Router
  step conversion seam in `gateway_endpoints.py` records the route of each error it raises, the
  evaluate port requires the JOIN route, and the `Failed` docstring in `router_answer.py` says
  so. `gateway_endpoints.py` takes the reviewed change beside the ADMIT `model_files` port through
  a conflict-free three-way merge. One reviewed port case changes its input: the `router-failure`
  row now holds the error the JOIN route's conversion raised, and the earlier unmarked
  `ResolutionError` with the same code becomes the `unmarked` row, which now propagates. To keep
  the test at 450 lines after the run-file case widened to three forms and gained a vision
  control, the test was compacted mechanically: the four parametrize tables open on one line and
  use a hanging indent (rows, ids and values unchanged), the `_answer` signature is laid out by
  hand under `# fmt: skip`, and `_answer` takes `form` (`subrequest`, `source`, `split`) instead
  of `source: bool`, with the same case ids. The single run-file case becomes
  `test_a_run_file_is_admitted_alike_in_every_entry_form` (six cases) and keeps its assertions: a
  `ResolutionError`, permanent `intent_error`, GET calls only and no JOIN record. To fit the five
  JOIN-origin cases in the same 450 lines, no case or assertion was dropped: `_refused` takes the
  expected code, so the foreign-error test keeps its two assertions through it; the port test's
  fake node is an `AsyncMock` and its comment now lives in the port's docstring; `_failed` and the
  `_answer` `with` header are laid out by hand under `# fmt: skip`; and the blank lines between
  arrange, act and assert were removed in six tests. None of these layout changes alters a
  syntax tree: against the previous test, only the imports, `_refused`, the foreign-error test and
  the port test differ, besides the new cases.
