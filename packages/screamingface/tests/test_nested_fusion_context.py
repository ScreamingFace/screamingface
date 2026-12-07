"""OME-1741: a Fusion used as another Fusion's synthesizer reads the outer context as JSON text.

FEATURE: image support on the benchmark path: the picture reaches every synthesizer of a nested
Fusion as an image part (the engine reader, #2139, unwraps one layer at a time down to the Case).
STORY: as a researcher, I nest a Fusion as another Fusion's synthesizer and its last synthesizer
sees the Case's picture, not base64 text.
INVARIANT: each nested layer's ``input`` is the layer below rendered as JSON text in a JSON
string (spec ``docs/spec/2026-11-30-OME-1741-nested-fusion-pictures.md``); every single-level
Fusion and every other recipe keeps its compiled bytes (owner decision 2026-11-30, "Yes, all
nested Fusions").
"""

from __future__ import annotations

import hashlib
import json
from functools import cache
from pathlib import Path

import pytest
from _combine_flow_fixtures import flow_operators
from _ome1741_shapes import NESTED, NON_NESTED, nested
from url4.core.context import Context
from url4.dag import ExecutionContext, run
from url4.io.static import RouteHandler, StaticIOLayer

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.fusion_layers import MAX_FUSION_LAYERS

_BEFORE = Path(__file__).parent / "data" / "ome1741_compiled_before.json"
_QUESTION = "What is 6 times 7?"


@cache
def _before() -> dict[str, str]:
    rows = json.loads(_BEFORE.read_text(encoding="utf-8"))
    assert isinstance(rows, dict)
    return rows


def _url4(recipe: sf.Recipe) -> str:
    return compile_candidate(recipe, operators=flow_operators()).url4


def _layer(input_text: str, answer: str) -> str:
    """One Fusion layer as url4 renders a struct: ``json.dumps`` with its defaults."""

    return json.dumps({"input": input_text, "outputs": {"member_1": answer}})


async def _run(recipe: sf.Recipe, depth: int, extra: tuple[str, ...] = ()) -> dict[str, list[str]]:
    """Run ``recipe`` through the url4 resolver; each route answers "42" and records its context."""

    seen: dict[str, list[str]] = {}

    def route(name: str) -> RouteHandler:
        def handler(context: str, intent: str) -> str:
            seen.setdefault(name, []).append(context)
            return "42"

        return handler

    names = [f"m{index}" for index in range(1, depth + 1)] + ["s", *extra]
    routes = {f"/prov/{name}": route(name) for name in names}
    ctx = ExecutionContext(
        io=StaticIOLayer(routes=routes), scope=Context(bindings={"input": _QUESTION})
    )
    assert await run(_url4(recipe), ctx=ctx) == "42"
    return seen


@pytest.mark.asyncio
async def test_a_depth_2_synthesizer_receives_the_spec_wire_shape() -> None:
    seen = await _run(nested(2), 2)

    # The spec's exact text: the layer below is JSON text in a JSON string, never url4 text.
    assert seen["s"] == [
        '{"input": "{\\"input\\": \\"What is 6 times 7?\\", \\"outputs\\": '
        '{\\"member_1\\": \\"42\\"}}", "outputs": {"member_1": "42"}}'
    ]
    assert seen["s"] == [_layer(_layer(_QUESTION, "42"), "42")]
    # INVARIANT: the nested Fusion's member reads the outer context exactly as before.
    assert seen["m2"] == [_layer(_QUESTION, "42")]
    assert seen["m1"] == [_QUESTION]


@pytest.mark.asyncio
async def test_a_depth_3_synthesizer_unwraps_layer_by_layer_to_the_case() -> None:
    seen = await _run(nested(3), 3)

    layer_3 = _layer(_QUESTION, "42")
    layer_2 = _layer(layer_3, "42")
    assert seen["s"] == [_layer(layer_2, "42")]
    assert seen["m3"] == [layer_2]
    assert seen["m2"] == [layer_3]
    # Walking the JSON down reaches the Case's input as written, one string layer at a time.
    text = seen["s"][0]
    for _ in range(3):
        value = json.loads(text)
        assert set(value) == {"input", "outputs"}
        assert isinstance(value["input"], str)
        text = value["input"]
    assert text == _QUESTION


def test_the_nested_context_is_bound_once_and_read_by_reference() -> None:
    url4 = _url4(nested(2))

    assert "context_1:0.0:{input: '$input', outputs: {member_1: '$model_1'}}" in url4
    assert "/prov/m2($context_1)" in url4
    assert "/prov/s({input: '$context_1', outputs: {member_1: '$model_2'}})" in url4
    # The old quoted-url4 shape is gone.
    assert "'{input: " not in url4


def test_depth_3_binds_one_context_per_nested_layer() -> None:
    url4 = _url4(nested(3))

    assert "context_1:0.0:{input: '$input', outputs: {member_1: '$model_1'}}" in url4
    assert "context_2:0.0:{input: '$context_1', outputs: {member_1: '$model_2'}}" in url4
    assert "/prov/s({input: '$context_2', outputs: {member_1: '$model_3'}})" in url4
    assert "context_3" not in url4


def test_a_reducer_inside_a_nested_fusion_reads_the_layer_below_as_text() -> None:
    url4 = _url4(NESTED["nested_vote"]())

    assert "context_1:0.0:{input: '$input', outputs: {member_1: '$model_1'}}" in url4
    assert "'{input: " not in url4


@pytest.mark.parametrize("shape", sorted(NON_NESTED))
def test_every_non_nested_recipe_keeps_its_bytes(shape: str) -> None:
    assert _url4(NON_NESTED[shape]()) == _before()[shape]


@pytest.mark.parametrize("shape", sorted(NESTED))
def test_only_nested_fusions_get_a_new_expression_hash(shape: str) -> None:
    def digest(text: str) -> str:
        return hashlib.sha256(text.encode()).hexdigest()

    assert digest(_url4(NESTED[shape]())) != digest(_before()[shape])


@pytest.mark.parametrize("depth", [2, 3])
def test_a_nested_recipe_still_decodes_to_python(depth: int) -> None:
    python = sf.Url4(_url4(nested(depth))).to_python()
    namespace: dict[str, object] = {}
    exec(python, namespace)  # noqa: S102 - our own generated code
    assert _url4(namespace["candidate"]) == _url4(nested(depth))  # type: ignore[arg-type]


def test_the_engine_bound_of_nested_layers_compiles() -> None:
    assert MAX_FUSION_LAYERS == 8
    url4 = _url4(nested(MAX_FUSION_LAYERS))
    assert f"context_{MAX_FUSION_LAYERS - 1}:" in url4


def test_more_nested_layers_than_the_engine_reads_is_refused_at_compile_time() -> None:
    # WHY: the engine refuses a context nesting more than 8 Fusions (spec, reader rule 3); the
    # SDK says so first, by name, instead of letting the run fail on the server.
    with pytest.raises(ValueError, match="nests more than 8 fanout blocks"):
        _url4(nested(MAX_FUSION_LAYERS + 1))


def _roundtrips(recipe: sf.Recipe) -> None:
    namespace: dict[str, object] = {}
    exec(sf.Url4(_url4(recipe)).to_python(), namespace)  # noqa: S102 - our own generated code
    assert _url4(namespace["candidate"]) == _url4(recipe)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_a_quorum_fusion_hands_its_panel_context_to_the_nested_fusion_as_json() -> None:
    inner = sf.Fanout(["prov/m2", sf.Model("prov/gone", optional=True)], quorum=1) >> (
        sf.Synthesize("prov/s")
    )
    recipe = sf.Fanout(["prov/m1", sf.Model("prov/gone", optional=True)], quorum=1) >> (
        sf.Synthesize(inner)
    )
    seen = await _run(recipe, 2)

    outer = json.dumps({"input": _QUESTION, "outputs": "member_1: 42"})
    assert seen["m2"] == [outer]
    assert json.loads(seen["s"][0]) == {"input": outer, "outputs": "member_1: 42"}
    _roundtrips(recipe)


@pytest.mark.asyncio
async def test_a_nested_fusion_inside_a_quorum_member_keeps_its_context_in_scope() -> None:
    recipe = sf.Fanout(
        [nested(2), sf.Model("prov/gone", optional=True)], quorum=1
    ) >> sf.Synthesize("prov/top")
    seen = await _run(recipe, 2, extra=("top",))

    assert seen["s"] == [_layer(_layer(_QUESTION, "42"), "42")]
    assert json.loads(seen["top"][0]) == {"input": _QUESTION, "outputs": "member_1: 42"}
    _roundtrips(recipe)


@pytest.mark.asyncio
async def test_a_fusion_opening_a_pipeline_synthesizer_is_nested_too() -> None:
    recipe = sf.Fusion(
        ["prov/m1"],
        synthesizer=sf.Pipeline([sf.Fusion(["prov/m2"], synthesizer="prov/s"), "prov/polish"]),
    )
    seen = await _run(recipe, 2, extra=("polish",))

    assert seen["s"] == [_layer(_layer(_QUESTION, "42"), "42")]
    assert seen["polish"] == ["42"]
    _roundtrips(recipe)


def test_the_bound_counts_layers_not_fusions_side_by_side() -> None:
    # Two depth-8 chains as members of one Fusion: each chain carries 8 layers, never 16.
    recipe = sf.Fusion([nested(MAX_FUSION_LAYERS), nested(MAX_FUSION_LAYERS)], synthesizer="prov/s")
    assert "context_14:" in _url4(recipe)
