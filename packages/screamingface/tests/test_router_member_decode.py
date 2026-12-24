"""Both readers of a stored Candidate accept a sf.Router member and refuse each hand edit (C15).

FEATURE: Router placement, the direct root Fusion member.
INVARIANT: each negative differs from a Candidate the readers accept in one part only, and names
both the message and the function that raised it, so it proves the rule that refused it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from _router_fixtures import DECODERS, refusal, replayed
from _router_member_fixtures import (
    BYTES,
    CALLS,
    DEFINITION,
    ORDERS,
    SIBLING,
    WRITER,
    Sources,
    compiled,
    fusion,
    gate_pipeline,
    llm_router,
    regex_router,
    router_first,
    router_last,
    scoring_router,
    sources_of,
    two_routers,
    with_calls,
    with_envelope,
    with_panel,
    with_read,
    with_slot_intent,
    with_slot_sources,
    with_top,
)
from _router_mutations import _named, _top, with_node
from url4 import Expression, RelExpr, Source, Text, render

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface.url4 import _decode_candidate

_BOTH = pytest.mark.parametrize("decoder", sorted(DECODERS))

ADMIT = "check_router_admit"
WALK = "_validate_topology"
RECOMPILE = "_require_recompiles"

# --- the accepted Candidates ---------------------------------------------------------------------


def _model_and(router: sf.Router) -> sf.Recipe:
    return fusion([SIBLING, router])


POSITIVES: dict[str, Callable[[], sf.Recipe]] = {
    **ORDERS,
    "numeric-quorum": lambda: two_routers(1),
    "zero-quorum": lambda: router_first(0),
    "router-alone": lambda: fusion([llm_router()]),
    "llm-default": lambda: _model_and(llm_router(default="first/other")),
    "regex": lambda: _model_and(regex_router()),
    "regex-default": lambda: _model_and(regex_router(default="first/other")),
    "scoring": lambda: _model_and(scoring_router()),
    "scoring-default": lambda: _model_and(scoring_router(default="first/other")),
    "two-regex": lambda: fusion([regex_router("first"), regex_router("second")]),
    "pipeline-writer": lambda: fusion(
        [llm_router(), SIBLING], writer=sf.Pipeline(["acme/draft", WRITER])
    ),
    "fusion-writer": lambda: fusion(
        [llm_router(), SIBLING], writer=fusion(["acme/x", "acme/y"], quorum=1)
    ),
    "gate-sibling-last": lambda: fusion([llm_router(), gate_pipeline()]),
    "gate-sibling-first": lambda: fusion([gate_pipeline(), llm_router()]),
    "optional-sibling": lambda: fusion([llm_router(), sf.Model(SIBLING, optional=True)]),
    "fusion-sibling": lambda: fusion([llm_router(), fusion(["acme/x", "acme/y"], quorum=1)]),
    "ordinary-panel": lambda: fusion([SIBLING, "acme/x"], quorum=1),
    "ordinary-no-panel": lambda: fusion([SIBLING, "acme/x"]),
}


@pytest.mark.parametrize("name", sorted(POSITIVES))
def test_the_public_reader_accepts_what_the_compiler_writes(name: str) -> None:
    decoded = _decode_candidate(compiled(POSITIVES[name]()))

    assert decoded.topology.kind == "fusion"


@pytest.mark.parametrize("name", sorted(POSITIVES))
def test_a_replay_recovers_the_compiled_candidate(name: str) -> None:
    compiled_candidate = compile_candidate(POSITIVES[name]())

    recovered = replayed(compiled_candidate.url4).candidate

    assert recovered.kind == compiled_candidate.kind
    assert recovered.members == compiled_candidate.members
    assert recovered.operations == compiled_candidate.operations
    assert recovered.models == compiled_candidate.models


# --- the edits -----------------------------------------------------------------------------------


def _swap(items: list[Any]) -> None:
    items[0], items[1] = items[1], items[0]


def _exchange_both_calls(url4: str) -> str:
    """F2: Router 1 holds Router 2's calls and the reverse, in the nodes and in the ADMITs."""

    first = {
        "candidates": ["model_1", "model_2"],
        "classifier": "selector_1",
        "default": None,
        "synthesizer": None,
    }
    second = {**first, "candidates": ["model_3", "model_4"], "classifier": "selector_2"}
    url4 = with_calls(url4, 1, lambda calls: calls.update(second))
    return with_calls(url4, 2, lambda calls: calls.update(first))


def _exchange_bodies(url4: str) -> str:
    def edit(slots: Sources) -> Sources:
        one, two = slots
        return [replace(one, value=two.value), replace(two, value=one.value)]

    return with_panel(url4, edit)


def _exchange_members(url4: str) -> str:
    return with_node(url4, lambda recipe: _swap(recipe["members"]))


def _without_read(sources: Sources) -> Sources:
    return [item for item in sources if item.name != "router_1_member"]


def _twice(name: str) -> Callable[[Sources], Sources]:
    def edit(sources: Sources) -> Sources:
        return [
            copy for item in sources for copy in ([item, item] if item.name == name else [item])
        ]

    return edit


def _without_block(sources: Sources) -> Sources:
    return [item for item in sources if item.name != "router_1_block"]


def _block_at_the_top(url4: str) -> str:
    slot = _named(_panel(url4), "member_1").value
    block = sources_of(slot)[0]
    return with_top(with_slot_sources(url4, 1, _without_block), lambda top: [block, *top])


def _panel(url4: str) -> Expression:
    value = _named(_top(url4), "panel_1").value
    assert isinstance(value, Expression)
    return value


def _marks(position: int, annotations: tuple[tuple[str, str | None], ...], **changes: Any):
    def edit(slots: Sources) -> Sources:
        changed = list(slots)
        item = changed[position - 1]
        changed[position - 1] = replace(item, annotations=annotations, **changes)
        return changed

    return lambda url4: with_panel(url4, edit)


def _panel_quorum(url4: str, params: tuple[tuple[str, str], ...]) -> str:
    def edit(top: Sources) -> Sources:
        changed = []
        for item in top:
            if item.name == "panel_1":
                assert isinstance(item.value, Expression)
                item = replace(item, value=replace(item.value, params=params))
            changed.append(item)
        return changed

    return with_top(url4, edit)


def _without_policy(url4: str) -> str:
    """F13b: every marker the ordinary recompile trigger reads is gone at once."""

    def plain(slots: Sources) -> Sources:
        return [replace(item, annotations=(), expand=False) for item in slots]

    return _panel_quorum(with_panel(url4, plain), ())


def _select_all(value: dict[str, Any]) -> None:
    value["definition"]["policy"]["select"] = "all"


def _by_reference(url4: str) -> str:
    from screamingface._evaluation.router_stored import with_reference_carriers

    return with_reference_carriers(url4)


def _member_param(params: tuple[tuple[str, str], ...]) -> Callable[[str], str]:
    return lambda url4: with_read(url4, 1, params=params)


type Case = tuple[Callable[[], sf.Recipe], Callable[[str], str], str, str]

NEGATIVES: dict[str, Case] = {
    "F1-node-calls": (
        router_first,
        lambda url4: with_node(url4, lambda r: _swap(r["members"][0]["calls"]["candidates"])),
        DEFINITION,
        ADMIT,
    ),
    "F1-admit-calls": (
        router_first,
        lambda url4: with_envelope(url4, 1, lambda v: _swap(v["calls"]["candidates"])),
        DEFINITION,
        ADMIT,
    ),
    "F2-two-routers-exchange-calls": (two_routers, _exchange_both_calls, BYTES, RECOMPILE),
    "F3-one-router-exchanges-candidates": (
        router_first,
        lambda url4: with_calls(url4, 1, lambda calls: _swap(calls["candidates"])),
        BYTES,
        RECOMPILE,
    ),
    "F4-metadata-order-model-router": (router_last, _exchange_members, DEFINITION, ADMIT),
    "F4-metadata-order-two-routers": (two_routers, _exchange_members, DEFINITION, ADMIT),
    "F5-slots-reordered": (
        router_first,
        lambda url4: with_panel(url4, lambda slots: slots[::-1]),
        CALLS,
        WALK,
    ),
    "F5-two-router-slots-reordered": (
        two_routers,
        lambda url4: with_panel(url4, lambda slots: slots[::-1]),
        CALLS,
        WALK,
    ),
    "F6-slot-bodies-exchanged": (two_routers, _exchange_bodies, DEFINITION, ADMIT),
    "F7-bodies-and-metadata-exchanged": (
        two_routers,
        lambda url4: _exchange_members(_exchange_bodies(url4)),
        BYTES,
        RECOMPILE,
    ),
    "F8-read-removed": (
        router_first,
        lambda url4: with_slot_sources(url4, 1, _without_read),
        CALLS,
        WALK,
    ),
    "F9-read-names-another-router": (
        two_routers,
        _member_param((("binding", "router_2"),)),
        CALLS,
        WALK,
    ),
    "F10-route": (
        router_first,
        lambda url4: with_read(url4, 1, path="/ensemble/router/v1/join"),
        CALLS,
        WALK,
    ),
    "F10-extra-param": (
        router_first,
        _member_param((("binding", "router_1"), ("extra", "1"))),
        CALLS,
        WALK,
    ),
    "F10-repeated-param": (
        router_first,
        _member_param((("binding", "router_1"), ("binding", "router_1"))),
        CALLS,
        WALK,
    ),
    "F10-no-param": (router_first, _member_param(()), CALLS, WALK),
    "F10-context": (
        two_routers,
        lambda url4: with_read(url4, 1, context="$router_2_block"),
        CALLS,
        WALK,
    ),
    "F10-intent": (router_first, lambda url4: with_read(url4, 1, intent=Text("x")), CALLS, WALK),
    "F10-read-twice": (
        router_first,
        lambda url4: with_slot_sources(url4, 1, _twice("router_1_member")),
        CALLS,
        WALK,
    ),
    "F11-slot-reads-the-block": (
        router_first,
        lambda url4: with_slot_intent(url4, 1, "$router_1_block"),
        CALLS,
        WALK,
    ),
    "F12-slot-reads-the-join": (
        router_first,
        lambda url4: with_slot_intent(url4, 1, "$router_1"),
        CALLS,
        WALK,
    ),
    "F13-no-at-most-one": (
        router_first,
        _marks(1, (("required", None),)),
        BYTES,
        RECOMPILE,
    ),
    "F13-not-expanded": (
        router_first,
        _marks(1, (("required", None),), expand=False),
        BYTES,
        RECOMPILE,
    ),
    "F13-optional": (
        router_first,
        _marks(1, (("optional", None), ("expand.at_most_one", "true"))),
        BYTES,
        RECOMPILE,
    ),
    "F13-weight": (
        router_first,
        _marks(1, (("required", None), ("expand.at_most_one", "true")), weight=0.5),
        BYTES,
        RECOMPILE,
    ),
    "F13-quorum": (
        router_first,
        lambda url4: _panel_quorum(url4, (("quorum", "1"),)),
        BYTES,
        RECOMPILE,
    ),
    "F13b-every-marker-removed": (router_first, _without_policy, BYTES, RECOMPILE),
    "F14-block-missing": (
        router_first,
        lambda url4: with_slot_sources(url4, 1, _without_block),
        DEFINITION,
        ADMIT,
    ),
    "F14-block-twice": (
        router_first,
        lambda url4: with_slot_sources(url4, 1, _twice("router_1_block")),
        DEFINITION,
        ADMIT,
    ),
    "F14-block-at-the-top": (router_first, _block_at_the_top, DEFINITION, ADMIT),
    "F14-slot-missing": (
        router_first,
        lambda url4: with_panel(url4, lambda slots: slots[:1]),
        DEFINITION,
        "_shape",
    ),
    "F14-slot-twice": (
        router_first,
        lambda url4: with_panel(url4, lambda slots: [*slots, slots[1]]),
        DEFINITION,
        "_shape",
    ),
    "F16-reference-with-no-row": (router_first, _by_reference, DEFINITION, ADMIT),
    "F18-select-all": (
        router_first,
        lambda url4: with_envelope(url4, 1, _select_all, recompute=True),
        DEFINITION,
        ADMIT,
    ),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(NEGATIVES))
def test_each_hand_edit_is_refused_by_its_own_rule(decoder: str, name: str) -> None:
    recipe, edit, message, site = NEGATIVES[name]
    url4 = compiled(recipe())
    DECODERS[decoder](url4)  # the positive
    edited = edit(url4)
    assert edited != url4

    assert refusal(DECODERS[decoder], edited) == (message, site)


def test_the_edits_change_a_rendered_call_and_nothing_else() -> None:
    url4 = compiled(router_first())

    def same(sources: Sources) -> Sources:
        return [item for item in sources if isinstance(item, Source)]

    assert with_panel(url4, same) == url4
    assert with_slot_sources(url4, 1, same) == url4
    assert with_read(url4, 1) == url4
    assert with_envelope(url4, 1, lambda value: None, recompute=True) == url4
    assert render(_top(url4)) == url4
    assert isinstance(_named(_top(url4), "synthesis_1").value, RelExpr)
