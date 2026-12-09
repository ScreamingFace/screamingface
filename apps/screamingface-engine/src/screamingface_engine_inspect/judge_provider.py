# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against. Only unresolved-import
# reporting is relaxed; every other diagnostic stays on, and with the extra installed
# these imports type-check normally.
"""The gateway-backed judge provider — an imported eval's judge is one of OUR calls.

Think of it as a switchboard plug: an imported scorer asks inspect for a model named
``screamingface/<gateway-model-id>`` and, instead of calling OpenAI or Anthropic
directly, the call comes out of the engine's own wall socket — the node route the
aigateway connector serves. There it is routed, metered into the run's usage sink
(and so into ``cost_usd``), and identity-stamped like every other model call in the
run. FEATURE: model-graded imported benchmarks grade through our gateway (OME-1240).

Stages, in execution order (see :meth:`_GatewayJudgeModelAPI.generate`):

    Stage 1 — scope checks: the bound :class:`JudgeTransport` (a ContextVar the
              aggregate wiring binds around grading) must exist — unbound refuses
              loudly, a judge call may NEVER leave the engine except through the
              node's model route; a tool-bearing call refuses (plain chat only);
              and any config field outside the transport allowlist refuses by
              name — the wire carries only the row's pinned params. Two
              exceptions: on a row that declares judge passes, ``seed`` is read
              as the pass number and sent as the pass's seed (OME-1527 R12); and
              ``response_schema`` (structured output) is sent as OpenAI's
              ``response_format``, spelled the way inspect's own OpenAI provider
              spells it (OME-1875, :func:`_params_with_response_format`).
    Stage 2 — fold the judge's chat messages into the candidate input envelope
              (``screamingface.candidate-input.v1``), the exact shape the
              connector's ``_messages`` decoder reads. Tool messages refuse —
              judge prompts are plain chat (§7 scope).
    Stage 3 — encode the sub-request URL (``/<model>?[params&]q=(envelope)``,
              the wire codec's own encoder) and fetch it through the transport.
              The route is the model name's tail verbatim: ``screamingface/x/y``
              calls route ``/x/y`` — no second mapping to drift. Inside
              :func:`fresh_judge_draw` (a redraw), the fetch runs under a request
              scope that opts out of the gateway's exact-request cache.
    Stage 4 — return the completion text as inspect's ``ModelOutput``, with the reply's
              origin (live, cache, replay) in its metadata under
              :data:`REPLY_ORIGIN_KEY`, as the connector recorded it. Errors
              propagate: the scorer adapter's Stage-3 catch turns them into the Case's
              named ``scorer_error``, never an aborted aggregate.

INVARIANT: this module never talks HTTP and holds no credentials — the transport's
fetch is the node's in-process dispatch, and everything past it (auth, retries,
metering, identity headers) is the connector's one implementation.
"""

from __future__ import annotations

import base64
import contextvars
import hashlib
import json
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass, field
from typing import Any, Final

from inspect_ai.model import (
    ChatMessage,
    GenerateConfig,
    ModelAPI,
    ModelOutput,
    ResponseSchema,
    get_model,
    model_roles,
    modelapi,
)

# WHY the private import: init_model_roles is the setter inspect's own eval() uses
# to bind roles; the public model_roles() is read-only (OME-1370).
from inspect_ai.model._model import init_model_roles
from inspect_ai.tool import ToolChoice, ToolInfo

from screamingface_engine.benchmarks.contract import CANDIDATE_INPUT_SCHEMA
from screamingface_engine.request_scope import RequestScope, current_scope, request_scope
from screamingface_engine.world.fresh_judge_retry import without_gateway_cache
from screamingface_engine.world.reply_origin import ReplyOrigin, watch_reply_origin
from screamingface_engine.world.request_parameters import (
    ANSWER_SEED_PARAM,
    RESPONSE_FORMAT_B64_PARAM,
    model_params,
)
from url4.wire.subrequest import encode_subrequest

#: One in-process node fetch: a relative sub-request URL in, the completion text out.
JudgeFetch = Callable[[str], Awaitable[str]]

#: inspect's provider-registry key: scorer model strings spell ``screamingface/<route>``.
PROVIDER_NAME = "screamingface"

#: The ``ModelOutput.metadata`` key carrying where the judge's reply came from: ``"live"``,
#: ``"cache"``, ``"replay"``, or ``None`` when the connector reported nothing. The redraw
#: helper reads it: a recorded reply is never redrawn (spec 2026-10-16-judge-redraw-live-only).
REPLY_ORIGIN_KEY: Final = "screamingface_reply_origin"

#: Chat roles the candidate input envelope admits — the connector's own closed set
#: minus "developer", which inspect's message types never produce.
_ENVELOPE_ROLES = frozenset({"system", "user", "assistant"})

#: The highest judge pass a scorer may name. Far above any pass count a Benchmark declares
#: (draco grades 5), and low enough that a real seed (a hash, a timestamp) refuses instead of
#: passing as a pass number.
MAX_JUDGE_PASS: Final[int] = 100


@dataclass(frozen=True, slots=True)
class JudgeTransport:
    """One run's judge wall socket: the node's fetch plus the judge's pinned params.

    Attributes:
        fetch: the node's in-process relative fetch (``Url4Node.fetch`` bound with
            ``relative=True``) — the ONLY exit a judge call has.
        params: protocol params pinned at import time (e.g. ``temperature``),
            emitted on the wire before ``q=``; part of the judge's benchmark identity.
    """

    fetch: JudgeFetch
    params: Sequence[tuple[str, str]] = ()
    #: The benchmark the judge grades for (OME-1240 observability): with it set, every
    #: judge call registers against its Case's evidence, so the run's payload-free
    #: grading join attributes the judge's tokens/cost/latency per Case.
    benchmark_id: str | None = None
    #: The row grades over judge passes (OME-1527 R12): a scorer may then name pass ``k`` as
    #: ``GenerateConfig(seed=k)``, sent as ``seed=k`` after the pinned params, and a call
    #: naming no pass is refused. False refuses a scorer's seed like any other
    #: grade-affecting setting.
    seed_per_pass: bool = False
    #: The row's ``JudgeSpec.redraw_repeats`` (OME-1478): a judge call that repeats, in the
    #: same Case and the same bytes, one whose reply came back live skips the gateway cache,
    #: so the scorer's own re-ask (hle's ``max_grader_attempts``) is a new draw.
    redraw_repeats: bool = False
    #: Where each judge call's last reply came from, by (Case, sha256 of the call): what
    #: ``redraw_repeats`` reads. One per transport, so one run's grading pass.
    last_origins: dict[tuple[int | str | None, str], ReplyOrigin | None] = field(
        default_factory=dict, compare=False, repr=False
    )


class JudgeReplyBlank(RuntimeError):
    """The judge's reply was blank — a successful call that carries no verdict at all.

    WHY its own class: the redraw helper treats this one refusal as an unparseable reply
    and asks again (judges do send blanks: DRACO's reply format names ``empty`` as a
    rejection reason); every other provider error still propagates on the first ask. A
    ``RuntimeError`` so existing catches still see it.

    ``origin`` says where the blank came from (:data:`REPLY_ORIGIN_KEY`); a recorded blank
    is final, like any recorded reply.
    """

    def __init__(self, message: str, *, origin: ReplyOrigin | None = None) -> None:
        super().__init__(message)
        self.origin: ReplyOrigin | None = origin


_transport: contextvars.ContextVar[JudgeTransport | None] = contextvars.ContextVar(
    "screamingface_judge_transport", default=None
)


@contextmanager
def bound_judge_transport(transport: JudgeTransport) -> Iterator[None]:
    """Bind the judge wall socket for the duration of one grading pass.

    INVARIANT: the binding never leaks past its context — the next benchmark's grade
    starts unplugged, so a benchmark that pins no judge cannot ride another's socket.
    """

    token: contextvars.Token[JudgeTransport | None] = _transport.set(transport)
    try:
        yield
    finally:
        _transport.reset(token)


#: Set inside :func:`fresh_judge_draw`: the judge call in flight is a redraw.
_fresh_draw: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "screamingface_judge_fresh_draw", default=False
)


@contextmanager
def fresh_judge_draw() -> Iterator[None]:
    """Mark the enclosed judge calls as redraws, each a fresh sample from the judge.

    WHY: a redraw sends the same bytes as the ask before it, and the AI Gateway's
    exact-request cache (on by default) would answer it with the same unparseable text.
    Inside this block the provider sends its fetch under a request scope whose cache
    policy opts out, which the connector writes as ``cache: {"use-cache": false}``
    (``world/cache.py``). Neither the wire request nor its accounting key changes, so the
    redraw's cost still lands on its Case (OME-1527 R3).
    """

    token: contextvars.Token[bool] = _fresh_draw.set(True)
    try:
        yield
    finally:
        _fresh_draw.reset(token)


def _gateway_cache_opt_out() -> AbstractContextManager[RequestScope]:
    """Rebind the run's request scope with one change: this call skips the gateway cache.

    INVARIANT: no bound scope raises ``RequestScopeError`` — a redraw that cannot opt out
    would re-read the cached broken reply, so it refuses instead of pretending to redraw.
    """

    return request_scope(without_gateway_cache(current_scope()))


def _pinned_generation_settings(params: Sequence[tuple[str, str]]) -> GenerateConfig:
    """The row's pinned judge params that inspect's ``GenerateConfig`` has a field for.

    WHY: a scorer that looks up its role with a stanza (``get_model(role=..., config=...)``)
    gets the stanza's settings filled into every field the bound model left unset. Bound
    bare, the stanza's values would reach ``_refuse_config_overrides`` and a pin that differs
    from them would be refused on every call. Worked example (OME-1939): hle pins
    ``max_tokens=131072`` and inspect_evals' default.yaml stanza says ``max_tokens=32768``;
    bound bare, the judge asks for 32768 and the guard refuses it; bound with these settings,
    the role keeps 131072 and the guard admits it. A pin with no ``GenerateConfig`` field
    (``web_search``) is left out here and still reaches the wire through the transport.
    """

    # WHY model_params: the same coercion the guard compares against ("131072" → 131072).
    carried: dict[str, object] = model_params(dict(params))
    known: dict[str, object] = {
        name: value for name, value in carried.items() if name in GenerateConfig.model_fields
    }
    return GenerateConfig.model_validate(known)


@contextmanager
def judge_filling_model_role(
    role: str, model: str, params: Sequence[tuple[str, str]] = ()
) -> Iterator[None]:
    """Fill one inspect model role with our gateway judge for one grading pass.

    Most inspect judges never name a model — they call ``get_model(role="grader")``
    and expect the eval runner to have bound the role. Outside inspect's own eval
    loop nobody has, so this binds ``role`` to ``screamingface/<model>``: the scorer's
    lookup then resolves to THIS provider, and the call rides the bound transport
    like any named judge (OME-1370).

    ``params`` are the row's pinned judge params. The bound model carries the ones inspect
    names as its own settings, so a scorer's stanza cannot overwrite a pin
    (:func:`_pinned_generation_settings`). The wire still sends only the pins.

    WHY save-and-restore through ``init_model_roles``: inspect exposes no token for
    its ``model_roles`` ContextVar, so the previous mapping is put back by value.
    INVARIANT: the binding never leaks past its context — an unbound role falls
    back to inspect's own resolution, which outside an eval raises (verified
    against inspect 0.3.263 and 0.3.266), so the next benchmark cannot ride this benchmark's judge.
    """

    previous: dict[str, Any] = dict(model_roles())
    bound: Any = get_model(f"{PROVIDER_NAME}/{model}", config=_pinned_generation_settings(params))
    init_model_roles({**previous, role: bound})
    try:
        yield
    finally:
        init_model_roles(previous)


@modelapi(name=PROVIDER_NAME)
def gateway_judge_provider() -> type[ModelAPI]:
    """Register the provider under inspect's registry key (their factory idiom)."""

    return _GatewayJudgeModelAPI


class _GatewayJudgeModelAPI(ModelAPI):
    """inspect's ModelAPI face over the node's model route (see the module doc)."""

    async def generate(
        self,
        input: list[ChatMessage],
        tools: list[ToolInfo],
        tool_choice: ToolChoice,
        config: GenerateConfig,
    ) -> ModelOutput:
        """Send one judge call through the node's model route.

        Args:
            input: the judge's chat messages (plain chat only — see Stage 2).
            tools: refused when non-empty — a judge that asked for tools would
                otherwise grade WITHOUT them, silently.
            tool_choice: ignored; meaningless once ``tools`` is refused.
            config: inspect's per-call settings; only transport-level fields are
                allowed (Stage 1) — grade-affecting ones belong in the row's
                pinned params. On a row with ``seed_per_pass``, ``seed`` is the judge
                pass number (``0..MAX_JUDGE_PASS``).

        Returns:
            The completion text as inspect's ``ModelOutput``.
        """
        # Stage 1 — the wall socket must be plugged in, and the call must be
        # within scope: no tools, no grade-affecting config outside the pins.
        transport: JudgeTransport | None = _transport.get()
        if transport is None:
            raise RuntimeError(
                "no judge transport is bound — a judge call may only leave the "
                "engine through the node's declared model route (OME-1240)"
            )
        if tools:
            raise RuntimeError(
                "the judge asked for tools — judge prompts are plain chat (§7 "
                "scope); a call graded without its requested tools would be a "
                "silently different exam (OME-1240)"
            )
        # A row that declares judge passes admits GenerateConfig.seed as the pass number;
        # every other row refuses it with the rest.
        allowed: frozenset[str] = (
            _TRANSPORT_CONFIG_FIELDS | _CARRIED_CONFIG_FIELDS | {"seed"}
            if transport.seed_per_pass
            else _TRANSPORT_CONFIG_FIELDS | _CARRIED_CONFIG_FIELDS
        )
        _refuse_config_overrides(config, allowed, transport.params)
        params: tuple[tuple[str, str], ...] = _params_with_response_format(
            _params_with_pass_seed(transport, config.seed), config.response_schema
        )
        # Stage 2-3 — envelope the messages, call the route.
        context: str = json.dumps(
            {
                "schema": CANDIDATE_INPUT_SCHEMA,
                "messages": [_message(message) for message in input],
            },
            separators=(",", ":"),
        )
        target: str = encode_subrequest("/" + self.model_name, context, None, params)
        _register_against_the_case(transport, "/" + self.model_name, params, context)
        repeat: tuple[int | str | None, str] = _repeat_key(target)
        # WHY only after a LIVE reply (spec 2026-10-16-judge-redraw-live-only): a reply that
        # came from the cache or a frozen copy is final, so a replay grades as it was recorded.
        redraw: bool = _fresh_draw.get() or (
            transport.redraw_repeats and transport.last_origins.get(repeat) == "live"
        )
        # FEATURE (spec 2026-10-16-judge-redraw-live-only): the watch learns from the connector
        # whether this reply is live or a recording (cache hit, frozen-copy replay).
        with (
            watch_reply_origin() as watch,
            _gateway_cache_opt_out() if redraw else nullcontext(),
        ):
            completion: str = await transport.fetch(target)
        transport.last_origins[repeat] = watch.origin
        if not completion.strip():
            # A blank completion can never be a grade — refuse loudly; a scorer
            # coercing silence into a score is a silently wrong benchmark.
            raise JudgeReplyBlank(
                f"the gateway judge at {self.model_name!r} returned an empty reply",
                origin=watch.origin,
            )
        # Stage 4 — their output form, the text verbatim, with the reply's origin beside it.
        output: ModelOutput = ModelOutput.from_content(model=self.model_name, content=completion)
        output.metadata = {REPLY_ORIGIN_KEY: watch.origin}
        return output


#: GenerateConfig fields that change DELIVERY, never the grade — the only ones an
#: eval may set. Everything else is ALLOWLIST-refused by name: the wire carries only
#: the JudgeSpec's pinned params, so any other field would be dropped silently and
#: the judge would grade a different benchmark (persistbench's reasoning_effort="high"
#: is the live example). A forbidden-list here would go stale on every inspect
#: field addition; the allowlist refuses new fields by default.
#: WHY cache: inspect passes an eval's max_connections, adaptive_connections,
#: max_retries, timeout and cache down to every other model it calls, so a judge
#: under an eval with caching set would otherwise refuse a setting nobody gave it.
#: A cache hit is answered by inspect before this provider runs, so the field never
#: changes what a fresh judge call sends (OME-1369).
_TRANSPORT_CONFIG_FIELDS = frozenset(
    {
        "max_retries",
        "timeout",
        "attempt_timeout",
        "stream_idle_timeout",
        "max_connections",
        "adaptive_connections",
        "batch",
        "cache",
    }
)


#: GenerateConfig fields that DO change the grade but that the wire now carries as the scorer set
#: them, so they are not refused: ``response_schema`` goes out as ``response_format_b64``
#: (:func:`_params_with_response_format`). WHY admitted for every row: the guard refuses what the
#: wire would DROP; a setting it carries is the eval's own exam, sent as written (OME-1875). No
#: row before GDP.pdf sent one (each would have been refused), so no other row's bytes move.
_CARRIED_CONFIG_FIELDS = frozenset({"response_schema"})


def _refuse_config_overrides(
    config: GenerateConfig, allowed: frozenset[str], pinned: Sequence[tuple[str, str]] = ()
) -> None:
    """Refuse any eval-supplied setting outside the ``allowed`` fields, by name, unless the
    pins already carry it with the same value.

    WHY allow-then-refuse (never a forbidden list): the transport sends only the
    JudgeSpec's pinned params, so an unlisted field is a field the judge silently
    ignores — and inspect adds fields over time. A plain ``model.generate(...)``
    delivers zero set fields (verified 2026-09-24), so defaults never trip this.

    WHY a setting the pins already carry passes (OME-1478): it is not dropped, the wire sends
    it with that very value. HLE's judge asks for its role with inspect_evals' default.yaml
    stanza (``temperature=0``, ``max_tokens=32768``); the role is bound with the row's pins
    (``temperature=0``, ``max_tokens=131072``, OME-1939), which the stanza cannot overwrite,
    so the judge asks with exactly the pinned values. A different value is still refused.
    AIDEV-NOTE: this guard sees generation settings only; model args a scorer passes beside a
    role lookup (hle's OpenRouter fp8 provider pin) never reach it, so the row must name such a
    loss.
    """

    # WHY model_params: it is how the connector turns the pinned params into the chat body,
    # so "carried" means exactly what reaches the gateway (``"131072"`` → ``131072``).
    carried: dict[str, object] = model_params(dict(pinned))
    overridden: list[str] = sorted(
        name
        for name, value in config.model_dump().items()
        if value is not None
        and name not in allowed
        and not (name in carried and carried[name] == value)
    )
    if overridden:
        raise RuntimeError(
            f"the eval supplies judge settings {overridden} the wire does not carry — "
            "grade-affecting settings belong in the board row's pinned params "
            "(JudgeSpec.params); pin them there instead (OME-1240)"
        )


def _params_with_pass_seed(
    transport: JudgeTransport, judge_pass: int | None
) -> tuple[tuple[str, str], ...]:
    """The wire params of one judge call: the row's pins, then the pass's seed if one is named.

    Think of the passes as numbered exam copies: pass ``k`` is stamped ``seed=k``, so the
    gateway's exact-request cache files each pass under its own slot. Worked example: pins
    ``(("temperature", "0"),)`` and ``GenerateConfig(seed=2)`` → ``(("temperature", "0"),
    ("seed", "2"))``. WHY the pass number itself is the seed: it is the hand-built draco
    judge's own mapping (``(*JUDGE_PARAMS, ("seed", str(run)))``), stable across reruns, so a
    rerun may reuse a pass's slot while two passes of one run never share one. A seed only
    reaches here on a ``seed_per_pass`` transport; Stage 1 refused it everywhere else. On that
    transport a call naming NO pass is refused: unseeded passes are identical bytes, so the
    cache would answer all N with one reply and the vote would be fake (5-0 from one draw).
    """

    if judge_pass is None:
        if transport.seed_per_pass:
            raise RuntimeError(
                "the scorer sent a judge call with no pass number, but this row declared "
                "seed_per_pass — every judge call must name its pass via "
                "GenerateConfig(seed=k), or the passes go out as identical requests and the "
                "gateway cache answers them all with one reply (OME-1527 R12)"
            )
        return tuple(transport.params)
    if not 0 <= judge_pass <= MAX_JUDGE_PASS:
        raise RuntimeError(
            f"the scorer sent seed={judge_pass}, which is not a judge pass number "
            f"(0..{MAX_JUDGE_PASS}) — on this row the seed names the judge pass, and the "
            "pass number becomes the pinned seed (OME-1527 R12)"
        )
    return (*transport.params, (ANSWER_SEED_PARAM, str(judge_pass)))


def _params_with_response_format(
    params: tuple[tuple[str, str], ...], schema: ResponseSchema | None
) -> tuple[tuple[str, str], ...]:
    """The call's wire params with its structured-output request appended, when it made one.

    Stages, in execution order:

    1. No ``response_schema`` → ``params`` unchanged, the very tuple: a judge that asks for no
       structure sends byte-identical requests to before, so its gateway cache entries and pinned
       replays still match.
    2. Spell the schema as OpenAI's ``response_format`` (:func:`_response_format`).
    3. Encode it as compact JSON in base64url without padding, and append it last as
       ``response_format_b64``. WHY encoded: url4's ``param-value`` admits only ALPHA / DIGIT /
       ``.-_,:/``; the connector's param projection decodes it back
       (``world/request_parameters.py``).

    Worked example, Surge's GDP.pdf judge: pins ``(("web_search", "false"),)`` and the
    ``individual_criteria_score`` schema → ``(("web_search", "false"), ("response_format_b64",
    "eyJ0eXBlIjoianNvbl9zY2hlbWEi..."))``, which the gateway receives as
    ``"response_format": {"type": "json_schema", "json_schema": {"name":
    "individual_criteria_score", "schema": {...}, "description": null, "strict": null}}``.

    DECLARED DEVIATION from Surge's call (OME-1875 decision 11): Surge calls Gemini through
    inspect's Google provider; ours goes through OpenRouter, where the gateway forces
    ``provider.require_parameters = true`` on every chat call (OME-651, the OpenRouter plugin's
    ``build_provider_policy``). WHY that matters here: OpenRouter then routes the call only to a
    host that honours ``response_format``, never to one that would drop it and answer free text.
    That flag is routing, not what the judge is asked, and it needs no code on this side.
    """

    # Stage 1 — no structure asked for: today's bytes.
    if schema is None:
        return params
    # Stage 2-3 — OpenAI's spelling, made url4-safe.
    text: str = json.dumps(_response_format(schema), separators=(",", ":"))
    encoded: str = base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")
    return (*params, (RESPONSE_FORMAT_B64_PARAM, encoded))


def _response_format(schema: ResponseSchema) -> dict[str, Any]:
    """inspect's ``ResponseSchema`` as OpenAI's ``response_format`` object, as inspect writes it.

    A copy of ``openai_completion_params`` (``inspect_ai/model/_openai.py`` L415-L426 at
    inspect-ai 0.3.263), the mapping inspect's OpenAI chat-completions provider sends
    (``openai_completions.py`` L150 calls it with no ``schema_exclude``, so the schema is
    ``model_dump(exclude_none=True)``, the same as ``json_schema_dump`` with no exclusions).
    ``description`` and ``strict`` stay in even when ``None``: the OpenAI SDK sends them as
    ``null``, so this is the body inspect would send. A test compares this with inspect's own
    function, so an inspect upgrade that changes the mapping fails loudly.
    """

    return {
        "type": "json_schema",
        "json_schema": {
            "name": schema.name,
            "schema": schema.json_schema.model_dump(exclude_none=True),
            "description": schema.description,
            "strict": schema.strict,
        },
    }


def _repeat_key(target: str) -> tuple[int | str | None, str]:
    """One judge call's identity for ``redraw_repeats``: its Case and the sha256 of its bytes.

    WHY a digest: a judge call carries the whole prompt, and a run makes thousands; WHY the
    Case: two Cases may send identical bytes, and the second's first ask is not a re-ask.
    """

    from screamingface_engine.grading_call_scope import current_grading_case

    return current_grading_case(), hashlib.sha256(target.encode("utf-8")).hexdigest()


def _register_against_the_case(
    transport: JudgeTransport, path: str, params: Sequence[tuple[str, str]], context: str
) -> None:
    """Key this judge call to its Case's evidence for the run's accounting join.

    The identity must be byte-identical to what the connector records
    (``operation_call_identity`` on the decoded Request): the path, the decoded
    params, the envelope context, and the empty intent the wire carries when
    ``encode_subrequest`` is given none. ``params`` are the call's own (a pass's seed
    included), never only the row's pins. The owner names the scorer adapter's fixed
    evidence shape (one check "1", sequence 1). A no-op outside a run's capture
    or when the transport carries no benchmark — tests and the draft-feedback offer stay
    join-free.
    """

    from screamingface_engine.grading_accounting import (
        GradingEvidenceOwner,
        register_grading_request,
    )
    from screamingface_engine.grading_call_scope import current_grading_case

    case_id: int | str | None = current_grading_case()
    if transport.benchmark_id is None or case_id is None:
        return
    register_grading_request(
        GradingEvidenceOwner(
            benchmark_id=transport.benchmark_id,
            case_id=case_id,
            check_id="1",
            sequence=1,
        ),
        path=path,
        params=dict(params),
        context=context,
        intent="",
    )


def _message(message: ChatMessage) -> dict[str, str]:
    """Project one inspect chat message into the envelope's ``{role, content}`` row."""

    role: str = message.role
    if role not in _ENVELOPE_ROLES:
        raise TypeError(
            f"judge prompts are plain chat — a {role!r} message (e.g. a tool result) "
            "cannot cross the candidate input envelope (§7 scope)"
        )
    return {"role": role, "content": message.text}


__all__ = [
    "MAX_JUDGE_PASS",
    "PROVIDER_NAME",
    "JudgeFetch",
    "JudgeReplyBlank",
    "REPLY_ORIGIN_KEY",
    "JudgeTransport",
    "judge_filling_model_role",
    "bound_judge_transport",
    "fresh_judge_draw",
]
