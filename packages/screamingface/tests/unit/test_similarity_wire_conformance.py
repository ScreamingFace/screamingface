"""The similarity vote wire texts of the SDK, bound to the Engine source (OME-2183 unit 6).

FEATURE: the SDK compiles the similarity source and the combine context that the Engine of this
repository reads (contracts C1, C4, C7; similarity-call SC-9).
STORY: as a researcher, a url4 the SDK writes is a url4 the Engine accepts: the route, the
similarity spec keys and schema, the context key, the operator names and the capability id are
one value on each side.
WHY the syntax tree: the constants are compared through the Engine source (no import), as the
binding pattern conformance test does. One test also imports the Engine parsers lazily inside the
test, as tests/test_router_llm_prompt.py does, and feeds them the texts that the url4 resolver
sends to each route of the compiled Candidate.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from url4 import Expression, RelExpr, Source, Text, build
from url4.core.context import Context
from url4.dag import ExecutionContext, run
from url4.io.static import RouteHandler, StaticIOLayer

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.capability_requirements import SIMILARITY_VOTE
from screamingface._evaluation.combine_spec import (
    COMBINE_ROUTE,
    SIMILARITY_ROUTE,
    SIMILARITY_SPEC_SCHEMA,
)
from screamingface._evaluation.operators import Stage, _OperatorCatalog
from screamingface.reducer import _MAX_EMBEDDING_MODEL_CHARS

# parents[4] = the monorepo root (tests/unit → tests → screamingface → packages → root)
_ENGINE_APP = Path(__file__).resolve().parents[4] / "apps" / "screamingface-engine"
_ENGINE = _ENGINE_APP / "src" / "screamingface_engine"

pytestmark = pytest.mark.skipif(
    not _ENGINE_APP.exists(), reason="engine app not present (installed run)"
)

_OPERATOR_IDS: dict[Stage, tuple[str, ...]] = {
    "extract": ("whole@1", "last_line@1"),
    "normalize": ("text@1",),
    "reduce": ("similarity_mode@1",),
    "select": ("first_holder@1",),
}


def _operators() -> _OperatorCatalog:
    return _OperatorCatalog.from_pinned(
        tuple((stage, op) for stage, ops in _OPERATOR_IDS.items() for op in ops)
    )


_EMBEDDING_MODEL = "google/gemini-embedding-001"
_MEMBER_ROUTES = ("/prov/a", "/prov/b", "/prov/c")


def _url4() -> str:
    """The compiled url4 of a similarity vote over three members."""

    recipe = sf.Fanout([route[1:] for route in _MEMBER_ROUTES]) >> sf.SimilarityVote(
        embedding_model=_EMBEDDING_MODEL, threshold=0.85
    )
    return compile_candidate(recipe, operators=_operators()).url4


def _intents() -> dict[str, str]:
    """The intent text of each route call in the compiled url4, keyed by the route path."""

    root = build(_url4())
    assert isinstance(root, Expression)
    intents: dict[str, str] = {}
    for node in root.sources:
        if isinstance(node, Source) and isinstance(node.value, RelExpr):
            assert isinstance(node.value.intent, Text)
            intents[node.value.path] = node.value.intent.value
    return intents


def _specs() -> tuple[dict[str, object], dict[str, object]]:
    """(the combine spec, the similarity spec) of a compiled similarity vote."""

    intents = _intents()
    return json.loads(intents[COMBINE_ROUTE]), json.loads(intents[SIMILARITY_ROUTE])


async def _calls(similarity_text: str) -> dict[str, tuple[str, str]]:
    """Run the compiled url4 through the url4 resolver; each route records (context, intent).

    A member route answers its own path, the similarity route answers ``similarity_text``
    and the combine route answers "done".
    """

    seen: dict[str, tuple[str, str]] = {}

    def route(path: str, answer: str) -> RouteHandler:
        def handler(context: str, intent: str) -> str:
            assert path not in seen, f"{path} was called more than one time"
            seen[path] = (context, intent)
            return answer

        return handler

    answers = {path: f"answer of {path}" for path in _MEMBER_ROUTES}
    answers |= {SIMILARITY_ROUTE: similarity_text, COMBINE_ROUTE: "done"}
    routes = {path: route(path, answer) for path, answer in answers.items()}
    ctx = ExecutionContext(io=StaticIOLayer(routes=routes), scope=Context(bindings={"input": "q"}))
    assert await run(_url4(), ctx=ctx) == "done"
    return seen


def _assigned(path: Path, name: str) -> object:
    """The literal value of the module-level assignment ``name = ...`` in an Engine module."""

    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            return _literal(node.value)
    raise AssertionError(f"{path.name} has no assignment {name}")


def _literal(value: ast.expr) -> object:
    # WHY: ``frozenset({...})`` is a call, so its one argument holds the literal set.
    if isinstance(value, ast.Call) and getattr(value.func, "id", "") == "frozenset":
        return frozenset(ast.literal_eval(value.args[0]))
    return ast.literal_eval(value)


def test_the_similarity_spec_has_the_engine_keys_and_schema() -> None:
    _, similarity = _specs()
    path = _ENGINE / "combine" / "similarity_spec.py"

    assert set(similarity) == _assigned(path, "_KEYS")
    assert (
        similarity["schema"] == SIMILARITY_SPEC_SCHEMA == _assigned(path, "SIMILARITY_SPEC_SCHEMA")
    )


def test_the_embedding_model_length_is_the_engine_length() -> None:
    path = _ENGINE / "combine" / "similarity_spec.py"

    assert _assigned(path, "_MAX_MODEL_CHARS") == _MAX_EMBEDDING_MODEL_CHARS


def test_the_similarity_route_is_the_engine_route() -> None:
    assert SIMILARITY_ROUTE == _assigned(_ENGINE / "world" / "similarity.py", "SIMILARITY_ROUTE")


def test_the_context_key_and_the_operator_names_are_the_engine_names() -> None:
    combine, _ = _specs()
    path = _ENGINE / "combine" / "spec.py"
    reduce, select = combine["reduce"], combine["select"]
    assert isinstance(reduce, dict)
    assert isinstance(select, dict)

    context_keys = _assigned(path, "_CONTEXT_KEYS")
    assert isinstance(context_keys, frozenset)
    assert "similarity" in context_keys
    assert _assigned(path, "_SIMILARITY_OPS") == (
        str(reduce["op"]).partition("@")[0],
        str(select["op"]).partition("@")[0],
    )
    assert combine["reducer"] == "similarity_vote"


def test_the_capability_id_is_the_engine_id() -> None:
    assert SIMILARITY_VOTE == _assigned(_ENGINE / "config.py", "SIMILARITY_VOTE_CAPABILITY_ID")


def test_sc9_the_two_specs_read_the_same_members_and_texts() -> None:
    combine, similarity = _specs()

    for key in ("members", "extract", "normalize"):
        assert similarity[key] == combine[key]


@pytest.mark.asyncio
async def test_the_engine_parsers_accept_the_compiled_texts() -> None:
    # WHY a lazy import: the module-level skip covers an installed run with no Engine app, and
    # these two Engine modules need only pydantic, as in tests/test_router_llm_prompt.py.
    from screamingface_engine.combine.similarity_spec import parse_similarity_spec
    from screamingface_engine.combine.spec import parse_context, parse_spec

    similarity_text = '{"bound": "the similarity result"}'
    calls = await _calls(similarity_text)
    intents = _intents()
    similarity_context, similarity_intent = calls[SIMILARITY_ROUTE]
    combine_context, combine_intent = calls[COMBINE_ROUTE]
    # The routes receive the intents of the compiled url4 byte for byte.
    assert (similarity_intent, combine_intent) == (
        intents[SIMILARITY_ROUTE],
        intents[COMBINE_ROUTE],
    )

    combine = parse_spec(combine_intent)
    assert combine.reducer == "similarity_vote"
    assert (combine.reduce.op, combine.reduce.args) == ("similarity_mode@1", {"threshold": 0.85})
    assert combine.select.op == "first_holder@1"
    similarity = parse_similarity_spec(similarity_intent)
    assert similarity.model == _EMBEDDING_MODEL
    assert list(similarity.members) == combine.members == ["member_1", "member_2", "member_3"]

    outputs = {f"member_{n}": f"answer of {path}" for n, path in enumerate(_MEMBER_ROUTES, 1)}
    # The similarity call reads the members as the combine call does, and no similarity key.
    read = parse_context(similarity_context, similarity.members)
    assert (read.input, dict(read.outputs), read.similarity) == ("q", outputs, None)
    # The combine call reads the similarity result that the similarity call answered.
    read = parse_context(combine_context, combine.members, similarity_expected=True)
    assert (read.input, dict(read.outputs), read.similarity) == ("q", outputs, similarity_text)
