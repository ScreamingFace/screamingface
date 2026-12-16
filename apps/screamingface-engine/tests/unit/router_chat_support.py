"""Standalone Router roots for the chat Stage 4 tests (B1: a Router Candidate runs in chat).

WHY the Engine's own blocks: Engine tests never import the SDK. The `select="one"` blocks are the
hand-authored C4 sketch, and the Model-subset and Vote blocks are the pinned SDK goldens. `root`
wraps each in the SDK's Candidate form:
`(router_N_block:<block>, _sf_recipe:...)!'$router_N_block'`.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace

from router_block_support import block
from router_subset_support import fixture
from router_support import (
    choice_definition,
    envelope,
    fixed_definition,
    llm_definition,
    model,
    regex_definition,
)
from routing_support import MODELS

from url4.core.nodes import Expression, Node, Source, Text
from url4.core.parser import build
from url4.core.render import render

DESCRIPTOR = json.dumps(
    {
        "recipe": {"binding": "router_1_block", "kind": "router"},
        "schema": "screamingface.recipe.v1",
    },
    separators=(",", ":"),
)
_TAIL = ")!'$router_1'"


def root(body: str, *, name: str = "router_1_block") -> str:
    """The Candidate root that runs `body` as its Router block, `_sf_recipe` beside it."""
    return f"({name}:0.0:{body}, _sf_recipe:0.0:'{DESCRIPTOR}')!'${name}'"


def _default() -> str:
    return block(fixed_definition(default=model(MODELS["general"], max_tokens="64")))


# Every Router form the SDK compiles today (router_compile.py): select one, Model subset, Vote.
BLOCKS: dict[str, Callable[[], str]] = {
    "one-llm": lambda: block(llm_definition()),
    "one-fixed": lambda: block(fixed_definition()),
    "one-choice": lambda: block(choice_definition()),
    "one-regex": lambda: block(regex_definition()),
    "one-default": _default,
    "subset-ga-all": lambda: fixture("router_subset_ga_all"),
    "subset-gd-default": lambda: fixture("router_subset_gd_default"),
    "vote-gb-two": lambda: fixture("router_subset_gb_numeric_two"),
}


def canonical(shape: str) -> str:
    """The canonical standalone root of one Router form."""
    return root(BLOCKS[shape]())


def _spec() -> str:
    return json.dumps(envelope(fixed_definition()), separators=(",", ":"))


def _fixed() -> str:
    return block(fixed_definition())


def _inside(body: str, extra: str) -> str:
    """`body` with one more source `extra` at the end of the block."""
    assert body.endswith(_TAIL)
    return f"{body[: -len(_TAIL)]}, {extra}{_TAIL}"


def _second() -> str:
    return _fixed().replace("router_1", "router_2")


def _swap(name: str, value: Node) -> str:
    """The canonical one-fixed root with the block's source `name` bound to `value` instead."""
    block = build(_fixed())
    assert isinstance(block, Expression)
    sources = tuple(
        replace(s, value=value) if isinstance(s, Source) and s.name == name else s
        for s in block.sources
    )
    return root(render(replace(block, sources=sources)))


# A root that names router_1_block but whose block is not the canonical C15 block (recipe_invalid).
SPOOFS: dict[str, Callable[[], str]] = {
    "not-an-expression": lambda: root("'a text, not a block'"),
    "no-admit": lambda: root(
        "(router_1:0.0:/ensemble/router/v1/join?binding=router_1&q=($input)!'')!'$router_1'"
    ),
    "join-wrong-route": lambda: root(
        _fixed().replace("router_1:0.0:/ensemble/router/v1/join", "router_1:0.0:/x/join")
    ),
    "wrong-binding": lambda: root(_second()),
    "dynamic-admit": lambda: root(_fixed().replace(f"!'{_spec()}'", "!'$question'")),
    "join-params": lambda: root(
        _fixed().replace("join?binding=router_1&", "join?binding=router_1&x=1&")
    ),
    "admit-params": lambda: root(
        _fixed().replace("admit?binding=router_1&", "admit?binding=router_1&x=1&")
    ),
    "two-admits": lambda: root(_inside(_fixed(), "router_1_admit:0.0:'{}'")),
    "block-intent": lambda: root(f"{_fixed()[: -len(_TAIL)]})!'$router_1_admit'"),
    "join-not-a-route": lambda: _swap("router_1", Text("a join")),
    "admit-not-a-route": lambda: _swap("router_1_admit", Text("an admit")),
    "admit-intent-expression": lambda: root(
        _fixed().replace(f"!'{_spec()}'", f"!(spec:0.0:'{_spec()}')!'$spec'")
    ),
}


def no_definition() -> str:
    """A canonical block whose ADMIT carries no definition object, so C9 has no revision."""
    return root(_fixed().replace(f"!'{_spec()}'", "!'{}'"))


def nested_in_block() -> str:
    """A canonical block that declares a second Router inside itself (C9 sees two)."""
    return root(_inside(_fixed(), f"router_2_block:0.0:{_second()}"))


def nested_dynamic() -> str:
    """A canonical block that nests a second Router whose ADMIT is dynamic: C9 refuses the set."""
    # WHY unquoted: C9 refuses a raw `$` (`has_raw_dollar`); a quoted `'$question'` still declares.
    admit = f"!'{_spec()}'"
    assert _fixed().count(admit) == 1
    nested = _fixed().replace(admit, "!$question").replace("router_1", "router_2")
    return root(_inside(_fixed(), f"router_2_block:0.0:{nested}"))


def sibling_router() -> str:
    """A canonical root with a second Router block beside the one it runs (C9 sees two)."""
    return f"(router_1_block:0.0:{_fixed()}, router_2_block:0.0:{_second()})!'$router_1_block'"


_FIRST_BODY = "$router_1_open_c0*(model_1:0.0:"


def loop_inside(shape: str) -> str:
    """The canonical root of `shape` with a corrective loop in its first candidate's body.

    WHY this place: a select-one block runs `router_1_c0` and a subset block runs panel
    `member_1` over the same `$router_1_open_c0*(model_1...)` body; CC-S14 reads iterate bodies.
    """
    body = BLOCKS[shape]()
    assert body.count(_FIRST_BODY) == 1
    loop = "$router_1_open_c0*(loop_candidate:0.0:'a loop', model_1:0.0:"
    return root(body.replace(_FIRST_BODY, loop))
