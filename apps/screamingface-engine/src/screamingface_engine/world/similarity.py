"""The similarity route: one embedding call gives the similarity matrix of a step's voters.

FEATURE: OME-2183 unit 3, route `/ensemble/similarity/v1` (PRD similarity-call section 2.1). The
route reads the SIMILARITY_SPEC and the voters with the combine core's own parser and steps, sends
the distinct voter texts to the embedding server, and returns one SIMILARITY_RESULT text with the
cost of the call in its accounting record.

WHY no url4 import: `tests/unit/test_url4_executor.py` pins the modules that import url4. The
handler raises `RunnerRequestError`, and `world/gateway_endpoints.py` converts it at the route.
INVARIANT: the route reaches the server only through the `EmbeddingClient` port (C10).
INVARIANT: no answer text, no vector and no key in a log line, an error text or the result (SC-20,
SC-22). The one log line of a call has counts, the model id, the code and the status only.
INVARIANT: a failed call fails the step: never a fallback to an exact vote (ans:Q10).

FEATURE: OME-2183 unit 4 (PRD similarity-call SC-S8 to SC-S10, contracts C5, plan P2). In a capture
Run the route stores its result in the frozen copy through the tool lane; in a replay it reads the
stored result, checks it against the voters and makes no embedding call.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Literal

from screamingface_engine.benchmarks.case_context import current_capture_case
from screamingface_engine.capture_outcomes import (
    CaptureOutcome,
    current_capture_tally,
    record_capture_outcome,
    request_digest,
)
from screamingface_engine.combine.endpoint import read_similarity_voters
from screamingface_engine.combine.ports import (
    Answer,
    CombineError,
    SimilarityMismatch,
    canonical_decimal,
)
from screamingface_engine.combine.registry import OperatorRegistry
from screamingface_engine.combine.similarity import (
    check_similarity,
    parse_similarity_result,
    text_digest,
)
from screamingface_engine.combine.similarity_spec import SimilaritySpec
from screamingface_engine.operation_accounting import (
    OperationAccounting,
    OperationCache,
    OperationUsage,
    SignalAccounting,
)
from screamingface_engine.operation_calls import operation_call_identity, record_operation_call
from screamingface_engine.request_scope import RequestScope, RequestScopeError, current_scope
from screamingface_engine.world import gateway_transport
from screamingface_engine.world.connector import frozen_tool_results
from screamingface_engine.world.embedding_client import (
    EMBEDDING_BAD_RESPONSE,
    EMBEDDING_TOO_MANY_INPUTS,
    EmbeddingCallError,
    EmbeddingClient,
)
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.similarity_matrix import (
    MAX_DISTINCT_TEXTS,
    call_cost,
    distinct_texts,
    result_text,
    similarity_rows,
)
from screamingface_engine.world.web_tools import FrozenToolResults, capture_tool_result

if TYPE_CHECKING:
    import httpx

SIMILARITY_ROUTE = "/ensemble/similarity/v1"
SIMILARITY_UNSUPPORTED = "similarity_unsupported"
EMBEDDINGS_PROVIDER = "embeddings"
_BINDING = re.compile(r"similarity_\d+")  # same \d+ as benchmarks/operation_outputs.py

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _Outcome:
    """The result text of one call, its accounting, and where the matrix came from."""

    text: str
    accounting: OperationAccounting
    signals: SignalAccounting
    source: Literal["none", "live", "replay"]


class SimilarityEndpoint:
    """The url4 handler of the similarity route (contracts C1 to C4)."""

    __slots__ = ("_client", "_gateway", "_price", "_registry")

    def __init__(
        self,
        *,
        client: EmbeddingClient | None,
        price_usd_per_million_tokens: Decimal | None,
        gateway_client: httpx.AsyncClient,
        registry: OperatorRegistry,
    ) -> None:
        self._client = client
        self._price = price_usd_per_million_tokens
        # AIDEV-NOTE: the aigateway client of the world, for the frozen copy of unit 4 only; the
        # embedding call never goes through aigateway (ans:Q2).
        self._gateway = gateway_client
        self._registry = registry

    async def __call__(self, context: str, intent: str, params: Mapping[str, str]) -> str:
        client = self._client
        # WHY first (P3, P13): the installer gives no client when the setting is not enabled, so
        # this is the only check. An Engine with no usable server refuses each call, before it
        # reads the request and with no log line; the runner logged the setting one time at start.
        if client is None:
            raise RunnerRequestError(
                "the Engine has no usable embedding server, so a similarity vote cannot run here",
                code=SIMILARITY_UNSUPPORTED,
                permanent=True,
            )
        if set(params) != {"binding"} or not _BINDING.fullmatch(params["binding"]):
            raise RunnerRequestError(
                "a similarity call takes binding=similarity_N and no other parameter",
                code="combine_spec_invalid",
                permanent=True,
            )
        try:
            spec, voters = read_similarity_voters(self._registry, intent, context)
        except CombineError as exc:
            raise RunnerRequestError(str(exc), code=exc.code, permanent=True) from exc
        values = _values(voters)
        texts = distinct_texts(values)
        started = time.monotonic()
        try:
            if len(texts) > MAX_DISTINCT_TEXTS:
                raise EmbeddingCallError(
                    f"a similarity call takes at most {MAX_DISTINCT_TEXTS} distinct texts",
                    code=EMBEDDING_TOO_MANY_INPUTS,
                    permanent=True,
                )
            with operation_call_identity(SIMILARITY_ROUTE, params):
                outcome = await self._run(client, spec, voters, values, texts, _bound_scope())
                record_operation_call(outcome.text, "stop", outcome.accounting, outcome.signals)
        except RunnerRequestError as exc:
            _log_failure(spec.model, exc, len(voters), texts, _elapsed_ms(started))
            raise
        logger.info(
            "similarity call model=%s voters=%d texts=%d chars=%d duration_ms=%d source=%s",
            spec.model,
            len(voters),
            len(texts),
            _chars(texts),
            _elapsed_ms(started),
            outcome.source,
        )
        return outcome.text

    async def _run(
        self,
        client: EmbeddingClient,
        spec: SimilaritySpec,
        voters: Sequence[Answer],
        values: tuple[str, ...],
        texts: tuple[str, ...],
        scope: RequestScope | None,
    ) -> _Outcome:
        # WHY no call under two texts (SC-S5, SC-S6): equal texts are 1 and an empty text is 0
        # with no vector, so exact agreement stays free.
        if len(texts) < 2:
            return _no_call(spec, voters, values)
        frozen = (
            None
            if scope is None
            else frozen_tool_results(self._gateway, gateway_transport._headers(scope), scope)
        )
        if scope is None or frozen is None:
            return await self._live(client, spec, voters, values, texts, scope)
        return await self._frozen(client, frozen, spec, voters, values, texts, scope)

    async def _frozen(
        self,
        client: EmbeddingClient,
        frozen: FrozenToolResults,
        spec: SimilaritySpec,
        voters: Sequence[Answer],
        values: tuple[str, ...],
        texts: tuple[str, ...],
        scope: RequestScope,
    ) -> _Outcome:
        """One call of a capture or a replay Run, on the tool lane of its frozen copy (C5)."""
        description = similarity_description(spec.model, values)
        digest = request_digest(description)
        tally = current_capture_tally()
        # INVARIANT (design §5.4, as `web_tools._executed`): with no tally, each call would send
        # occurrence 0, so the call fails loudly.
        if tally is None:
            raise RuntimeError("a frozen-copy similarity call needs the run's capture tally bound")
        case_id, case_key = current_capture_case()
        # INVARIANT (SC-S17): the occurrence is taken before the call, so a retry of the source
        # takes the next occurrence in capture and in replay.
        occurrence = tally.next_occurrence(case_key, "tool", digest)
        if frozen.replay:
            return await self._replay(frozen, description, case_key, occurrence, spec, voters)
        try:
            outcome = await self._live(client, spec, voters, values, texts, scope)
        except BaseException:
            # WHY (SC-S16, D1): a failed or cancelled call has no result to store; the occurrence
            # is not answered.
            record_capture_outcome(
                CaptureOutcome(
                    "tool",
                    "error",
                    digest,
                    case_id=case_id,
                    case_key=case_key,
                    occurrence=occurrence,
                    answered=False,
                )
            )
            raise
        # WHY no check of the status (SC-S8): a failed store makes the capture partial and does
        # not change the answer of the route.
        await capture_tool_result(
            frozen, description, digest, outcome.text, case_key, occurrence, case_id
        )
        return outcome

    async def _replay(
        self,
        frozen: FrozenToolResults,
        description: Mapping[str, object],
        case_key: str,
        occurrence: int,
        spec: SimilaritySpec,
        voters: Sequence[Answer],
    ) -> _Outcome:
        """The stored result of the call, checked against the voters (SC-S9, P2).

        INVARIANT: no embedding call and no matrix; a lookup failure (frozen_copy_miss,
        frozen_copy_unavailable) passes through.
        """
        text = await frozen.lookup(description, case_key, occurrence)
        try:
            parsed = parse_similarity_result(text)
            check_similarity(parsed, voters)
            if parsed.model != spec.model:
                raise SimilarityMismatch("the similarity result breaks the rule: the model")
        except CombineError as exc:
            raise RunnerRequestError(str(exc), code=exc.code, permanent=True) from exc
        # WHY 0 (ans:Q24): a replay spends nothing, as a replayed chat call.
        gateway_transport.report_priced_call(EMBEDDINGS_PROVIDER, spec.model, 0, Decimal(0))
        accounting = _accounting(
            spec.model, parsed.input_tokens, "0", cache="hit", latency_ms=0, attempts=0
        )
        # WHY the original numbers: a Budget is charged as a replayed chat call charges it.
        signals = SignalAccounting(
            cost_usd=float(Decimal(parsed.cost_usd)),
            latency_ms=None,
            tokens_in=None if parsed.input_tokens is None else float(parsed.input_tokens),
            tokens_out=0.0,
        )
        return _Outcome(text, accounting, signals, "replay")

    async def _live(
        self,
        client: EmbeddingClient,
        spec: SimilaritySpec,
        voters: Sequence[Answer],
        values: tuple[str, ...],
        texts: tuple[str, ...],
        scope: RequestScope | None,
    ) -> _Outcome:
        # WHY the scope deadline (SC-S16): the adapter bounds each attempt by the time that
        # remains for the Run.
        reply = await client.embed(
            spec.model, texts, deadline=None if scope is None else scope.deadline
        )
        cost = call_cost(reply.cost, reply.prompt_tokens, self._price)
        if cost is None:
            # WHY refused (P12, SC-S25): a priced call with no cost and no token count has no
            # cost the Engine can compute, and a zero would hide a real spend.
            raise EmbeddingCallError(
                "the embedding server reply is not valid: a price is set and the reply has no "
                "cost and no token count",
                code=EMBEDDING_BAD_RESPONSE,
                permanent=True,
                status=200,
            )
        cost_text = canonical_decimal(cost)
        text = result_text(
            # INVARIANT (L2): the model id of the step, never the model name of the reply.
            model=spec.model,
            dimensions=len(reply.vectors[0]),
            members=[voter.member_id for voter in voters],
            values=values,
            rows=similarity_rows(values, texts, reply.vectors),
            input_tokens=reply.prompt_tokens,
            cost_usd=cost_text,
        )
        gateway_transport.report_priced_call(
            EMBEDDINGS_PROVIDER, spec.model, reply.prompt_tokens, cost
        )
        accounting = _accounting(
            spec.model,
            reply.prompt_tokens,
            cost_text,
            cache="bypass",
            latency_ms=reply.latency_ms,
            attempts=reply.attempts,
        )
        signals = SignalAccounting(
            cost_usd=float(cost),
            latency_ms=float(reply.latency_ms),
            tokens_in=None if reply.prompt_tokens is None else float(reply.prompt_tokens),
            tokens_out=0.0,
        )
        return _Outcome(text, accounting, signals, "live")


def similarity_description(model: str, values: Sequence[str]) -> dict[str, object]:
    """The tool description of one similarity call in the frozen copy (contracts C5).

    INVARIANT: the digests of all voters in author order, the same list as the result digests.
    """
    return {
        "tool": "embedding_similarity",
        "arguments": {"model": model, "digests": [text_digest(value) for value in values]},
    }


def _values(voters: Sequence[Answer]) -> tuple[str, ...]:
    values: list[str] = []
    for voter in voters:
        if voter.value is None:
            # INVARIANT: parse_context and the extract step make a voter with no value impossible.
            raise RuntimeError("a similarity voter has no normalized value")
        values.append(voter.value)
    return tuple(values)


def _no_call(spec: SimilaritySpec, voters: Sequence[Answer], values: tuple[str, ...]) -> _Outcome:
    """The result when fewer than two distinct texts need no call: no usage report, cost "0"."""
    text = result_text(
        model=spec.model,
        dimensions=None,
        members=[voter.member_id for voter in voters],
        values=values,
        rows=similarity_rows(values, distinct_texts(values), ()),
        input_tokens=0,
        cost_usd="0",
    )
    accounting = _accounting(spec.model, 0, "0", cache="bypass", latency_ms=0, attempts=0)
    signals = SignalAccounting(cost_usd=0.0, latency_ms=0.0, tokens_in=0.0, tokens_out=0.0)
    return _Outcome(text, accounting, signals, "none")


def _accounting(
    model: str,
    input_tokens: int | None,
    cost_text: str,
    *,
    cache: Literal["bypass", "hit"],
    latency_ms: int,
    attempts: int,
) -> OperationAccounting:
    """The accounting record of one similarity call.

    WHY zeros for the output, cache and reasoning tokens: an embedding call has none, and a null
    would make the token totals of the Candidate null (absence is contagious,
    `operation_accounting.py`). WHY one bypass when no call was made: the cache model needs one
    response, and no cache served this result.
    """
    return OperationAccounting(
        provider=EMBEDDINGS_PROVIDER,
        request_model=model,
        response_model=None,
        usage=OperationUsage(
            input_tokens=input_tokens,
            output_tokens=0,
            cache_read_tokens=0,
            cache_creation_tokens=0,
            reasoning_tokens=0,
            cost_usd=cost_text,
        ),
        provider_latency_ms=latency_ms,
        provider_attempts=attempts,
        cache=OperationCache(
            hits=1 if cache == "hit" else 0,
            misses=0,
            bypasses=1 if cache == "bypass" else 0,
            unknown=0,
        ),
    )


def _bound_scope() -> RequestScope | None:
    try:
        return current_scope()
    except RequestScopeError:
        return None


def _chars(texts: Sequence[str]) -> int:
    return sum(len(text) for text in texts)


def _elapsed_ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


def _log_failure(
    model: str, exc: RunnerRequestError, voters: int, texts: Sequence[str], duration_ms: int
) -> None:
    """The one failure line of a call (SC-S15, SC-S20): the code and the status, never a text."""
    status = exc.status if isinstance(exc, EmbeddingCallError) else None
    logger.error(
        "similarity call failed model=%s code=%s status=%s voters=%d texts=%d chars=%d "
        "duration_ms=%d",
        model,
        exc.code,
        "-" if status is None else status,
        voters,
        len(texts),
        _chars(texts),
        duration_ms,
    )


__all__ = [
    "SIMILARITY_ROUTE",
    "SIMILARITY_UNSUPPORTED",
    "SimilarityEndpoint",
    "similarity_description",
]
