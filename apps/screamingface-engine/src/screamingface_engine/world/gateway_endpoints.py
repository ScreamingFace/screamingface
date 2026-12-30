"""The Engine's own request-addressed endpoints on a Gateway world.

FEATURE (OME-1795, OME-1822): `factory._gateway_world` installs `/classify` and `/route-answer`
right after the declared model routes, so each is a direct mount, and a declared model at either
route fails composition.

FEATURE (Unit 5.2/6, C4): `factory` installs the Router steps `/ensemble/router/v1/{admit,classify,
decide,open,floor,join}` after the direct-mount snapshot, beside the other runtimes, so none
is a direct mount and every Gateway world serves them, with or without Benchmarks.

FEATURE (Unit 6, C13): the inline entry `/ensemble/router/v1/answer` registers with them; its
evaluate port is the one url4 part of `router_answer`.

FEATURE (Unit 7, C18): the member read `/ensemble/router/v1/member` registers with them too, under
the same taken-route check; its recorded failure code passes through the same conversion.

FEATURE (B1, C15): chat Stage 4 reads a standalone Router root here, beside the C9 scan: the block's
form (`is_router_root`) and then its declarations, before the App writes the input.

WHY its own module (OME-1822 review, C3): registering an endpoint speaks url4, the node, its
request and its error type, which `classification.py` and `routing.py` may not import
(`tests/unit/test_url4_executor.py` pins the importers); and `factory.py` builds the world
rather than describing each Engine endpoint on it.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Awaitable, Callable, Mapping
from typing import cast

from screamingface_engine.benchmarks.contract import CANDIDATE_ROUTE
from screamingface_engine.benchmarks.ensemble.policy import (
    MEMBER_ROUTE as CORRECTIVE_MEMBER_ROUTE,
)
from screamingface_engine.benchmarks.ensemble.policy import ROLE_ROUTE as CORRECTIVE_ROLE_ROUTE
from screamingface_engine.error_text import CONTROL_PLANE_TERMINAL_CODES
from screamingface_engine.world import (
    router_admit,
    router_answer,
    router_decide,
    router_floor,
    router_join,
    router_member,
)
from screamingface_engine.world.classification import CLASSIFY_ROUTE, ClassificationEndpoint
from screamingface_engine.world.config import WorldConfigError, routes_for
from screamingface_engine.world.connector import AigatewayConfig, AigatewayWorld, admit_run_files
from screamingface_engine.world.corrective import CORRECTIVE_RECIPE_INPUT
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.gateway_transport import _GatewayRefusal
from screamingface_engine.world.router_admit import (
    Classified,
    ClassifyFailure,
    RouterPorts,
    canonical_models,
)
from screamingface_engine.world.router_definition_set import (
    CallObservation,
    DefinitionSet,
    DispatchKind,
    RouterLimitError,
    freeze_declarations,
    prepared_references,
)
from screamingface_engine.world.router_error_origin import note_raised_at, raised_by_router_join
from screamingface_engine.world.router_prepared_input import (
    DEFINITION_KIND,
    QUESTION_BINDING,
    QUESTION_KIND,
    SourceBinding,
)
from screamingface_engine.world.router_prepared_run import QuestionPlan, question_plan
from screamingface_engine.world.router_question import question_digest
from screamingface_engine.world.router_spec_ref import names_prepared_definition
from screamingface_engine.world.router_steps import (
    ROUTER_ADMIT_ROUTE,
    ROUTER_ANSWER_ROUTE,
    ROUTER_CLASSIFY_ROUTE,
    ROUTER_DECIDE_ROUTE,
    ROUTER_FLOOR_ROUTE,
    ROUTER_JOIN_ROUTE,
    ROUTER_MEMBER_ROUTE,
    ROUTER_OPEN_ROUTE,
    ROUTER_QUESTION_ROUTE,
    StepCall,
)
from screamingface_engine.world.routing import ROUTE_ANSWER_ROUTE, RoutedAnswerEndpoint, not_found
from screamingface_engine.world.routing_config import RoutingBranch, RoutingProfile
from url4.core.errors import ErrorCode, ResolutionError, Url4Error
from url4.core.nodes import Expression, Node, RelExpr, Source, Text, VarRef
from url4.core.parser import build
from url4.dag.compiler import LoweringRegistry
from url4.dag.execution_carriers import (
    DynamicCall,
    ExecutionCarrierReport,
    StaticCall,
    inspect_execution_carriers,
)
from url4.peer.server import Request, Url4Node
from url4.wire.subrequest import encode_subrequest

ROUTED_CALL_FAILED_MESSAGE = "the routed answer failed after its classifier or branch call was sent"
"""The one message of a relayed classifier or branch failure (spec 3.5)."""

PREPARED_ROOT_UNREADABLE = "the prepared root is not one its run can read"
"""The one message of a prepared root ``GET`` the admission scan refuses (C14)."""

# WHY a boundary: url4 keeps a read's query and intent in its path; a longer name is another route.
_QUESTION_PATH = re.compile(re.escape(ROUTER_QUESTION_ROUTE) + r"(?:[?;!/(#].*)?", re.DOTALL)

_DECLARATION_EVALUATORS = {
    CANDIDATE_ROUTE: ("input",),
    CORRECTIVE_MEMBER_ROUTE: (CORRECTIVE_RECIPE_INPUT,),
    CORRECTIVE_ROLE_ROUTE: (CORRECTIVE_RECIPE_INPUT,),
    ROUTER_ANSWER_ROUTE: ("input",),
}


def _carriers(
    expression: str, *, chat: bool, registry: LoweringRegistry | None = None
) -> ExecutionCarrierReport:
    # WHY authored sites: url4 states a call's dispatch kind only with its authored site.
    return inspect_execution_carriers(
        expression,
        evaluator_routes=_DECLARATION_EVALUATORS,
        dynamic_env=("input",) if chat else (),
        registry=registry,
        include_authored_sites=True,
    )


def inspect_router_declarations(
    expression: str, *, chat: bool, report: ExecutionCarrierReport | None = None
) -> DefinitionSet:
    """Inspect one exact Run root without executing a URL4 resolver or I/O (from ``report``, the
    root's carrier report, when the caller already built it)."""

    report = _carriers(expression, chat=chat) if report is None else report
    observations = []
    for entry in report.entries:
        if isinstance(entry, StaticCall):
            observations.append(
                CallObservation(
                    entry.authored_site,
                    entry.path,
                    entry.params,
                    entry.final_intent,
                    entry.raw_intent,
                    entry.has_raw_dollar,
                    cast(DispatchKind | None, entry.dispatch_kind),
                    False,
                )
            )
        elif isinstance(entry, DynamicCall):
            observations.append(
                CallObservation(
                    entry.authored_site,
                    entry.path,
                    entry.params,
                    None,
                    None,
                    False,
                    cast(DispatchKind | None, entry.dispatch_kind),
                    True,
                )
            )
    return freeze_declarations(observations, root_malformed=report.root_malformed)


def is_router_root(root: Expression, binding: str) -> bool:
    """Whether a chat root is exactly the C15 block of Router `binding`, read with no I/O.

    The root binds `<binding>_block` once, to a block whose intent is `$<binding>`; the block binds
    its JOIN `<binding>` and its ADMIT `<binding>_admit` once each, directly, with only the
    `binding` param, and the ADMIT intent is literal text. `_sf_recipe` is never read: a client
    recipe can omit or fake it.
    """

    return is_router_block(_only_source(root, f"{binding}_block"), binding)


def is_router_block(block: Node | None, binding: str) -> bool:
    """Whether ``block`` is Router ``binding``'s own block, as `is_router_root` states it."""

    if not isinstance(block, Expression) or not _refers_to(block.intent, binding):
        return False
    params = (("binding", binding),)
    join, admit = _only_source(block, binding), _only_source(block, f"{binding}_admit")
    return (
        isinstance(join, RelExpr)
        and (join.path, join.params) == (ROUTER_JOIN_ROUTE, params)
        and isinstance(admit, RelExpr)
        and (admit.path, admit.params) == (ROUTER_ADMIT_ROUTE, params)
        and isinstance(admit.intent, Text)
        # WHY: a `$` makes the ADMIT dynamic, which C9 refuses too (`has_raw_dollar`).
        and "$" not in admit.intent.value
    )


def _only_source(expr: Expression, name: str) -> Node | None:
    """The value of the one source named `name`; None when there is none, or more than one."""

    values = [n.value for n in expr.sources if isinstance(n, Source) and n.name == name]
    return values[0] if len(values) == 1 else None


def _refers_to(intent: Node | None, name: str) -> bool:
    """Whether an intent names `name`: a quoted `$name` text or a plain `$name`."""

    if isinstance(intent, VarRef):
        return intent.name == name and not intent.path
    return isinstance(intent, Text) and intent.value == f"${name}"


def run_declarations(url4: object, shape: str) -> DefinitionSet | None:
    if shape == "direct" or not isinstance(url4, str):
        return None
    try:
        return inspect_router_declarations(url4, chat=shape == "chat")
    except RunnerRequestError as exc:
        raise ResolutionError(str(exc), code=exc.code, permanent=exc.permanent) from None


def prepared_get_sources(
    q: str, *, question: bool = True, report: ExecutionCarrierReport | None = None
) -> tuple[SourceBinding, ...]:
    """The inputs a marked root ``q`` holds: its question, then each definition by binding (C14).

    INVARIANT: no downgrade: a ``q`` refused here is never admitted as an ordinary run either.
    ``question=False`` reads a Run's Candidate start, which holds no prepared question; ``report``
    is ``q``'s carrier report, when the caller already built it.

    Raises:
        RouterLimitError: ``router_definition_invalid``, permanent: ``q`` declares one binding
            twice or too many Routers (C16).
        RunnerRequestError: ``invalid_request``, permanent: the run would refuse ``q``, url4
            cannot read it within its depth, or it names no prepared input.
    """
    sources = prepared_root_sources(q, question=question, report=report)
    if sources is None:
        raise _unreadable()
    return sources


def prepared_root_sources(
    q: str, *, question: bool = True, report: ExecutionCarrierReport | None = None
) -> tuple[SourceBinding, ...] | None:
    """The inputs root ``q`` holds, as `prepared_get_sources` reads them; None when the scan
    reads all of ``q`` and finds no site: no question call and no prepared definition claim.

    WHY the run's own two reads (`run_declarations`, `prepared_question_plan`) over one carrier
    report: the admission holds exactly what its run reads before it schedules, at half the scan.
    INVARIANT: only a whole read proves no site. A root url4 cannot read, a malformed carrier (a
    part url4 cannot compile, or one nested past the scan's depth) and a claim no declaration
    holds are refused, never None: the bound is url4's own scan, the one the run makes.

    Raises:
        RouterLimitError: the freeze's own ``router_definition_invalid``, for ``q``'s limits (C16).
        RunnerRequestError: ``invalid_request``, permanent: the run would refuse ``q``, the scan
            cannot read it whole, or an ADMIT claims a definition no declaration holds.
    """
    try:
        report = _carriers(q, chat=False) if report is None else report
        declarations = inspect_router_declarations(q, chat=False, report=report)
        plan = _question_plan(q, "expression", report, declarations, served=question)
        references = prepared_references(declarations)
        sources = [SourceBinding(QUESTION_BINDING, QUESTION_KIND, plan.digest)] if plan else []
        sources += [
            SourceBinding(binding, DEFINITION_KIND, reference.removeprefix("sha256:"))
            for binding, reference in references.items()
        ]
    except RouterLimitError:
        raise
    # WHY RecursionError: url4 refuses most too-deep roots itself, but not a deep source nesting.
    except (Url4Error, ValueError, RecursionError):
        raise _unreadable() from None
    if sources:
        return tuple(sources)
    if report.root_malformed or report.malformed_carriers or any(map(_claims, report.static_calls)):
        raise _unreadable()
    return None


def _claims(call: StaticCall) -> bool:
    """Whether ``call`` is an ADMIT whose intent names a prepared definition."""
    return call.path == ROUTER_ADMIT_ROUTE and names_prepared_definition(call.final_intent or "")


def _unreadable() -> RunnerRequestError:
    return RunnerRequestError(PREPARED_ROOT_UNREADABLE, code="invalid_request", permanent=True)


def prepared_question_plan(
    url4: object, shape: str, declarations: DefinitionSet | None, *, served: bool
) -> QuestionPlan | None:
    """The sole prepared root's plan, read with no I/O; None for a run that names no question.

    INVARIANT: the question route runs only as the one question call of that
    exact root, in an expression run that has an authority to read it through. Any other call is
    refused here, before the run schedules anything, with the route's own not-found answer.
    WHY url4's carriers, never the text: the route in prose or a malformed root is no call, and a
    bound or interpolated intent calls it unspelled. A route only the run knows is never mounted.
    """
    if shape == "direct" or not isinstance(url4, str):
        return None
    report = _carriers(url4, chat=shape == "chat")
    return _question_plan(url4, shape, report, declarations, served=served)


def _question_plan(
    url4: str,
    shape: str,
    report: ExecutionCarrierReport,
    declarations: DefinitionSet | None,
    *,
    served: bool,
) -> QuestionPlan | None:
    found = [entry for entry in report.entries if isinstance(entry, StaticCall | DynamicCall)]
    calls = [entry for entry in found if _QUESTION_PATH.fullmatch(entry.path or "")]
    if not calls:
        return None
    answer = _sole_call(url4, ROUTER_ANSWER_ROUTE) if shape == "expression" else None
    question = None if answer is None else _sole_call(answer.context, ROUTER_QUESTION_ROUTE)
    carried = len(calls) == 1 and isinstance(calls[0], StaticCall) and not calls[0].has_raw_dollar
    if answer is None or question is None or question.context is not None or not carried:
        raise _question_refused()
    digest = question_digest(cast(Text, question.intent).value)
    if digest is None or not served or calls[0].dispatch_kind != "local_expression":
        raise _question_refused()
    return question_plan(digest, cast(Text, answer.intent).value, declarations)


def _sole_call(text: str | None, path: str) -> RelExpr | None:
    """The call at ``path`` that is all of ``text``: one source, no intent, broadcast or params."""
    root: Node | None = None
    with contextlib.suppress(Url4Error):
        root = build(text or "")
    call: Node | None = None
    if isinstance(root, Expression) and len(root.sources) == 1 and root.broadcast is False:
        call = root.sources[0] if (root.intent, root.params) == (None, ()) else None
    if isinstance(call, RelExpr) and (call.path, call.params) == (path, ()):
        return call if isinstance(call.intent, Text) else None
    return None


def _question_refused() -> ResolutionError:
    return ResolutionError(
        f"the route {ROUTER_QUESTION_ROUTE} runs only as the prepared root's question",
        code=ErrorCode.ENDPOINT_NOT_FOUND,
        permanent=True,
    )


def install_gateway_endpoints(
    world: AigatewayWorld, cfg: AigatewayConfig, profiles: Mapping[str, RoutingProfile]
) -> None:
    """Register `/classify`, then `/route-answer`, on the world node.

    Raises:
        WorldConfigError: a declared model takes either route; nothing after it registers.
    """
    _install_classification(world, cfg)
    _install_routing(world, cfg, profiles)


def _install_classification(world: AigatewayWorld, cfg: AigatewayConfig) -> None:
    """Register `/classify` on the world node, over the node's own Gateway client (spec E9).

    INVARIANT (E2): a declared model whose route is `/classify` fails composition here, named,
    before anything registers. Skipping the endpoint instead would leave a world without
    classification and nothing saying why.

    Raises:
        WorldConfigError: a declared model takes the `/classify` route.
    """
    # WHY the world's own client: it is the one the chat calls and the frozen-copy open and seal
    # use, so a classification carries the same identity, trace and transport limits.
    endpoint = ClassificationEndpoint(world._client, cfg)
    _register(world.node, CLASSIFY_ROUTE, "classification", endpoint)


def _install_routing(
    world: AigatewayWorld, cfg: AigatewayConfig, profiles: Mapping[str, RoutingProfile]
) -> None:
    """Register `/route-answer`; a branch is a nested call of its own chat route (spec 4.1)."""
    node = world.node

    async def branch(choice: RoutingBranch, text: str) -> str:
        # WHY a nested dispatch: the branch is the ordinary chat route, with its scope, cache
        # policy, limits and refusals. No intent sends the input as the one user message.
        # INVARIANT (C2): the parameters a dynamic profile's revision hashed are the ones sent.
        target = encode_subrequest("/" + choice.model, text, None, choice.params())
        try:
            return await node.fetch(target, relative=True)
        except _GatewayRefusal:
            # INVARIANT (review P3): a Gateway answer is relayed, never the hiding below,
            # whatever code its body names.
            raise
        except ResolutionError as exc:
            # INVARIANT: an ungranted private branch answers url4's undeclared route, whose
            # message names the path; the caller learns only that the profile is not theirs.
            if exc.code != ErrorCode.ENDPOINT_NOT_FOUND:
                raise
            raise not_found() from None

    endpoint = RoutedAnswerEndpoint(world._client, cfg, profiles, branch)

    async def routed(context: str, intent: str, params: Mapping[str, str]) -> str:
        try:
            return await endpoint(context, intent, params)
        except ResolutionError as exc:
            # WHY every url4 error here: the handler's own refusals are `RunnerRequestError`, and
            # the preflight reads raise nothing else, so one here answers the classifier or the
            # branch call, which was already sent.
            # WHY `from None`: a logged traceback would print the cause, and its upstream text.
            raise _relayed(exc) from None

    _register(node, ROUTE_ANSWER_ROUTE, "routed answers", routed)


def _relayed(exc: ResolutionError) -> ResolutionError:
    """``exc`` as a routed answer relays it: its permanence, an Engine code, a fixed message.

    INVARIANT (OME-1822 review, spec 3.5 and 6.1 C9): no relayed text crosses. The Gateway, or a
    proxy in front of it, wrote a refusal's message, and the Engine's own failure of a sent call
    can quote the answer or the transport error behind it. Any of them can name a key, an origin,
    a path or a private model ID, and no screen tells a private model ID from a plain word, so the
    message is always `ROUTED_CALL_FAILED_MESSAGE`. This runs before the error becomes the run's
    terminal error, so the envelope, the run's events and the runner's terminal log read the same
    text. The connector's own model-call log line, which reads the lifted code inside the branch
    call, is the separate connector unit's (spec 9).

    INVARIANT (review P3 and C9): a Gateway refusal never keeps its body's code, whatever it names:
    it takes the connector's `aigateway_http_<status>`, so it neither leaks, nor reads as a
    refusal of the caller's request, nor borrows an Engine diagnosis such as `model_token_cap`.
    The Engine's own code for a sent call (`aigateway_bad_response`, `model_token_cap` from a
    `length` answer, `timeout`) is not a refusal and is kept.
    """
    code = exc.code
    if isinstance(exc, _GatewayRefusal):
        code = f"aigateway_http_{exc.status}"
    return ResolutionError(ROUTED_CALL_FAILED_MESSAGE, code=code, permanent=exc.permanent)


def install_router_runtime(world: AigatewayWorld, cfg: AigatewayConfig) -> None:
    """Register the six Router steps, the inline entry and the member read; a taken route fails.

    INVARIANT (C8): the classification port is the one `/classify` uses, over the world's own
    Gateway client; ADMIT's preflight reads that client too, so every Router read and call carries
    the caller's identity, trace and transport limits.

    Raises:
        WorldConfigError: a declared model takes a Router step route.
    """
    routes = routes_for(cfg.models)
    ports = RouterPorts(world._client, canonical_models(routes), _classification_port(world, cfg))

    async def admit(request: Request) -> str:
        async def files() -> None:
            await admit_run_files(world._client, cfg, routes, request.attachments)

        async def model_files(models: frozenset[str]) -> None:
            await admit_run_files(world._client, cfg, routes, request.attachments, models)

        return await router_admit.admit(ports, _step(request), files, model_files)

    async def scores(request: Request) -> str:
        return await router_admit.classify(ports, _step(request))

    evaluate = _evaluate_port(world.node)

    async def answer(request: Request) -> str:
        return await router_answer.answer(_step(request), evaluate)

    taken = frozenset(world.node.processor_routes())
    steps: tuple[tuple[str, Callable[[Request], Awaitable[str]]], ...] = (
        (ROUTER_ADMIT_ROUTE, admit),
        (ROUTER_CLASSIFY_ROUTE, scores),
        (ROUTER_DECIDE_ROUTE, _pure(router_decide.decide)),
        (ROUTER_OPEN_ROUTE, _pure(router_decide.open_branch)),
        (ROUTER_FLOOR_ROUTE, _pure(router_floor.floor)),
        (ROUTER_JOIN_ROUTE, _pure(router_join.join)),
        (ROUTER_ANSWER_ROUTE, answer),
        (ROUTER_MEMBER_ROUTE, _pure(router_member.member)),
    )
    for route, handler in steps:
        if route in taken:
            raise WorldConfigError(
                f"the declared model {route[1:]!r} takes the route {route}, which "
                "the Engine reserves for Router steps"
            )
        world.node.endpoint(route)(_converted(route, handler))


def _evaluate_port(node: Url4Node) -> router_answer.Evaluate:
    """C13's evaluate port: the block in the same world, a Router failure as data.

    INVARIANT (C4, C13): a control-plane ending and every other error propagate unchanged; only
    the non-control-plane `ResolutionError` the block's JOIN raised becomes `Failed`, which keeps
    the error itself.

    WHY by identity, never by code: once an `;optional` JOIN has failed, a later
    endpoint can end the block with the same code, and that ending is not the Router's failure.
    """

    async def evaluate(
        expression: str, env: Mapping[str, str]
    ) -> router_answer.Evaluated | router_answer.Failed:
        try:
            result = await node.evaluate(expression, env=env)
        except ResolutionError as exc:
            if exc.code in CONTROL_PLANE_TERMINAL_CODES or not raised_by_router_join(exc):
                raise
            return router_answer.Failed(str(exc.code), exc)
        return router_answer.Evaluated(result.text)

    return evaluate


def _classification_port(world: AigatewayWorld, cfg: AigatewayConfig) -> router_admit.Classify:
    """The C8 classification port over `/classify`'s endpoint, failing as `ClassifyFailure`."""
    endpoint = ClassificationEndpoint(world._client, cfg)

    async def classify(
        model: str, value: str | Mapping[str, object], binding: str
    ) -> str | Classified:
        try:
            result, accounting = await endpoint.router_classify(model, value, binding)
            return Classified(result, accounting)
        except RunnerRequestError as exc:
            raise ClassifyFailure(exc.code, permanent=exc.permanent) from None
        except ResolutionError as exc:
            raise _classify_failure(exc) from None

    return classify


def _classify_failure(exc: ResolutionError) -> ClassifyFailure | ResolutionError:
    """A failed classification as the Router reads it, or a control-plane ending unchanged.

    INVARIANT (C8): a Gateway refusal is `aigateway_http_<status>`, never its body's code, as its
    attempt fact is. INVARIANT (C4): a deadline or cancellation of the run is no Router failure.
    """
    if exc.code in CONTROL_PLANE_TERMINAL_CODES:
        return exc
    if isinstance(exc, _GatewayRefusal):
        return ClassifyFailure(f"aigateway_http_{exc.status}", permanent=exc.permanent)
    return ClassifyFailure(str(exc.code), permanent=exc.permanent)


def _step(request: Request) -> StepCall:
    return StepCall(request.context or "", request.intent or "", dict(request.params))


def _pure(step: Callable[[StepCall], str]) -> Callable[[Request], Awaitable[str]]:
    async def handle(request: Request) -> str:
        return step(_step(request))

    return handle


def _converted(
    route: str, handler: Callable[[Request], Awaitable[str]]
) -> Callable[[Request], Awaitable[str]]:
    """``handler`` with its `RunnerRequestError` as url4's, as `_register` converts it.

    INVARIANT (C13): each converted error is recorded under ``route``, the one
    proof `_evaluate_port` accepts that JOIN raised it.
    """

    async def handle(request: Request) -> str:
        try:
            return await handler(request)
        except RunnerRequestError as exc:
            error = ResolutionError(str(exc), code=exc.code, permanent=exc.permanent)
            note_raised_at(error, route)
            raise error from None

    return handle


def _register(
    node: Url4Node,
    route: str,
    purpose: str,
    endpoint: Callable[[str, str, Mapping[str, str]], Awaitable[str]],
) -> None:
    """Register a request-addressed endpoint, refused when a declared model takes its route."""
    if route in node.processor_routes():
        raise WorldConfigError(
            f"the declared model {route[1:]!r} takes the route {route}, which "
            f"the Engine reserves for {purpose}"
        )

    async def handle(request: Request) -> str:
        try:
            return await endpoint(request.context, request.intent, request.params)
        except RunnerRequestError as exc:
            # The url4 half of the handler's stable codes, as `connector._ModelEndpoint` does.
            raise ResolutionError(str(exc), code=exc.code, permanent=exc.permanent) from exc

    node.endpoint(route)(handle)


evaluate_port = _evaluate_port
"""C13's evaluate port over a world node; the prepared root's answer evaluates its block here."""


__all__ = [
    "PREPARED_ROOT_UNREADABLE",
    "evaluate_port",
    "inspect_router_declarations",
    "install_gateway_endpoints",
    "install_router_runtime",
    "is_router_block",
    "is_router_root",
    "prepared_get_sources",
    "prepared_question_plan",
    "prepared_root_sources",
]
