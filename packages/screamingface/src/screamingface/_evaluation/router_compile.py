"""Compile a ``sf.Router`` into its Router block (C4) and node (C15).

FEATURE: standalone sf.Router (Unit 6). The whole Router is one source,
``router_1_block``, whose expression runs ADMIT (the C2 envelope as its inline intent), the
classifier evidence, DECIDE, one opened iterate per candidate (and the default), and the JOIN
``router_1``, the block's result. A candidate call runs only when DECIDE opens it, so it carries
its binding param first, like a call in a Gate body.

A direct member of the root Fusion, or the member of a Cascade tier, compiles to the same block,
beside the member read its slot answers with, and so do the decision of a generated Gate and the
last stage of a Pipeline, whose ADMIT reads the stage before it, the writer of the root Fusion,
whose ADMIT reads the bound Fusion context, and a branch of a Gate, in its own body (C18). The
names below are the first Router's; ``router_names`` allocates each.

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

from dataclasses import replace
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
from screamingface._evaluation.router_carrier import admit_carrier
from screamingface._evaluation.router_definitions import (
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
    MEMBER_ROUTE,
    OPEN_ROUTE,
    definition,
    scores_name,
)
from screamingface._evaluation.router_names import ROOT, RouterNames, allocate, model_calls_range
from screamingface._evaluation.router_vote_compile import supports_vote, vote_synthesis
from screamingface._evaluation.topology import _RecipeTopology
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
    from screamingface._evaluation.operators import _OperatorCatalog
    from screamingface._surface.router import Router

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


def compile_router(
    compiler: _CandidateCompiler,
    router: Router,
    *,
    input_context: str = "$input",
    input_dependencies: tuple[str, ...] = (),
) -> _ResolvedRecipe:
    """Append the Router block to ``compiler``: the candidate's root, a branch of a Gate, the writer
    of a Fusion, the last stage of a Pipeline or the decision of a generated Gate. The last two read
    the stage before them (C18)."""

    # WHY bound: ADMIT accepts the raw url4 text of a Fusion context and would hand that text to the
    # classifier. A ``context_N`` source is JSON text. Any other input stays as it is.
    input_context, bound = compiler._layers.bind(input_context)
    if bound is not None:
        compiler._append_source(bound)
    # INVARIANT (C18): the Router's own context is one more layer of the limit of eight.
    compiler._layers.layers(input_context)
    _, resolved, block = _router_block(compiler, router, input_context, input_dependencies)
    compiler._append_source(block)
    return resolved


def compile_router_member(
    compiler: _CandidateCompiler, router: Router, *, optional: bool = False
) -> tuple[_ResolvedRecipe, tuple[Node, ...]]:
    """A direct member of the root Fusion, or the one member of a Cascade tier: the Router and the
    two sources of its slot (C18). ``optional`` marks the node of a tier, as its slot is marked.

    WHY the read: its list has no element when the Router abstained, so the slot adds no answer
    and no failure; the block's own text cannot tell an abstention from an empty answer.
    """

    names, resolved, block = _router_block(compiler, router)
    read = _helper(names, names.member, MEMBER_ROUTE, f"${names.block}", "", bound=True)
    topology = replace(resolved.topology, optional=optional)
    return replace(resolved, reference=f"${names.member}", topology=topology), (block, read)


def _router_block(
    compiler: _CandidateCompiler,
    router: Router,
    input_context: str = "$input",
    input_dependencies: tuple[str, ...] = (),
) -> tuple[RouterNames, _ResolvedRecipe, Source]:
    """The Router's block, after its operations are appended; the caller places the source."""

    if not supports_router(router):
        raise ValueError(SELECT_ALL)
    # INVARIANT (C15): the names come first, so the envelope states the calls compiled after it.
    names = allocate(compiler, router)
    # WHY only ADMIT: every later source of the block reads the input that ADMIT accepted.
    sources: list[Node] = [_admit(compiler, names, router, input_context)]
    calls: list[_SourceCall] = []
    evidence = _evidence(compiler, names, router, sources, calls)
    context = render(struct({"admit": f"${names.admit}", "evidence": f"${evidence}"}))
    sources.append(_helper(names, names.decide, DECIDE_ROUTE, context, "", bound=True))
    join = {"admit": f"${names.admit}", "decision": f"${names.decide}"}
    if router.synthesizer is not None:
        panel, default = _subset_panel(compiler, names, router, router.synthesizer, calls)
        sources.extend(panel)
        join["panel"] = f"${names.join}_panel"
        if default is not None:
            sources += _opened(names, f"{names.join}_d", f"${names.decide}", "default", default)
            join["d"] = f"${names.join}_d"
    else:
        for slot, word, model in _answer_slots(router):
            body, call = _answer(compiler, names, router, model)
            calls.append(call)
            sources += _opened(names, f"{names.join}_{slot}", f"${names.decide}", word, body)
            join[slot] = f"${names.join}_{slot}"
    sources.append(_helper(names, names.join, JOIN_ROUTE, render(struct(join)), "", bound=True))
    block = Source(
        value=Expression(sources=tuple(sources), intent=Text(f"${names.join}")),
        name=names.block,
        weight=0.0,
    )
    compiler._append_operation(
        _compiled_operation(
            id=f"op_{names.join}",
            kind="router",
            label=f"{router.name} router",
            depends_on=_join_dependencies(names, router, calls, input_dependencies),
        )
    )
    compiler._branch_state().ranges[names.block] = model_calls_range(router)
    return names, _resolved(names, router, calls), block


def _join_dependencies(
    names: RouterNames, router: Router, calls: list[_SourceCall], upstream: tuple[str, ...]
) -> tuple[str, ...]:
    """JOIN follows the stage before the Router and every call; a Vote's combine call is not a
    counted call, so it is added here."""

    operations = tuple(f"op_{call.binding}" for call in calls)
    voted = (f"op_{names.synthesis}",) if isinstance(router.synthesizer, Vote) else ()
    return (*upstream, *operations, *voted)


def _subset_panel(
    compiler: _CandidateCompiler,
    names: RouterNames,
    router: Router,
    synthesis: Model | Vote,
    calls: list[_SourceCall],
) -> tuple[list[Node], Node | None]:
    sources: list[Source] = []
    members: list[Node] = []
    candidate_ops: list[str] = []
    for index, (_, candidate, _) in enumerate(router.candidates):
        word = f"c{index}"
        opener = f"{names.join}_open_{word}"
        sources.append(_helper(names, opener, OPEN_ROUTE, f"${names.decide}", word))
        body, call = _answer(compiler, names, router, candidate)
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
        default, call = _answer(compiler, names, router, router.default)
        calls.append(call)
    # WHY optional, quorum=0: FLOOR checks the selected members and preserves their outcomes.
    # C4: a Model reads the text panel; a Vote's combine call reads the broadcast rows.
    panel = Expression(
        sources=tuple(members),
        intent=Text(""),
        broadcast=isinstance(synthesis, Vote),
        params=(("quorum", "0"),),
    )
    sources.append(Source(value=panel, name=names.panel, weight=0.0))
    reads = {"admit": names.admit, "decision": names.decide, "panel": names.panel}
    floor = render(struct({key: f"${name}" for key, name in reads.items()}))
    sources.append(_helper(names, names.floor, FLOOR_ROUTE, floor, "", bound=True))
    ops = tuple(candidate_ops)
    if isinstance(synthesis, Vote):
        context = render(struct({"input": names.input, "panel": f"${names.floor}"}))
        sources.append(
            vote_synthesis(
                compiler,
                router,
                synthesis,
                binding=names.synthesis,
                join=names.join,
                context=context,
                dependencies=ops,
            )
        )
    else:
        sources.append(_synthesis(compiler, names, router, synthesis, calls, ops))
    opener = f"{names.join}_open_p"
    return (
        [
            _helper(names, opener, OPEN_ROUTE, f"${names.decide}", "panel"),
            src(
                iterate(
                    url4_ref(opener),
                    body=tuple(sources),
                    intent=Text(f"${names.synthesis}"),
                    on_error="collect",
                ),
                name=f"{names.join}_panel",
                weight=0.0,
            ),
        ],
        default,
    )


def _synthesis(
    compiler: _CandidateCompiler,
    names: RouterNames,
    router: Router,
    model: Model,
    calls: list[_SourceCall],
    dependencies: tuple[str, ...],
) -> Source:
    route = _canonical_model(model.model)
    params = ((OPERATION_BINDING_PARAM, names.synthesis), ("router_floor", names.join))
    call = compiler._count_call(names.synthesis, _model_route(route), params)
    calls.append(call)
    operation_id = f"op_{names.synthesis}"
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
            context=render(struct({"input": names.input, "outputs": f"${names.floor}"})),
            intent=Text(_url4_text(model.prompt or DEFAULT_SYNTHESIS_PROMPT)),
            params=call.params,
        ),
        name=names.synthesis,
        weight=0.0,
    )


def _evidence(
    compiler: _CandidateCompiler,
    names: RouterNames,
    router: Router,
    sources: list[Node],
    calls: list[_SourceCall],
) -> str:
    """Append the classifier's evidence source(s) and return its name; an LlmSelector call is
    appended to ``calls`` first."""

    classifier = router.classifier
    if isinstance(classifier, ScoringClassifier):
        # WHY: the scoring classifier makes no call of its own, so its route meets the Model
        # route rule here, as a selector's or a candidate's route does in its call.
        _model_route(_canonical_model(classifier.classifier))
        scores = scores_name(names.join)
        sources.append(_helper(names, scores, CLASSIFY_ROUTE, f"${names.admit}", ""))
        return scores
    if isinstance(classifier, LLMClassifier):
        body, call = _selector(compiler, names, router, classifier)
        calls.append(call)
    else:
        body = _keywords(names, classifier._spec())
    sources += _opened(names, f"{names.join}_sel", f"${names.admit}", "classify", body)
    return f"{names.join}_sel"


def _resolved(names: RouterNames, router: Router, calls: list[_SourceCall]) -> _ResolvedRecipe:
    """The Router where it runs: its block reference, JOIN operation and C15 node."""

    return _ResolvedRecipe(
        reference=f"${names.block}",
        operation_id=f"op_{names.join}",
        name=router.name,
        kind="router",
        models=_models(router),
        topology=_RecipeTopology(
            kind="router",
            name=router.name,
            binding=names.block,
            router=names.calls(router),
        ),
        calls=tuple(calls),
    )


def _answer_slots(router: Router) -> list[tuple[str, str, Model]]:
    """``(slot, OPEN word, Model)``: ``c{k}`` per candidate in author order, then the default."""

    slots = [(f"c{k}", f"c{k}", model) for k, (_, model, _) in enumerate(router.candidates)]
    return slots if router.default is None else [*slots, ("d", "default", router.default)]


def admit_envelope(
    router: Router, operators: _OperatorCatalog | None, names: RouterNames = ROOT
) -> dict[str, Any]:
    """The C2 envelope ``R`` this Router's ADMIT carries: shared by the compile and preparation,
    so a prepared definition is the very ``D`` and ``R`` its Router compiles to."""

    value = definition(router, operators)
    return {
        "schema": ENVELOPE_SCHEMA,
        "router": names.join,
        "revision": definition_revision(value),
        "revision_scheme": REVISION_SCHEME,
        "calls": names.calls(router).payload(),
        "definition": value,
    }


def _admit(
    compiler: _CandidateCompiler, names: RouterNames, router: Router, input_context: str = "$input"
) -> Node:
    """ADMIT, whose literal intent is the C2 envelope, or its reference for a bound Router.

    ``input_context`` is what a Model in the Router's position reads (C4's ``Q``).
    """

    # WHY the shared encoder: the stored-Recipe reader proves these very bytes, in this
    # carrier or in the reference carrier it writes for the same R.
    text = admit_carrier(admit_envelope(router, compiler._operators, names), router._prepared)
    return _helper(
        names, names.admit, ADMIT_ROUTE, render(struct({"input": input_context})), text, bound=True
    )


def _helper(
    names: RouterNames, name: str, path: str, context: str, intent: str, *, bound: bool = False
) -> Source:
    """One Router helper call, never an operation; ADMIT, DECIDE and JOIN name the Router."""

    params = ((OPERATION_BINDING_PARAM, names.join),) if bound else ()
    return Source(
        value=RelExpr(path=path, context=context, intent=Text(intent), params=params),
        name=name,
        weight=0.0,
    )


def _opener(names: RouterNames, name: str) -> str:
    """``router_1_sel`` opens with ``router_1_open_s``, ``router_1_c0`` with its ``open_c0``."""

    slot = name.removeprefix(f"{names.join}_")
    return f"{names.join}_open_{'s' if slot == 'sel' else slot}"


def _opened(names: RouterNames, name: str, opened_from: str, word: str, body: Node) -> list[Node]:
    """An OPEN of ``word`` and the iterate that runs ``body`` only when that word is open."""

    assert isinstance(body, Source) and body.name is not None
    opener = _opener(names, name)
    return [
        _helper(names, opener, OPEN_ROUTE, opened_from, word),
        src(
            iterate(
                url4_ref(opener), body=[body], intent=Text(f"${body.name}"), on_error="collect"
            ),
            name=name,
            weight=0.0,
        ),
    ]


def _selector(
    compiler: _CandidateCompiler, names: RouterNames, router: Router, selector: LLMClassifier
) -> tuple[Node, _SourceCall]:
    """The LlmSelector call: bound and not optional (it is the Router's evidence)."""

    binding = names.selector
    route = _canonical_model(selector.model.model)
    call = compiler._count_call(binding, _model_route(route), _call_params(binding, selector.model))
    intent = _url4_text(router_label_intent(selector))
    node = _model_call(names, call, intent)
    operation_id = f"op_{binding}"
    compiler._append_operation(
        _compiled_operation(
            id=operation_id, kind="selector", label=f"{router.name} selector", depends_on=()
        )
    )
    # WHY (decision 2A): the route is not a Candidate model, but its params are preflighted.
    compiler._record_parameter_assignment(operation_id, route, selector.model.params)
    return node, call


def _keywords(names: RouterNames, spec: dict[str, Any]) -> Node:
    """The pure KEYWORDS call of a RegexClassifier: no model, no operation, no binding param."""

    intent = canonical_json({names.keywords_key: spec})
    return src(
        RelExpr(path=KEYWORDS_ROUTE, context=names.input, intent=Text(intent)),
        name=names.keywords,
        weight=0.0,
    )


def _answer(
    compiler: _CandidateCompiler, names: RouterNames, router: Router, model: Model
) -> tuple[Node, _SourceCall]:
    """One candidate or default answer call; it runs only when DECIDE opens its slot."""

    route = _canonical_model(model.model)
    compiler._model_count += 1
    binding = f"model_{compiler._model_count}"
    call = compiler._count_call(binding, _model_route(route), _call_params(binding, model))
    node = _model_call(names, call, _url4_text(model.prompt or DEFAULT_ANSWER_PROMPT))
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


def _model_call(names: RouterNames, call: _SourceCall, intent: str) -> Node:
    """A counted model call that reads the admitted Case input."""

    return src(
        RelExpr(path=call.path, context=names.input, intent=Text(intent), params=call.params),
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
