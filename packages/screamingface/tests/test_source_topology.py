"""SV-13, SV-14 and DS-7: the metadata of a recipe with a sf.DataSource, and the reader that
checks it.

FEATURE: a data source in the recipes of the sf client
(docs/spec/2026-12-03-syfthub-search-route.md,
D16.4 and D17.2; plan unit U9, PD35 and PD38, and plan unit U12, PD49 to PD51). The source
node holds the full id (``syfthub/nasa/news``); the call holds the route of the provider and
the id of the provider.

STORY: as an SDK user, I get my recipe back from its compiled text: as Python
(``sf.Url4(text).to_python()``), as a recipe value (``rebuild``) and as a replayed Candidate. A
text that was changed by hand is refused before a request.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from _combine_flow_fixtures import flow_operators
from test_source_compile import (
    AFTER_STAGE,
    BLOCK,
    CONCAT,
    CONTEXT,
    CONTEXT_AFTER,
    CONTEXT_TWO,
    FLAT,
    PANEL,
    REQUEST_AT_TWO_POSITIONS,
    SOURCE_PIPELINE,
    SRC_REQUEST_NODE,
    TWO_READERS,
)
from url4 import Expression, Source, Text, build, expr, render, src, text

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.url4 import _candidate_from_url4
from screamingface._surface.rebuild import rebuild
from screamingface._surface.render import code
from screamingface.url4 import _decode_candidate

FORMS = {
    "block": BLOCK,
    "concat": CONCAT,
    "panel": PANEL,
    "source-pipeline": SOURCE_PIPELINE,
    "flat": FLAT,
    "context": CONTEXT,
    "context-two": CONTEXT_TWO,
    "context-after": CONTEXT_AFTER,
    "two-readers": TWO_READERS,
    "request-at-two-positions": REQUEST_AT_TWO_POSITIONS,
    "block-member-after-a-stage": AFTER_STAGE,
}
_SOURCE_KEYS = {"binding", "kind", "limit", "name", "named", "query", "source"}


def _compiled(recipe: sf.Recipe) -> Any:
    return compile_candidate(recipe, operators=flow_operators())


def _metadata(url4: str) -> dict[str, Any]:
    root = build(url4)
    assert isinstance(root, Expression)
    (node,) = [
        node for node in root.sources if isinstance(node, Source) and node.name == "_sf_recipe"
    ]
    assert isinstance(node.value, Text)
    payload: dict[str, Any] = json.loads(node.value.value)
    return payload


def _nodes(value: object) -> list[dict[str, Any]]:
    """Each node of the decoded metadata that has a ``kind``, at each depth."""

    found: list[dict[str, Any]] = []
    if isinstance(value, dict):
        if "kind" in value:
            found.append(value)  # pyright: ignore[reportUnknownArgumentType]
        for item in value.values():  # pyright: ignore[reportUnknownVariableType]
            found.extend(_nodes(item))
    elif isinstance(value, list):
        for item in value:  # pyright: ignore[reportUnknownVariableType]
            found.extend(_nodes(item))
    return found


def _linked(candidate: str) -> str:
    return render(
        expr(
            src(text(candidate), name="candidate", weight=0.0),
            src("/benchmarks/ifeval/revision-1/cases", name="rows", weight=0.0),
            intent=text("$rows"),
        )
    )


@pytest.mark.parametrize("url4", list(FORMS.values()), ids=list(FORMS))
def test_each_source_node_has_exactly_the_keys_of_pd38(url4: str) -> None:
    """DS-7 (SV-13): a source node has binding, kind, name, named, source, query and limit (and
    optional only when it is set); the schema id does not change."""

    payload = _metadata(url4)
    sources = [node for node in _nodes(payload["recipe"]) if node["kind"] == "source"]

    assert payload["schema"] == "screamingface.recipe.v1"
    assert sources
    for node in sources:
        assert set(node) in (_SOURCE_KEYS, _SOURCE_KEYS | {"optional"})
        assert node.get("optional", True) is True
        assert node["query"] is None or isinstance(node["query"], str)
    for node in _nodes(payload["recipe"]):
        if node["kind"] == "model" and "context" in node:
            assert all(item["kind"] == "source" for item in node["context"])


@pytest.mark.parametrize("url4", list(FORMS.values()), ids=list(FORMS))
def test_each_form_decodes_rebuilds_and_compiles_to_the_same_bytes(url4: str) -> None:
    """DS-7 (SV-13): to_python, rebuild and compile again give the same bytes; the code of the
    rebuilt recipe builds an equal recipe."""

    python = sf.Url4(url4).to_python()
    namespace: dict[str, Any] = {}
    exec(python, namespace)  # noqa: S102 - our own generated code
    rebuilt = rebuild(url4)
    again: dict[str, Any] = {"sf": sf}
    exec(code(rebuilt.value, "candidate"), again)  # noqa: S102 - our own generated code

    assert _compiled(namespace["candidate"]).url4 == url4
    assert _compiled(rebuilt.value).url4 == url4
    assert again["candidate"] == rebuilt.value


@pytest.mark.parametrize("url4", list(FORMS.values()), ids=list(FORMS))
def test_the_replayed_candidate_is_the_compiled_candidate(url4: str) -> None:
    """DS-7 (SV-13), SV-15: the replay projection has the operations, models and members of
    the compile."""

    compiled = _compiled(rebuild(url4).value)
    replayed = _candidate_from_url4(_linked(url4))

    assert replayed.operations == compiled.operations
    assert replayed.models == compiled.models
    assert [(m.operation_id, m.name, m.kind, m.models) for m in replayed.members] == [
        (m.operation_id, m.name, m.kind, m.models) for m in compiled.members
    ]


def _recipe_code_round_trip(build_recipe: Callable[[], sf.Recipe]) -> None:
    recipe = build_recipe()
    namespace: dict[str, Any] = {"sf": sf}
    exec(code(recipe, "candidate"), namespace)  # noqa: S102 - our own generated code
    assert namespace["candidate"] == recipe


@pytest.mark.parametrize(
    "build_recipe",
    [
        lambda: (
            sf.Fanout(
                [
                    sf.DataSource(
                        "syfthub/nasa/news", query="q", limit=3, name="docs", optional=True
                    ),
                    "a/b",
                ],
                quorum=1,
            )
            >> sf.Synthesize("a/c")
        ),
        lambda: sf.DataSource("syfthub/nasa/news", query=sf.REQUEST) >> sf.Model("a/b", prompt="p"),
        lambda: sf.Model("a/b", context=[sf.DataSource("syfthub/nasa/news", query="it's $5")]),
        lambda: (
            sf.Fanout([sf.Model("a/b", context=[sf.DataSource("syfthub/x/y", query=sf.REQUEST)])])
            >> sf.Synthesize("a/c")
        ),
    ],
    ids=["member-options", "request-stage", "context", "context-member"],
)
def test_the_code_of_a_recipe_with_a_source_builds_an_equal_recipe(
    build_recipe: Callable[[], sf.Recipe],
) -> None:
    """DS-7: the rendered code names sf.DataSource with the full id, sf.REQUEST and context=, and
    builds the recipe."""

    _recipe_code_round_trip(build_recipe)


def test_the_rendered_code_of_a_context_model() -> None:
    """DS-7: a Model with context renders each source through the ``sf`` alias, with the full id."""

    recipe = sf.Model(
        "a/b", prompt="p", context=[sf.DataSource("syfthub/nasa/news", query=sf.REQUEST)]
    )

    assert code(recipe, "candidate") == (
        "candidate = sf.Model('a/b', prompt='p', context=[sf.DataSource('syfthub/nasa/news', "
        "query=sf.REQUEST)])"
    )


# --- SV-14 and DS-7: the reader refuses a text changed by hand ----------------------------------

_CALL = "source_1:0.0:/syfthub?limit=5&q=(nasa/news)!'what happened'"


@pytest.mark.parametrize(
    ("url4", "old", "new"),
    [
        (BLOCK, "(source_1:", "(source_2:0.0:/syfthub?limit=5&q=(nasa/news)!'x', source_1:"),
        (BLOCK, f"{_CALL}, ", ""),
        (BLOCK, "/syfthub?limit=5", "/syfthub2?limit=5"),
        (BLOCK, "?limit=5&q=(nasa", "?limit=5&top=2&q=(nasa"),
        (BLOCK, "?limit=5&q=(nasa", "?q=(nasa"),
        (BLOCK, "?limit=5&q=(nasa", "?limit=6&q=(nasa"),
        (BLOCK, "q=(nasa/news)!", "q=(esa/news)!"),
        (BLOCK, "!'what happened'", "!'what else'"),
        (BLOCK, "!'what happened'", "!'$input'"),
        (SOURCE_PIPELINE, "(nasa/news)!'$input'", "(nasa/news)!'what happened'"),
        (SOURCE_PIPELINE, "(nasa/news)!'$input'", "(nasa/news)!'$$input'"),
        (CONTEXT, "outputs: {member_1: '$source_1'}", "outputs: {member_1: '$input'}"),
        (BLOCK, '"limit":5', '"limit":0'),
        (BLOCK, '"limit":5', '"limit":21'),
        (BLOCK, '"limit":5', '"limit":true'),
        (BLOCK, '"source":"syfthub/nasa/news"', '"source":"syfthub/nasa"'),
        (BLOCK, '"source":"syfthub/nasa/news"', '"source":"syfthub/../news"'),
        (BLOCK, '"source":"syfthub/nasa/news"', '"source":"nasa/news"'),
        (BLOCK, '"source":"syfthub/nasa/news"', '"source":"other/nasa/news"'),
        (BLOCK, "q=(nasa/news)!", "q=(syfthub/nasa/news)!"),
        (CONTEXT_AFTER, "(nasa/news)!'$input'", "(nasa/news)!'$model_1'"),
        (BLOCK, '"query":"what happened"', '"query":" "'),
        (BLOCK, '"query":"what happened"', '"query":7'),
        (BLOCK, '"named":false,"query"', '"named":false,"extra":1,"query"'),
        (BLOCK, '"binding":"source_1","kind"', '"binding":"source_0","kind"'),
        (BLOCK, '"binding":"source_1","kind"', '"binding":"model_9","kind"'),
        (CONTEXT, '"context":[', '"context":[{"binding":"model_1"},'),
        (CONTEXT, '"limit":5,"name"', '"limit":5,"optional":true,"name"'),
        (CONTEXT, f'"context":[{SRC_REQUEST_NODE}]', '"context":[]'),
        (CONTEXT, f'"context":[{SRC_REQUEST_NODE}]', '"context":{}'),
        (BLOCK, '"query":"what happened"', r'"query":"what\\u0001happened"'),
    ],
    ids=[
        "call-with-no-node",
        "node-with-no-call",
        "another-path",
        "a-second-param",
        "no-limit-param",
        "another-limit",
        "another-source-id",
        "another-query",
        "input-in-place-of-text",
        "text-in-place-of-input",
        "escaped-dollar-in-place-of-input",
        "model-no-longer-reads-the-source",
        "node-limit-0",
        "node-limit-21",
        "node-limit-bool",
        "node-id-with-no-slash",
        "node-id-with-dot-dot",
        "node-id-with-no-provider",
        "node-id-with-unknown-provider",
        "call-with-the-full-id",
        "request-mark-reads-a-stage",
        "node-blank-query",
        "node-query-not-text",
        "node-extra-key",
        "node-binding-0",
        "node-model-binding",
        "context-not-a-source",
        "optional-context-source",
        "empty-context",
        "context-not-a-list",
        "node-query-with-a-control-character",
    ],
)
def test_a_hand_edit_of_a_source_is_refused_at_decode(url4: str, old: str, new: str) -> None:
    """SV-14 and DS-7: each hand edit raises ValueError from the decode, and from the replay
    reader."""

    assert old in url4
    edited = url4.replace(old, new, 1)

    with pytest.raises(ValueError):
        _decode_candidate(edited)
    with pytest.raises(ValueError):
        _candidate_from_url4(_linked(edited))
