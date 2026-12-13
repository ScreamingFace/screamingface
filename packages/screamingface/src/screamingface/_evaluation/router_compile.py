"""Compile a root ``sf.Router`` into its Router block (C4) and node (C15).

FEATURE: standalone sf.Router (Unit 6). The whole Router is one source,
``router_1_block``, whose expression runs ADMIT (the C2 envelope as its inline intent), the
classifier evidence, DECIDE, one opened iterate per candidate (and the default), and the JOIN
``router_1``, the block's result. A candidate call runs only when DECIDE opens it, so it carries
its binding param first, like a call in a Gate body.

    router_1_admit  = /ensemble/router/v1/admit({input})?binding=router_1   ! envelope
    router_1_scores = /ensemble/router/v1/classify($router_1_admit)          (scoring)
    router_1_sel    = open(admit, 'classify') * (selector_1 | keywords_1)    (selector)
    router_1_decide = /ensemble/router/v1/decide({admit, evidence})?binding=router_1
    router_1_c{k}   = open(decide, 'c{k}') * model_N        router_1_d = open(decide, 'default')
    router_1        = /ensemble/router/v1/join({admit, decision, c0.., d})?binding=router_1

A Model subset opens one panel instead. Each selected member can supply at most one answer;
FLOOR checks the selected quorum and supplies the only panel that synthesis reads. A Vote
synthesizer reads that panel through one combine call (``router_vote_compile``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from url4 import Expression, Node, RelExpr, Source, Text, iterate, render, src, struct
from url4 import ref as url4_ref

from screamingface._evaluation.branch import KEYWORDS_ROUTE
from screamingface._evaluation.candidate import (
    _canonical_model,
    _model_route,
    _ResolvedRecipe,
    _url4_text,
)
from screamingface._evaluation.combine_sources import _SourceCall
from screamingface._evaluation.combine_spec import canonical_json
from screamingface._evaluation.model import _compiled_operation
from screamingface._evaluation.policy import (
    DEFAULT_ANSWER_PROMPT,
    DEFAULT_SYNTHESIS_PROMPT,
    resolved_params,
)
from screamingface._evaluation.router_definitions import (
    MAX_DEFINITION_BYTES,
    REVISION_SCHEME,
    definition_revision,
)
from screamingface._evaluation.router_ir import (
    ADMIT_ROUTE,
    CLASSIFY_ROUTE,
    DECIDE_ROUTE,
    ENVELOPE_SCHEMA,
    FLOOR_ROUTE,
    JOIN_ROUTE,
    OPEN_ROUTE,
    definition,
)
from screamingface._evaluation.router_vote_compile import supports_vote, vote_synthesis
from screamingface._evaluation.topology import _RecipeTopology, _RouterCalls
from screamingface._operation_bindings import OPERATION_BINDING_PARAM
from screamingface._surface.router import ScoringClassifier
from screamingface._surface.selectors import (
    _DEFAULT_TASK,
    _LABEL_DATA_RULE,
    _LABEL_FORMATS,
    LLMClassifier,
)
from screamingface._surface.steps import Vote
from screamingface.model import Model

if TYPE_CHECKING:
    from screamingface._evaluation.candidate import _CandidateCompiler
    from screamingface._surface.router import Router

# INVARIANT (C15): this slice compiles one Router, at the root, so it is always number 1.
_N = 1
_JOIN = f"router_{_N}"
_BLOCK = f"{_JOIN}_block"
_ADMIT = f"{_JOIN}_admit"
_DECIDE = f"{_JOIN}_decide"
_INPUT = f"${_ADMIT}.input"
_PANEL = f"panel_{_N}"
_FLOOR = f"{_JOIN}_floor"
_SYNTHESIS = f"synthesis_{_N}"
SELECT_ALL = (
    'sf.Router select="all" requires Model synthesis with no params; '
    'an authored default requires quorum="all"'
)
ROUTER_LABEL_TEMPLATE_ID = "router-label-template@1"


def router_label_intent(selector: LLMClassifier) -> str:
    """The LlmSelector call's system prompt (``router-label-template@1``).

    WHY its own template: the selector's user message is the accepted question itself (C4), not
    Gate's one JSON object, so the sentence that names the user message says that, and the id line
    changes with it because a changed template must change the replay identity.
    INVARIANT: every line after the second is Gate's ``label-template@1`` text, byte for byte; the
    data rule, the reply formats and the default tasks are Gate's own constants, so they cannot
    drift apart.
    """

    multi = selector.multi
    return (
        f"{ROUTER_LABEL_TEMPLATE_ID} multi={'true' if multi else 'false'}\n"
        "You are a classifier. The user message is the request to classify.\n"
        f"Allowed labels, in order: {', '.join(selector.labels)}\n"
        f"{_LABEL_DATA_RULE}{_LABEL_FORMATS[multi]}Task:\n"
        f"{_DEFAULT_TASK[multi] if selector.prompt is None else selector.prompt}"
    )


def supports_router(router: Router) -> bool:
    """The enabled slice, shared by compile and the local inline preflight."""

    synthesis = router.synthesizer
    if isinstance(synthesis, Vote):
        # H1 and E1: no default, a numeric quorum, and only the slice's rules.
        return router.default is None and router.quorum != "all" and supports_vote(synthesis)
    return router.select == "one" or (
        isinstance(synthesis, Model)
        and not synthesis.params
        and (router.default is None or router.quorum == "all")
    )


def compile_router(compiler: _CandidateCompiler, router: Router) -> _ResolvedRecipe:
    """Append the Router block to ``compiler`` and return the Router as the candidate's root."""

    if not supports_router(router):
        raise ValueError(SELECT_ALL)
    bindings = _bindings(router)
    sources: list[Node] = [_admit(compiler, router, bindings)]
    calls: list[_SourceCall] = []
    evidence = _evidence(compiler, router, sources, calls)
    context = render(struct({"admit": f"${_ADMIT}", "evidence": f"${evidence}"}))
    sources.append(_helper(_DECIDE, DECIDE_ROUTE, context, "", bound=True))
    join = {"admit": f"${_ADMIT}", "decision": f"${_DECIDE}"}
    if router.synthesizer is not None:
        panel, default = _subset_panel(compiler, router, router.synthesizer, calls)
        sources.extend(panel)
        join["panel"] = f"${_JOIN}_panel"
        if default is not None:
            sources += _opened(f"{_JOIN}_d", f"${_DECIDE}", "default", default)
            join["d"] = f"${_JOIN}_d"
    else:
        for slot, word, model in _answer_slots(router):
            body, call = _answer(compiler, router, model)
            calls.append(call)
            sources += _opened(f"{_JOIN}_{slot}", f"${_DECIDE}", word, body)
            join[slot] = f"${_JOIN}_{slot}"
    sources.append(_helper(_JOIN, JOIN_ROUTE, render(struct(join)), "", bound=True))
    compiler._append_source(
        src(Expression(sources=tuple(sources), intent=Text(f"${_JOIN}")), name=_BLOCK, weight=0.0)
    )
    compiler._append_operation(
        _compiled_operation(
            id=f"op_{_JOIN}",
            kind="router",
            label=f"{router.name} router",
            depends_on=_join_dependencies(router, calls),
        )
    )
    return _resolved(router, bindings, calls)


def _join_dependencies(router: Router, calls: list[_SourceCall]) -> tuple[str, ...]:
    """JOIN follows every call; a Vote's combine call is not a counted call, so it is added here."""

    operations = tuple(f"op_{call.binding}" for call in calls)
    return (*operations, f"op_{_SYNTHESIS}") if isinstance(router.synthesizer, Vote) else operations


def _subset_panel(
    compiler: _CandidateCompiler, router: Router, synthesis: Model | Vote, calls: list[_SourceCall]
) -> tuple[list[Node], Node | None]:
    sources: list[Source] = []
    members: list[Node] = []
    candidate_ops: list[str] = []
    for index, (_, candidate, _) in enumerate(router.candidates):
        word = f"c{index}"
        opener = f"{_JOIN}_open_{word}"
        sources.append(_helper(opener, OPEN_ROUTE, f"${_DECIDE}", word))
        body, call = _answer(compiler, router, candidate)
        calls.append(call)
        candidate_ops.append(f"op_{call.binding}")
        members.append(
            src(
                iterate(
                    url4_ref(opener), body=[body], intent=Text(f"${call.binding}"), on_error="fail"
                ),
                name=f"member_{index + 1}",
                weight=1.0,
                required=False,
                expand=True,
                at_most_one=True,
            )
        )
    # INVARIANT (C15): calls and operations keep author order — candidates, default, synthesis —
    # while the default source itself follows the panel and opens only on DECIDE's default word.
    default: Node | None = None
    if router.default is not None:
        default, call = _answer(compiler, router, router.default)
        calls.append(call)
    # WHY optional, quorum=0: FLOOR checks the selected members and preserves their outcomes.
    # C4: a Model reads the text panel; a Vote's combine call reads the broadcast rows.
    panel = Expression(
        sources=tuple(members),
        intent=Text(""),
        broadcast=isinstance(synthesis, Vote),
        params=(("quorum", "0"),),
    )
    sources.append(Source(value=panel, name=_PANEL, weight=0.0))
    floor = render(
        struct({"admit": f"${_ADMIT}", "decision": f"${_DECIDE}", "panel": f"${_PANEL}"})
    )
    sources.append(_helper(_FLOOR, FLOOR_ROUTE, floor, "", bound=True))
    ops = tuple(candidate_ops)
    if isinstance(synthesis, Vote):
        context = render(struct({"input": _INPUT, "panel": f"${_FLOOR}"}))
        sources.append(
            vote_synthesis(
                compiler,
                router,
                synthesis,
                binding=_SYNTHESIS,
                join=_JOIN,
                context=context,
                dependencies=ops,
            )
        )
    else:
        sources.append(_synthesis(compiler, router, synthesis, calls, ops))
    opener = f"{_JOIN}_open_p"
    return (
        [
            _helper(opener, OPEN_ROUTE, f"${_DECIDE}", "panel"),
            src(
                iterate(
                    url4_ref(opener),
                    body=tuple(sources),
                    intent=Text(f"${_SYNTHESIS}"),
                    on_error="collect",
                ),
                name=f"{_JOIN}_panel",
                weight=0.0,
            ),
        ],
        default,
    )


def _synthesis(
    compiler: _CandidateCompiler,
    router: Router,
    model: Model,
    calls: list[_SourceCall],
    dependencies: tuple[str, ...],
) -> Source:
    route = _canonical_model(model.model)
    params = ((OPERATION_BINDING_PARAM, _SYNTHESIS), ("router_floor", _JOIN))
    call = compiler._count_call(_SYNTHESIS, _model_route(route), params)
    calls.append(call)
    operation_id = f"op_{_SYNTHESIS}"
    compiler._append_operation(
        _compiled_operation(
            id=operation_id,
            kind="synthesis",
            label=f"{router.name} synthesis",
            depends_on=dependencies,
        )
    )
    compiler._record_parameter_assignment(operation_id, route, model.params)
    return Source(
        value=RelExpr(
            path=call.path,
            context=render(struct({"input": _INPUT, "outputs": f"${_FLOOR}"})),
            intent=Text(_url4_text(model.prompt or DEFAULT_SYNTHESIS_PROMPT)),
            params=call.params,
        ),
        name=_SYNTHESIS,
        weight=0.0,
    )


def _evidence(
    compiler: _CandidateCompiler, router: Router, sources: list[Node], calls: list[_SourceCall]
) -> str:
    """Append the classifier's evidence source(s) and return its name; an LlmSelector call is
    appended to ``calls`` first."""

    classifier = router.classifier
    if isinstance(classifier, ScoringClassifier):
        # WHY: the scoring classifier makes no call of its own, so its route meets the Model
        # route rule here, as a selector's or a candidate's route does in its call.
        _model_route(_canonical_model(classifier.classifier))
        sources.append(_helper(f"{_JOIN}_scores", CLASSIFY_ROUTE, f"${_ADMIT}", ""))
        return f"{_JOIN}_scores"
    if isinstance(classifier, LLMClassifier):
        body, call = _selector(compiler, router, classifier)
        calls.append(call)
    else:
        body = _keywords(classifier._spec())
    sources += _opened(f"{_JOIN}_sel", f"${_ADMIT}", "classify", body)
    return f"{_JOIN}_sel"


def _resolved(router: Router, bindings: _RouterCalls, calls: list[_SourceCall]) -> _ResolvedRecipe:
    """The Router as the candidate's root: its block reference, JOIN operation and C15 node."""

    return _ResolvedRecipe(
        reference=f"${_BLOCK}",
        operation_id=f"op_{_JOIN}",
        name=router.name,
        kind="router",
        models=_models(router),
        topology=_RecipeTopology(
            kind="router",
            name=router.name,
            binding=_BLOCK,
            router=bindings,
        ),
        calls=tuple(calls),
    )


def _answer_slots(router: Router) -> list[tuple[str, str, Model]]:
    """``(slot, OPEN word, Model)``: ``c{k}`` per candidate in author order, then the default."""

    slots = [(f"c{k}", f"c{k}", model) for k, (_, model, _) in enumerate(router.candidates)]
    return slots if router.default is None else [*slots, ("d", "default", router.default)]


def _bindings(router: Router) -> _RouterCalls:
    count = len(router.candidates)
    return _RouterCalls(
        candidates=tuple(f"model_{k}" for k in range(1, count + 1)),
        classifier=f"selector_{_N}" if isinstance(router.classifier, LLMClassifier) else None,
        default=None if router.default is None else f"model_{count + 1}",
        synthesizer=None if router.synthesizer is None else _SYNTHESIS,
        synthesizer_kind="vote" if isinstance(router.synthesizer, Vote) else "model",
    )


def _admit(compiler: _CandidateCompiler, router: Router, bindings: _RouterCalls) -> Node:
    """ADMIT, whose inline intent is the whole C2 envelope (C4: never a prepared source)."""

    value = definition(router, compiler._operators)
    envelope = {
        "schema": ENVELOPE_SCHEMA,
        "router": _JOIN,
        "revision": definition_revision(value),
        "revision_scheme": REVISION_SCHEME,
        "calls": bindings.payload(),
        "definition": value,
    }
    text = canonical_json(envelope)
    try:
        encoded = text.encode("utf-8")
    except UnicodeEncodeError:
        # WHY: canonical JSON keeps a lone surrogate, and the Engine's JSON reader refuses it.
        # The Router's own text is refused when authored; a Model's or a classifier's is here.
        raise ValueError(
            "sf.Router definition must be valid UTF-8 text: a prompt, a parameter or a pattern "
            "holds a lone surrogate"
        ) from None
    if len(encoded) > MAX_DEFINITION_BYTES:
        raise ValueError("sf.Router definition is larger than 64 KiB: shorten its text fields")
    return _helper(_ADMIT, ADMIT_ROUTE, render(struct({"input": "$input"})), text, bound=True)


def _helper(name: str, path: str, context: str, intent: str, *, bound: bool = False) -> Source:
    """One Router helper call, never an operation; ADMIT, DECIDE and JOIN name the Router."""

    params = ((OPERATION_BINDING_PARAM, _JOIN),) if bound else ()
    return Source(
        value=RelExpr(path=path, context=context, intent=Text(intent), params=params),
        name=name,
        weight=0.0,
    )


def _opener(name: str) -> str:
    """``router_1_sel`` opens with ``router_1_open_s``, ``router_1_c0`` with its ``open_c0``."""

    slot = name.removeprefix(f"{_JOIN}_")
    return f"{_JOIN}_open_{'s' if slot == 'sel' else slot}"


def _opened(name: str, opened_from: str, word: str, body: Node) -> list[Node]:
    """An OPEN of ``word`` and the iterate that runs ``body`` only when that word is open."""

    assert isinstance(body, Source) and body.name is not None
    opener = _opener(name)
    return [
        _helper(opener, OPEN_ROUTE, opened_from, word),
        src(
            iterate(
                url4_ref(opener), body=[body], intent=Text(f"${body.name}"), on_error="collect"
            ),
            name=name,
            weight=0.0,
        ),
    ]


def _selector(
    compiler: _CandidateCompiler, router: Router, selector: LLMClassifier
) -> tuple[Node, _SourceCall]:
    """The LlmSelector call: bound and not optional (it is the Router's evidence)."""

    binding = f"selector_{_N}"
    route = _canonical_model(selector.model.model)
    call = compiler._count_call(binding, _model_route(route), _call_params(binding, selector.model))
    intent = _url4_text(router_label_intent(selector))
    node = _model_call(call, intent)
    operation_id = f"op_{binding}"
    compiler._append_operation(
        _compiled_operation(
            id=operation_id, kind="selector", label=f"{router.name} selector", depends_on=()
        )
    )
    # WHY (decision 2A): the route is not a Candidate model, but its params are preflighted.
    compiler._record_parameter_assignment(operation_id, route, selector.model.params)
    return node, call


def _keywords(spec: dict[str, Any]) -> Node:
    """The pure KEYWORDS call of a RegexClassifier: no model, no operation, no binding param."""

    intent = canonical_json({f"sel_{_N}": spec})
    return src(
        RelExpr(path=KEYWORDS_ROUTE, context=_INPUT, intent=Text(intent)),
        name=f"keywords_{_N}",
        weight=0.0,
    )


def _answer(compiler: _CandidateCompiler, router: Router, model: Model) -> tuple[Node, _SourceCall]:
    """One candidate or default answer call; it runs only when DECIDE opens its slot."""

    route = _canonical_model(model.model)
    compiler._model_count += 1
    binding = f"model_{compiler._model_count}"
    call = compiler._count_call(binding, _model_route(route), _call_params(binding, model))
    node = _model_call(call, _url4_text(model.prompt or DEFAULT_ANSWER_PROMPT))
    operation_id = f"op_{binding}"
    compiler._append_operation(
        _compiled_operation(
            id=operation_id, kind="model", label=f"{router.name} answer", depends_on=()
        )
    )
    compiler._record_parameter_assignment(operation_id, route, model.params)
    return node, call


def _call_params(binding: str, model: Model) -> tuple[tuple[str, str], ...]:
    """The binding param first, then the Model's params in ``D``'s key order.

    INVARIANT (rule 6): the ADMIT envelope is canonical JSON, so ``D`` holds each Model's params
    sorted by key; the calls follow ``D``, so the Router rebuilt from it compiles to these bytes
    whatever order the author wrote them in.
    """

    return ((OPERATION_BINDING_PARAM, binding), *sorted(resolved_params(model.params)))


def _model_call(call: _SourceCall, intent: str) -> Node:
    """A counted model call that reads the admitted Case input."""

    return src(
        RelExpr(path=call.path, context=_INPUT, intent=Text(intent), params=call.params),
        name=call.binding,
        weight=0.0,
    )


def _models(router: Router) -> tuple[str, ...]:
    """The answer models (C4): candidates in author order, then default or synthesis."""

    routes = [_canonical_model(model.model) for _, model, _ in router.candidates]
    if router.default is not None:
        routes.append(_canonical_model(router.default.model))
    if isinstance(router.synthesizer, Model):
        routes.append(_canonical_model(router.synthesizer.model))
    return tuple(dict.fromkeys(routes))


__all__: list[str] = []
