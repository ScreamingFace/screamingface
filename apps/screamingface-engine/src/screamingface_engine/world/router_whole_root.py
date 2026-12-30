"""Whether a recipe is one Router and nothing else that runs (C4, C15, C18).

FEATURE: Router placement. A recipe whose result is a Router's block can still run more: a stage
before the Router, a panel it writes for, a call hidden in the block. That Router is placed, not a
root. `RouterUse` cannot tell the two apart: it also names a root placed when its policy selects
several candidates, whose panel holds C19 marks.
INVARIANT: a list of what may stand, never of what may not, down to each source of each body. Any
other source, call, param or annotation makes the Router a placed one.
"""

from __future__ import annotations

from typing import Final

from screamingface_engine.combine.endpoint import COMBINE_ROUTE
from screamingface_engine.world.gateway_endpoints import _only_source, _refers_to, is_router_block
from screamingface_engine.world.recipe_routes import is_model_route, is_node_address
from screamingface_engine.world.router_admission import (
    _IDLE,
    RouterUse,
    _again,
    _bound,
    _is_block,
    _is_branch,
    _is_idle,
    _is_literal,
    _is_step,
    _parsed,
)
from screamingface_engine.world.router_definition_set import Declaration
from screamingface_engine.world.router_spec_ref import selects_one
from screamingface_engine.world.router_steps import (
    ROUTER_ADMIT_ROUTE,
    ROUTER_FLOOR_ROUTE,
    ROUTER_OPEN_ROUTE,
)
from url4.core.nodes import Expression, Iteration, Node, RelExpr, Source, Text, VarRef, walk

_STEPS: Final = frozenset({"", "_admit", "_decide", "_open_p", "_panel"})
"""The names, after the binding, of what every block with a panel holds."""
_CLASSIFIERS: Final = (frozenset({"_scores"}), frozenset({"_open_s", "_sel"}))
_DEFAULTS: Final = (frozenset[str](), frozenset({"_open_d", "_d"}))


def whole_root_use(url4: str, root: Expression, declaration: Declaration) -> RouterUse | None:
    """How ``root``, the recipe ``url4``, uses the declared Router when it runs that Router's block
    and nothing beside or inside it; None when it runs anything else.

    WHY not `read_start`'s own answer: that reading takes any value beside the block, but for the
    Client's description, for a placement. Here a value that makes no call leaves a Router that
    selects one candidate a root (C12), unless the recipe holds a mark or a part no scan reads.
    """
    one = selects_one(declaration.exact_intent.decode())
    if not _is_whole_root(root, declaration.binding, one=one):
        return None
    if not one:
        return RouterUse.PLACED
    _, found = _again(url4, chat=True)
    return RouterUse.PLACED if found else RouterUse.ROOT


def _is_whole_root(root: Expression, binding: str, *, one: bool) -> bool:
    """Whether ``root`` runs Router ``binding``'s block and nothing beside or inside it.

    A source beside the block may hold a value that makes no call: the Client's description of the
    Recipe, or a part of the input that the Router reads. It never bears a name of the Router's
    steps, which a step that the block lacks would then read from it.
    """
    name = f"{binding}_block"
    block = _only_source(root, name)
    plain = not (root.params or root.broadcast) and all(
        isinstance(source, Source)
        and (
            source == Source(source.value, name, 0.0)
            or (not _is_own(source.name, binding) and _states_a_value(source))
        )
        for source in root.sources
    )
    if not plain or not _refers_to(root.intent, name) or not isinstance(block, Expression):
        return False
    formed = _is_block(block, binding) if one else _is_panel_block(block, binding)
    return formed and _opens_come_first(block) and not _asks_the_node(block)


def _is_own(name: str | None, binding: str) -> bool:
    """Whether ``name`` is one that Router ``binding`` keeps for its block and its steps."""
    return name is not None and (name == binding or name.startswith(f"{binding}_"))


def _opens_come_first(block: Expression) -> bool:
    """Whether ``block`` binds, before each call that waits for an OPEN, the OPEN it waits for.

    WHY the order: a named source reads only the ones before it (url4), so an OPEN that is missing
    or comes later is looked for outside the block, and any list found there opens the call (C4).
    """
    parts = list(_bound(block).items())
    names = [name for name, _ in parts]
    return all(
        isinstance(value.collection, VarRef) and value.collection.name in names[:index]
        for index, (_, value) in enumerate(parts)
        if isinstance(value, Iteration)
    )


def states_router(url4: str) -> bool:
    """Whether ``url4`` states a Router, even in a recipe that only the run knows whole.

    WHY apart from the declarations: one message or answer in a Candidate's text leaves all of it
    undeclared, a Router that the text states among it. Here a message is read as a text and an
    answer as empty, so what the recipe itself states is read.

    Raises:
        RunnerRequestError: ``invalid_request`` when this reading refuses the start.
    """
    calls, _ = _again(url4, answers=True)
    return any(call.path == ROUTER_ADMIT_ROUTE for call in calls)


def _states_a_value(source: Source) -> bool:
    """Whether ``source`` binds a value that makes no call, with no guard and no expansion."""
    return isinstance(source.value, _IDLE) and source == Source(
        source.value, source.name, source.weight
    )


def _asks_the_node(value: Node) -> bool:
    """Whether a call in ``value``, or in a body in it, is of the node's own address.

    WHY apart from `is_model_route`: that test leaves this address to its caller, and what the node
    evaluates there is a recipe of its own.
    """
    bodies = [
        _parsed(f"({part.body})!{part.intent}")
        for part in walk(value)
        if isinstance(part, Iteration)
    ]
    return any(
        isinstance(part, RelExpr) and is_node_address(part.path) for part in walk(value)
    ) or any(body is not None and _asks_the_node(body) for body in bodies)


def _is_panel_block(block: Node | None, binding: str) -> bool:
    """Whether ``block`` is Router ``binding``'s C4 block for several selected candidates."""
    if not isinstance(block, Expression) or not is_router_block(block, binding):
        return False
    parts = _bound(block)
    own = {name for name in parts if _is_own(name, binding)}
    steps = {name.removeprefix(binding): parts[name] for name in own}
    others = [parts[name] for name in parts.keys() - own]
    forms = [_STEPS | scored | default for scored in _CLASSIFIERS for default in _DEFAULTS]
    return (
        steps.keys() in forms
        and all(isinstance(value, _IDLE) for value in others)
        and steps.pop("_open_p") == _opener(binding, "panel")
        and _is_panel(steps.pop("_panel"), binding)
        and all(_is_step(slot, value, binding) for slot, value in steps.items())
    )


def _opener(binding: str, word: str) -> RelExpr:
    """The OPEN of DECIDE's ``word``."""
    return RelExpr(ROUTER_OPEN_ROUTE, f"${binding}_decide", Text(word))


def _is_panel(panel: Node, binding: str) -> bool:
    """Whether ``panel`` runs its body once its own OPEN opens it."""
    if not isinstance(panel, Iteration):
        return False
    body = _parsed(f"({panel.body})!{panel.intent}")
    opened = panel.collection == VarRef(f"{binding}_open_p")
    return opened and isinstance(body, Expression) and _is_panel_body(body, binding)


def _is_panel_body(body: Expression, binding: str) -> bool:
    """Whether ``body`` binds the candidates' OPENs, then runs their panel, FLOOR and the one call
    that answers from what FLOOR supplies."""
    prefix = f"{binding}_open_"
    match list(_bound(body).items()):
        case [
            *openers,
            (_, Expression() as members),
            (_, RelExpr() as floor),
            (answer, RelExpr() as call),
        ]:
            words = [name.removeprefix(prefix) for name, _ in openers]
            return (
                openers == [(prefix + word, _opener(binding, word)) for word in words]
                and _runs_each_once(members, words, binding)
                and (floor.path, floor.params) == (ROUTER_FLOOR_ROUTE, (("binding", binding),))
                and (is_model_route(call.path) or call.path == COMBINE_ROUTE)
                and all(_makes_no_call(step) for step in (floor, call))
                and _refers_to(body.intent, answer)
            )
        case _:
            return False


def _runs_each_once(members: Expression, openers: list[str], binding: str) -> bool:
    """Whether ``members`` runs one candidate for each word of ``openers``, in their order, and
    joins the answers as they are. No member bears a name of the Router's steps: the members after
    it would read its answer as that step's."""
    values = [part.value if isinstance(part, Source) else part for part in members.sources]
    named = any(
        isinstance(part, Source) and _is_own(part.name, binding) for part in members.sources
    )
    joined = members.intent == Text("") and len(values) == len(openers)
    return (
        joined
        and not named
        and all(
            isinstance(value, Iteration) and _is_branch(f"_{word}", value, binding)
            for word, value in zip(openers, values, strict=True)
        )
    )


def _makes_no_call(step: RelExpr) -> bool:
    """Whether what ``step`` is given is stated or read, and its instruction is its own text."""
    return _is_idle(step.context) and step.intent is not None and _is_literal(step.intent)


__all__ = ["states_router", "whole_root_use"]
