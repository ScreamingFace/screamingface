"""The result of a Fusion with a Router member is the result of its writer (C15 rule 3).

FEATURE: Router placement, the direct root Fusion member. The writer may be a Model or any other
allowed Recipe, and the Candidate then ends in the binding that Recipe itself ends in. A result
that comes from a panel member instead would skip the writer, so both URL4 readers refuse it.
STORY: as a researcher, I pick the writer of my Fusion freely and still get the writer's answer.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import pytest
from _router_fixtures import DECODERS, refusal
from _router_member_fixtures import (
    SIBLING,
    WRITER,
    compiled,
    fusion,
    gate_pipeline,
    llm_router,
    slot,
    sources_of,
)
from _router_mutations import _top
from url4 import Text, render

import screamingface as sf

_UNSUPPORTED = {
    "public": ("URL4 Candidate has an unsupported result binding", "_final_binding"),
    "replay": ("Evaluation URL4 Candidate has an unsupported result binding", "_final_binding"),
}
_MISMATCH = (
    "URL4 Candidate Recipe topology does not match its result binding",
    "_validate_topology",
)

# Each writer form, with its result beside a Model sibling and beside a sibling that ends in a Gate.
_WRITERS: dict[str, tuple[Callable[[], str | sf.Recipe], str, str]] = {
    "model": (lambda: WRITER, "synthesis_1", "synthesis_1"),
    "pipeline": (
        lambda: sf.Pipeline([sf.Model("writer/draft"), sf.Model("writer/final")]),
        "model_5",
        "model_7",
    ),
    "gate": (gate_pipeline, "gate_1_block", "gate_2_block"),
    "fusion": (
        lambda: fusion(["writer/one", "writer/two"], "writer/last"),
        "synthesis_2",
        "synthesis_2",
    ),
}
_EACH_WRITER = pytest.mark.parametrize("writer", list(_WRITERS))
_EACH_READER = pytest.mark.parametrize("reader", list(DECODERS))


def _url4(writer: str, sibling: str | sf.Recipe = SIBLING) -> str:
    return compiled(fusion([llm_router(), sibling], _WRITERS[writer][0]()))


def _ending_in(url4: str, binding: str) -> str:
    """``url4`` with only its result replaced."""

    changed = render(replace(_top(url4), intent=Text(f"${binding}")))
    assert changed != url4
    return changed


@_EACH_WRITER
def test_the_result_is_the_binding_the_writer_ends_in(writer: str) -> None:
    _, beside_model, beside_gate = _WRITERS[writer]

    for url4, expected in (
        (_url4(writer), beside_model),
        (_url4(writer, gate_pipeline()), beside_gate),
    ):
        top = _top(url4)
        assert top.intent == Text(f"${expected}")
        # The binding belongs to the writer: it is a root source, never a source of a panel slot.
        assert expected in {source.name for source in sources_of(top)}
        for position in (1, 2):
            assert expected not in {source.name for source in sources_of(slot(url4, position))}
        for decode in DECODERS.values():
            decode(url4)


@_EACH_READER
@_EACH_WRITER
@pytest.mark.parametrize("binding", ["model_1", "model_2", "model_3"])
def test_a_member_model_is_never_the_result(binding: str, writer: str, reader: str) -> None:
    """The two Router choices and the sibling Model."""

    changed = _ending_in(_url4(writer), binding)

    assert refusal(DECODERS[reader], changed) == _MISMATCH


@_EACH_READER
@_EACH_WRITER
@pytest.mark.parametrize("binding", ["router_1_block", "router_1", "router_1_member"])
def test_no_router_binding_is_ever_the_result(binding: str, writer: str, reader: str) -> None:
    """The Router block, its JOIN and the member read."""

    changed = _ending_in(_url4(writer), binding)

    assert refusal(DECODERS[reader], changed) == _UNSUPPORTED[reader]


@_EACH_READER
@_EACH_WRITER
def test_a_sibling_gate_is_never_the_result(writer: str, reader: str) -> None:
    changed = _ending_in(_url4(writer, gate_pipeline()), "gate_1_block")

    expected = _UNSUPPORTED["public"] if reader == "public" else _MISMATCH
    assert refusal(DECODERS[reader], changed) == expected
