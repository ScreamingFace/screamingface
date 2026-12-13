"""A standalone Router root at chat Stage 4, without tools (B1; C15 `$router_N_block`, CC-S13).

FEATURE: Engine chat runs a compiled `sf.Router` sent as the chat model.
STORY: as an SDK user, I send a Router Candidate to POST /v1/chat/completions and the Engine runs
it as built; a root that only names a Router block is refused before any work.
INVARIANT: the leaf check recognizes the root form only and keeps the ordinary FINAL_BINDING; the
block's shape is read beside the C9 scan; a Router final stays unknown, so tools fail closed.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable
from dataclasses import replace

import pytest
from _chat_corpus import REPO
from router_chat_support import (
    BLOCKS,
    SPOOFS,
    canonical,
    loop_inside,
    nested_dynamic,
    nested_in_block,
    no_definition,
    root,
    sibling_router,
)

from screamingface_engine.chat.recipe import (
    _ROUTER_BLOCK,
    LINKED_EXPRESSION_MESSAGE,
    UNKNOWN_FINAL_MESSAGE,
    FinalPosition,
    RecipeRefusal,
    check_recipe,
    one_model_recipe,
)
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.gateway_endpoints import (
    inspect_router_declarations,
    is_router_root,
)
from url4.core.nodes import Expression, Node, Source, Text, VarRef
from url4.core.parser import build
from url4.core.render import render

_SDK_BINDINGS = REPO / "packages/screamingface/src/screamingface/_operation_bindings.py"
_UNKNOWN = (FinalPosition("unknown", "router_1_block", (), None),)


def _refusal(text: str, *, with_tools: bool = False) -> RecipeRefusal:
    with pytest.raises(RecipeRefusal) as refused:
        check_recipe(text, with_tools=with_tools)
    return refused.value


def _sdk_router_block() -> str:
    """The source text of `ROUTER_BLOCK = ...` in the SDK binding module."""
    for node in ast.parse(_SDK_BINDINGS.read_text()).body:
        if isinstance(node, ast.Assign) and [ast.unparse(t) for t in node.targets] == [
            "ROUTER_BLOCK"
        ]:
            return ast.unparse(node.value)
    raise AssertionError("ROUTER_BLOCK moved in the SDK; update this bind")


def test_router_block_is_in_lock_step_with_the_sdk() -> None:
    """The Router root form is the SDK's ROUTER_BLOCK: one-based, ASCII digits only."""

    assert _sdk_router_block() == f"re.compile({_ROUTER_BLOCK.pattern!r}, re.ASCII)"
    assert _ROUTER_BLOCK.flags & re.ASCII


@pytest.mark.parametrize("shape", list(BLOCKS))
def test_a_canonical_router_root_runs_as_built_without_tools(shape: str) -> None:
    text = canonical(shape)

    checked = check_recipe(text, with_tools=False)

    assert (checked.router_binding, checked.positions) == ("router_1", _UNKNOWN)
    assert is_router_root(checked.root, "router_1")
    declarations = inspect_router_declarations(text, chat=True)
    assert set(declarations.by_binding) == {"router_1"}
    assert declarations.by_binding["router_1"].revision is not None


def test_the_router_number_names_the_binding() -> None:
    body = BLOCKS["one-fixed"]().replace("router_1", "router_7")

    checked = check_recipe(root(body, name="router_7_block"), with_tools=False)

    assert checked.router_binding == "router_7"
    assert is_router_root(checked.root, "router_7")
    assert not is_router_root(checked.root, "router_1")


def test_an_ordinary_recipe_names_no_router() -> None:
    assert check_recipe(one_model_recipe("prov/a"), with_tools=False).router_binding is None


@pytest.mark.parametrize("shape", list(BLOCKS))
def test_with_tools_a_router_final_fails_closed(shape: str) -> None:
    """TC-S9: the re-point cannot classify a Router final, so a tool turn never runs one."""

    refused = _refusal(canonical(shape), with_tools=True)

    assert (refused.code, refused.message) == ("recipe_not_supported", UNKNOWN_FINAL_MESSAGE)


@pytest.mark.parametrize(
    "name",
    ["router_0_block", "router_01_block", "router_١_block", "router_block", "router_1_blocks"],
)
def test_a_root_name_outside_the_router_form_is_invalid(name: str) -> None:
    """CC-S13: only `router_N_block`, N one-based in ASCII digits, is a Router root."""

    assert _refusal(root(BLOCKS["one-fixed"](), name=name)).code == "recipe_invalid"


def test_a_router_root_with_no_block_is_dangling() -> None:
    text = "(_sf_recipe:0.0:'{}')!'$router_1_block'"

    refused = _refusal(text)

    assert (refused.code, refused.message) == (
        "recipe_invalid",
        "the recipe names a final step that it does not define",
    )


@pytest.mark.parametrize("spoof", list(SPOOFS))
def test_a_root_that_only_names_a_router_block_is_not_one(spoof: str) -> None:
    """The leaf recognizes the root form; the block is not the canonical C15 block."""

    checked = check_recipe(SPOOFS[spoof](), with_tools=False)

    assert checked.router_binding == "router_1"
    assert not is_router_root(checked.root, "router_1")


def test_a_canonical_block_with_no_definition_declares_no_revision() -> None:
    text = no_definition()

    assert is_router_root(check_recipe(text, with_tools=False).root, "router_1")
    assert inspect_router_declarations(text, chat=True).by_binding["router_1"].revision is None


@pytest.mark.parametrize("build_text", [nested_in_block, sibling_router])
def test_a_second_router_is_a_second_declaration(build_text: Callable[[], str]) -> None:
    text = build_text()

    assert is_router_root(check_recipe(text, with_tools=False).root, "router_1")
    assert set(inspect_router_declarations(text, chat=True).by_binding) == {"router_1", "router_2"}


def test_a_nested_router_that_c9_refuses_makes_the_set_invalid() -> None:
    """The root form holds, but the C9 scan refuses the whole set (a dynamic nested ADMIT)."""

    text = nested_dynamic()

    assert is_router_root(check_recipe(text, with_tools=False).root, "router_1")
    with pytest.raises(RunnerRequestError):
        inspect_router_declarations(text, chat=True)


@pytest.mark.parametrize(
    ("intent", "expected"),
    [
        (Text("$router_1"), True),
        (VarRef("router_1", ()), True),
        (VarRef("router_1", ("x",)), False),
        (VarRef("router_2", ()), False),
        (Text("$router_1.x"), False),
    ],
)
def test_the_block_intent_names_its_own_join(intent: Node, expected: bool) -> None:
    """The block intent reads like the root's: a `$name` text or a plain `$name`, no field.

    WHY built nodes: url4 parses every `!` intent as text, so only a built root has a VarRef.
    """

    parsed = check_recipe(canonical("one-fixed"), with_tools=False).root
    sources = tuple(
        replace(s, value=replace(s.value, intent=intent))
        if s.name == "router_1_block" and isinstance(s.value, Expression)
        else s
        for s in parsed.sources
        if isinstance(s, Source)
    )

    assert is_router_root(replace(parsed, sources=sources), "router_1") is expected


@pytest.mark.parametrize("shape", ["one-fixed", "subset-ga-all", "vote-gb-two"])
def test_a_corrective_loop_inside_a_router_is_not_supported(shape: str) -> None:
    """CC-S14 walks into the Router's candidate and panel member bodies."""

    assert _refusal(loop_inside(shape)).code == "recipe_not_supported"


def test_a_benchmark_linked_router_is_invalid() -> None:
    """CC-S15: a top-level `candidate` Text source is a benchmark-linked expression."""

    inner = canonical("one-fixed")
    parsed = build(inner)
    assert isinstance(parsed, Expression)
    linked = Source(value=Text(inner), name="candidate", weight=0.0)
    text = render(replace(parsed, sources=(linked, *parsed.sources)))

    refused = _refusal(text)

    assert (refused.code, refused.message) == ("recipe_invalid", LINKED_EXPRESSION_MESSAGE)


def test_the_chat_route_prefix_inside_a_router_is_not_supported() -> None:
    """TC-S23: a quoted `/ensemble/chat/v1/` anywhere is refused before the parse."""

    text = canonical("one-fixed").replace("Which integral", "/ensemble/chat/v1/final")

    assert _refusal(text).code == "recipe_not_supported"
