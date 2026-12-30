"""Edited Candidates with a sf.Router as a Cascade tier: which rule refuses each edit (C15 2e to 6).

FEATURE: Router placement, the Cascade tier.
INVARIANT: each edit changes one part of a Candidate that both decoders accept, so the message says
which rule read that part. The optional mark of the node and the one of its slot agree, or the
Candidate is refused (rule 6).
"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable
from copy import deepcopy
from typing import Any

import pytest
from _router_fixtures import DECODERS
from _router_member_fixtures import (
    BYTES,
    CALLS,
    DEFINITION,
    METADATA,
    compiled,
    llm_router,
    router_first,
    subset_router,
    with_slot_intent,
    with_slot_sources,
)
from _router_mutations import node, with_node
from _router_stage_fixtures import GATE, compile_stage, swapped, vote_router, with_spec
from _router_tier_fixtures import LINE, OTHER, SECOND, VALID, tier_url4
from _stored_member_fixtures import admit_text, with_admit
from test_router_branch_refusals import _as_root, _gate
from test_router_stage_refusals import _below_root, _chain, _fusion_node, _model, _refused

import screamingface as sf
from screamingface._evaluation.capability_requirements import _router_below_root
from screamingface._evaluation.combine_spec import canonical_json
from screamingface._evaluation.router_definitions import definition_revision
from screamingface._surface import router_positions
from screamingface.branch import BranchCondition, BranchNode
from screamingface.fusion import FusionNode
from screamingface.reducer import VoteNode

type Node = dict[str, Any]
type Edit = Callable[[Node], None]

FUSION = "URL4 Candidate has invalid fusion topology metadata"
_BOTH = pytest.mark.parametrize("decoder", sorted(DECODERS))
_url4 = functools.cache(tier_url4)

_OPTIONAL = ";optional;expand.at_most_one=true"


def _panel() -> Node:
    """The complete tier node of a Candidate: the Fusion under ``panel``."""

    return deepcopy(node(_url4("first"))["panel"])


def _member(edit: Edit) -> Edit:
    return lambda recipe: edit(recipe["panel"]["members"][0])


# --- rule 6: the node and the slot agree ---------------------------------------------------------


def _slot(url4: str, mark: str) -> str:
    return swapped(url4, _OPTIONAL, f"{mark};expand.at_most_one=true")


@_BOTH
@pytest.mark.parametrize("name", ["first", "middle", "after-a-panel"])
def test_an_optional_node_with_a_required_slot_is_refused(name: str, decoder: str) -> None:
    assert _refused(decoder, _slot(_url4(name), ";required")) == BYTES


@_BOTH
@pytest.mark.parametrize("mark", [";optional", ";required"])
def test_a_node_with_no_mark_is_no_tier_whatever_its_slot_says(mark: str, decoder: str) -> None:
    url4 = with_node(
        _slot(_url4("first"), mark) if mark != ";optional" else _url4("first"),
        _member(lambda router: router.pop("optional")),
    )

    assert _refused(decoder, url4) == METADATA
    assert _below_root(url4)


@_BOTH
@pytest.mark.parametrize("value", [False, 1, "true", None])
def test_the_mark_of_the_node_is_true_and_nothing_else(value: object, decoder: str) -> None:
    url4 = with_node(_url4("first"), _member(lambda router: router.update(optional=value)))

    assert _refused(decoder, url4) in (METADATA, _POLICY)


_POLICY = "URL4 Candidate has invalid optional policy metadata"


@_BOTH
def test_a_member_of_the_root_fusion_takes_no_mark(decoder: str) -> None:
    plain = compiled(router_first(1))
    marked = with_node(plain, lambda recipe: recipe["members"][0].update(optional=True))
    slot = swapped(plain, ";required;expand.at_most_one=true", _OPTIONAL)

    assert DECODERS[decoder](plain)
    assert _refused(decoder, marked) == METADATA
    assert _refused(decoder, slot) == BYTES


# --- the places of a tier node -------------------------------------------------------------------

# Each holds a complete tier node in a place that is not the panel of a chained Gate.
PLACES: dict[str, Callable[[Node], Node]] = {
    "root": lambda panel: panel,
    "stage": lambda panel: _chain(_gate(panel=panel, then="step")),
    "gate-under-then": lambda panel: _gate(
        binding="gate_1_block", then=_gate(panel=panel, then="step")
    ),
    "gate-in-the-then-of-an-inner-gate": lambda panel: _gate(
        binding="gate_1_block",
        otherwise=_gate(then=_gate(binding="gate_3_block", panel=panel, then="step")),
    ),
    "member": lambda panel: _fusion_node(_gate(panel=panel, then="step")),
    "a-panel-in-the-panel": lambda panel: _gate(
        binding="gate_1_block", panel=_fusion_node(panel), then="step"
    ),
    "then": lambda panel: _gate(binding="gate_1_block", then=panel),
    "otherwise": lambda panel: _gate(binding="gate_1_block", otherwise=panel),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(PLACES))
def test_only_the_panel_of_a_chained_gate_holds_a_tier(name: str, decoder: str) -> None:
    url4 = with_node(_url4("first"), _as_root(PLACES[name](_panel())))

    assert _refused(decoder, url4) == METADATA
    assert _router_below_root(url4) is not None


# --- rule 2e: any other refusal around a complete tier node --------------------------------------

_MODEL = "URL4 Candidate has invalid Model topology metadata"


def _two_members(recipe: Node) -> None:
    recipe["panel"]["members"].append(_model("model_9"))


# The Candidate, the edit of its metadata, and the refusal that stays.
AROUND: dict[str, tuple[str, Edit, str]] = {
    "otherwise-keys": ("first", lambda gate: gate["otherwise"].pop("role"), _MODEL),
    "no-otherwise": ("first", lambda gate: gate.pop("otherwise"), GATE),
    "one-more-key": ("first", lambda gate: gate.update(more=1), GATE),
    "a-word": ("first", lambda gate: gate.update(otherwise="maybe"), GATE),
    "selectors": ("first", lambda gate: gate.update(selectors=[1]), GATE),
    "name": ("first", lambda gate: gate.update(name=" "), METADATA),
    "binding": ("first", lambda gate: gate.update(binding="gate_1"), GATE),
    "panel-kind": ("first", lambda gate: gate["panel"].update(kind="gate"), GATE),
    "panel-more": ("first", lambda gate: gate["panel"].update(more=1), FUSION),
    "panel-optional": ("first", lambda gate: gate["panel"].update(optional=True), FUSION),
    "panel-binding": ("first", lambda gate: gate["panel"].update(binding="bad"), METADATA),
    "panel-another-binding": (
        "first",
        lambda gate: gate["panel"].update(binding="synthesis_9"),
        FUSION,
    ),
    "panel-name": ("first", lambda gate: gate["panel"].update(name=" "), METADATA),
    "quorum-all": ("first", lambda gate: gate["panel"].pop("quorum"), GATE),
    "quorum-1": ("first", lambda gate: gate["panel"].update(quorum=1), GATE),
    "writer": (
        "first",
        lambda gate: gate["panel"].update(synthesizer=_model("synthesis_1", "synthesis")),
        GATE,
    ),
    "outer-then": ("middle", lambda gate: gate.update(then="maybe"), GATE),
    "outer-panel": (
        "middle",
        lambda gate: gate["panel"]["members"][0].pop("role"),
        _MODEL,
    ),
    "inner-otherwise-keys": (
        "middle",
        lambda gate: gate["otherwise"]["otherwise"].pop("role"),
        _MODEL,
    ),
    "after-a-panel-outer-selectors": (
        "after-a-panel",
        lambda gate: gate.update(selectors=[1]),
        GATE,
    ),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(AROUND))
def test_a_refusal_around_the_tier_still_says_where_the_router_is(name: str, decoder: str) -> None:
    candidate, edit, message = AROUND[name]
    url4 = with_node(_url4(candidate), edit)

    assert _refused(decoder, url4) == message
    assert _router_below_root(url4) == "metadata"
    assert _below_root(url4)


@_BOTH
def test_a_tier_has_one_member(decoder: str) -> None:
    url4 = with_node(_url4("first"), _two_members)

    assert _refused(decoder, url4) == METADATA


@_BOTH
@pytest.mark.parametrize(
    "edit",
    [
        lambda router: router.pop("calls"),
        lambda router: router.update(more=1),
        lambda router: router.update(name=" "),
        lambda router: router["calls"].update(classifier="model_1"),
    ],
    ids=["no-calls", "one-more-key", "name", "classifier"],
)
def test_the_router_node_of_a_tier_is_closed(edit: Edit, decoder: str) -> None:
    url4 = with_node(_url4("first"), _member(edit))

    assert _refused(decoder, url4) == METADATA


@_BOTH
def test_a_model_tier_keeps_its_refusals(decoder: str) -> None:
    plain = compile_stage(sf.Cascade(OTHER, LINE, SECOND)).url4
    url4 = with_node(plain, lambda gate: gate.update(more=1))

    assert DECODERS[decoder](plain)
    assert _refused(decoder, url4) == GATE
    assert not _below_root(url4)


# --- the slot, the vote and the Gate over it -----------------------------------------------------


def _no_block(sources: Any) -> Any:
    return [item for item in sources if item.name != "router_1_block"]


SLOTS: dict[str, tuple[Callable[[], str], str]] = {
    "no-block": (lambda: with_slot_sources(_url4("first"), 1, _no_block), DEFINITION),
    "block-twice": (
        lambda: with_slot_sources(_url4("first"), 1, lambda items: [items[0], *items]),
        DEFINITION,
    ),
    "slot-reads-the-join": (lambda: with_slot_intent(_url4("first"), 1, "$router_1"), CALLS),
    "slot-reads-the-block": (lambda: with_slot_intent(_url4("first"), 1, "$router_1_block"), CALLS),
    "slot-name": (
        lambda: swapped(_url4("first"), "*member_1:1.0:", "*member_2:1.0:"),
        DEFINITION,
    ),
    "expand-gone": (
        lambda: swapped(_url4("first"), ";optional;expand.at_most_one=true", ";optional;expand"),
        BYTES,
    ),
    "quorum": (lambda: swapped(_url4("first"), ")!*'';quorum=0", ")!*'';quorum=1"), BYTES),
    "extract": (
        lambda: swapped(_url4("first"), '"op":"last_line@1"', '"op":"last_number@1"'),
        BYTES,
    ),
    "median": (lambda: swapped(_url4("first"), '"op":"mode@1"', '"op":"median@1"'), BYTES),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(SLOTS))
def test_the_slot_and_the_vote_of_a_tier_have_one_form(name: str, decoder: str) -> None:
    build_url4, message = SLOTS[name]

    assert _refused(decoder, build_url4()) == message


SPECS: dict[str, Edit] = {
    "agreement": lambda spec: spec.update(when={"cmp": ">=", "observe": "agreement", "value": 0.5}),
    "unanswered": lambda spec: spec["when"].update(value=False),
    "one-for-true": lambda spec: spec["when"].update(value=1),
    "another-vote": lambda spec: spec.update(panel={"binding": "synthesis_2"}),
    "calls": lambda spec: spec["calls"].update(then={"max": 1, "min": 0}),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(SPECS))
def test_the_gate_over_a_tier_reads_whether_it_answered(name: str, decoder: str) -> None:
    assert _refused(decoder, with_spec(_url4("first"), SPECS[name]))


# --- rules 4 and 4b: the definition --------------------------------------------------------------


def _other_model(url4: str, join: str, name: str, *, recompute: bool) -> str:
    text = admit_text(url4, join)
    assert text.count(f"{name}/code") == 1
    envelope = json.loads(text.replace(f"{name}/code", f"{name}/other"))
    if recompute:
        envelope["revision"] = definition_revision(envelope["definition"])
    return with_admit(url4, join, canonical_json(envelope))


@_BOTH
@pytest.mark.parametrize(
    ("candidate", "join", "name"),
    [
        ("first", "router_1", "first"),
        ("middle", "router_1", "first"),
        ("two-tiers", "router_1", "first"),
        ("two-tiers", "router_2", "second"),
        ("tier-then-last", "router_2", "second"),
        ("last", "router_1", "first"),
        ("third", "router_1", "first"),
    ],
)
def test_the_definition_of_each_tier_is_checked(
    candidate: str, join: str, name: str, decoder: str
) -> None:
    url4 = _url4(candidate)

    changed = _other_model(url4, join, name, recompute=False)
    recomputed = _other_model(url4, join, name, recompute=True)

    assert _refused(decoder, changed) == DEFINITION
    assert _refused(decoder, recomputed) == BYTES


@_BOTH
def test_two_tiers_do_not_exchange_their_definitions(decoder: str) -> None:
    url4 = _url4("two-tiers")
    first, second = admit_text(url4, "router_1"), admit_text(url4, "router_2")

    # A text of its own in between: ``with_admit`` replaces a literal that is there once.
    moved = with_admit(with_admit(url4, "router_1", "between"), "router_2", first)
    moved = with_admit(moved, "router_1", second)

    assert _refused(decoder, moved) == DEFINITION


@_BOTH
@pytest.mark.parametrize("build", [subset_router, vote_router], ids=["writer", "vote"])
def test_a_tier_that_selects_all_candidates_is_refused(
    build: Callable[[], sf.Router], decoder: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def url4(router: sf.Router) -> str:
        panel = FusionNode([router], synthesizer=VoteNode(), quorum=0)
        gate = BranchNode(
            condition=BranchCondition("answered", "eq", True),
            then=panel.synthesizer,
            otherwise=sf.Model(OTHER),
            panel=panel,
        )
        return compile_stage(gate).url4

    # WHY the patch: the surface refuses this member, so only a url4 from elsewhere can have it.
    with monkeypatch.context() as patch:
        patch.setattr(router_positions, "check_router_members", lambda _members: None)
        control, changed = url4(llm_router()), url4(build())

    assert control == _url4("first")
    assert _refused(decoder, changed) == DEFINITION


@_BOTH
@pytest.mark.parametrize("name", sorted(VALID))
def test_the_edits_start_from_accepted_candidates(name: str, decoder: str) -> None:
    assert DECODERS[decoder](_url4(name))
