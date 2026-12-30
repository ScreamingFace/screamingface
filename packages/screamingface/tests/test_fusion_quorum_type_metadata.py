"""A Fusion node whose ``quorum`` is no integer is refused as invalid metadata (C15 rule 2c, C12).

INVARIANT: ``quorum`` is any JSON value of a stored Candidate. The authoring rule raises TypeError
for a wrong type, which is right for ``sf.Fanout(quorum=...)`` and wrong for stored text: no caller
of the readers expects it, so the refusal loses its type, and chat loses the place of the Router.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Iterator
from dataclasses import replace
from typing import Any, get_args

import pytest
from _router_capability_fixtures import ROUTER_ID, document
from _router_fixtures import DECODERS, protocol
from _router_member_fixtures import SIBLING, compiled, fusion, llm_router, router_first
from _router_mutations import RECIPE, _named, _top, _with, with_node
from test_router_capability_chat import CHAT
from test_router_capability_chat import _Engine as ChatEngine
from test_router_capability_chat import _outcomes as chat_outcomes
from url4 import Expression, Text, render

import screamingface as sf
from screamingface._evaluation.capability_requirements import _router_below_root, chat_capabilities
from screamingface._evaluation.topology import (
    _RouterBelowRootError,
    _topology_from_expression,
    _TopologyKind,
)
from screamingface._inference.request import model_source
from screamingface.errors import EngineCapabilityError, PlanningError

_TYPE = "sf.Fanout quorum must be an integer or 'all'"
_RANGE = "sf.Fanout quorum must be between zero and the member count"

# "out-of-range" is the control: 9 was always refused, so each other value must behave like it.
_QUORUMS: dict[str, tuple[object, str]] = {
    "out-of-range": (9, _RANGE),
    "text": ("bad", _TYPE),
    "null": (None, _TYPE),
    "boolean": (True, _TYPE),
    "fraction": (1.5, _TYPE),
    "array": ([], _TYPE),
    "object": ({}, _TYPE),
}
_WRONG_TYPES = sorted(set(_QUORUMS) - {"out-of-range"})


def _inner() -> sf.Recipe:
    return fusion(["inner/a", "inner/b"], "inner/writer")


# Where the Fusion with the edited quorum is: a Recipe with a Router member, and the node in it.
_PLACES: dict[str, tuple[Callable[[], sf.Recipe], Callable[[dict[str, Any]], dict[str, Any]]]] = {
    "root": (router_first, lambda recipe: recipe),
    "sibling": (lambda: fusion([llm_router(), _inner()]), lambda recipe: recipe["members"][1]),
    "writer": (
        lambda: fusion([llm_router(), SIBLING], _inner()),
        lambda recipe: recipe["synthesizer"],
    ),
}

_BOTH = pytest.mark.parametrize("decoder", sorted(DECODERS))
_QUORUM = pytest.mark.parametrize("quorum", sorted(_QUORUMS))
_PLACE = pytest.mark.parametrize("place", sorted(_PLACES))
_FORMS = pytest.mark.parametrize("form", [str, protocol], ids=["candidate-url4", "evaluation-url4"])
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_MODES = pytest.mark.parametrize("mode", ["create", "stream", "endpoint"])


def _beside_a_router(place: str, quorum: str) -> str:
    recipe, find = _PLACES[place]
    return with_node(compiled(recipe()), lambda node: find(node).update(quorum=_QUORUMS[quorum][0]))


def _ordinary(quorum: str) -> str:
    recipe = fusion(["acme/other", SIBLING])
    return with_node(compiled(recipe), lambda node: node.update(quorum=_QUORUMS[quorum][0]))


@_BOTH
@_QUORUM
@_PLACE
def test_after_a_router_member_the_refusal_says_where_the_router_is(
    decoder: str, quorum: str, place: str
) -> None:
    with pytest.raises(_RouterBelowRootError) as caught:
        DECODERS[decoder](_beside_a_router(place, quorum))

    assert str(caught.value) == _QUORUMS[quorum][1]


@_BOTH
@_QUORUM
def test_an_ordinary_fusion_gives_the_same_message_as_a_plain_value_error(
    decoder: str, quorum: str
) -> None:
    with pytest.raises(ValueError) as caught:
        DECODERS[decoder](_ordinary(quorum))

    assert (type(caught.value), str(caught.value)) == (ValueError, _QUORUMS[quorum][1])


@_QUORUM
@_PLACE
def test_the_metadata_rule_still_finds_the_router(quorum: str, place: str) -> None:
    assert _router_below_root(_beside_a_router(place, quorum)) == "metadata"


@_QUORUM
def test_an_ordinary_fusion_holds_no_router(quorum: str) -> None:
    assert _router_below_root(_ordinary(quorum)) is None


@_FORMS
@_QUORUM
@pytest.mark.parametrize("place", ["ordinary", *sorted(_PLACES)])
def test_text_with_unreadable_metadata_asks_for_no_capability(
    form: Callable[[str], str], quorum: str, place: str
) -> None:
    text = _ordinary(quorum) if place == "ordinary" else _beside_a_router(place, quorum)

    assert chat_capabilities(form(text)) == frozenset()


@_TWINS
@_MODES
@_FORMS
@_QUORUM
@_PLACE
def test_chat_refuses_the_router_member_before_any_request(
    asynchronous: bool, mode: str, form: Callable[[str], str], quorum: str, place: str
) -> None:
    engine = ChatEngine(document(ROUTER_ID, "router-placement-v1"))

    (outcome,) = chat_outcomes(
        engine, [form(_beside_a_router(place, quorum))], mode, asynchronous=asynchronous
    )

    assert isinstance(outcome, PlanningError), outcome
    assert not isinstance(outcome, EngineCapabilityError)
    assert (outcome.code, outcome.permanent) == ("recipe_not_supported", True)
    assert outcome.hint == "Use the sf.Router as the whole recipe."
    assert engine.log == []


@_TWINS
@_MODES
@_FORMS
@_QUORUM
def test_chat_leaves_an_ordinary_fusion_text_to_the_engine(
    asynchronous: bool, mode: str, form: Callable[[str], str], quorum: str
) -> None:
    # WHY no refusal: with no Router, the SDK does not judge the metadata of chat text (P14).
    engine = ChatEngine()

    (outcome,) = chat_outcomes(engine, [form(_ordinary(quorum))], mode, asynchronous=asynchronous)

    assert not isinstance(outcome, Exception), outcome
    assert engine.log == ([] if mode == "endpoint" else [CHAT])


@pytest.mark.parametrize("quorum", _WRONG_TYPES)
def test_an_authored_fanout_still_refuses_a_wrong_type_with_type_error(quorum: str) -> None:
    value: Any = _QUORUMS[quorum][0]

    with pytest.raises(TypeError) as caught:
        sf.Fanout(["acme/other", SIBLING], quorum=value)

    assert str(caught.value) == _TYPE


# --- the cross-field control ---------------------------------------------------------------------


def _model(binding: str, role: str = "model", **fields: object) -> dict[str, Any]:
    return {
        "binding": binding,
        "kind": "model",
        "name": binding,
        "named": False,
        "role": role,
        **fields,
    }


def _corrective(kind: str, **fields: object) -> dict[str, Any]:
    return {
        "binding": "model_30",
        "check_route": "/check",
        "kind": kind,
        "max_rounds": 2,
        "name": kind,
        "protocol": "protocol",
        **fields,
    }


def _every_field(recipe: dict[str, Any]) -> None:
    """Give a root Fusion with a Router member one node of each kind, with each optional field.

    WHY hand-written nodes: authoring keeps a loop, a source and a reducer away from a Router
    member, but stored text can hold them, and the readers take them before they compare the calls.
    """

    source = {
        "binding": "source_1",
        "kind": "source",
        "limit": 3,
        "name": "source",
        "named": False,
        "query": _model("model_20", "query"),
        "source": "syfthub/owner/slug",
    }
    panel = {
        "binding": "synthesis_7",
        "kind": "fusion",
        "members": [_model("model_21"), _model("model_22", optional=True)],
        "name": "panel",
        "quorum": 1,
        "synthesizer": _model("synthesis_7", "synthesis"),
    }
    selector = {"binding": "selector_9", "kind": "model", "name": "selector", "role": "selector"}
    gate = {
        "binding": "gate_1_block",
        "kind": "gate",
        "name": "gate",
        "otherwise": "step",
        "panel": panel,
        "selectors": [selector],
        "then": _model("model_23"),
    }
    pipeline = {
        "binding": "gate_1_block",
        "kind": "pipeline",
        "name": "pipeline",
        "named": False,
        "stages": [_model("model_25"), gate],
    }
    loop = _corrective(
        "corrective_loop",
        judge=_model("model_26"),
        members=[_model("model_27"), _model("model_28")],
    )
    recipe["members"] += [
        _model("model_24", context=[source]),
        pipeline,
        loop,
        _corrective("self_corrective", member=_model("model_29")),
    ]
    recipe["quorum"] = 2
    recipe["synthesizer"] = {
        "binding": recipe["binding"],
        "kind": "reducer",
        "name": "reducer",
        "samples": [{"member": "member_1", "sources": [_model("model_31", "sample")]}],
        "signals": [
            {"key": "judge", "source": _model("judge_1", "judge")},
            {
                "key": "writer_answer",
                "projection": {"binding": "synthesis_8", "kind": "reducer", "name": "project"},
                "source": _model("writer_1", "writer"),
            },
        ],
    }


def _payload(top: Expression) -> dict[str, Any]:
    value = _named(top, RECIPE).value
    assert isinstance(value, Text)
    return json.loads(value.value)


def _with_payload(top: Expression, payload: object) -> str:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return render(_with(top, RECIPE, replace(_named(top, RECIPE), value=Text(text))))


def _fields(value: object, path: tuple[Any, ...] = ()) -> Iterator[tuple[tuple[Any, ...], Any]]:
    """Each field and each list item of a JSON value, at every depth, with its path."""

    items: Any = ()
    if isinstance(value, dict):
        items = value.items()
    elif isinstance(value, list):
        items = enumerate(value)
    for key, item in items:
        yield (*path, key), item
        yield from _fields(item, (*path, key))


def _put(payload: dict[str, Any], path: tuple[Any, ...], value: object) -> dict[str, Any]:
    changed = copy.deepcopy(payload)
    parent: Any = changed
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    return changed


def _raised(call: Callable[[str], object], text: str) -> Exception | None:
    # WHY the broad catch: the test is about the type of whatever escapes a reader.
    try:
        call(text)
    except Exception as exc:
        return exc
    return None


def _escapes(text: str) -> Iterator[str]:
    """Each reader of ``text`` that ends in another way than its callers expect."""

    for name, decoder in DECODERS.items():
        error = _raised(decoder, text)
        if error is not None and not isinstance(error, ValueError):
            yield f"{name}: {error!r}"
    error = _raised(chat_capabilities, text)
    if error is not None:
        yield f"capabilities: {error!r}"
    for name, linked in {"candidate": text, "evaluation": protocol(text)}.items():
        # INVARIANT (C12): the calls still run the Router, whatever the metadata became.
        error = _raised(model_source, linked)
        if not isinstance(error, PlanningError) or error.code != "recipe_not_supported":
            yield f"chat {name}: {error!r}"


@pytest.mark.parametrize("value", [None, True, 7, 1.5, "bad", [], {}], ids=json.dumps)
def test_no_json_value_in_any_metadata_field_escapes_as_another_error(value: object) -> None:
    top = _top(with_node(compiled(router_first()), _every_field))
    payload = _payload(top)
    fields = dict(_fields(payload))
    # The control: the reader takes the whole base, so no early refusal hides a deep field.
    _topology_from_expression(top)
    kinds = {item for path, item in fields.items() if path[-1] == "kind" and "calls" not in path}
    assert kinds == set(get_args(_TopologyKind.__value__))

    escaped = {}
    for path in fields:
        found = list(_escapes(_with_payload(top, _put(payload, path, value))))
        if found:
            escaped[".".join(map(str, path))] = found

    assert not escaped, json.dumps(escaped, indent=1)
