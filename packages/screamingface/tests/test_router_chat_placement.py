"""A chat model with a sf.Router below the root of its recipe is refused before any request (C12).

FEATURE: the capability gate for the first authored sf.Router (root ``select="one"``, Unit 6).
C12: a Recipe with a Router anywhere but its root needs ``router-placement-v1``, which Unit 7 adds;
until then the SDK refuses it before submission, with zero requests. A chat model is URL4 text, so
two rules recognize such a Router there:

- the metadata rule: the Recipe metadata holds a complete Router node below the root. The closed
  topology reader accepts it in the places of C15 rule 2, and refuses it anywhere else in its
  binding check, a refusal that says it was a Router;
- the executable rule: the expression calls a Router route outside the root Router block, with
  its metadata stripped or forged.

Text that does not parse, text with missing, bad or unknown metadata and a malformed Router-shaped
node stay ordinary chat: the Engine is their authority, and no capability is read for them.
STORY: as a developer, a recipe the Engine fleet cannot place is refused on my machine, with no
request, whether its Router is described in the metadata or only in the calls.
"""

from __future__ import annotations

import asyncio
import functools
import json
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import httpx
import pytest
from _router_capability_fixtures import (
    CAPABILITIES,
    ENGINE_URL,
    ROUTER_ID,
    document,
    gate,
    model,
    router,
)
from _router_fixtures import CASES, DATA, protocol
from _router_mutations import ADMIT, BLOCK, _named, _top, with_block, with_body
from test_router_capability_chat import CHAT, _Engine, _outcomes
from url4 import Expression, Iteration, RelExpr, Source, Text, build, expr, iterate, render, src

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface.errors import EngineCapabilityError, PlanningError

_RECIPE = "_sf_recipe"
_SCHEMA = "screamingface.recipe.v1"
_ROOT_ONLY = "a sf.Router runs only at the root"


# --- the inputs ----------------------------------------------------------------------------------


@functools.cache
def _router_url4() -> str:
    return compile_candidate(router()).url4


def _metadata(url4: str) -> dict[str, Any]:
    value = _named(_top(url4), _RECIPE).value
    assert isinstance(value, Text)
    return json.loads(value.value)


def _with_metadata(url4: str, payload: str | None) -> str:
    """``url4`` with its Recipe metadata text replaced, or dropped when ``payload`` is None."""

    top = _top(url4)
    sources = []
    for source in top.sources:
        if isinstance(source, Source) and source.name == _RECIPE:
            if payload is None:
                continue
            source = replace(source, value=Text(payload))
        sources.append(source)
    return render(replace(top, sources=tuple(sources)))


def _json(recipe: object, schema: str = _SCHEMA) -> str:
    return json.dumps({"recipe": recipe, "schema": schema}, separators=(",", ":"), sort_keys=True)


def _router_node() -> dict[str, Any]:
    return _metadata(_router_url4())["recipe"]


def _nested(recipe: sf.Recipe, edit: Callable[[dict[str, Any], dict[str, Any]], None]) -> str:
    """``recipe``'s Candidate with its own calls and a Router node edited into its metadata."""

    url4 = compile_candidate(recipe).url4
    payload = _metadata(url4)
    edit(payload["recipe"], _router_node())
    return _with_metadata(url4, _json(payload["recipe"], payload["schema"]))


def _pipeline() -> sf.Recipe:
    return sf.Pipeline([model(), "provider/b"])


def _fusion() -> sf.Recipe:
    return sf.Fusion([model(), "provider/b"], synthesizer="provider/s")


def _set(path: tuple[str | int, ...], *, result: bool = False):
    """An edit that puts the Router node at ``path``; ``result``: the node takes its binding."""

    def edit(recipe: dict[str, Any], node: dict[str, Any]) -> None:
        parent: Any = recipe
        for key in path[:-1]:
            parent = parent[key]
        parent[path[-1]] = node
        if result:
            recipe["binding"] = node["binding"]

    return edit


def _ending_in_a_pipeline(recipe: dict[str, Any], node: dict[str, Any]) -> None:
    inner = {"binding": node["binding"], "kind": "pipeline", "name": "inner", "named": False}
    recipe["stages"][-1] = {**inner, "stages": [recipe["stages"][0], node]}
    recipe["binding"] = node["binding"]


def _optional_member(recipe: dict[str, Any], node: dict[str, Any]) -> None:
    recipe["members"][0] = {**node, "optional": True}


def _result_of_another_block(recipe: dict[str, Any], node: dict[str, Any]) -> None:
    # A Router last stage whose block is not the Pipeline's result: the parent keeps its own
    # refusal, so this is an ordinary metadata error, not a Router below the root.
    _set(("stages", -1))(recipe, node)
    recipe["binding"] = "router_2_block"


def _block() -> Source:
    return _named(_top(_router_url4()), BLOCK)


def _admit() -> RelExpr:
    block = _block().value
    assert isinstance(block, Expression)
    call = _named(block, ADMIT).value
    assert isinstance(call, RelExpr)
    return call


def _model_call(binding: str) -> Source:
    call = RelExpr(path="/provider/b", context="$input", intent=Text("x"))
    node = src(call, name=binding, weight=0.0)
    assert isinstance(node, Source)
    return node


def _beside_a_model(payload: str | None) -> str:
    """A Router block beside the model call that is the root result."""

    sources: list[Any] = [_block(), _model_call("model_2")]
    if payload is not None:
        sources.append(src(Text(payload), name=_RECIPE, weight=0.0))
    return render(expr(*sources, intent=Text("$model_2")))


def _forged_model() -> str:
    node = {"binding": "model_2", "kind": "model", "name": "b", "named": False, "role": "model"}
    return _beside_a_model(_json(node))


def _in_a_candidate_body() -> str:
    """A second Router's ADMIT call inside the body of the root Router's first candidate."""

    def edit(sources: list[Source]) -> list[Source]:
        return [*sources, Source(value=_admit(), name="router_2_admit", weight=0.0)]

    return with_body(_router_url4(), "router_1_c0", edit)


def _in_a_gate_branch() -> str:
    """The Router block inside the then branch body of a Gate, with the Gate's own metadata."""

    top = _top(compile_candidate(gate()).url4)
    block_source = _named(top, "gate_1_block")
    block = block_source.value
    assert isinstance(block, Expression)
    branch = _named(block, "gate_1_then")
    iteration = branch.value
    assert isinstance(iteration, Iteration) and iteration.intent is not None
    body = build(f"({iteration.body})!{iteration.intent}")
    assert isinstance(body, Expression)
    rebuilt = iterate(
        iteration.collection,
        body=(*body.sources, _block()),
        intent=Text(iteration.intent.strip("'")),
        on_error="collect",
    )
    changed = replace(iteration, body=rebuilt.body, intent=rebuilt.intent)
    sources = tuple(replace(s, value=changed) if s is branch else s for s in block.sources)
    new_block = replace(block_source, value=replace(block, sources=sources))
    rebuilt_top = tuple(new_block if s is block_source else s for s in top.sources)
    return render(replace(top, sources=rebuilt_top))


def _nested_in_the_root_block() -> str:
    """A second Router's ADMIT call in an inner expression of the root Router block itself."""

    inner = expr(src(_admit(), name="router_2_admit", weight=0.0), intent=Text("$router_2_admit"))
    extra = Source(value=inner, name="router_2_inner", weight=0.0)
    return with_block(_router_url4(), lambda sources: [*sources, extra])


def _iterate(body: str) -> str:
    return f"$input*({body})!'$x'"


def _after_an_unparseable_body() -> str:
    admit = render(expr(src(_admit(), name="r", weight=0.0), intent=Text("$r")))
    body = admit[1 : -len(")!'$r'")]
    return (
        "(model_1:0.0:/provider/b($input)!'x', "
        f"bad:0.0:{_iterate('::bad::')}, "
        f"later:0.0:{_iterate(body)})!'$model_1'"
    )


def _in_a_nested_recipe() -> str:
    call = RelExpr(
        path="/ensemble/corrective/v1/member",
        context="$input",
        intent=Text(_with_metadata(_router_url4(), None)),
    )
    member = src(call, name="member", weight=0.0)
    return render(expr(_model_call("model_1"), member, intent=Text("$model_1")))


_LEGACY = "(model_1:0.0:/prov/a($input)!'x')!'$model_1'"

# The metadata rule: a complete Router node below the root of valid current metadata.
METADATA: dict[str, Callable[[], str]] = {
    "N20-pipeline-sole-stage": lambda: DATA["nonroot"]["N20"]["candidate"],
    "N21-gate-panel": lambda: DATA["nonroot"]["N21"]["candidate"],
    "N22-fusion-member": lambda: DATA["nonroot"]["N22"]["candidate"],
    "gate-then": lambda: _nested(gate(), _set(("then",))),
    "gate-otherwise": lambda: _nested(gate(), _set(("otherwise",))),
    "pipeline-first-stage": lambda: _nested(_pipeline(), _set(("stages", 0))),
    "pipeline-last-stage": lambda: _nested(_pipeline(), _set(("stages", -1), result=True)),
    "pipeline-ending-in-a-pipeline": lambda: _nested(_pipeline(), _ending_in_a_pipeline),
    "fusion-member": lambda: _nested(_fusion(), _set(("members", 1))),
    "fusion-optional-member": lambda: _nested(_fusion(), _optional_member),
    "fusion-synthesizer": lambda: _nested(_fusion(), _set(("synthesizer",), result=True)),
    "pipeline-of-a-fusion-member": lambda: _nested(
        sf.Pipeline([_fusion(), "provider/c"]), _set(("stages", 0, "members", 0))
    ),
}

# The executable rule: a Router call outside the root Router block, its metadata stripped or forged.
EXECUTABLE: dict[str, Callable[[], str]] = {
    "stripped-beside-a-model": lambda: _beside_a_model(None),
    "forged-model-metadata": _forged_model,
    "forged-root-router-metadata": lambda: _beside_a_model(_json(_router_node())),
    "in-a-candidate-body": _in_a_candidate_body,
    "nested-in-the-root-block": _nested_in_the_root_block,
    "in-a-gate-branch-body": _in_a_gate_branch,
    "after-an-unparseable-body": _after_an_unparseable_body,
    "route-reference": lambda: (
        "(model_1:0.0:/provider/b($input)!'x', r:0.0:/ensemble/router/v1/join)!'$model_1'"
    ),
    "in-a-nested-corrective-recipe": _in_a_nested_recipe,
}

BELOW_ROOT: dict[str, Callable[[], str]] = {**METADATA, **EXECUTABLE}

# Ordinary chat: each stays delegated to the Engine with no capability read.
ORDINARY: dict[str, Callable[[], str]] = {
    "unparseable-text": lambda: "(candidate:0.0:",
    "legacy-url4": lambda: _LEGACY,
    "no-metadata": lambda: _with_metadata(compile_candidate(_fusion()).url4, None),
    "invalid-metadata-json": lambda: _with_metadata(compile_candidate(_fusion()).url4, "{not json"),
    "unsupported-schema": lambda: _nested(
        _fusion(), lambda recipe, node: recipe["members"].__setitem__(0, node)
    ).replace(_SCHEMA, "screamingface.recipe.v2"),
    "malformed-non-router-node": lambda: _nested(
        _fusion(), lambda recipe, node: recipe["members"].__setitem__(0, {"kind": "model"})
    ),
    "router-kind-only-member": lambda: _nested(
        _fusion(), lambda recipe, node: recipe["members"].__setitem__(0, {"kind": "router"})
    ),
    "router-member-without-calls": lambda: _nested(
        _fusion(),
        lambda recipe, node: recipe["members"].__setitem__(
            0, {key: node[key] for key in ("binding", "kind", "name")}
        ),
    ),
    "router-result-without-calls": lambda: _nested(
        _pipeline(),
        lambda recipe, node: _set(("stages", -1), result=True)(
            recipe, {key: node[key] for key in ("binding", "kind", "name")}
        ),
    ),
    "router-result-of-another-block": lambda: _nested(_pipeline(), _result_of_another_block),
    "route-quoted-in-a-prompt": lambda: (
        "(model_1:0.0:/prov/a($input)!'send it to /ensemble/router/v1/admit')!'$model_1'"
    ),
    "look-alike-route": lambda: "(model_1:0.0:/ensemble/routerx/v1/admit($input)!'x')!'$model_1'",
    "unparseable-body-alone": lambda: (
        f"(model_1:0.0:/prov/a($input)!'x', bad:0.0:{_iterate('::bad::')})!'$model_1'"
    ),
}


# --- the chat surfaces ---------------------------------------------------------------------------

_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_MODES = pytest.mark.parametrize("mode", ["create", "stream", "endpoint"])
_FORMS = pytest.mark.parametrize(
    "form", [lambda text: text, protocol], ids=["candidate-url4", "evaluation-url4"]
)


def _refused_before_any_request(outcome: object, engine: _Engine) -> None:
    assert isinstance(outcome, PlanningError), outcome
    assert not isinstance(outcome, EngineCapabilityError)
    assert outcome.code == "recipe_not_supported"
    assert outcome.permanent is True
    assert _ROOT_ONLY in outcome.message
    assert engine.log == []


@_TWINS
@_MODES
@_FORMS
@pytest.mark.parametrize("name", sorted(BELOW_ROOT))
def test_a_router_below_the_root_is_refused_before_any_request(
    asynchronous: bool, mode: str, form: Callable[[str], str], name: str
) -> None:
    engine = _Engine(document(ROUTER_ID))

    (outcome,) = _outcomes(engine, [form(BELOW_ROOT[name]())], mode, asynchronous=asynchronous)

    _refused_before_any_request(outcome, engine)


@_TWINS
@_MODES
@pytest.mark.parametrize("name", sorted(ORDINARY))
def test_ordinary_chat_text_is_sent_with_no_capability_read(
    asynchronous: bool, mode: str, name: str
) -> None:
    engine = _Engine()

    (sent,) = _outcomes(engine, [ORDINARY[name]()], mode, asynchronous=asynchronous)

    assert not isinstance(sent, Exception), sent
    assert engine.log == ([] if mode == "endpoint" else [CHAT])


@_TWINS
@_MODES
@pytest.mark.parametrize("case", sorted(CASES))
def test_every_compiled_root_router_reads_once_and_is_sent(
    asynchronous: bool, mode: str, case: str
) -> None:
    engine = _Engine(document(ROUTER_ID))

    (sent,) = _outcomes(
        engine, [compile_candidate(CASES[case]()).url4], mode, asynchronous=asynchronous
    )

    assert not isinstance(sent, Exception), sent
    assert engine.log == ([CAPABILITIES] if mode == "endpoint" else [CAPABILITIES, CHAT])


def test_the_async_refusal_is_raised_by_the_call_itself() -> None:
    """A model error is raised by the call, before a coroutine exists (C1.2, EB-S7)."""

    engine = _Engine()
    text = METADATA["gate-then"]()

    async def calls() -> list[type[BaseException]]:
        raised: list[type[BaseException]] = []
        async with sf.AsyncClient(
            engine_url=ENGINE_URL, http_transport=httpx.MockTransport(engine), save_results=False
        ) as client:
            for call in (
                lambda: client.chat.completions.create(model=text, prompt="hi"),
                lambda: client.chat.completions.create(model=text, prompt="hi", stream=True),
                lambda: client.chat.endpoint(text),
            ):
                with pytest.raises(PlanningError) as caught:
                    call()
                raised.append(type(caught.value))
        return raised

    assert asyncio.run(calls()) == [PlanningError] * 3
    assert engine.log == []


# --- which rule recognizes each input ------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "rule"),
    [*((name, "metadata") for name in METADATA), *((name, "executable") for name in EXECUTABLE)],
)
def test_each_router_below_the_root_is_recognized_by_its_rule(name: str, rule: str) -> None:
    from screamingface._evaluation.capability_requirements import _router_below_root

    assert _router_below_root(BELOW_ROOT[name]()) == rule


@pytest.mark.parametrize("name", sorted(ORDINARY))
def test_ordinary_chat_text_is_recognized_by_no_rule(name: str) -> None:
    from screamingface._evaluation.capability_requirements import _router_below_root

    assert _router_below_root(ORDINARY[name]()) is None


# The two inputs whose Router node is a direct member of the root Fusion (C15 rule 2a).
_ACCEPTED_MEMBER = {"N22-fusion-member", "fusion-member"}


@pytest.mark.parametrize("name", sorted(_ACCEPTED_MEMBER))
def test_the_metadata_reader_accepts_a_direct_root_fusion_member(name: str) -> None:
    from screamingface._evaluation.topology import _topology_from_expression

    topology = _topology_from_expression(_top(METADATA[name]()))

    assert topology.kind == "fusion"
    assert [member.kind for member in topology.members].count("router") == 1


# The two inputs whose Router node ends the root Pipeline and shares its binding (C15 rule 2f).
_ACCEPTED_LAST = {"N20-pipeline-sole-stage", "pipeline-last-stage"}


@pytest.mark.parametrize("name", sorted(_ACCEPTED_LAST))
def test_the_metadata_reader_accepts_a_router_that_ends_the_root_pipeline(name: str) -> None:
    from screamingface._evaluation.topology import _topology_from_expression

    topology = _topology_from_expression(_top(METADATA[name]()))

    assert topology.kind == "pipeline"
    assert topology.stages[-1].kind == "router"
    assert topology.stages[-1].binding == topology.binding


# The two inputs whose Router node is a whole branch of the root Gate (C15 rule 2).
_ACCEPTED_BRANCH = {"gate-then": "then_branch", "gate-otherwise": "otherwise_branch"}


@pytest.mark.parametrize("name", sorted(_ACCEPTED_BRANCH))
def test_the_metadata_reader_accepts_a_router_that_is_a_branch_of_the_root_gate(name: str) -> None:
    from screamingface._evaluation.topology import _topology_from_expression

    topology = _topology_from_expression(_top(METADATA[name]()))

    assert topology.kind == "gate"
    assert getattr(topology, _ACCEPTED_BRANCH[name]).kind == "router"


# The input whose Router node writes the root Fusion and shares its binding (C15 rule 2f).
_ACCEPTED_WRITER = {"fusion-synthesizer"}


@pytest.mark.parametrize("name", sorted(_ACCEPTED_WRITER))
def test_the_metadata_reader_accepts_a_router_that_writes_the_root_fusion(name: str) -> None:
    from screamingface._evaluation.topology import _topology_from_expression

    topology = _topology_from_expression(_top(METADATA[name]()))

    assert topology.kind == "fusion"
    assert topology.synthesizer is not None
    assert topology.synthesizer.kind == "router"
    assert topology.synthesizer.binding == topology.binding


@pytest.mark.parametrize(
    "name",
    sorted(
        METADATA.keys()
        - _ACCEPTED_MEMBER
        - _ACCEPTED_LAST
        - _ACCEPTED_BRANCH.keys()
        - _ACCEPTED_WRITER
    ),
)
def test_the_binding_check_says_a_complete_router_node_was_refused(name: str) -> None:
    from screamingface._evaluation.topology import (
        _RouterBelowRootError,
        _topology_from_expression,
    )

    with pytest.raises(_RouterBelowRootError) as caught:
        _topology_from_expression(_top(METADATA[name]()))

    assert str(caught.value) == "URL4 Candidate has invalid Recipe topology metadata"


@pytest.mark.parametrize(
    "name",
    [
        "malformed-non-router-node",
        "router-kind-only-member",
        "router-member-without-calls",
        "router-result-without-calls",
        "router-result-of-another-block",
    ],
)
def test_a_malformed_router_shaped_node_is_an_ordinary_metadata_refusal(name: str) -> None:
    from screamingface._evaluation.topology import _topology_from_expression

    with pytest.raises(ValueError) as caught:
        _topology_from_expression(_top(ORDINARY[name]()))

    assert type(caught.value) is ValueError
