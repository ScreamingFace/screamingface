# Contracts: Router entries — inline result and classifier catalog

Base `31c1158e8`. Path conventions, design citations and the strict-record rule are those of
[contracts.md](contracts.md).

## C13 — Inline entry, `router-answer.v1` and `sf.RouterAnswer` (Unit 6)

### Why an entry adapter

The design keeps entry adapters separate where their envelopes differ
(`engine/router-execution.md:36`) and requires the inline entry to return one typed answer or
terminal outcome with its routing evidence (`engine/routing-inputs.md:119-121`). A raw `GET /?q=`
run cannot: it has no recorder scope, so ADMIT refuses a Router there (C4), and its terminal error is
scrubbed: `_sanitized_error` (`rest/routes.py:90-131`) keeps only `permanent` for a Router code. The
inline entry is therefore one Engine adapter shaped like Candidate Invocation
(`world/candidate_adapter.py`).

### Engine entry

```text
/ensemble/router/v1/answer({input: <question>})!'<compiled router_N_block>'
```

- The SDK sends this one call as a URL4 expression in the existing authenticated `GET /?q=`
  lifecycle. It checks the final encoded request target before minting the capability (C16).
  It does not fall back to `POST /runs`. The intent is the C4 block; the adapter binds `input`
  (or, with C14, the prepared-question reader result) as C4's strict input document. The block
  alone turns success into `Q` or publishes a failed C5 record at phase `input`.
- The adapter opens one recorder scope, evaluates the block in the same world, and reads the one C5
  record JOIN published. It adds no completion logic of its own: every Router outcome, failures
  included, is completed by C4's failure-completion mechanism. When JOIN raised, the adapter catches
  that one `ResolutionError` and returns the envelope with `status: "failed"`; the record JOIN
  published is its only source.
- The adapter returns one `router-answer.v1` JSON document as the run's result text, for answered,
  abstained and Router-failed outcomes alike. Only failures outside the Router occurrence end the run
  with a terminal frame: a run definition set refusal before `url4_run` (C9); a run-file admission
  refusal re-raised unchanged by ADMIT (C4); an ADMIT membership refusal re-raised unchanged (C9);
  an adapter contract error; a published record missing; deadline, cancellation and other
  control-plane endings. Their code/message projection and preserved permanence continue through
  `_sanitized_error`; the blind-route refusal keeps public `intent_error`.
- An inline invocation has no Benchmark Case: use `case_key=""` and omit `X-AIGW-Case-Key`
  in capture and replay, including for a prepared question. Number logical calls from zero in
  the run-local tally per `(case_key, lane, digest)` at first send (C9); a resend keeps its slot.
  Do not derive a key from a run ID, question or input reference. Benchmark keys are unchanged.

### Envelope `router-answer.v1`

```text
{"contract": "router-answer.v1",
 "status": "answered" | "abstained" | "failed",
 "answer": str | null,
 "abstain_reason": str | null,
 "failure": {"phase": <C11 phase>, "code": str, "may_have_billed": bool} | null,
 "decision": <completed screamingface.router-decision.v1, C5>}
```

| `status` | `answer` | `abstain_reason` | `failure` |
|---|---|---|---|
| `answered` | `str` | `null` | `null` |
| `abstained` | `null` | `"no_selection"` iff `decision.outcome` is `no_selection`, else `decision.synthesis.reason` | `null` |
| `failed` | `null` | `null` | `decision.failure` plus `may_have_billed` |

- `status` always equals `decision.status`; every other combination is a decode error.
- Dispatch the decoder from the selected Client overload, then check the exact closed
  `contract="router-answer.v1"` and its `status` variant. Reject duplicate keys or a projection
  inconsistent with C5, including a failed envelope not matching `decision.failure`. An answered
  empty string is not an abstention. Deploy this reader before enabling the new writer.
- On failed `input` and `admit` envelopes, `decision.revision`, `decision.revision_scheme` and
  `decision.policy` are all null (C5). Other envelopes retain the admitted identity.
- `failure.code` is the failing operation's bounded code (a Router code, `aigateway_http_<status>`,
  `quorum_not_met`, `frozen_copy_miss`, ...) as data in an Engine-authored record. It is never a
  message, and `phase` never derives from it. A relayed upstream code cannot be a Router code (C11).
- `may_have_billed` is `false` only when every `Attempts` record in `decision`
  (`classifier_call`, each of `branches`, `synthesis`) has `possibly_billed` `false`, or no model call
  ran (phase `admit` or `input`, or a regex classifier with no branch). Otherwise it is `true`.

### SDK surface

```python
@overload
def route_answer(self, profile: str, input: str) -> RoutedAnswer: ...
@overload
def route_answer(
    self, profile: sf.Router, input: str, *, capture: bool = False, pinned_cache: str | None = None
) -> sf.RouterAnswer: ...
```

The design names the arguments `router` and `question` (`client/router-recipes.md`); the exact
Python signature keeps the pilot's parameter names (`profile`, `input`, pilot `client.py:517`), as
`classify(model, input)` (`client.py:543`) already does for `classifier_id, text`, so pilot keyword
calls keep working. `router=` and `question=` are not keywords and raise `TypeError`. A `str` keeps
the pilot mount and `RoutedAnswer` unchanged.
These signatures cover inline text. The C14 input leaf alone widens the Router overload to accept
`str | PreparedRouterQuestion`, subject to that leaf's approval and capability gate.

`capture` and `pinned_cache` belong to the Router overload only. A non-default mode on a string
profile or a wrongly typed mode argument is a `TypeError`. A noncanonical copy ID or both modes
at once is a `ValueError`. All are refused before any request. An exactly empty question (`""`)
is refused as `PlanningError` with code `invalid_request` and `details={"field": "input"}` before
discovery or execution. Nonempty questions, including whitespace-only questions, pass unchanged.

`sf.RouterAnswer` is the strict decoding of an `answered` or `abstained` envelope, and of nothing
else. The routing fields come from the envelope, which carries the selected Model IDs in its C5
record, so the decoder needs neither the authored Router nor a stored definition.

| Field | Type | Source |
|---|---|---|
| `status` | `Literal["answered", "abstained"]` | envelope |
| `answer` | `str \| None` | envelope |
| `abstain_reason` | `str \| None` | envelope |
| `route` | `Literal["selected", "default", "none"]` | `decision.outcome` (`no_selection` gives `"none"`) |
| `selected` | `tuple[tuple[str, str], ...]` | `(label, model)` per `decision.selected` entry; `()` when it is empty |
| `selected_model` | `str \| None` | for `select="one"` and `status` `answered`: `decision.selected[0].model` when `outcome` is `selected`, the `model` of the `branches` entry with `role` `default` when `outcome` is `default`; else `None` |
| `evidence` | typed C5 evidence | `decision.evidence` |
| `policy`, `reason` | typed | `decision` |
| `quorum`, `synthesis` | typed or `None` | `decision`, subset only |
| `revision`, `revision_scheme` | `str` | `decision` |
| `run_id` | `str \| None` | `None` for this GET entry; a Runs registry ID only when the execution has a corresponding registered Run |

This GET entry does not register a Run. Its event-stream identity is private to the lifecycle and
is not a public `run_id`. `RouterExecutionError` and `RouterResultError` also have `run_id: str | None`,
set to `None` for this entry. Do not promise lookup by ID for an unregistered execution.

Failure mapping inside the existing SDK error hierarchy:

| Case | Result | `may_have_billed` |
|---|---|---|
| Capability, shape, size or catalog refusal before execution | `PlanningError` or its `EngineCapabilityError` subtype, no run | `False` |
| Envelope `failed` | `RouterExecutionError(ExecutionError)` with `phase`, `code`, `run_id`, `may_have_billed` | envelope value |
| Terminal run failure without an envelope, received as a structured HTTP error | `ExecutionError` with the public HTTP diagnosis; no retry after execution starts | `True`, except for a confirmed no-call refusal |
| Terminal run failure without an envelope, read from an unconfirmed event stream (except the prepared `stopped` case in the next row) | Permanent `ExecutionError` with code `execution_failed`; the event's code and message are not exposed | `True` |
| A `stopped` terminal read from the event stream of a call that uses a prepared input (C14) | Permanent `ExecutionError` with code `cancelled`, the code of the pending GET's `409 cancelled`: for such a call the Engine appends the terminal only for its durable terminal decision. No HTTP status; the event's code and message are not exposed; never resent | `True` |
| Lost start acknowledgment, an Engine `503` with `code: start_unconfirmed` (C14), or an interrupted stream | Recover the existing call using the same capability. If its outcome cannot be established, raise `ExecutionError` with code `router_outcome_unknown` and `permanent=True`. Never resend the execution GET | `True` |
| Completed result fetch failure, or an envelope that fails strict decoding | `RouterResultError(ExecutionError)` with `run_id`, a stable fetch/decode code and `may_have_billed`; no rerun | `True` |

`may_have_billed` is an explicit boolean attribute only on `RouterExecutionError` and
`RouterResultError`. `PlanningError`, including its `EngineCapabilityError` subtype, and a plain
`ExecutionError` have no such attribute: the column above states how such a call counts, and the
error expresses it through its message and the call context. Callers must never treat an absent
`may_have_billed` attribute as `False`.

An interrupted stream has a 90 s reconnect budget per outage. For an
unconfirmed send, the SDK uses a separate 120 s first-run-frame deadline
during recovery. Neither is an overall deadline for an accepted execution.
A `503` with `code: start_unconfirmed` is an unconfirmed send. A structured `503` without that
code raises a permanent `ExecutionError` with no recovery and no resend, and `may_have_billed`
stays `True`: the missing code never proves that nothing started.

A `409` with `code: run_canceled` is a confirmed no-call refusal only on a call that uses a
prepared input (C14). There the Engine sends it only when the stop won before admission and before
any publish. The error states that the call did not run, the call counts as `may_have_billed`
`False` in the table above, and the GET is never resent. On any other call the same code can
follow a successful queue publish, so it keeps `may_have_billed` `True`. Any other `409` keeps
`True` too, including a refused duplicate execution GET.

The direct mount's status and retry table is not reused. Approve the exact SDK exports and
fetch/decode diagnostic code transitions with the public-surface snapshot before the SDK writer.

### Capture and pinned replay

| Mode | Additional request header | Capabilities required | SDK classifier catalog preflight |
|---|---|---|---|
| Ordinary | None | `router-v1` | Yes |
| `capture=True` | `X-Capture: true` | `router-v1` and `classify-frozen-copy-v1` | Yes |
| `pinned_cache=<id>` | `X-Replay-Frozen-Copy: <id>` | `router-v1` and `classify-frozen-copy-v1` | No |

Ordinary calls retain the Gateway's existing response cache policy. Capture and replay attach to
the same capability's event stream before the one execution GET. After reading a `200` response
body, the SDK has one 25.0 s monotonic budget for metadata and cleanup. It includes stopping and
joining the SDK reader, the remaining reads, at most one same-token reattach (including the
handshake and attach write), and closing the socket. Metadata validated before the cutoff is kept.
On the supported transport no SDK event reader remains active when the call returns. An accepted
or lost HTTP response recovers the existing execution; it never sends another execution GET.

The six-field HTTP envelope is unchanged. Capture status is read from the first run summary
carrying `capture.*` attributes. A confirmed complete copy contributes its canonical ID; a partial
copy contributes its reasons and its ID if one was opened. `RouterAnswer` and `RouterExecutionError`
expose this evidence as `pinned_cache`, `capture_status` and `capture_partial_reasons`. If uniform
capture evidence cannot be validated, the fields stay at `None`, `None` and `()`, respectively,
and an `EvaluationWarning` cannot replace either the answer or the original Router failure.

Replay must confirm the requested copy in the run summary. A confirmed answer or typed Router
failure carries only that copy ID, without capture status. Missing or invalid confirmation fails
with `replay_unsupported`; a confirmed HTTP refusal can instead report `frozen_copy_miss` or
`frozen_copy_unavailable`. Replay never falls back to a live provider call. An unconfirmed event
terminal is not evidence that an HTTP refusal occurred or that no provider call was made.

## C17 — Engine classifier catalog `GET /v1/classifiers` (Unit 5.2)

The design requires SDK whole-Recipe metadata preflight before submission
(`client/router-recipes.md:395-396`) and lets classifier metadata decide which input contract can
execute (`client/router-recipes.md:160-161`), but names no transport. The SDK talks only to the
Engine, and classifier metadata lives in the Gateway; the Engine serves model discovery
(`rest/catalog.py:116`) but no classifier catalog today. This is the transport:

```text
{"object": "list", "data": [{"id": str, "input_contracts": <C7 input_contracts>,
                             "limits": <C7 TextLimits | ChoiceLimits | null>}]}
```

- Same caller identity, credential handling and RFC 9457 problem mapping as `GET /v1/models`; it
  fetches a fresh Gateway list for each request with the existing selector refusal. Success and
  route-generated refusals carry `Cache-Control: private, no-store` and
  `Vary: X-Profile, X-User-Email`. There is no per-caller cache, cross-request coalescing, ETag or
  stale fallback. The list makes no inference or readiness call and reads no credential secret.
- Project the caller-visible Gateway rows to `id`, `input_contracts` and `limits` in their original
  order. No intersection with the Engine's chat routes, named profiles or admission overlay.
  Request identity encoding and bound the successful body during the read to 1,000,000 bytes
  inclusive, before JSON decoding. Unsupported content encoding, an oversized body or a malformed
  list envelope produces a fixed, sanitized 502 problem; do not truncate or return an empty
  success. Keep the existing authentication and timeout mappings.
- Rows are strict under C7: an unknown `input_contracts` value, a `limits.contract` other than
  `classifier-limits-v1`, a missing or unknown limit key, or a value outside `1..2147483647` makes that
  row unusable, and the SDK refuses a Router that needs it. A missing row means the classifier is
  not usable. `limits: null` is a valid row for a target that declares no limits: the classifier
  still serves direct scalar classification, and ADMIT and the SDK preflight refuse a Router that
  needs it. Omit unusable rows and all rows with a duplicate classifier ID.
- ADMIT independently reads caller-scoped details for the requested classifier and checks its
  identity, C7 metadata and Connection access. The SDK's list is preflight metadata, not
  authorization. The actual dispatch is still authorized by the Gateway.
- Covered by `router-v1` (C12); the SDK reads it only after the capability check.
