"""What the metadata reader and the later rules do with a sf.Router member's node (C12, C15).

FEATURE: Router placement, the direct root Fusion member. A complete Router node is accepted only
as a direct required member of the root Fusion; every other place keeps the older refusal, and so
do the definition rows, the budget marker and the two older result pins.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from _router_fixtures import DATA, DECODERS, protocol, refusal
from _router_member_fixtures import (
    BYTES,
    CALLS,
    DEFINITION,
    METADATA,
    SIBLING,
    compiled,
    fusion,
    recipe_node,
    router_first,
    subset_router,
    with_calls,
    with_envelope,
    with_panel,
    with_top,
)
from _router_mutations import _named, _top, with_node
from test_router_chat_placement import METADATA as BELOW_ROOT
from url4 import Expression, RelExpr, Text

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.topology import (
    _decode_root_fusion,
    _RouterBelowRootError,
    _topology_from_expression,
)
from screamingface._evaluation.url4 import _replayed_url4
from screamingface.url4 import _decode_candidate

_BOTH = pytest.mark.parametrize("decoder", sorted(DECODERS))

ADMIT = "check_router_admit"
WALK = "_validate_topology"

# --- the position of the node (F15) --------------------------------------------------------------


def _node() -> dict[str, Any]:
    return recipe_node(compiled(router_first()))["members"][0]


def _in(place: Callable[[dict[str, Any], dict[str, Any]], None]) -> str:
    """The sibling of an accepted Candidate replaced by a node that holds a complete Router."""

    router = {**_node(), "binding": "router_2_block"}

    def edit(recipe: dict[str, Any]) -> None:
        place(recipe, router)

    return with_node(compiled(router_first()), edit)


def _model_node(binding: str, role: str = "model") -> dict[str, Any]:
    return {"binding": binding, "kind": "model", "name": "a", "named": False, "role": role}


def _put(value: Callable[[dict[str, Any]], dict[str, Any]]):
    return lambda recipe, router: recipe["members"].__setitem__(1, value(router))


def _gate_node(**branches: Any) -> dict[str, Any]:
    node = {"binding": "gate_1_block", "kind": "gate", "name": "g"}
    return {**node, "then": _model_node("model_3"), "otherwise": "abstain", **branches}


_PLACES: dict[str, Callable[[dict[str, Any], dict[str, Any]], None]] = {
    "optional": lambda recipe, router: recipe["members"][0].update(optional=True),
    "optional-false": lambda recipe, router: recipe["members"][0].update(optional=False),
    "stage": _put(
        lambda router: {
            "binding": "router_2_block",
            "kind": "pipeline",
            "name": "p",
            "named": False,
            "stages": [_model_node("model_3"), router],
        }
    ),
    "gate-branch": _put(lambda router: _gate_node(then=router)),
    "gate-panel": _put(
        lambda router: _gate_node(
            panel={
                "binding": "synthesis_2",
                "kind": "fusion",
                "members": [router],
                "name": "f",
                "synthesizer": _model_node("synthesis_2", "synthesis"),
            }
        )
    ),
    "nested-fusion": _put(
        lambda router: {
            "binding": "synthesis_2",
            "kind": "fusion",
            "members": [router],
            "name": "f",
            "synthesizer": _model_node("synthesis_2", "synthesis"),
        }
    ),
    "synthesizer": lambda recipe, router: recipe.update(synthesizer=router),
}


@_BOTH
@pytest.mark.parametrize("place", sorted(_PLACES))
def test_a_router_node_anywhere_else_is_still_refused_by_the_binding_check(
    decoder: str, place: str
) -> None:
    url4 = _in(_PLACES[place])

    assert refusal(DECODERS[decoder], url4) == (METADATA, "_binding")
    with pytest.raises(_RouterBelowRootError):
        DECODERS[decoder](url4)


@pytest.mark.parametrize(
    "edit",
    [
        lambda recipe: recipe["members"][1].pop("role"),
        lambda recipe: recipe["members"][1].update(binding="bad"),
        lambda recipe: recipe["members"][1].update(optional="yes"),
        lambda recipe: recipe["synthesizer"].pop("role"),
        lambda recipe: recipe.update(quorum=9),
    ],
    ids=["member-keys", "member-binding", "member-optional", "synthesizer", "quorum"],
)
def test_metadata_malformed_after_a_router_member_still_says_where_the_router_is(
    edit: Callable[[dict[str, Any]], None],
) -> None:
    """C12: the chat check reads the type, so an accepted Router is not lost to a later error."""

    def message(url4: str) -> tuple[type[ValueError], str]:
        with pytest.raises(ValueError) as caught:
            _topology_from_expression(_top(url4))
        return type(caught.value), str(caught.value)

    # The same edit of an ordinary Fusion gives the message; only the type differs.
    kind, text = message(with_node(compiled(fusion(["acme/x", SIBLING])), edit))

    assert kind is ValueError
    assert message(with_node(compiled(router_first()), edit)) == (_RouterBelowRootError, text)


def test_the_metadata_reader_accepts_an_overlap_and_the_walk_refuses_it() -> None:
    # F20: the Router claims its sibling's call in its node and in its ADMIT.
    def claim(calls: dict[str, Any]) -> None:
        calls["candidates"] = ["model_1", "model_3"]

    url4 = with_calls(compiled(router_first()), 1, claim)

    assert _topology_from_expression(_top(url4)).kind == "fusion"
    for decoder in DECODERS.values():
        assert refusal(decoder, url4) in {
            ("Evaluation URL4 has conflicting Recipe topology metadata", "_model"),
            (CALLS, WALK),
        }


# --- the rows, the budget and the two older pins -------------------------------------------------

_ROWS = ({"binding": "router_1", "definition": {}},)


@pytest.mark.parametrize("recipe", [router_first, lambda: fusion([SIBLING, "acme/x"])])
def test_a_definition_row_with_a_fusion_root_is_refused(recipe: Callable[[], sf.Recipe]) -> None:
    # F17
    url4 = compiled(recipe())

    assert refusal(lambda value: _decode_candidate(value, router_definitions=_ROWS), url4) == (
        DEFINITION,
        "_router_rules",
    )
    assert refusal(
        lambda value: _replayed_url4(protocol(value), router_definitions=_ROWS), url4
    ) == (DEFINITION, "_router_rules")


@_BOTH
def test_a_budgeted_member_candidate_is_refused_as_a_value_error(decoder: str) -> None:
    # F19: no WithBudget takes a Router, so the marker source can only be a hand edit.
    budgeted = sf.WithBudget(sf.Model(SIBLING), max_tokens=10)
    marker = _named(_top(compile_candidate(budgeted).url4), "_sf_budget")
    url4 = with_top(compiled(router_first()), lambda top: [*top[:-1], marker, top[-1]])

    message, _ = refusal(DECODERS[decoder], url4)

    assert message in {CALLS, BYTES}


@_BOTH
def test_an_optional_root_fusion_with_a_router_member_is_refused(decoder: str) -> None:
    url4 = with_node(compiled(router_first()), lambda recipe: recipe.update(optional=True))

    assert refusal(DECODERS[decoder], url4) == (DEFINITION, "_shape")


@_BOTH
@pytest.mark.parametrize("kind", ["corrective_loop", "self_corrective"])
def test_a_loop_beside_a_router_member_is_never_a_type_error(decoder: str, kind: str) -> None:
    member = {
        "binding": "model_3",
        "check_route": "/check",
        "kind": "self_corrective",
        "max_rounds": 1,
        "member": _model_node("model_3"),
        "name": "a",
        "protocol": "corrective-v1",
    }
    loop = {key: field for key, field in member.items() if key != "member"}
    if kind == "corrective_loop":
        member = {
            **loop,
            "kind": kind,
            "members": [_model_node("model_3")],
            "judge": _model_node("model_3"),
        }
    url4 = with_node(
        compiled(router_first()), lambda recipe: recipe["members"].__setitem__(1, member)
    )

    refusal(DECODERS[decoder], url4)  # refusal() itself requires a ValueError


_OLDER = {
    "public": "URL4 Candidate has an unsupported result binding",
    "replay": "Evaluation URL4 Candidate has an unsupported result binding",
}


@_BOTH
def test_the_block_result_of_a_fusion_is_refused_at_the_result_binding(decoder: str) -> None:
    (name,) = [name for name in DATA["nonroot"] if name.startswith("N22")]

    observed = refusal(DECODERS[decoder], DATA["nonroot"][name]["candidate"])

    assert observed == (_OLDER[decoder], "_final_binding")


@_BOTH
def test_a_fusion_member_node_with_no_block_of_its_own_is_refused_at_its_admit(
    decoder: str,
) -> None:
    message, site = refusal(DECODERS[decoder], BELOW_ROOT["fusion-member"]())

    assert (message, site) == (DEFINITION, ADMIT)


@_BOTH
def test_a_member_with_a_checked_select_all_definition_is_refused(decoder: str) -> None:
    # F18 with nothing else wrong: the node, the calls and the subset's own D all agree.
    block = _named(_top(compiled(subset_router())), "router_1_block").value
    assert isinstance(block, Expression)
    admit = _named(block, "router_1_admit").value
    assert isinstance(admit, RelExpr) and isinstance(admit.intent, Text)
    definition = json.loads(admit.intent.value)["definition"]
    url4 = with_calls(
        compiled(router_first()), 1, lambda calls: calls.update(synthesizer="synthesis_2")
    )

    edited = with_envelope(
        url4, 1, lambda value: value.update(definition=definition), recompute=True
    )

    assert refusal(DECODERS[decoder], edited) == (DEFINITION, "_member_router")


def test_metadata_too_deep_after_a_router_member_still_says_where_the_router_is() -> None:
    nested = _model_node("model_3")
    for _ in range(sys.getrecursionlimit()):
        nested = {
            "binding": "model_3",
            "kind": "pipeline",
            "name": "p",
            "named": False,
            "stages": [_model_node("model_4"), nested],
        }
    recipe: dict[Any, Any] = recipe_node(compiled(router_first()))
    recipe["members"] = [recipe["members"][0], nested]

    with pytest.raises(_RouterBelowRootError, match=METADATA):
        _decode_root_fusion(recipe, recipe["name"], recipe["binding"])


@_BOTH
def test_a_reducer_node_as_the_writer_is_refused_by_the_shape_rule(decoder: str) -> None:
    # C15 rule 4a: only sf.Synthesize closes a block with a Router member.
    reducer = {"binding": "synthesis_1", "kind": "reducer", "name": "vote"}
    url4 = with_node(compiled(router_first()), lambda recipe: recipe.update(synthesizer=reducer))

    assert refusal(DECODERS[decoder], url4) == (DEFINITION, "_shape")


@_BOTH
def test_a_skip_gate_node_beside_a_router_member_is_refused_by_the_shape_rule(
    decoder: str,
) -> None:
    skip = _gate_node(otherwise="skip")
    url4 = with_node(
        compiled(router_first()), lambda recipe: recipe["members"].__setitem__(1, skip)
    )

    assert refusal(DECODERS[decoder], url4) == (DEFINITION, "_shape")


@_BOTH
def test_a_sibling_slot_with_another_name_is_refused_by_the_shape_rule(decoder: str) -> None:
    # The count is right and the Router's own slot is unchanged: only the sibling's name is wrong.
    url4 = with_panel(
        compiled(router_first()), lambda slots: [slots[0], replace(slots[1], name="member_9")]
    )

    assert refusal(DECODERS[decoder], url4) == (DEFINITION, "_shape")
