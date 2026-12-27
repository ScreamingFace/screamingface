"""A sf.Fusion that a sf.Router writes is accepted at the root alone (C12, C15 rule 2f).

FEATURE: Router placement, the Fusion synthesizer. The metadata reader lets only the root Fusion
take the binding of its writer's block. The same Fusion inside another Recipe keeps the refusal
that says where its Router is, also when another part of that Fusion is malformed. A reader that
gave a nested Fusion the root's exemption would report the malformed part first, and chat would
send the text.
STORY: as a developer, chat text that puts a Router-written Fusion inside another recipe is refused
on my machine, whatever else is wrong in it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from _router_capability_fixtures import document, gate, model
from _router_mutations import _top
from _router_writer_fixtures import writer_url4
from test_router_capability_chat import CHAT, _Engine, _outcomes
from test_router_chat_placement import (
    _json,
    _metadata,
    _refused_before_any_request,
    _with_metadata,
)

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.topology import _RouterBelowRootError, _topology_from_expression

_SCHEMA = "screamingface.recipe.v1"
_WRITER = {
    "binding": "synthesis_1",
    "kind": "model",
    "name": "s",
    "named": False,
    "role": "synthesis",
}


def _pair() -> list[str | sf.Recipe]:
    return [model(), "provider/b"]


# place -> the Recipe that holds the Fusion, and the path of its node there.
PLACES: dict[str, tuple[Callable[[], sf.Recipe], tuple[str | int, ...]]] = {
    "first-stage": (lambda: sf.Pipeline(_pair()), ("stages", 0)),
    "member": (lambda: sf.Fusion(_pair(), synthesizer="provider/s"), ("members", 0)),
    "gate-then": (gate, ("then",)),
    "gate-otherwise": (gate, ("otherwise",)),
}


def _written(*, malformed: bool, by_a_model: bool = False) -> dict[str, Any]:
    """The compiled node of a Fusion that a Router writes; ``malformed`` empties one member."""

    node = _metadata(writer_url4("llm"))["recipe"]
    assert (node["kind"], node["synthesizer"]["kind"]) == ("fusion", "router")
    if by_a_model:
        node.update(binding=_WRITER["binding"], synthesizer=_WRITER)
    if malformed:
        node["members"][0] = {"kind": "model"}
    return node


def _nested(place: str, node: dict[str, Any]) -> str:
    """The Candidate of ``place`` with its own calls, and ``node`` written into its metadata."""

    # WHY no Router call in the text: only the metadata can then say that a Router is below the
    # root, so the chat refusal shows what the metadata reader reported.
    build, path = PLACES[place]
    url4 = compile_candidate(build()).url4
    recipe = _metadata(url4)["recipe"]
    parent: Any = recipe
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = node
    assert "/ensemble/router/" not in url4
    return _with_metadata(url4, _json(recipe, _SCHEMA))


_PLACES = pytest.mark.parametrize("place", sorted(PLACES))
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_MODES = pytest.mark.parametrize("mode", ["create", "stream", "endpoint"])
_MALFORMED = pytest.mark.parametrize("malformed", [False, True], ids=["valid", "malformed-member"])


@_TWINS
@_MODES
@_PLACES
@_MALFORMED
def test_chat_refuses_a_nested_router_written_fusion_before_any_request(
    malformed: bool, place: str, mode: str, asynchronous: bool
) -> None:
    engine = _Engine(document())
    text = _nested(place, _written(malformed=malformed))

    (refused,) = _outcomes(engine, [text], mode, asynchronous=asynchronous)

    _refused_before_any_request(refused, engine)


@_PLACES
@_MALFORMED
def test_the_reader_says_that_the_nested_fusion_holds_a_router(malformed: bool, place: str) -> None:
    text = _nested(place, _written(malformed=malformed))

    with pytest.raises(_RouterBelowRootError):
        _topology_from_expression(_top(text))


@_PLACES
def test_the_control_written_by_a_model_is_an_ordinary_metadata_refusal(place: str) -> None:
    # The same malformed member with no Router: nothing is below the root, so chat sends the text.
    engine = _Engine(document())
    text = _nested(place, _written(malformed=True, by_a_model=True))

    with pytest.raises(ValueError, match="URL4 Candidate has invalid") as caught:
        _topology_from_expression(_top(text))
    (sent,) = _outcomes(engine, [text], "create", asynchronous=False)

    assert not isinstance(caught.value, _RouterBelowRootError)
    assert not isinstance(sent, Exception), sent
    assert engine.log == [CHAT]


def test_the_control_at_the_root_is_accepted() -> None:
    topology = _topology_from_expression(_top(writer_url4("llm")))

    assert topology is not None
    assert (topology.kind, topology.binding) == ("fusion", "router_1_block")
