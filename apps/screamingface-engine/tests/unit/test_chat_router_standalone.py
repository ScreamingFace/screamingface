"""POST /v1/chat/completions with a Router block as the recipe's result (C12, C15, C18).

FEATURE: Router placement. A recipe can end in `$router_1_block` and still run other work: a stage
before the Router, a panel that the Router writes for, a call hidden in its block. Such a Router is
placed, and chat runs none, whatever the Engine advertises.
INVARIANT: a root that is its Router's whole block still runs, beside the Client's description and
beside values that make no call.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from router_admission_starts import MARK, MARKED_FUSION, OPEN, ORDINARY
from router_admission_support import EXTRA_WORK, quote
from router_chat_support import BLOCKS, canonical, root
from test_chat_router_admission import (
    _BOTH,
    _EACH,
    _MODEL,
    _ROOT_ONLY,
    _app,
    _beside,
    _refused,
    _runs,
)

from screamingface_engine.benchmarks.contract import CANDIDATE_ROUTE
from screamingface_engine.benchmarks.ensemble.policy import MEMBER_ROUTE, ROLE_ROUTE
from screamingface_engine.world.router_steps import ROUTER_ADMIT_ROUTE

pytestmark = pytest.mark.asyncio

_ALONE = "a chat recipe runs a Router only as its whole root, with no other Router or call"
_PANEL_SHAPES = ("subset-ga-all", "subset-gd-default", "vote-gb-two")
_SHAPES = pytest.mark.parametrize("shape", ["one-llm", *_PANEL_SHAPES])
_CALL = "side:0.0:/prov/a('x')!''"


def _with(body: str, *sources: str) -> str:
    """The root that runs ``body`` as its Router block, after ``sources``."""
    return "(" + ", ".join([*sources, f"router_1_block:0.0:{body}"]) + ")!'$router_1_block'"


def _reading(shape: str, source: str) -> str:
    """The block of ``shape`` whose Router reads ``source`` as its question."""
    return _once(BLOCKS[shape](), "{input: '$question'}", f"{{input: '{source}'}}")


def _once(body: str, old: str, new: str) -> str:
    assert body.count(old) == 1, old
    return body.replace(old, new)


def _inside(shape: str, source: str) -> str:
    """The block of ``shape`` with one more ``source``."""
    return _once(BLOCKS[shape](), "(question:0.0:", f"({source}, question:0.0:")


AROUND: dict[str, Callable[[str], str]] = {
    "last stage of a Pipeline": lambda shape: _with(_reading(shape, "$model_1"), _MODEL),
    "writer of a Fusion": lambda shape: _with(
        _reading(shape, "$context_1"),
        _MODEL,
        "model_2:0.0:/prov/b($input)!''",
        "context_1:0.0:{question: '$input', responses: [$model_1, $model_2]}",
    ),
    "Model beside": lambda shape: _with(BLOCKS[shape](), _CALL),
    "Model with no name beside": lambda shape: _with(BLOCKS[shape](), ORDINARY),
    "step beside": lambda shape: _with(BLOCKS[shape](), f"side:0.0:{OPEN}"),
    "group with a call beside": lambda shape: _with(BLOCKS[shape](), f"g:0.0:({_CALL})!'$side'"),
    "iteration beside": lambda shape: _with(BLOCKS[shape](), f"g:0.0:'[1]'*({_CALL})!'$side'"),
    "page beside": lambda shape: _with(BLOCKS[shape](), "side:0.0:https://a.example/x"),
    "marked Fusion beside": lambda shape: _with(BLOCKS[shape](), f"side:0.0:{MARKED_FUSION}"),
    "marked text beside": lambda shape: _with(BLOCKS[shape](), f"*m:1.0:'x';optional;{MARK}"),
    "description that calls": lambda shape: _with(BLOCKS[shape](), f"_sf_recipe:0.0:{ORDINARY}"),
    "block with a guard": lambda shape: _once(
        _with(BLOCKS[shape]()), ")!'$router_1_block'", ";optional)!'$router_1_block'"
    ),
    "root with a param": lambda shape: f"{_with(BLOCKS[shape]())};t=5",
}
"""A Router block that is the recipe's result, with more than itself in the recipe."""

INSIDE: dict[str, Callable[[str], str]] = {
    "Model in the block": lambda shape: _inside(shape, _CALL),
    "Model with no name in the block": lambda shape: _inside(shape, ORDINARY),
    "Model under the end of a step's name": lambda shape: _inside(
        shape, "_admit:0.0:/prov/a('x')!''"
    ),
    "group with a call in the block": lambda shape: _inside(shape, f"g:0.0:({_CALL})!'$side'"),
    "candidate beside the panel": lambda shape: _inside(
        shape, f"router_1_c0:0.0:$router_1_open_c0*({_CALL})!'$side'"
    ),
    "step under no slot's name": lambda shape: _inside(shape, f"router_1_x:0.0:{OPEN}"),
    "second classifier": lambda shape: _inside(
        shape, "router_1_scores:0.0:/ensemble/router/v1/classify($router_1_admit)!''"
    ),
    "Model in ADMIT's context": lambda shape: _once(
        BLOCKS[shape](), "({input: '$question'})", f"({{input: '$question'}}, {ORDINARY})"
    ),
    "panel that no OPEN guards": lambda shape: _once(
        BLOCKS[shape](), "router_1_panel:0.0:$router_1_open_p*(", "router_1_panel:0.0:'[1]'*("
    ),
    "panel that the question opens": lambda shape: _once(
        BLOCKS[shape](), "$router_1_open_p*(", "$question*("
    ),
    "panel that the selector's OPEN opens": lambda shape: _once(
        BLOCKS[shape](), "$router_1_open_p*(", "$router_1_open_s*("
    ),
    "panel that another word opens": lambda shape: _once(
        BLOCKS[shape](), "($router_1_decide)!'panel'", "($router_1_decide)!'c0'"
    ),
    "Model in the panel's body": lambda shape: _once(
        BLOCKS[shape](), "router_1_floor:0.0:", f"{_CALL}, router_1_floor:0.0:"
    ),
    "text in the panel's body": lambda shape: _once(
        BLOCKS[shape](), "router_1_floor:0.0:", "note:0.0:'x', router_1_floor:0.0:"
    ),
    "Model in a member's body": lambda shape: _once(
        BLOCKS[shape](), "$router_1_open_c0*(", f"$router_1_open_c0*({_CALL}, "
    ),
    "member that is no iteration": lambda shape: _once(
        BLOCKS[shape](), "panel_1:0.0:(", f"panel_1:0.0:(member_9:1.0:{ORDINARY}, "
    ),
    "member that the word of another opens": lambda shape: _once(
        BLOCKS[shape](), "$router_1_open_c1*(", "$router_1_open_c0*("
    ),
    "member that reads another answer": lambda shape: _once(
        BLOCKS[shape](),
        "/code?binding=model_2&max_tokens=64&q=($router_1_admit.input)",
        "/code?binding=model_2&max_tokens=64&q=($router_1_sel)",
    ),
    "panel with a call as its result": lambda shape: _once(
        BLOCKS[shape](), "!'$synthesis_1'", "!/prov/a($synthesis_1)!'x'"
    ),
    "Model as a member's OPEN": lambda shape: _once(
        BLOCKS[shape](),
        "router_1_open_c1:0.0:/ensemble/router/v1/open($router_1_decide)!'c1'",
        "router_1_open_c1:0.0:/prov/a($router_1_decide)!'c1'",
    ),
    "OPEN that no member reads": lambda shape: _once(
        BLOCKS[shape](), "panel_1:0.0:(", f"router_1_open_c9:0.0:{OPEN}, panel_1:0.0:("
    ).replace(OPEN, "/ensemble/router/v1/open($router_1_decide)!'c9'"),
    "candidates' answers read by a Model": lambda shape: _once(
        BLOCKS[shape](), "'';quorum=0", "/prov/a('x')!'go';quorum=0"
    ),
    "candidates' answers read by a text": lambda shape: _once(
        BLOCKS[shape](), "'';quorum=0", "'$router_1_sel';quorum=0"
    ),
    "FLOOR of another Router": lambda shape: _once(
        BLOCKS[shape](), "/floor?binding=router_1", "/floor?binding=router_2"
    ),
    "FLOOR that calls a Model": lambda shape: _once(
        BLOCKS[shape](), "panel: '$panel_1'})", f"panel: '$panel_1'}}, {ORDINARY})"
    ),
    "synthesis that calls a Model": lambda shape: _once(
        BLOCKS[shape](), "'$router_1_floor'})", f"'$router_1_floor'}}, {ORDINARY})"
    ),
    "synthesis that reads an answer as its instruction": lambda shape: BLOCKS[shape]().replace(
        BLOCKS[shape]().split("'$router_1_floor'})!'")[1][:20], "$panel_1 "
    ),
}
"""The block of a Router that selects several candidates, with one piece of it changed."""

SYNTHESES = ("/benchmarks/x", "/ensemble/router/v1/join", "/classify", "/ensemble/corrective/v1/x")
"""Routes that are neither a Model's nor the one that combines answers."""

BESIDE_NOTHING_RUNS: dict[str, Callable[[str], str]] = {
    "no description": lambda shape: _with(BLOCKS[shape]()),
    "bound input": lambda shape: _with(_reading(shape, "$user"), "user:0.0:'$input'"),
    "bound part of the input": lambda shape: _with(
        _reading(shape, "$user"), "user:0.0:$input.messages[0].content"
    ),
    "record of the input": lambda shape: _with(
        _reading(shape, "$user"), "user:0.0:{question: '$input', style: 'brief'}"
    ),
    "text that quotes a call": lambda shape: _with(BLOCKS[shape](), "note:1.0:'/prov/a(x)!y'"),
    "text in the block": lambda shape: root(_inside(shape, "note:0.0:'x'")),
}
"""A whole Router block and at most values that make no call."""


@_EACH
@_SHAPES
@pytest.mark.parametrize("more", list(AROUND))
async def test_a_router_that_is_not_the_whole_recipe_is_never_supported(
    more: str, shape: str, capabilities: tuple[str, ...]
) -> None:
    ca, _ = _app(capabilities)

    message = await _refused(ca, AROUND[more](shape), "recipe_not_supported")

    # With `router-v1` missing, the root form is refused for that, before any scan.
    assert (message == _ALONE) is bool(capabilities)


@pytest.mark.parametrize("capabilities", [_ROOT_ONLY, _BOTH], ids=["v1", "both"])
@pytest.mark.parametrize("shape", _PANEL_SHAPES)
@pytest.mark.parametrize("change", list(INSIDE))
async def test_a_panel_block_with_other_work_in_it_is_never_supported(
    change: str, shape: str, capabilities: tuple[str, ...]
) -> None:
    ca, _ = _app(capabilities)

    message = await _refused(ca, root(INSIDE[change](shape)), "recipe_not_supported")

    assert message == _ALONE


@pytest.mark.parametrize("route", SYNTHESES)
async def test_a_panel_is_answered_by_a_model_or_the_combine_route_only(route: str) -> None:
    ca, _ = _app(_BOTH)
    model = _once(
        canonical("subset-ga-all"),
        "synthesis_1:0.0:/anthropic/claude-haiku-4-5?",
        f"synthesis_1:0.0:{route}?",
    )

    assert await _refused(ca, model, "recipe_not_supported") == _ALONE


@pytest.mark.parametrize("extra", list(EXTRA_WORK))
async def test_a_select_one_block_with_other_work_in_it_is_never_supported(extra: str) -> None:
    ca, _ = _app(_BOTH)
    # A block whose result is another step's is not the block of its Router at all.
    not_a_block = extra == "result that is not its JOIN's"

    code = "recipe_invalid" if not_a_block else "recipe_not_supported"
    await _refused(ca, root(EXTRA_WORK[extra]), code)


@_EACH
@_SHAPES
@pytest.mark.parametrize("said", ["$input", "$input.messages[0].content", "$input $model_1"])
@pytest.mark.parametrize("route", [CANDIDATE_ROUTE, MEMBER_ROUTE, ROLE_ROUTE])
async def test_a_message_never_hides_a_router_that_the_recipe_states(
    route: str, said: str, shape: str, capabilities: tuple[str, ...]
) -> None:
    """A message in the text of a Candidate, alone or with an answer, makes that whole text one that
    only the run knows."""
    ca, _ = _app(capabilities)
    stated = _with(BLOCKS[shape]()).replace("$", "$$")
    recipe = quote(stated.replace("(", f"(note:0.0:'{said}', ", 1))

    message = await _refused(ca, _beside(f"x:0.0:{route}('x')!{recipe}"), "recipe_not_supported")

    assert message == _ALONE


async def test_a_message_as_the_definition_of_a_router_is_not_supported() -> None:
    ca, _ = _app(_BOTH)
    admit = quote(f"{ROUTER_ADMIT_ROUTE}?binding=router_1&q=('hi')!'$input'")

    model = _beside(f"x:0.0:{CANDIDATE_ROUTE}('x')!{admit}")
    assert await _refused(ca, model, "recipe_not_supported") == _ALONE


async def test_a_router_that_a_candidate_only_quotes_beside_a_message_runs() -> None:
    ca, _ = _app(_BOTH)
    asks = quote(f"/prov/a('$input')!'What does {ROUTER_ADMIT_ROUTE} do?'")

    await _runs(ca, _beside(f"x:0.0:{CANDIDATE_ROUTE}('x')!{asks}"))


@_SHAPES
@pytest.mark.parametrize("beside", list(BESIDE_NOTHING_RUNS))
async def test_a_whole_router_root_runs_beside_values_that_make_no_call(
    beside: str, shape: str
) -> None:
    ca, _ = _app(_BOTH)

    await _runs(ca, BESIDE_NOTHING_RUNS[beside](shape))


def _moved(body: str, source: str, before: str) -> str:
    """``body`` with ``source`` taken from its place and put just before ``before``."""
    return _once(_once(body, f"{source}, ", ""), before, f"{source}, {before}")


_OPENED = "/ensemble/router/v1/open($router_1_decide)!"
_OPEN_C0 = f"router_1_open_c0:0.0:{_OPENED}'c0'"
_OPEN_P = f"router_1_open_p:0.0:{_OPENED}'panel'"
_OPEN_S = "router_1_open_s:0.0:/ensemble/router/v1/open($router_1_admit)!'classify'"
_JOIN = "router_1:0.0:/ensemble/router/v1/join"
_NINTH = f"router_1_c9:0.0:$router_1_open_c9*({_CALL})!'$side'"
_NINTH_ASKS = _NINTH.replace("('x')", "($router_1_admit.input)")

OPENED_ELSEWHERE: dict[str, tuple[str, str]] = {
    "branch with no OPEN": ("one-fixed", _inside("one-fixed", _NINTH_ASKS)),
    "candidate with no OPEN": ("one-fixed", _once(BLOCKS["one-fixed"](), f"{_OPEN_C0}, ", "")),
    "selector with no OPEN": ("one-llm", _once(BLOCKS["one-llm"](), f"{_OPEN_S}, ", "")),
    "keywords with no OPEN": ("one-regex", _once(BLOCKS["one-regex"](), f"{_OPEN_S}, ", "")),
    "candidate before its OPEN": ("one-fixed", _moved(BLOCKS["one-fixed"](), _OPEN_C0, _JOIN)),
    "selector before its OPEN": ("one-llm", _moved(BLOCKS["one-llm"](), _OPEN_S, _JOIN)),
    "panel before its OPEN": ("subset-ga-all", _moved(BLOCKS["subset-ga-all"](), _OPEN_P, _JOIN)),
    "panel's selector before its OPEN": (
        "vote-gb-two",
        _moved(BLOCKS["vote-gb-two"](), _OPEN_S, _JOIN),
    ),
    "member before its OPEN": (
        "subset-ga-all",
        # The last OPEN, so that the OPENs keep the order of the members.
        _moved(BLOCKS["subset-ga-all"](), _OPEN_C0.replace("c0", "c2"), "router_1_floor:0.0:"),
    ),
}
"""A block with a call that waits for a name its own OPEN has not given it yet.

WHY the order counts: url4 lets a named source read only the ones before it, so a name that comes
later is looked for outside the block, where any text can bear it."""

_OPENERS = [f"router_1_open_{word}" for word in ("c0", "c9", "p", "s")]


@pytest.mark.parametrize("outside", ["", "'[{}]'", "'$input'", "$input.messages"])
@pytest.mark.parametrize("change", list(OPENED_ELSEWHERE))
async def test_a_call_that_its_own_open_does_not_open_is_never_supported(
    change: str, outside: str
) -> None:
    ca, _ = _app(_BOTH)
    _, block = OPENED_ELSEWHERE[change]
    beside = [f"{name}:0.0:{outside}" for name in _OPENERS] if outside else []

    assert await _refused(ca, _with(block, *beside), "recipe_not_supported") == _ALONE


@_SHAPES
@pytest.mark.parametrize("slot", ["", "_admit", "_sel", "_decide", "_open_c0", "_c0", "_note"])
async def test_no_value_beside_a_router_bears_a_name_of_its_steps(slot: str, shape: str) -> None:
    ca, _ = _app(_BOTH)
    model = _with(BLOCKS[shape](), f"router_1{slot}:0.0:'[{{}}]'")

    assert await _refused(ca, model, "recipe_not_supported") == _ALONE


@pytest.mark.parametrize("shape", _PANEL_SHAPES)
@pytest.mark.parametrize("slot", ["_open_c1", "_admit", "_decide"])
async def test_no_member_of_a_panel_bears_a_name_of_the_router_steps(slot: str, shape: str) -> None:
    """A member's answer under such a name would open the next member, or be its question."""
    ca, _ = _app(_BOTH)
    model = root(_once(BLOCKS[shape](), "*member_1:1.0:", f"*router_1{slot}:1.0:"))

    assert await _refused(ca, model, "recipe_not_supported") == _ALONE


@pytest.mark.parametrize("name", ["router_10_open_c0", "router_2", "open_c0", "note"])
@_SHAPES
async def test_a_value_beside_a_router_can_bear_any_other_name(name: str, shape: str) -> None:
    ca, _ = _app(_BOTH)

    await _runs(ca, _with(BLOCKS[shape](), f"{name}:0.0:'[{{}}]'"))


_SELECT_ONE = [name for name in BLOCKS if name.startswith("one-")]


@pytest.mark.parametrize("shape", _SELECT_ONE)
async def test_every_select_one_root_runs_on_router_v1_alone(shape: str) -> None:
    ca, _ = _app(_ROOT_ONLY)

    await _runs(ca, canonical(shape))


@pytest.mark.parametrize("shape", _SELECT_ONE)
@pytest.mark.parametrize("beside", list(BESIDE_NOTHING_RUNS))
async def test_a_select_one_root_beside_values_runs_on_router_v1_alone(
    beside: str, shape: str
) -> None:
    ca, _ = _app(_ROOT_ONLY)

    await _runs(ca, BESIDE_NOTHING_RUNS[beside](shape))


@pytest.mark.parametrize("shape", _PANEL_SHAPES)
@pytest.mark.parametrize("beside", list(BESIDE_NOTHING_RUNS))
async def test_a_panel_root_beside_values_still_needs_both_capabilities(
    beside: str, shape: str
) -> None:
    ca, _ = _app(_ROOT_ONLY)

    message = await _refused(ca, BESIDE_NOTHING_RUNS[beside](shape), "recipe_not_supported")

    assert message != _ALONE


@pytest.mark.parametrize("shape", _SELECT_ONE)
@pytest.mark.parametrize("beside", ["no description", "bound input"])
async def test_a_mark_in_a_select_one_root_still_needs_both_capabilities(
    beside: str, shape: str
) -> None:
    model = BESIDE_NOTHING_RUNS[beside](shape)
    marked = _once(model, "({input: '", f"(*m:0.0:'x';optional;{MARK}, {{input: '")

    dormant, _ = _app(_ROOT_ONLY)
    assert await _refused(dormant, marked, "recipe_not_supported") != _ALONE
    both, _ = _app(_BOTH)
    await _runs(both, marked)
