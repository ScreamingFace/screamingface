"""Hand-built values of a Gate whose decision is a sf.Router: Recipe, topology and url4 text (C18).

FEATURE: Router placement, the stages after a Router. No recipe compiles to this form yet, so the
url4 text is written here around a compiled root Router block, which keeps its ADMIT envelope real.
Each edit of ``gate`` changes one part, so a negative differs from its positive in that part only.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from _router_member_fixtures import compiled, llm_router
from _router_mutations import _top
from url4 import Expression, build

import screamingface as sf
import screamingface.url4 as url4
from screamingface._evaluation import router_decision as readers
from screamingface._evaluation.combine_spec import canonical_json
from screamingface._evaluation.model import Candidate, _compiled_candidate, _compiled_operation
from screamingface._evaluation.topology import (
    _RecipeTopology,
    _topology_bindings,
    _topology_from_expression,
)
from screamingface.branch import BranchCondition, BranchNode

ANSWERED = BranchCondition("answered", "eq", True)
READ = "$router_1_block"

type Placed = tuple[Expression, _RecipeTopology]


# --- url4 text -----------------------------------------------------------------------------------


def source(router: sf.Router) -> str:
    """The compiled block source of a root Router, as url4 text."""

    return compiled(router)[1:].split(", _sf_recipe:0.0:")[0]


def second(text: str) -> str:
    """The text of a two-candidate Router with the names the counters give the second one."""

    text = text.replace("router_1", "router_2").replace("selector_1", "selector_2")
    return text.replace("model_2", "model_4").replace("model_1", "model_3")


def call(binding: str, context: str = READ) -> str:
    return f"{binding}:0.0:/acme/after?binding={binding}&q=({context})!'p'"


def spec(router: str = "router_1", **edits: object) -> str:
    """The spec of a generated Gate, with the fields rule 4e holds."""

    when = {"cmp": "eq", "observe": "answered", "value": True}
    value = {"kind": "panel", "when": when, "then": "recipe", "otherwise": "abstain"}
    return canonical_json({**value, "panel": {"binding": router}, **edits})


def gate(body: str, final: str, number: int = 1, **edits: str) -> str:
    """The block of the generated Gate ``number``, whose decision is the Router of that number."""

    name, router = f"gate_{number}", f"router_{number}"
    after = edits.get("after", f"r1:0.0:${router}_block")
    decide = edits.get("decide", spec(router))
    join = edits.get("join", decide)
    route = "/ensemble/branch/v1"
    return (
        f"{name}_block:0.0:({name}_after:0.0:{route}/after({after})!'after', "
        f"{name}_decide:0.0:{route}/decide?gate={name}&q=({{after: '${name}_after'}})!'{decide}', "
        f"{name}_open_then:0.0:{route}/open(${name}_decide)!'then', "
        f"{name}_then:0.0:${name}_open_then*({body})!'${final}';iteration.on_error=fail, "
        f"{name}:0.0:{route}/join?binding={name}&q="
        f"({{decision: '${name}_decide', then: '${name}_then'}})!'{join}')!'${name}'"
    )


def text(*sources: str, final: str = "gate_1_block") -> Expression:
    value = build(f"({', '.join(sources)})!'${final}'")
    assert isinstance(value, Expression)
    return value


# --- topology ------------------------------------------------------------------------------------


def router_node(router: sf.Router, *, number: int = 1) -> _RecipeTopology:
    url = compiled(router)
    return _topology_from_expression(_top(url if number == 1 else second(url)))


def model_node(binding: str, **fields: Any) -> _RecipeTopology:
    role = fields.pop("role", "model")
    return _RecipeTopology(kind="model", name="after", binding=binding, role=role, **fields)


def gate_node(decision: _RecipeTopology, then: _RecipeTopology, number: int = 1) -> _RecipeTopology:
    return _RecipeTopology(
        kind="gate",
        name="gate",
        binding=f"gate_{number}_block",
        then_branch=then,
        otherwise_branch="abstain",
        decision=decision,
    )


def pipeline(*stages: _RecipeTopology, **fields: Any) -> _RecipeTopology:
    binding = stages[-1].binding
    return _RecipeTopology(kind="pipeline", name="chain", binding=binding, stages=stages, **fields)


# --- the two forms -------------------------------------------------------------------------------


def placed(router: sf.Router, **edits: str) -> Placed:
    """``router >> Model``: the Router block, its generated Gate, and the Model in ``then``."""

    value = text(source(router), gate(call("model_9"), "model_9", 1, **edits))
    return value, pipeline(gate_node(router_node(router), model_node("model_9")))


def two_routers(inner: str = "$router_2_block") -> Placed:
    """``draft >> r1 >> r2 >> Model``: the second Gate is in the ``then`` of the first."""

    later = llm_router("second")
    body = f"{second(source(later))}, {gate(call('model_9', inner), 'model_9', 2)}"
    value = text(call("model_8", "$input"), source(llm_router()), gate(body, "gate_2_block"))
    tail = pipeline(gate_node(router_node(later, number=2), model_node("model_9"), 2))
    return value, pipeline(model_node("model_8"), gate_node(router_node(llm_router()), tail))


def decoded(value: Placed) -> url4._DecodedCandidate:
    """What the decoder will return for the form, once it accepts it."""

    candidate, topology = value
    return url4._DecodedCandidate(candidate, candidate, False, url4._calls(candidate), topology)


def checked(value: Placed) -> dict[str, sf.Router]:
    routes = {name: item.model for name, item in decoded(value).calls.items()}
    return readers.checked_decision_routers(*value, routes)


def operations(topology: _RecipeTopology) -> tuple[sf.OperationInfo, ...]:
    return tuple(
        _compiled_operation(
            id=f"op_{name}",
            kind=item.node.role or "model",
            label=name,
            depends_on=[f"op_{edge}" for edge in item.operation_dependencies],
        )
        for name, item in _topology_bindings(topology).items()
    )


def plan(value: Placed) -> Candidate:
    return _compiled_candidate(
        name="chain",
        kind="pipeline",
        models=("acme/after",),
        url4=url4.render(value[0]),
        operations=operations(value[1]),
    )


def recipe(router: sf.Router) -> BranchNode:
    return BranchNode(
        condition=ANSWERED, decision=router, then=sf.Model("acme/after"), otherwise="abstain"
    )


# --- forms a reader must refuse ------------------------------------------------------------------

# INVARIANT: each case changes one part of the link between a generated Gate and its Router.
BROKEN_LINKS: dict[str, dict[str, str]] = {
    "panel-names-another-router": {"decide": spec("router_2")},
    "panel-names-the-block": {"decide": spec("router_1_block")},
    "panel-has-one-more-key": {"decide": spec(panel={"binding": "router_1", "more": 1})},
    "panel-is-null": {"decide": spec(panel=None)},
    "join-spec-differs": {"join": spec("router_2")},
    "decide-spec-differs": {"decide": spec("router_2"), "join": spec()},
    "observes-agreement": {
        "decide": spec(when={"cmp": "eq", "observe": "agreement", "value": True})
    },
    "value-is-one": {"decide": spec(when={"cmp": "eq", "observe": "answered", "value": 1})},
    "input-gate": {"decide": spec(kind="input")},
    "then-is-a-step": {"decide": spec(then="step")},
    "otherwise-fails": {"decide": spec(otherwise="fail_closed")},
    "spec-is-a-list": {"decide": "[]"},
    "spec-is-no-json": {"decide": "{"},
    "after-reads-the-join": {"after": "r1:0.0:$router_1"},
    "after-has-no-r1": {"after": "r2:0.0:$router_1_block"},
    "after-reads-it-second": {"after": "r2:0.0:$input, r1:0.0:$router_1_block"},
    "after-has-two-r1": {"after": "r1:0.0:$router_1_block, r1:0.0:$input"},
}


def moved_blocks() -> dict[str, Placed]:
    """The Router block in another source list than the block of its Gate."""

    first, later = source(llm_router()), second(source(llm_router("second")))
    after = call("model_9")
    inner = gate(call("model_9", "$router_2_block"), "model_9", 2)
    one, two = placed(llm_router())[1], two_routers()[1]
    outside = text(call("model_8", "$input"), first, later, gate(inner, "gate_2_block"))
    return {
        "into-then": (text(gate(f"{first}, {after}", "model_9")), one),
        "out-of-then": (outside, two),
        "twice": (text(first, first, gate(after, "model_9")), one),
    }


def misplaced_decisions() -> dict[str, Placed]:
    """Correct url4 text whose topology has the decision off the path of generated Gates, or names
    another Router block of the scope than the one its Gate is linked to."""

    later = llm_router("second")
    two = text(source(llm_router()), second(source(later)), gate(call("model_9"), "model_9"))
    other = pipeline(gate_node(router_node(later, number=2), model_node("model_9")))
    candidate, topology = placed(llm_router())
    (only,) = topology.stages
    nested, outer = two_routers()
    draft, last = outer.stages
    inner = last.then_branch
    assert isinstance(inner, _RecipeTopology)
    named = replace(last, then_branch=replace(inner, named=True))
    member = _RecipeTopology(kind="fusion", name="f", binding="synthesis_1", members=(topology,))
    return {
        "no-pipeline": (candidate, only),
        "optional-pipeline": (candidate, replace(topology, optional=True)),
        "not-the-last-stage": (candidate, pipeline(only, only)),
        "fusion-member": (candidate, member),
        "named-inner-pipeline": (nested, replace(outer, stages=(draft, named))),
        "names-the-unlinked-router": (two, other),
    }
