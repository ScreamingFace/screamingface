"""The run mode's `Executor` port implementation: drives one url4 run over the real engine
(`url4.dag.run`) and bridges its synchronous `url4.observe` callback events into the async
`url4.streaming.protocol` wire frames the run publishes over NATS.

This module imports the url4 ENGINE and, since prd/01 F1, shares that allowance with the
shared world package (`world.connector`, `world.factory`, and the candidate/corrective
installers). `World` and `WorldFactory` are defined in `world.factory`, and every caller —
`runner.main` included — imports them from there. `tests/unit/test_url4_executor.py` pins that
allowance over the whole distribution, control plane included.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, cast

from screamingface_engine import job_env
from screamingface_engine.artifacts import (
    ArtifactWriter,
    ResultDelivery,
    allowed_result_bytes,
    decide_result_delivery,
    result_too_large_message,
)
from screamingface_engine.artifacts.run_results import (
    RESULT_STORE_MISSING,
    RESULT_STORE_UNAVAILABLE,
    ResultSink,
    RunResultStoreUnavailable,
)
from screamingface_engine.artifacts.spool import (
    ResultSpool,
    UnredeemedResultReference,
    bound_result_spool,
)
from screamingface_engine.benchmarks.picture_admission import run_expression_scope
from screamingface_engine.benchmarks.registry import served_routes
from screamingface_engine.candidate_record import RUN_SUMMARY_INVALID, bound_refusal
from screamingface_engine.capture_outcomes import CaptureTally, capture_outcomes
from screamingface_engine.chat.result import CHAT_RESULT_MEDIA_TYPE
from screamingface_engine.job_env import RunShape
from screamingface_engine.observations import bridge_loss_attributes
from screamingface_engine.request_scope import (
    RequestScope,
    RequestScopeError,
    current_scope,
    request_scope,
)
from screamingface_engine.runner.cache_counters import RunCacheCounters, SavedCostTotals
from screamingface_engine.runner.summary import RunOutcome, RunSummary
from screamingface_engine.trace_scope import bind_node_span, run_trace_scope
from screamingface_engine.world.accounting import PRICING_VERSION, UNPRICED, accumulate
from screamingface_engine.world.attachment_parts import BlobReader
from screamingface_engine.world.case_file_refs import run_case_files
from screamingface_engine.world.chat_turn import dispatch_chat_turn
from screamingface_engine.world.connector import (
    key_refusal_as_url4_error,
    open_frozen_copy,
    seal_frozen_copy,
)
from screamingface_engine.world.factory import WorldFactory, direct_mount_paths
from screamingface_engine.world.gateway_endpoints import (
    evaluate_port,
    prepared_question_plan,
    run_declarations,
)
from screamingface_engine.world.refused_key_stop import refused_key_scope
from screamingface_engine.world.router_definition_set import (
    DefinitionSet,
    bind_declarations,
)
from screamingface_engine.world.router_prepared_input import (
    PreparedInputContext,
    PreparedInputError,
)
from screamingface_engine.world.router_prepared_run import (
    PreparedQuestion,
    QuestionPlan,
    open_prepared_inputs,
)
from screamingface_engine.world.router_replay_manifest import check_replay_manifest
from url4.core.errors import ErrorCode, ResolutionError
from url4.dag import DagNode, refuse_remote_nodes
from url4.dag import run as url4_run
from url4.io.layer import IOLayer
from url4.observe import (
    Log,
    ModelResponse,
    NodeFinished,
    NodeStarted,
    ObservationEvent,
    RunStarted,
    Usage,
)
from url4.peer import dispatch_direct
from url4.peer.server import Url4Node
from url4.streaming.interfaces import Completed, ExecStep, Executor, SpanRef, TraceContext, Traced
from url4.streaming.protocol import (
    SEVERITY_NUMBER,
    CostUsageData,
    LogData,
    ResultData,
    Severity,
    SpanData,
    TokenUsage,
)
from url4.streaming.protocol.signals import ResultArtifact
from url4.streaming.protocol.taxonomy import CostBreakdown

_logger = logging.getLogger(__name__)

BRIDGE_HIGH_WATER = "bridge.high_water"
BRIDGE_SOFT_CAP = "bridge.soft_cap"
"""Attribute keys for the bridge's closing diagnostic.

Named as one `bridge.*` family, exactly as `RunCacheCounters` names its `cache.*` keys, so a
reader finds the pair by prefix. The soft cap travels WITH the mark because the mark alone is
uninterpretable — 3000 is alarming against a cap of 1024 and impossible against 8192.
"""

EVENT_SIZE_ESTIMATE_BYTES = 512
"""The per-event cost the bridge's memory budget is divided by to get its hard cap.

Deliberately about DOUBLE the largest measured event (278 B, OME-906), so the real ceiling
stays under the budget rather than over it. `sys.getsizeof` per event on the hot path would
cost more than the bound is worth; the estimate only has to be the right order of magnitude.
"""


class BridgeOverflowError(RuntimeError):
    """Raised by `_Bridge.on_event` when the backlog still exceeds the cap derived from the
    bridge's memory budget after the eviction policy has run — eviction only removes a `Log`
    when one happens to be buffered, so a backlog of non-Log events grows unchecked to the
    budget cap.

    The message separates the two shapes a full buffer can take: a drain count above zero
    means ONE DAG burst outran the budget (the engine gathers over `deps` unbounded and emits
    each node's events before it awaits anything, so a wide fan-in lands in a single
    event-loop slice); a drain count of zero means the consumer never ran at all.
    """


class _Bridge:
    """A bounded async event queue between the engine's synchronous `url4.observe` callback
    and the async streaming loop draining it.

    At either capacity limit, an incoming `Log` is dropped outright, while
    an incoming non-Log event instead evicts the oldest buffered `Log` to make room (or, if no
    `Log` is buffered, evicts nothing and the buffer grows toward the hard cap) — since a `Log`
    is the only event kind safe to lose without corrupting the run's span/cost accounting.
    Only past the hard cap does it give up and raise `BridgeOverflowError`.

    The HARD cap is not a count of events: it is `memory_budget // EVENT_SIZE_ESTIMATE_BYTES`,
    so an operator bounds what the backlog may COST in bytes, not how wide a DAG may be —
    the count-derived cap was a ceiling on DAG width (OME-906).
    """

    def __init__(
        self,
        maxsize: int,
        *,
        memory_budget: int = job_env.DEFAULT_BRIDGE_MEMORY_BUDGET_BYTES,
    ) -> None:
        self._buf: deque[ObservationEvent] = deque()
        self._max = maxsize
        self._budget_bytes = memory_budget
        self._hard_cap = max(1, memory_budget // EVENT_SIZE_ESTIMATE_BYTES)
        self._dropped = 0
        self._high_water = 0
        self._drained = 0
        self._closed = False
        self._wake = asyncio.Event()

    @property
    def dropped(self) -> int:
        return self._dropped

    @property
    def soft_cap(self) -> int:
        return self._max

    @property
    def high_water(self) -> int:
        """The deepest this backlog ever got.

        INVARIANT: a MARK, never a gauge — draining does not lower it. A figure that fell
        back with the queue would read as healthy on every run that recovered, which is
        every run an operator would still want to know about.
        """
        return self._high_water

    @property
    def drained(self) -> int:
        """How many events the consumer has taken off the buffer.

        INVARIANT: the honest signal for "is the consumer running at all?" — the overflow
        message keys on it to tell a wide-DAG burst (drained above zero) from a consumer
        that never ran (drained zero). A count that merely lagged would say "behind";
        only zero says "stuck".
        """
        return self._drained

    @property
    def backlogged(self) -> bool:
        """Whether the backlog ever passed the SOFT cap.

        The threshold worth reporting: below it the eviction policy never engaged, so there
        is nothing to say — and `_closing_logs` must stay silent when that is true.
        """
        return self._high_water > self._max

    def on_event(self, event: ObservationEvent) -> None:
        """Called synchronously by the engine for every observation event.

        Policy at either the soft or hard cap: a `Log` is dropped outright (counted in
        `dropped`); anything else evicts the oldest buffered `Log` to make room, since a
        `Log` is the only event kind safe to lose without corrupting the run's span/cost
        accounting. Only once the backlog still exceeds the hard cap after that eviction does
        this raise `BridgeOverflowError`.
        """
        # FEATURE (OME-1185): the calling node's span, bound for the outbound aigateway calls
        # that node is about to make (`trace_scope.current_traceparent`). This is the ONE place
        # the engine learns a node's span id in the context that node actually runs in: url4
        # calls `on_event` synchronously and inline from `Executor._eval`, in the node's own
        # `asyncio.Task`, immediately before `node.resolve` is awaited — the same per-Task
        # isolation `url4.observe._bind_node_sinks` relies on for the usage/response sinks, so
        # concurrent siblings never cross-talk. `_RunState.map` sees the same event later but
        # from the CONSUMER's context, where a binding would reach no model call.
        #
        # INVARIANT: bound BEFORE any queueing policy below. A `NodeStarted` that the buffer
        # refuses still describes a node that is about to call out, and a span the trace would
        # otherwise attribute to the run's root.
        if isinstance(event, NodeStarted):
            bind_node_span(event.span_id)
        # INVARIANT: optional activity cannot consume the last slot needed by an
        # authoritative event, even when the hard cap is below the soft cap.
        # The buffer never exceeds the hard cap, so one eviction admits one event.
        if len(self._buf) >= min(self._max, self._hard_cap):
            if isinstance(event, Log):
                self._dropped += 1
                return
            self._evict_oldest_log()
        if len(self._buf) >= self._hard_cap:
            # WHY keyed on `drained`: a consumer that HAS taken events is running, so a
            # full buffer is one producer burst wider than the budget — the DAG is the
            # driver. Zero drained events is the only shape where the consumer itself is
            # the suspect, and the message must say which of the two fired (OME-906).
            if self._drained:
                raise BridgeOverflowError(
                    f"event backlog exceeded the memory budget "
                    f"({self._budget_bytes:,} bytes ≈ {self._hard_cap:,} events; "
                    f"peak {self._high_water}, {self._dropped} Log(s) dropped, "
                    f"{self._drained:,} event(s) already drained) — one DAG burst wider "
                    f"than the budget: increase {job_env.BRIDGE_MEMORY_BUDGET_BYTES} "
                    "or narrow the DAG"
                )
            raise BridgeOverflowError(
                f"event backlog exceeded the memory budget "
                f"({self._budget_bytes:,} bytes ≈ {self._hard_cap:,} events; "
                f"peak {self._high_water}, {self._dropped} Log(s) dropped) and the "
                "consumer never drained one event — the consumer is stuck, not merely behind"
            )
        self._buf.append(event)
        if len(self._buf) > self._high_water:
            self._high_water = len(self._buf)
        self._wake.set()

    def _evict_oldest_log(self) -> None:
        for i, buffered in enumerate(self._buf):
            if isinstance(buffered, Log):
                del self._buf[i]
                self._dropped += 1
                return

    def close(self) -> None:
        self._closed = True
        self._wake.set()

    async def drain(self) -> AsyncIterator[ObservationEvent]:
        while True:
            if self._buf:
                self._drained += 1
                yield self._buf.popleft()
                continue
            if self._closed:
                return
            self._wake.clear()
            await self._wake.wait()


def _pricing_version(total: Decimal | None) -> str:
    """`PRICING_VERSION` when a total is known, `UNPRICED` otherwise.

    INVARIANT: the ONLY switch a consumer reads to decide dash-versus-figure. Degrade to `UNPRICED`,
    never to a zero that reads as "this was free".
    """
    return UNPRICED if total is None else PRICING_VERSION


def _token_usage(usage: _SpanUsage) -> TokenUsage:
    """The wire token counts for one span.

    AIDEV-NOTE: the wire's `TokenUsage` fields are non-optional ints, so a class the gateway did not
    report flattens to 0 here — "unknown" and "zero" are indistinguishable ON THE WIRE for tokens.
    That is tolerable because tokens do NOT enter the price under this pricing method: the amount is
    provider-authored, so an unknown cache class cannot make the cost wrong. If a rate-card method
    ever multiplies these counts, that stops being true and the wire type has to gain optionality
    first.
    """
    return TokenUsage(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_read_tokens=usage.cache_read_tokens or 0,
        cache_creation_tokens=usage.cache_creation_tokens or 0,
        reasoning_tokens=usage.reasoning_tokens or 0,
        # INVARIANT (OME-1744): NOT flattened like the classes above — the wire spells "unknown"
        # for this one by omitting the key, so `None` must reach it as `None`.
        image_and_file_tokens=usage.image_and_file_tokens,
    )


@dataclass(frozen=True, slots=True)
class _SpanUsage:
    """One span's accumulated model accounting, folded from its `Usage` events.

    FEATURE: per-run cost reporting (OME-849). Replaced a positional 4-tuple: nine fields read as
    `usage[2]` is unreadable, and the tuple could not express "not reported".

    INVARIANT: an optional field is `None` when no call reported it — never zero. `cost_usd` `None`
    means this span is UNPRICED, which is a different claim from `Decimal("0")` ("the calls were
    genuinely free", e.g. every one served from cache).
    """

    provider: str
    model: str
    response_model: str | None
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int | None
    cache_creation_tokens: int | None
    reasoning_tokens: int | None
    cost_usd: Decimal | None
    # FEATURE: image/file token accounting (OME-1744). A subset of `input_tokens`, never added.
    image_and_file_tokens: int | None = None


@dataclass
class _SpanState:
    """An in-flight span's accumulated fields, held between its `NodeStarted` and matching
    `NodeFinished` events so `_RunState._finish` can build the wire-protocol `SpanData`."""

    kind: str
    detail: str
    # WHY two readings of one moment: `start` is the wall-clock ANCHOR the wire publishes, and
    # `start_monotonic` is what `_finish` measures the duration from. CLOCK_REALTIME is not
    # monotonic — on the kind-on-Colima stack lima-guestagent's `SyncTime` steps the guest clock
    # back about 211 ms every 10 s — and most spans last about 2 us (both events drain from the
    # bridge in one batch), so a SECOND wall reading at the finish published `end` before `start`
    # and the SDK refused the whole run over it.
    # INVARIANT: `end = start + monotonic elapsed`, so `end >= start` holds by construction.
    start: datetime
    start_monotonic: float
    parent_span_id: str | None
    usage: _SpanUsage | None = field(default=None)
    # INVARIANT: a LIST, accumulated — one span can make several model calls (the web-tools loop
    # is the normal case), and each round trip's reason is separately auditable.
    #
    # AIDEV-NOTE: empty here covers TWO cases that `_finish` deliberately collapses to one on the
    # wire — a node that called no model, and a call whose provider omitted `finish_reason`. They
    # are NOT distinguishable downstream. Nothing consumes the difference today; if something ever
    # needs it, count the folded events here rather than inferring it from this list.
    finish_reasons: list[str] = field(default_factory=list)
    refusal: str | None = field(default=None)
    # A span carries ONE cache outcome while a turn may be several gateway calls, so last-wins
    # (see `_fold_response`). Held as a pair and written as a pair: a status from one round trip
    # beside a reason from another would describe a call that never happened.
    cache_status: Literal["hit", "miss", "bypass"] | None = field(default=None)
    cache_reason: str | None = field(default=None)
    # FEATURE: saved cost (ans:Q2). ACCUMULATED, NOT last-wins — deliberately unlike the status
    # above it. A status is categorical, so the last round trip's outcome is the turn's outcome;
    # money is additive, so the last round trip's saving is not the turn's saving. A span that
    # latched only the final hit would publish a third of the truth for a three-hit tool loop
    # while the run counted all three, and a backend summing an attribute named for money across
    # spans — the obvious thing to do with it — would land nowhere near the run's own total.
    #
    # The same two-accumulator type the run uses, so the never-mix rule (PRD S5/S7) is stated
    # once. `None` in a total means no hit reported a priceable saving of that provenance —
    # never zero.
    saved_cost: SavedCostTotals = field(default_factory=SavedCostTotals)


def _keep_result(sink: ResultSink, encoded: bytes) -> str:
    """Write the run's whole result to the run-results store (E5 P2 spec R5), the same bytes the
    frame carries or names, and return its checksum. A store that refuses for the whole budget
    fails the run, not permanently."""
    try:
        return sink.write(encoded)
    except RunResultStoreUnavailable as exc:
        raise ResolutionError(str(exc), code=RESULT_STORE_UNAVAILABLE, permanent=False) from exc


async def _check_sink(sink: ResultSink) -> None:
    """Fail the run before it spends when it could not keep its result (E5 P2 spec R5): a pool
    with no run-results store, or one the store does not answer within the write budget.

    WHY a write: the runner pool's key may only write. It writes the empty result, whose key
    is one the Candidate's prefix already allows, so no object of a new kind is kept.
    """
    if sink.store is None:
        raise ResolutionError(
            "this run must keep its result, and this pool has no run-results store",
            code=RESULT_STORE_MISSING,
        )
    await asyncio.to_thread(_keep_result, sink, b"")


class _RunState:
    """Accumulates one run's `url4.observe` events into wire-protocol span and cost frames.

    Tracks in-flight spans by `span_id` (opened on `NodeStarted`, closed on `NodeFinished`)
    and folds every `Usage` event into both the owning span's usage and the run-wide subtree
    totals returned by `build_subtree`.
    """

    def __init__(self) -> None:
        self.trace_id: str | None = None
        self.root_span_id: str | None = None
        self.spans: dict[str, _SpanState] = {}
        # Run-level, exactly like the subtree token sums beside it, and for the same reason: the
        # per-span outcome answers "what happened to this call", while the question an operator
        # asks is about the run. Published once at the end — see `Url4Executor.execute`.
        self.cache_counters = RunCacheCounters()
        # FEATURE: OME-1307 — replaced by the tally `_drive` binds around the run (the model calls
        # publish into THAT one), so a state that never ran reads as a normal run.
        self.capture_tally = CaptureTally()
        self._sum_input = 0
        self._sum_output = 0
        # WHY these three are summed as plain ints while the SPAN-level equivalents poison through
        # `accumulate`: money and tokens have different escape hatches on the wire.
        #
        # A run whose price is unknowable says so — `pricing_version: "unpriced"` exists for it —
        # so poisoning the money total loses nothing. `TokenUsage`'s fields are non-optional ints
        # with no such spelling, so poisoning a token class cannot publish "unknown"; it publishes
        # ZERO, which is a false claim rather than an absent one, and it discards the real counts
        # the reporting calls did supply.
        #
        # INVARIANT (OME-869): at RUN level an unreported class contributes nothing and never
        # erases what its siblings reported. The mixed-provider case is the one that matters — one
        # model reports cache reads and no reasoning, another the reverse — where poisoning would
        # zero BOTH real figures to encode an uncertainty the frame cannot carry anyway.
        #
        # AIDEV-NOTE: do NOT "make this consistent" with the span-level `accumulate` calls in
        # `_fold_usage`. The asymmetry is the decision. A span is one model, so mixed reporting is
        # unlikely there; a run spans many, so it is the normal case. If `TokenUsage` ever gains
        # optional counts, revisit this — then poisoning could finally say what it means.
        self._sum_cache_read = 0
        self._sum_cache_creation = 0
        self._sum_reasoning = 0
        # WHY this class POISONS at run level, unlike the three above (owner decision, OME-1744):
        # the OME-869 rule exists because a poisoned int publishes ZERO, a false claim. This class
        # is optional on the wire — `None` is published as an omitted key — so poisoning finally
        # says what it means, exactly as the AIDEV-NOTE above anticipates. A run total that
        # silently skipped an unknown call would present a partial media count as the whole.
        # INVARIANT: `None` until the first call; latches unknown on the first unknown call and
        # never unlatches (the `_subtree_cost` / `_subtree_unpriced` pattern below).
        self._sum_image_and_file: int | None = None
        self._image_and_file_unknown = False
        self._providers_models: set[tuple[str, str]] = set()
        # `None` until the first priced call: a run that made no model call at all stays unpriced,
        # which is the shape it published before cost reporting existed.
        self._subtree_cost: Decimal | None = None
        self._subtree_unpriced = False

    def map(self, event: ObservationEvent) -> list[Traced]:
        """Fold one observation event into run state, returning the wire frames it produces.

        Dispatches on event type: `RunStarted` records the trace/root ids (no frame);
        `NodeStarted` opens a span (no frame); `Log` maps straight to a `Traced` log frame;
        `Usage` folds token counts into the owning span and the run totals (no frame);
        `NodeFinished` closes the span and returns its `SpanData` frame, plus a `CostUsageData`
        frame when the span carried usage. Any other event type produces nothing.
        """
        if isinstance(event, RunStarted):
            self.trace_id = event.trace_id
            self.root_span_id = event.root_span_id
        elif isinstance(event, NodeStarted):
            self.spans[event.span_id] = _SpanState(
                event.node_kind,
                event.detail,
                datetime.now(UTC),
                time.monotonic(),
                event.parent_span_id,
            )
        elif isinstance(event, Log):
            # The engine attributes each log line to the span that emitted it; carry that through
            # so a consumer can tell WHICH node logged. A span-less line (logged outside any
            # node) legitimately has none and falls back to the run root.
            return [Traced(payload=_log_frame(event), span=self._span_ref(event.span_id))]
        elif isinstance(event, Usage):
            self._fold_usage(event)
        elif isinstance(event, ModelResponse):
            self._fold_response(event)
        elif isinstance(event, NodeFinished):
            return self._finish(event)
        return []

    def _span_ref(self, span_id: str | None) -> SpanRef | None:
        """A `SpanRef` for a live span, or None when the frame belongs to the run itself.

        A span id the run has never seen (or has already finished) resolves to None rather than
        being fabricated: publishing under an id no span frame ever carried would be worse than
        falling back to the root, because a consumer cannot tell the two apart.
        """
        if span_id is None:
            return None
        span = self.spans.get(span_id)
        if span is None:
            return None
        return SpanRef(span_id, span.parent_span_id)

    def _fold_response(self, event: ModelResponse) -> None:
        """Accumulate one model round trip's outcome onto the span that made the call.

        Mirrors `_fold_usage`'s guard and its accumulate-don't-assign rule: an event for a span
        this run never opened is dropped rather than fabricating one, and several calls on the
        same span each keep their own entry.
        """
        # Counted BEFORE the span guard, and that difference is deliberate. A span frame must not
        # be fabricated for an id this run never opened — a consumer cannot tell an invented span
        # from a real one. A run TOTAL has no such problem: the round trip happened and it either
        # cost or saved money, so dropping it would under-report the run's own summary.
        self.cache_counters.record(event.cache_status, event.cache_reason)
        span = self.spans.get(event.span_id) if event.span_id is not None else None
        if event.cache_status == "hit":
            # Beside the outcome, and only for a HIT: a miss or a bypass avoided nothing, whatever
            # price rides along with it. The counters keep the two provenances in separate
            # accumulators, so the provider-authored total and the archive-paired total can never
            # be summed into one figure (PRD S7).
            #
            # INVARIANT: the run tally and the span tally are taken under ONE guard, from one
            # event. They are the same claim at two scopes — a saving the span reports that the
            # run does not (or the reverse) is a contradiction no consumer can resolve — so the
            # guards must not be free to drift apart. The span still folds only when this run
            # opened it, for the fabrication reason above.
            self.cache_counters.record_saved_cost(
                event.cache_saved_cost_usd, event.cache_saved_cost_provenance
            )
            if span is not None:
                span.saved_cost.add_saved_cost(
                    event.cache_saved_cost_usd, event.cache_saved_cost_provenance
                )
        if span is None:
            return
        if event.finish_reason is not None:
            span.finish_reasons.append(event.finish_reason)
        if event.refusal is not None:
            # Last refusal wins: for a multi-call turn the final one is the turn's outcome.
            span.refusal = event.refusal
        if event.cache_status is not None:
            # Same rule, and guarded on the STATUS rather than on the event: a later round trip
            # that reported no outcome at all — an older gateway, a non-cache error path — must
            # leave the earlier one standing rather than blanking it, because "nothing reported"
            # is not "no cache involved".
            span.cache_status = event.cache_status
            span.cache_reason = event.cache_reason

    def _fold_usage(self, event: Usage) -> None:
        self._sum_input += event.input_tokens
        self._sum_output += event.output_tokens
        self._sum_cache_read += event.cache_read_tokens or 0
        self._sum_cache_creation += event.cache_creation_tokens or 0
        self._sum_reasoning += event.reasoning_tokens or 0
        if event.image_and_file_tokens is None:
            self._image_and_file_unknown = True
        else:
            self._sum_image_and_file = (self._sum_image_and_file or 0) + event.image_and_file_tokens
        self._providers_models.add((event.provider, event.model))
        # INVARIANT: the run total latches UNPRICED on the first call it cannot price, and never
        # unlatches. A grand total that silently omits a step while presenting itself as a total is
        # worse than no total — the consumer cannot tell a complete sum from a lossy one. Counted
        # here rather than in `_finish` for the same reason the token sums are: a round trip on a
        # span this run never opened still spent money.
        if event.cost_usd is None:
            self._subtree_unpriced = True
        elif self._subtree_cost is None:
            self._subtree_cost = event.cost_usd
        else:
            self._subtree_cost += event.cost_usd
        span = self.spans.get(event.span_id) if event.span_id is not None else None
        if span is None:
            return
        # INVARIANT: a span ACCUMULATES its usage, exactly as the subtree totals above do — one
        # node can emit several `Usage` events. The web-tools tool loop is the normal case: every
        # aigateway round trip reports its own usage against the SAME span, so assigning here
        # (as this once did) kept only the final round trip and silently dropped every earlier
        # one from both the span frame and its `scope="self"` cost frame, while `subtree` stayed
        # correct — per-node cost that under-reports against a run total that does not.
        prior = span.usage
        if prior is None:
            # Seeding rather than accumulating from zero is what lets a genuine `None` in the FIRST
            # round trip poison the class, instead of being mistaken for "nothing seen yet".
            span.usage = _SpanUsage(
                provider=event.provider,
                model=event.model,
                response_model=event.response_model,
                input_tokens=event.input_tokens,
                output_tokens=event.output_tokens,
                cache_read_tokens=event.cache_read_tokens,
                cache_creation_tokens=event.cache_creation_tokens,
                reasoning_tokens=event.reasoning_tokens,
                cost_usd=event.cost_usd,
                image_and_file_tokens=event.image_and_file_tokens,
            )
            return
        span.usage = _SpanUsage(
            provider=event.provider,
            model=event.model,
            # Last reported wins, and an unreported one leaves the earlier standing: a later round
            # trip that named no served model must not blank one an earlier trip did name.
            response_model=event.response_model or prior.response_model,
            input_tokens=prior.input_tokens + event.input_tokens,
            output_tokens=prior.output_tokens + event.output_tokens,
            cache_read_tokens=accumulate(prior.cache_read_tokens, event.cache_read_tokens),
            cache_creation_tokens=accumulate(
                prior.cache_creation_tokens, event.cache_creation_tokens
            ),
            reasoning_tokens=accumulate(prior.reasoning_tokens, event.reasoning_tokens),
            cost_usd=accumulate(prior.cost_usd, event.cost_usd),
            image_and_file_tokens=accumulate(
                prior.image_and_file_tokens, event.image_and_file_tokens
            ),
        )

    def _finish(self, event: NodeFinished) -> list[Traced]:
        finished_monotonic = time.monotonic()
        span = self.spans.pop(event.span_id, None)
        if span is None:
            # No start was recorded, so no duration is known: the span opens and closes at the
            # same reading, `end == start`.
            span = _SpanState("", "", datetime.now(UTC), finished_monotonic, None)
        kind, detail, start, usage, parent_span_id = (
            span.kind,
            span.detail,
            span.start,
            span.usage,
            span.parent_span_id,
        )
        span_data = SpanData(
            name=detail or kind,
            operation=kind,
            provider=usage.provider if usage else None,
            request_model=usage.model if usage else None,
            # AIDEV-NOTE: this deliberately still ECHOES the requested model when the provider named
            # no served one, unlike `url4.observe.Usage.response_model`, whose invariant forbids
            # the echo. Changing `SpanData`'s long-standing behaviour is a wire change for every
            # existing run and belongs to its own unit of work, not to OME-849.
            response_model=(usage.response_model or usage.model) if usage else None,
            input_tokens=usage.input_tokens if usage else None,
            output_tokens=usage.output_tokens if usage else None,
            # Empty -> None so the attribute is simply ABSENT rather than an empty list, matching
            # how OTel treats `gen_ai.*` attributes. This collapses "no model call" and "a call
            # that reported no reason" into the same wire shape — intended, not an oversight.
            finish_reasons=span.finish_reasons or None,
            refusal=span.refusal,
            # Absent for the many nodes that call no gateway at all. A default of "bypass" would
            # read as "the cache refused this call" — a claim nobody made.
            cache_status=span.cache_status,
            cache_reason=span.cache_reason,
            # The counterfactual this span's hits avoided, one total per provenance. Wire fields
            # and NOT part of `CostBreakdown`, which is closed — mixing avoided money into the
            # cost block would let one call be counted twice. Each is a SUM over this span's hits
            # of that provenance, so summing either across a run's spans reproduces the run's own
            # figure; summing the two together reproduces nothing (PRD S5).
            cache_saved_cost_usd=span.saved_cost.saved_cost_usd,
            cache_saved_cost_archive_usd=span.saved_cost.saved_cost_archive_usd,
            start=start,
            # Never a second wall reading — see `_SpanState.start_monotonic`. The `max` only guards
            # a clock that misbehaves; a monotonic clock never runs backwards.
            end=start + timedelta(seconds=max(0.0, finished_monotonic - span.start_monotonic)),
            status="ok" if event.status == "ok" else "error",
        )
        frames: list[Traced] = [
            Traced(payload=span_data, span=SpanRef(event.span_id, parent_span_id))
        ]
        if usage is not None:
            frames.append(
                Traced(
                    payload=CostUsageData(
                        scope="self",
                        provider=usage.provider,
                        model=usage.model,
                        pricing_version=_pricing_version(usage.cost_usd),
                        usage=_token_usage(usage),
                        # INVARIANT: an unpriced span publishes total 0 with the `unpriced` version,
                        # exactly as it did before cost reporting existed — the consumer reads the
                        # version, not the number, to decide whether to show a figure at all.
                        cost=CostBreakdown(total_usd=usage.cost_usd or Decimal("0")),
                    ),
                    # INVARIANT: the self-scoped cost carries the SAME span as the span frame it
                    # accompanies. Without it every `scope="self"` frame in a run is published
                    # under the run root and is therefore indistinguishable from every other —
                    # nobody can tell which node spent the tokens, and self cannot be reconciled
                    # against subtree per node, which is the whole point of emitting both.
                    span=SpanRef(event.span_id, parent_span_id),
                )
            )
        return frames

    def build_result(
        self,
        result_str: str,
        *,
        inline_cap: int,
        hard_cap: int,
        store: ArtifactWriter | None,
        media_type: str | None = None,
        spool: ResultSpool | None = None,
        sink: ResultSink | None = None,
    ) -> ResultData:
        """Build the final `ResultData`: inline, spilled whole, or refused — never cut.

        A body that is the run spool's reference is the streamed result: it returns that
        ticket with no second encode or write.

        FEATURE: deliver large results in full instead of cutting them off at 1 MiB
        (OME-892). Three-way fork by UTF-8 size, HARD CAP FIRST: (1) over `hard_cap` —
        or over `inline_cap` with no store to spill into — raise `result_too_large`
        naming both byte counts, which the lifecycle turns into a failed terminal event;
        (2) ≤ `inline_cap` → the body rides the result frame exactly as before OME-892;
        (3) otherwise the COMPLETE body is written to the content-addressed `store` and
        the frame carries only the claim ticket (`ResultArtifact`). A driver-started run (a
        `sink`) keeps it in the run-results store alone, which its ticket names.

        WHY the hard cap is checked first: it is absolute. If the inline check ran first,
        inverted knobs (inline_cap > hard_cap) would let an over-hard-cap body sail into
        one WS frame — bypassing the ceiling and resurrecting the close-1009
        `websocket_disconnected` failure the client's frame bound exists to prevent.

        The body is encoded ONCE — the same bytes that are measured are the bytes written
        (`write_bytes`), so a gigabyte-scale result never pays a second encoding copy.
        Blocking work (hashing, disk write) is the CALLER's problem: `execute` runs this
        whole method in a worker thread so the event loop pumping heartbeats never stalls.

        INVARIANT: no branch emits a truncated body — the truncate-and-still-succeed
        path of GitHub #642 is unrepresentable here.
        """
        artifact = _redeemed_artifact(spool, result_str)
        if artifact is not None:
            return ResultData(media_type=media_type, artifact=artifact)
        encoded = result_str.encode("utf-8")
        # WHY the run-results store counts: a driver-started run keeps its whole result there.
        spill_available = store is not None or sink is not None
        # The hard-cap-first decision lives in `decide_result_delivery`, so the boundary and
        # which check wins are defined once (T6).
        decision = decide_result_delivery(
            len(encoded),
            inline_cap=inline_cap,
            hard_cap=hard_cap,
            spill_available=spill_available,
        )
        if decision is ResultDelivery.TOO_LARGE:
            allowed = allowed_result_bytes(inline_cap, hard_cap, spill_available=spill_available)
            raise ResolutionError(
                result_too_large_message(len(encoded), allowed),
                code="result_too_large",
                permanent=True,
            )
        digest = None if sink is None else _keep_result(sink, encoded)
        if decision is ResultDelivery.INLINE:
            return ResultData(body=result_str, media_type=media_type)
        return ResultData(media_type=media_type, artifact=_spilled(encoded, digest, store))

    def build_subtree(self) -> CostUsageData:
        provider, model = self._subtree_provider_model()
        # INVARIANT: priced only when EVERY observed call was priced. `_subtree_unpriced` latches
        # on the first one that was not; a run with no model call at all has `_subtree_cost is
        # None` and stays unpriced — the shape it published before cost reporting existed.
        total = None if self._subtree_unpriced else self._subtree_cost
        return CostUsageData(
            scope="subtree",
            provider=provider,
            model=model,
            pricing_version=_pricing_version(total),
            usage=TokenUsage(
                input_tokens=self._sum_input,
                output_tokens=self._sum_output,
                cache_read_tokens=self._sum_cache_read,
                cache_creation_tokens=self._sum_cache_creation,
                reasoning_tokens=self._sum_reasoning,
                image_and_file_tokens=(
                    None if self._image_and_file_unknown else self._sum_image_and_file
                ),
            ),
            cost=CostBreakdown(total_usd=total or Decimal("0")),
        )

    def _subtree_provider_model(self) -> tuple[str, str]:
        if not self._providers_models:
            return "none", "none"
        if len(self._providers_models) == 1:
            return next(iter(self._providers_models))
        return "mixed", "mixed"


def _spilled(encoded: bytes, digest: str | None, store: ArtifactWriter | None) -> ResultArtifact:
    """The ticket of a result over the inline cap. ``digest`` is set when a driver-started run
    kept it in the run-results store.

    WHY no artifact copy then (review round 3): such a result is read from its Run's result
    route only, so the ticket names the checksum it is kept under and is never redeemed (E5 P2
    spec §4.2), as the spool path's is.
    """
    if digest is not None:
        return ResultArtifact(id=digest, size_bytes=len(encoded), sha256=digest)
    assert store is not None  # over inline yet allowed ⇒ a store existed
    return store.write_bytes(encoded)


def _redeemed_artifact(spool: ResultSpool | None, body: str) -> ResultArtifact | None:
    """The artifact a spooled result reference stands for, or None for any other body.

    FEATURE: memory fix 3 (OME-1835).

    INVARIANT: fail closed. If the run's spool issued a reference and the run body is not
    exactly one, the run fails with result_spool_unredeemed (permanent). The only known cause
    is an expression that used an aggregate output over the inline cap inside another node.
    """
    if spool is None:
        return None
    try:
        return spool.redeem(body)
    except UnredeemedResultReference as exc:
        raise ResolutionError(str(exc), code="result_spool_unredeemed", permanent=True) from exc


def _bind_frozen_copy_mode(tally: CaptureTally) -> None:
    """Set the tally's mode from the request scope this same task is about to run under.

    Read where the tally is bound, so ``capture.replay`` is stated only by an engine that actually
    honoured the header (the SDK reads its absence as `replay_unsupported`). No scope bound means
    a normal run.
    """
    try:
        scope = current_scope()
    except RequestScopeError:
        return
    if scope.replay_frozen_copy is not None:
        tally.mode, tally.frozen_copy_id = "replay", scope.replay_frozen_copy
    elif scope.capture:
        tally.mode = "capture"
        # FEATURE: E14 Q23 — a local capture is never reproducible: partial.
        tally.local = scope.local_runtime


def _closing_logs(
    bridge: _Bridge, counters: RunCacheCounters, capture: CaptureTally | None = None
) -> list[Traced]:
    """The log frames a run emits about ITSELF, after its last span and before `Completed`.

    All are statements about the whole run rather than about any node, so all carry
    ``span=None`` and none can be made until every event has been folded. Extracted from
    `Url4Executor.execute` so the generator stays a straight line — the run loop's shape is what
    a reader checks for correctness, and a growing tail of end-of-run bookkeeping obscures it.

    Args:
        bridge: The run's event bridge, for its dropped count and its high-water mark.
        counters: The run's cache tallies.
        capture: The run's frozen-copy tally; its attributes join the cache summary line.

    Returns:
        Only the frames that have something to say. A run that dropped nothing, never
        backlogged, and touched no cache — the overwhelming majority, since most expressions
        call no gateway at all — produces none, rather than three lines reporting that
        nothing happened.
    """
    frames: list[Traced] = []
    if bridge.dropped:
        frames.append(
            Traced(
                payload=LogData.at(
                    "WARN",
                    f"dropped {bridge.dropped} log event(s) (telemetry overflow)",
                    bridge_loss_attributes(bridge.dropped),
                ),
                span=None,
            )
        )
    # FEATURE: bridge high-water reporting (OME-906). Emitted only PAST the soft cap: a run
    # that never queued has nothing to report, and an always-on line would bury the signal in
    # the runs that are fine. The pair answers "how close did this run come?" — which the
    # overflow error can only answer for runs that already failed.
    #
    # WHY not Prometheus: same two reasons as `RunCacheCounters` — the run mode is a one-shot
    # Job with no scrape endpoint, and `check_layering.py` forbids `runner.*` to import
    # `screamingface_engine.metrics`. The run's own telemetry stream is the only channel.
    if bridge.backlogged:
        frames.append(
            Traced(
                payload=LogData.at(
                    "WARN",
                    f"event backlog peaked at {bridge.high_water} events "
                    f"(soft cap {bridge.soft_cap})",
                    {
                        BRIDGE_HIGH_WATER: bridge.high_water,
                        BRIDGE_SOFT_CAP: bridge.soft_cap,
                    },
                ),
                span=None,
            )
        )
    # FEATURE: OME-1307 — a capture or replay run ALWAYS writes the line: `capture.frozen_copy_id`
    # and `capture.replay` must reach the client even when no call reported a cache outcome.
    if counters.observed or (capture is not None and capture.mode is not None):
        # The run's cache summary (spec §7): hits, misses and bypasses BY REASON, which is what
        # turns "I asked for no caching and something still cached" into an answerable question.
        frames.append(
            Traced(
                payload=LogData.at(
                    "INFO",
                    counters.summary_body(),
                    {**counters.attributes(), **(capture.attributes() if capture else {})},
                ),
                span=None,
            )
        )
    return frames


def _summary_attributes(
    state: _RunState, outcome: RunOutcome
) -> Mapping[str, str | int | float | bool | None] | None:
    """The run summary's cache attributes.

    A succeeded run states its cache counters and its frozen-copy state. A FAILED run states no
    cache counts (a partial figure would read as a complete one) but still states its frozen-copy
    state; with no capture or replay that is nothing, so a normal failed run keeps ``None``. A
    stopped run states neither: its copy stays open.
    """
    if outcome == "succeeded":
        return {**state.cache_counters.attributes(), **state.capture_tally.attributes()}
    if outcome == "failed":
        return state.capture_tally.attributes() or None
    return None


class SummaryRefusedError(ResolutionError):
    """The run's failure when its record refused its run summary (E5 P2 spec §4.3, OME-1988).

    Permanent: the summary is the run's own, and the same Candidate on the same Engine computes
    it the same way. It carries the run's subtree cost: the run made and paid for every call, so
    that spend is exact, and `Url4Executor.execute` states it for the Candidate.
    """

    def __init__(self, message: str, subtree: CostUsageData) -> None:
        super().__init__(message, code=RUN_SUMMARY_INVALID, permanent=True)
        self.subtree = subtree


def _refuse_an_unvouched_summary(subtree: CostUsageData) -> None:
    """Fail the run when its record refused its run summary (E5 P2 spec §4.3, OME-1988).

    WHY here: after the run's last log, so its record has read every summary the run published
    (the lifecycle publishes each step before it asks for the next), and before the result is
    built or written and before `Completed`, so url4's lifecycle publishes `Terminated(failed)`
    with this code. The terminal frame is then what every reader settles from, R7 included, and
    the run's summary line states `failed` too.
    """
    refusal = bound_refusal()
    if refusal is not None:
        raise SummaryRefusedError(refusal, subtree)


def _failed_run_logs(capture: CaptureTally) -> list[Traced]:
    """The one log frame a failed capture or replay run emits: its frozen-copy state.

    A normal failed run emits nothing, as before.
    """
    attributes: dict[str, str | int | float | bool | None] = dict(capture.attributes())
    if not attributes:
        return []
    return [
        Traced(
            payload=LogData.at("INFO", "frozen copy state of the failed run", attributes),
            span=None,
        )
    ]


def _log_frame(event: Log) -> LogData:
    # The engine's severity is a free string; anything the protocol does not name maps to INFO.
    severity = cast(Severity, event.severity.upper())
    return LogData.at(
        severity if severity in SEVERITY_NUMBER else "INFO", event.body, dict(event.attributes)
    )


@dataclass(frozen=True, slots=True)
class _EvalResult:
    """One run's evaluated text plus the media type its route declares (S4).

    An expression run (`url4_run`) declares none; a direct run's `DirectResult` carries
    whatever its route did. Returned by `_evaluate`/`_drive` rather than stashed on the
    executor, so the media type flows to `state.build_result` as DATA, not as per-run state
    an executor instance could carry stale between calls.
    """

    body: str
    media_type: str | None = None


class Url4Executor(Executor):
    """The `Executor` port implementation that drives one url4 run against the real engine.

    Resolves its `World` (an `IOLayer` plus teardown) lazily on first `execute`, runs
    `url4.dag.run` against it with a `_Bridge` as observer, and maps the resulting
    `url4.observe` events through `_RunState` into the `ExecStep` frames it yields.
    """

    def __init__(
        self,
        io: IOLayer | None = None,
        *,
        queue_cap: int = 1024,
        result_cap: int = job_env.DEFAULT_RESULT_INLINE_CAP_BYTES,
        hard_cap: int = job_env.DEFAULT_RESULT_HARD_CAP_BYTES,
        memory_budget: int = job_env.DEFAULT_BRIDGE_MEMORY_BUDGET_BYTES,
        artifact_store: ArtifactWriter | None = None,
        world_aclose: Callable[[], Awaitable[None]] | None = None,
        world_factory: WorldFactory | None = None,
        request_scope_factory: Callable[[], RequestScope] | None = None,
        io_wrap: Callable[[IOLayer], IOLayer] | None = None,
        io_concurrency: int | None = None,
        run_shape: RunShape = "expression",
        result_sink: ResultSink | None = None,
        chat_input: str | None = None,
        chat_input_reader: Callable[[], BlobReader] | None = None,
        prepared_inputs: PreparedInputContext | None = None,
    ) -> None:
        self._io = io
        # FEATURE (Router Recipe extension, Unit 6 C2): opens one run's authority over its
        # prepared inputs. Entered only by a run that names one; None serves no prepared question
        # and leaves a prepared definition for ADMIT to refuse.
        self._prepared_inputs = prepared_inputs
        # E5 P2 spec R5: a driver-started run's result also goes to the run-results store,
        # before its frame. None for every other run, which writes exactly what it did.
        self._result_sink = result_sink
        # FEATURE (uniform executor PRD 04): a `direct` run is a MOUNT CALL — its "expression"
        # is `<mount path>?<raw query>` and it runs ONE registered handler of the world node via
        # `url4.peer.dispatch_direct`, never a DAG (D1). Same lifecycle, same frames. A `chat`
        # run dispatches the internal turn route `/ensemble/chat/v1/turn` as one observed node
        # (chat-run PRD).
        self._run_shape = run_shape
        self._chat_input = chat_input
        self._chat_input_reader = chat_input_reader
        # The world NODE a direct call dispatches on (`self._node`) is set ONLY by
        # `_resolve_world` — from `self._io` before any wrap is applied, since a wrapper is
        # not a node (a direct run is one call; there is nothing to fan out or bound).
        # `execute` always calls `_resolve_world` before a direct run can dispatch, so there
        # is no window where `_node` is read unset.
        self._queue_cap = queue_cap
        # WHY: `result_cap` is now the INLINE threshold (biggest body that rides the
        # result frame), not a truncation point; `hard_cap` bounds the spill path. The
        # result already sits in this process's memory when checked (string + encoded
        # copy ≈ 2-3× its size), so operators size hard_cap to pod RAM, not disk.
        self._result_cap = result_cap
        self._hard_cap = hard_cap
        # WHY bytes, not a count: the bridge's hard cap is this budget divided by
        # `EVENT_SIZE_ESTIMATE_BYTES`, so an operator bounds what the backlog may COST —
        # a count cap was a ceiling on DAG width (OME-906).
        self._memory_budget = memory_budget
        self._artifact_store = artifact_store
        self._world_aclose = world_aclose
        self._world_factory = world_factory
        # FEATURE (F2, prd/01): the child boot's caller-state producer, resolved lazily when the
        # run starts so a malformed value fails INSIDE the run (a Terminated frame) rather than
        # taking down the scheduling caller with nothing on the stream — the same reason the
        # world itself is resolved lazily. `None` is a direct-IO executor (tests, the local
        # shared-grading): it binds nothing and relies on an outer producer's scope.
        self._request_scope_factory = request_scope_factory
        # FEATURE (OME-908): the run's downstream admission policy, injected as data.
        # `io_wrap` is the LOCAL shape — one wrapper binding this run into the process's
        # shared `FairShareGate` — and when set it REPLACES URL4's per-run bound, so the
        # `url4_run` call below passes `concurrency=None` explicitly (an opt-out; leaving
        # the kwarg off would stack `BoundedIOLayer(32)` under the gate and re-create the
        # static cap the gate exists to replace). `io_concurrency` is the DEPLOYED shape —
        # a static per-run budget a one-shot Job enforces through that same layer. Neither
        # set ⇒ the kwarg is omitted entirely and URL4's own default applies, which keeps
        # an unconfigured run byte-identical to a pre-OME-908 one.
        self._io_wrap = io_wrap
        self._io_concurrency = io_concurrency
        self._io_wrapped = False
        # FEATURE (OME-1069): the most recent run's process-level summary, recorded in
        # `execute` and read back by the composition root for its terminal/summary log lines.
        # `None` until a run has executed (or when the caller closed the generator early).
        self._last_summary: RunSummary | None = None
        # Derived ONCE, at construction, from the injected policy: which `concurrency` (if
        # any) the `url4_run` call states. See the policy comment above for why gate-mode
        # must say `None` explicitly while an unconfigured run says nothing at all.
        self._run_kwargs: dict[str, Any] = (
            {"concurrency": None}
            if io_wrap is not None
            else ({} if io_concurrency is None else {"concurrency": io_concurrency})
        )

    async def execute(
        self, url4: str, *, trace: TraceContext | None = None
    ) -> AsyncIterator[ExecStep]:
        """Run `url4` to completion, yielding `ExecStep` frames as observation events arrive.

        The engine runs in a separate task while this generator drains its events through the
        `_Bridge`, so a slow consumer never blocks the engine's synchronous observer callback
        (see `_run_steps`). On exit — including early return by the caller not exhausting the
        iterator — the world is always closed via `_aclose_world`, even when the run failed
        or was cancelled.
        """
        bridge = _Bridge(self._queue_cap, memory_budget=self._memory_budget)
        state = _RunState()
        started = time.monotonic()

        def record(outcome: RunOutcome, error: BaseException | None) -> None:
            self._record_summary(outcome, trace, started, bridge, state, error=error)

        declarations, plan = self._scan(url4, record)
        # INVARIANT (C2): the authority stays open for the whole run and closes after its world.
        async with contextlib.AsyncExitStack() as inputs:
            declarations, question = await self._open_inputs(inputs, declarations, plan, record)
            # INVARIANT: only scan and prepared-input failures gain a pre-sink summary; sink/world
            # setup retains its existing no-summary configuration lifecycle.
            if self._result_sink is not None:
                await _check_sink(self._result_sink)
            await self._resolve_world()
            try:
                async for step in self._run_steps(
                    url4, trace, bridge, state, started, declarations, question
                ):
                    yield step
            except asyncio.CancelledError:
                # The run was stopped (deadline, an external stop, the caller's cancellation).
                # `lifecycle.run` publishes Terminated(stopped) and re-raises; the summary
                # records the outcome so the composition root can log it.
                self._record_summary("stopped", trace, started, bridge, state)
                raise
            except Exception as exc:
                # A failed run states no cost and no cache counts: neither is exact, and a
                # partial figure would read as a complete one. The error code/type follow the
                # stream's own `_error_info` vocabulary (code, or None when the exception
                # carries none). The one exception is a run refused for its run summary: it made
                # every call, so its cost is exact (OME-1988); its cache counts stay unstated.
                spent = exc.subtree if isinstance(exc, SummaryRefusedError) else None
                self._record_summary(
                    "failed", trace, started, bridge, state, subtree=spent, error=exc
                )
                raise
            finally:
                await self._aclose_world()

    def _scan(
        self, url4: str, record: Callable[[RunOutcome, BaseException | None], None]
    ) -> tuple[DefinitionSet | None, QuestionPlan | None]:
        """The run's scanned declarations and its prepared root's plan, read with no I/O.

        FEATURE (Unit 6, C3): any use of the question route but the sole prepared root is refused
        here, before the run schedules anything. A refusal gains a pre-sink summary.
        """
        try:
            declarations = run_declarations(url4, self._run_shape)
            served = self._prepared_inputs is not None
            return declarations, prepared_question_plan(
                url4, self._run_shape, declarations, served=served
            )
        except Exception as exc:
            record("failed", exc)
            raise

    async def _open_inputs(
        self,
        stack: contextlib.AsyncExitStack,
        declarations: DefinitionSet | None,
        plan: QuestionPlan | None,
        record: Callable[[RunOutcome, BaseException | None], None],
    ) -> tuple[DefinitionSet | None, PreparedQuestion | None]:
        """Open the run's authority on ``stack`` and freeze its prepared ``D`` (C2, B1-B3).

        INVARIANT: a definition the run cannot verify fails the run before the sink, the
        world, the copy or any question read, with the input's code and permanence and a summary.
        WHY a url4 error: the stream states the code and permanence a C11 input failure carries.
        """
        try:
            return await open_prepared_inputs(stack, self._prepared_inputs, declarations, plan)
        except asyncio.CancelledError:
            record("stopped", None)
            raise
        except PreparedInputError as exc:
            error = ResolutionError(str(exc), code=exc.code, permanent=exc.permanent)
            record("failed", error)
            raise error from None
        except Exception as exc:
            record("failed", exc)
            raise

    def _scope_context(self) -> contextlib.AbstractContextManager[RequestScope | None]:
        """The request scope bound around one run, or a no-op when no producer was supplied.

        WHY a method rather than inline in `_drive`: the factory must run INSIDE the driving task
        (a ContextVar token may not cross a task boundary) and inside the `bridge.close()` guard,
        so the selection of "bind a scope or nothing" lives here. A factory that raises therefore
        leaves the consumer's `drain` a closed bridge rather than one it waits on forever.
        """
        if self._request_scope_factory is None:
            return contextlib.nullcontext()
        return request_scope(self._request_scope_factory())

    async def _run_steps(  # noqa: C901, PLR0912, PLR0915 - the one place the run's frames are yielded
        self,
        url4: str,
        trace: TraceContext | None,
        bridge: _Bridge,
        state: _RunState,
        started: float,
        declarations: DefinitionSet | None,
        question: PreparedQuestion | None = None,
    ) -> AsyncIterator[ExecStep]:
        """Drive the engine task and yield its wire frames, ending with `Completed`.

        The engine runs in a separate task (`_drive`) while this generator drains its events
        through the `_Bridge`, so a slow consumer never blocks the engine's synchronous
        observer callback. On exit — including early return by the caller not exhausting the
        iterator — any still-running driving task is cancelled and awaited, and an already
        finished task's exception (if not itself a cancellation) is retrieved so it isn't
        reported as "never retrieved".
        """

        async def _drive() -> _EvalResult:
            # FEATURE (OME-1119, F2): outbound Gateway calls inherit trace and caller scope
            # from the single driving task.
            #
            # WHY: `execute` is an async generator; callers may advance it from copied
            # contexts. Bind and reset ContextVar tokens here to avoid a cross-context reset
            # (`test_a_cancelled_run_records_stopped`).
            # INVARIANT: the outer `finally` closes the bridge even if the scope factory
            # raises, so the consumer never waits on an open bridge after the driver fails.
            try:
                # FEATURE (OME-1970 PR 7): one run token and one set of uploaded Case files per
                # run, bound here so every model call the run spawns shares them.
                with (
                    run_trace_scope(trace),
                    self._scope_context(),
                    capture_outcomes() as tally,
                    run_case_files() as case_files,
                ):
                    _bind_frozen_copy_mode(tally)
                    state.capture_tally = tally
                    try:
                        # WHY a None set binds nothing: only a direct or non-text run is unscanned.
                        # INVARIANT: the question pair lives with the lease and is
                        # revoked however the run ends.
                        with (
                            bind_declarations(declarations, terminal=True),
                            self._question_pair(question) as target,
                        ):
                            return await self._evaluate_in_copy(
                                url4, trace, bridge, tally, declarations, target
                            )
                    finally:
                        # INVARIANT (OME-1970 PR 7 review): however the run ends, it ends only
                        # once no upload of its own is pending and no decode runs, so none
                        # reaches the gateway after the run or races the world's client close.
                        await case_files.aclose()
            finally:
                bridge.close()

        task = asyncio.ensure_future(_drive())
        try:
            async for ev in bridge.drain():
                for frame in state.map(ev):
                    yield frame
            try:
                eval_result = await task
            except Exception:
                # FEATURE: OME-1307 (design §5.2 item 6) — a FAILED capture or replay run still
                # states its copy. Only the `capture.*` attributes: a failed run's cache counters
                # are not exact. A cancelled run is not an `Exception` and states nothing.
                for frame in _failed_run_logs(state.capture_tally):
                    yield frame
                raise
            for frame in _closing_logs(bridge, state.cache_counters, state.capture_tally):
                yield frame
            # WHY before the refusal (OME-1988): a refused run made and paid for every call.
            subtree = state.build_subtree()
            _refuse_an_unvouched_summary(subtree)
            # WHY to_thread: for a spilled result this hashes and writes up to hard_cap
            # bytes — synchronous disk work that would otherwise stall the very loop that
            # pumps heartbeats, letting a client declare a FINISHING run dead.
            result = await asyncio.to_thread(
                state.build_result,
                eval_result.body,
                inline_cap=self._result_cap,
                hard_cap=self._hard_cap,
                store=self._artifact_store,
                media_type=eval_result.media_type,
                spool=bound_result_spool(),
                sink=self._result_sink,
            )
            # FEATURE (OME-1069): recorded BEFORE the Completed yield, because
            # `lifecycle.run` breaks out of its `async for` on Completed and never resumes
            # this generator — code after the yield would never run. The summary is the
            # operator's one-stop answer in a Job's logs; exact-only, like the stream's
            # own cost frames.
            self._record_summary("succeeded", trace, started, bridge, state, subtree=subtree)
            yield Completed(result=result, subtree_cost=subtree)
        finally:
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            elif not task.cancelled():
                task.exception()

    def _question_pair(
        self, question: PreparedQuestion | None
    ) -> contextlib.AbstractContextManager[DagNode | None]:
        """The run's prepared root as its url4 target, or nothing for every other run.

        FEATURE (Unit 6, C3): the answer node over the question node, both run by `url4.dag.run`
        in place of the root's text, so url4 observes, bounds and cancels them like any node.
        """
        if question is None:
            return contextlib.nullcontext()
        node = self._node
        if not isinstance(node, Url4Node):
            raise ResolutionError(
                "a prepared question needs a url4 node world", code="internal_error", permanent=True
            )
        return question.pair(evaluate_port(node))

    async def _evaluate_in_copy(
        self,
        url4: str,
        trace: TraceContext | None,
        bridge: _Bridge,
        tally: CaptureTally,
        scanned: DefinitionSet | None,
        target: DagNode | None = None,
    ) -> _EvalResult:
        """Run the run's work, in a capture run between the opening and the sealing of its copy.

        FEATURE: OME-1307 (design §5.2). A copy that cannot open leaves the run to go on uncaptured
        and partial. The copy is sealed after the steps, also when they failed, so a failed run
        leaves a replayable copy; it is NEVER sealed after a cancellation — a cancelled run is
        partial and its copy stays open, which a replay refuses.
        """
        if tally.mode == "replay":
            await check_replay_manifest(self._node, tally.frozen_copy_id)
        if tally.mode != "capture":
            return await self._evaluate(url4, trace, bridge, target)
        tally.frozen_copy_id = await open_frozen_copy(self._node)
        tally.open_failed = tally.frozen_copy_id is None
        cancelled = False
        try:
            return await self._evaluate(url4, trace, bridge, target)
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            if tally.frozen_copy_id is not None and not cancelled:
                # INVARIANT: the seal expects the scanned set, never a re-read of the live lease.
                tally.sealed = await seal_frozen_copy(self._node, tally.frozen_copy_id, scanned)

    async def _evaluate(
        self,
        url4: str,
        trace: TraceContext | None,
        bridge: _Bridge,
        target: DagNode | None = None,
    ) -> _EvalResult:
        """Run the run's work on this task: a DAG for an expression, one handler for a direct
        run (PRD 04). Either way the observation events reach `bridge`.

        A prepared root runs its ``target`` pair in place of its text, under the same scopes.
        """
        if self._run_shape == "chat":
            return await self._dispatch_chat(url4, trace, bridge)
        if self._run_shape == "direct":
            return await self._dispatch_direct(url4, trace, bridge)
        # FEATURE (OME-1548): a picture Benchmark's Cases route reads the linked Candidate from
        # the run's own url4, to refuse a model that can't see pictures before any paid call.
        # INVARIANT (OME-1811, #1450 F1b / §4): an engine run is a node context like
        # `Url4Node.evaluate`, so every url4:// remote-node call fails
        # `x.remote_node_unsupported` (permanent) before any DNS lookup or request.
        # FEATURE (OME-1989): a run the provider's refusals stopped ends here with one run-level
        # `provider_key_refused`, raised as the scope closes, never a Report of failed Cases.
        # FEATURE (SyftHub route, plan PD29): a SyftHub credential refusal ends the run the same
        # way, with the route code (`syfthub_credential_missing` or `syfthub_credential_refused`).
        # INVARIANT (Unit 6): the pair keeps the root's text for the run's own scope, so a
        # prepared run is scoped exactly as its inline run's root.
        root: str | DagNode = url4 if target is None else target
        with run_expression_scope(url4), key_refusal_as_url4_error(), refused_key_scope():
            if trace is not None:
                body = await refuse_remote_nodes(
                    url4_run(
                        root,
                        self._io,
                        observer=bridge,
                        trace_id=trace.trace_id,
                        root_span_id=trace.root_span_id,
                        **self._run_kwargs,
                    )
                )
            else:
                body = await refuse_remote_nodes(
                    url4_run(root, self._io, observer=bridge, **self._run_kwargs)
                )
        return _EvalResult(body)

    async def _dispatch_chat(
        self, recipe: str, trace: TraceContext | None, bridge: _Bridge
    ) -> _EvalResult:
        """A chat run: the turn route as ONE observed node, the result typed as a CHAT_RESULT."""
        body = await dispatch_chat_turn(
            self._node,
            recipe,
            chat_input=self._chat_input,
            reader=self._chat_input_reader,
            observer=bridge,
            trace_id=trace.trace_id if trace is not None else None,
            root_span_id=trace.root_span_id if trace is not None else None,
        )
        # WHY: an endpoint result carries no media type (url4 DirectResult), so the run states it
        # (chat-run CR-S1).
        return _EvalResult(body, CHAT_RESULT_MEDIA_TYPE)

    async def _dispatch_direct(
        self, target: str, trace: TraceContext | None, bridge: _Bridge
    ) -> _EvalResult:
        """Run a direct run's ONE handler, reported to `bridge` as a one-node run.

        `dispatch_direct` emits the events a single-call DAG run would (RunStarted, one
        NodeStarted/NodeFinished pair with the handler's Usage and ModelResponse on it), so
        `_RunState` maps them to the SAME span and cost frames — no second mapping to drift.

        INVARIANT (D1): no DAG runs here. `dispatch_direct` has no path to the eval branch and
        refuses an eval-path target with `direct_eval_refused` — the child's own check, after
        the App's (MC-D1: a tampered queue message).

        INVARIANT (D1): a direct run reaches only a MOUNT — a route `build_world` recorded
        before Benchmarks installed. WHY the child checks too: its world also serves the
        benchmark, candidate and judge endpoints, and a direct run carries `origin="sync"`, so a
        tampered message naming one would run it with a caller-chosen `X-Answer-Seed`. It is
        refused as `endpoint_not_found`, as the App refuses an unmounted path.
        """
        node = self._node
        if not isinstance(node, Url4Node):
            raise ResolutionError(
                "a direct run needs a url4 node world", code="internal_error", permanent=True
            )
        path = target.partition("?")[0]
        mounts = direct_mount_paths(node)
        served = served_routes(node)
        # Only a route the node SERVES but did not record as a mount is refused here; any other
        # target keeps `dispatch_direct`'s own code (`direct_eval_refused`, `endpoint_not_found`).
        if target not in mounts and path not in mounts and (target in served or path in served):
            raise ResolutionError(
                f"a direct run may reach only a mount, not {path!r}",
                code=ErrorCode.ENDPOINT_NOT_FOUND,
                permanent=True,
            )
        result = await dispatch_direct(
            node,
            target,
            observer=bridge,
            trace_id=trace.trace_id if trace is not None else None,
            root_span_id=trace.root_span_id if trace is not None else None,
        )
        return _EvalResult(result.body, result.media_type)

    def _record_summary(
        self,
        outcome: RunOutcome,
        trace: TraceContext | None,
        started: float,
        bridge: _Bridge,
        state: _RunState,
        *,
        subtree: CostUsageData | None = None,
        error: BaseException | None = None,
    ) -> None:
        """Record the run's process-level summary (OME-1069).

        Exact-only, like the rest of the run's accounting: cost is stated only for a run that
        made every call (``subtree``: a success, or a run refused for its run summary), and
        cache counters only for a success — a failed run's figures are partial and must not
        read as exact. The error code/type follow the stream's own `_error_info`
        vocabulary.
        """

        code = getattr(error, "code", None) if error is not None else None
        self._last_summary = RunSummary(
            outcome=outcome,
            trace_id=trace.trace_id if trace is not None else None,
            error_code=code if isinstance(code, str) else None,
            error_type=type(error).__name__ if error is not None else None,
            duration_s=time.monotonic() - started,
            cost_usd=subtree.cost.total_usd if subtree is not None else None,
            pricing_version=subtree.pricing_version if subtree is not None else None,
            cache_attributes=_summary_attributes(state, outcome),
            dropped_logs=bridge.dropped,
            high_water=bridge.high_water,
        )

    def last_summary(self) -> RunSummary | None:
        """The most recent run's process-level summary, or None if no run executed.

        FEATURE (OME-1069): read by the composition root after `lifecycle.run` returns to
        log the run's terminal outcome and summary. `None` covers both "never executed"
        and "the caller closed the generator before it completed" — the two shapes a
        caller cannot tell apart, and neither has a summary to state.
        """

        return self._last_summary

    async def _resolve_world(self) -> None:
        """Build the world on first execute. Idempotent; a failure leaves nothing to close.

        The factory owns cleanup of anything it allocated before failing, so there is no
        half-built world to tear down here.
        """
        if self._io is None and self._world_factory is not None:
            self._io, self._world_aclose = await self._world_factory()
        # The world NODE a direct call dispatches on — captured from `self._io` BEFORE any
        # wrap below, whether `self._io` just came from the factory or was injected directly
        # (a wrapper is not a node: a direct run is one call, with nothing to fan out or
        # bound). Captured only once, gated on the same `_io_wrapped` flag the wrap below
        # sets: on a later `execute` of the same executor, `self._io` is already the WRAPPED
        # layer, and re-reading it here would replace the real node with its own wrapper.
        if not self._io_wrapped:
            self._node = self._io
        # FEATURE (OME-908): the admission wrapper binds ONCE, to whatever io this run
        # uses — the resolved world or a directly injected test io — and a second
        # `execute` on the same executor must not wrap the wrapper.
        if self._io_wrap is not None and self._io is not None and not self._io_wrapped:
            self._io = self._io_wrap(self._io)
            self._io_wrapped = True

    async def _aclose_world(self) -> None:
        if self._world_aclose is None:
            return
        try:
            await self._world_aclose()
        except Exception:  # noqa: BLE001 - teardown failure must not mask the run's real outcome
            _logger.warning("aigateway world teardown failed", exc_info=True)


__all__ = ["Url4Executor"]
