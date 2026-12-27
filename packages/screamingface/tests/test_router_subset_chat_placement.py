"""A root sf.Router Model subset is sent over chat; a Router call off its own panel steps is not.

FEATURE: the C12 root-only rule for the standalone Model subset (root ``select="all"``, Unit 6).
C4 puts the subset's own steps inside the root block's panel iterate: one OPEN per candidate slot
(``router_N_open_cK``) and one FLOOR (``router_N_floor``). The chat route must take exactly those
direct panel steps as the root Router's own. Every other Router call still runs a Router below the
root and is refused before any request: an extra call directly in the panel, a call nested in a
member, or a panel step that names another Router's decision or binding.
STORY: as a developer, I chat with a root Router subset and it reads the capability once and is
sent; a forged or misplaced Router call in that panel is still refused on my machine.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from _router_capability_fixtures import CAPABILITIES, ROUTER_ID, document
from _router_fixtures import DATA
from _router_mutations import ADMIT, BLOCK, _named, _top, with_body
from test_router_capability_chat import CHAT, _Engine, _outcomes
from test_router_chat_placement import _FORMS, _MODES, _TWINS, _refused_before_any_request
from test_router_subset_metadata import HELD, _with_default
from url4 import Expression, Iteration, RelExpr, Source, Text, build, iterate

from screamingface._evaluation.capability_requirements import _router_below_root

# INVARIANT: the plan-named fixture's separately gated subset rows, byte-checked by their own
# metadata tests; this module only reads their Candidate text.
_SUBSET: dict[str, dict[str, Any]] = DATA["standalone_model_subset"]
_PANEL = "router_1_panel"
_FLOOR = "router_1_floor"
_OPEN_C0 = "router_1_open_c0"
_MEMBER = "member_1"


def _ga() -> str:
    return _SUBSET["ga_all"]["candidate"]


def _panel_body(url4: str) -> Expression:
    block = _named(_top(url4), BLOCK).value
    assert isinstance(block, Expression)
    iteration = _named(block, _PANEL).value
    assert isinstance(iteration, Iteration)
    body = build(f"({iteration.body})!''")
    assert isinstance(body, Expression)
    return body


def _step(url4: str, name: str) -> RelExpr:
    call = _named(_panel_body(url4), name).value
    assert isinstance(call, RelExpr)
    return call


def _admit(url4: str) -> RelExpr:
    block = _named(_top(url4), BLOCK).value
    assert isinstance(block, Expression)
    call = _named(block, ADMIT).value
    assert isinstance(call, RelExpr)
    return call


# --- the inputs ----------------------------------------------------------------------------------


def _in_the_panel(edit: Callable[[list[Source]], list[Source]]) -> str:
    """The GA Candidate with the direct sources of its root panel body edited."""

    return with_body(_ga(), _PANEL, edit)


def _changed_step(name: str, edit: Callable[[RelExpr], RelExpr]) -> str:
    """The GA Candidate with one of its own direct panel steps changed in place."""

    def change(sources: list[Source]) -> list[Source]:
        out: list[Source] = []
        for source in sources:
            if source.name == name:
                assert isinstance(source.value, RelExpr), name
                source = replace(source, value=edit(source.value))
            out.append(source)
        assert out != sources, name
        return out

    return _in_the_panel(change)


def _in_a_member(step: str) -> str:
    """The GA Candidate with a copy of its own panel ``step`` also inside member 1's body.

    WHY a byte-identical copy: the same OPEN or FLOOR one level down is no longer a direct panel
    step, so only its position tells it apart; an exemption by value would let it through.
    """

    copy = Source(value=_step(_ga(), step), name=step, weight=0.0)

    def member(iteration: Iteration) -> Iteration:
        assert iteration.intent is not None
        parsed = build(f"({iteration.body})!''")
        assert isinstance(parsed, Expression)
        rebuilt = iterate(
            iteration.collection,
            body=(copy, *parsed.sources),
            intent=Text(iteration.intent.strip("'")),
        )
        return replace(iteration, body=rebuilt.body, intent=rebuilt.intent)

    def change(sources: list[Source]) -> list[Source]:
        out: list[Source] = []
        for source in sources:
            panel = source.value
            if source.name == "panel_1" and isinstance(panel, Expression):
                inner = tuple(
                    replace(s, value=member(s.value))
                    if isinstance(s, Source)
                    and s.name == _MEMBER
                    and isinstance(s.value, Iteration)
                    else s
                    for s in panel.sources
                )
                assert inner != panel.sources
                source = replace(source, value=replace(panel, sources=inner))
            out.append(source)
        return out

    return _in_the_panel(change)


def _with_extra_admit(sources: list[Source]) -> list[Source]:
    return [*sources, Source(value=_admit(_ga()), name="router_2_admit", weight=0.0)]


# A Router call the root subset does not own, in or under its panel; each is refused by the
# executable rule, since the Recipe metadata still names a valid root Router.
FOREIGN: dict[str, Callable[[], str]] = {
    "extra-router-admit-direct-in-the-panel": lambda: _in_the_panel(_with_extra_admit),
    "own-open-copied-into-a-member": lambda: _in_a_member(_OPEN_C0),
    "own-floor-copied-into-a-member": lambda: _in_a_member(_FLOOR),
    "panel-open-on-another-decision": lambda: _changed_step(
        _OPEN_C0, lambda call: replace(call, context="$router_2_decide")
    ),
    "panel-floor-bound-to-another-router": lambda: _changed_step(
        _FLOOR, lambda call: replace(call, params=(("binding", "router_2"),))
    ),
}


# --- the canonical steps -------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(_SUBSET))
def test_each_subset_panel_holds_its_own_open_per_slot_and_one_floor(name: str) -> None:
    # WHY: the rows below are only meaningful while the panel holds exactly these C4 steps.
    body = _panel_body(_SUBSET[name]["candidate"])
    names = [s.name for s in body.sources if isinstance(s, Source)]
    opens = [_step(_SUBSET[name]["candidate"], f"router_1_open_c{k}") for k in range(3)]
    floor = _step(_SUBSET[name]["candidate"], _FLOOR)

    assert names == [*(f"router_1_open_c{k}" for k in range(3)), "panel_1", _FLOOR, "synthesis_1"]
    assert [(o.path, o.context, o.intent, o.params) for o in opens] == [
        ("/ensemble/router/v1/open", "$router_1_decide", Text(f"c{k}"), ()) for k in range(3)
    ]
    assert (floor.path, floor.params) == ("/ensemble/router/v1/floor", (("binding", "router_1"),))


# --- the chat surfaces ---------------------------------------------------------------------------


@_TWINS
@_MODES
@pytest.mark.parametrize("name", sorted(_SUBSET))
def test_a_root_router_subset_reads_once_and_is_sent(
    asynchronous: bool, mode: str, name: str
) -> None:
    engine = _Engine(document(ROUTER_ID, "router-placement-v1"))

    (sent,) = _outcomes(engine, [_SUBSET[name]["candidate"]], mode, asynchronous=asynchronous)

    assert not isinstance(sent, Exception), sent
    assert engine.log == ([CAPABILITIES] if mode == "endpoint" else [CAPABILITIES, CHAT])


@_TWINS
@_MODES
@_FORMS
@pytest.mark.parametrize("name", sorted(FOREIGN))
def test_a_router_call_off_the_root_panel_steps_is_refused_before_any_request(
    asynchronous: bool, mode: str, form: Callable[[str], str], name: str
) -> None:
    engine = _Engine(document(ROUTER_ID))

    (outcome,) = _outcomes(engine, [form(FOREIGN[name]())], mode, asynchronous=asynchronous)

    _refused_before_any_request(outcome, engine)


@_FORMS
@pytest.mark.parametrize("mode", sorted(HELD))
def test_chat_does_not_send_a_root_subset_in_a_held_mode(
    form: Callable[[str], str], mode: str
) -> None:
    engine = _Engine(document(ROUTER_ID))
    mutate, _, _ = HELD[mode]

    (outcome,) = _outcomes(engine, [form(mutate(_ga()))], "create", asynchronous=False)

    _refused_before_any_request(outcome, engine)


@_FORMS
def test_chat_does_not_send_a_default_declaration_without_its_source(
    form: Callable[[str], str],
) -> None:
    engine = _Engine(document(ROUTER_ID))

    (outcome,) = _outcomes(engine, [form(_with_default(_ga()))], "create", asynchronous=False)

    _refused_before_any_request(outcome, engine)


def test_chat_does_not_send_a_subset_with_an_unproved_synthesis_call() -> None:
    engine = _Engine(document(ROUTER_ID))
    url4 = _changed_step("synthesis_1", lambda call: replace(call, context="$panel_1"))

    (outcome,) = _outcomes(engine, [url4], "create", asynchronous=False)

    _refused_before_any_request(outcome, engine)


# --- which rule recognizes each input ------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(_SUBSET))
def test_a_root_router_subset_is_recognized_by_no_rule(name: str) -> None:
    assert _router_below_root(_SUBSET[name]["candidate"]) is None


@pytest.mark.parametrize("name", sorted(FOREIGN))
def test_each_foreign_panel_call_is_recognized_by_the_executable_rule(name: str) -> None:
    assert _router_below_root(FOREIGN[name]()) == "executable"
