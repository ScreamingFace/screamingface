"""The compile of sf.SimilarityVote: its similarity source, its combine source and its operations.

FEATURE: OME-2183 similarity vote, unit 6 (similarity-compile), PRD rows ST-16, ST-7, ST-8, ST-13,
ST-12, ST-3 and ST-10 (prd/similarity-vote-step.md, contracts C1, C4, C9).
STORY: as a researcher, I write ``sf.Fanout([...]) >> sf.SimilarityVote(...)``, and the Candidate
calls the similarity route once, before the combine call that reads its matrix.
INVARIANT defended (ST-16): a recipe with no similarity vote compiles to the same bytes as before.
"""

from __future__ import annotations

import json

import pytest
from _combine_contract import read_contract, requires_engine_app
from _combine_flow_fixtures import FLOW_OPERATOR_WIRE, flow_operators
from _combine_recipes import RECIPES, compile_recipe
from _similarity_fixtures import EMBEDDING_MODEL, PANEL, step
from url4 import Expression, RelExpr, Source, Text, build

import screamingface as sf
from screamingface._evaluation.candidate import _CompiledCandidate, compile_candidate
from screamingface._evaluation.operators import decode_operator_catalog
from screamingface.url4 import _executable_nodes

_SIMILARITY = "/ensemble/similarity/v1"
_COMBINE = "/ensemble/combine/v1"
_COMBINE_SPEC = (
    '{"extract":{"args":{},"op":"whole@1"},"members":["member_1","member_2","member_3"],'
    '"normalize":{"args":{},"op":"text@1"},'
    '"reduce":{"args":{"threshold":0.85},"op":"similarity_mode@1"},'
    '"reducer":"similarity_vote","schema":"screamingface.combine-spec.v1",'
    '"select":{"args":{},"op":"first_holder@1"},"weights":null}'
)
_SIMILARITY_SPEC = (
    '{"extract":{"args":{},"op":"whole@1"},"members":["member_1","member_2","member_3"],'
    '"model":"google/gemini-embedding-001","normalize":{"args":{},"op":"text@1"},'
    '"schema":"screamingface.similarity-spec.v1"}'
)


def _recipe() -> sf.Recipe:
    return sf.Fanout(PANEL) >> step()


def _compiled(recipe: sf.Recipe) -> _CompiledCandidate:
    return compile_candidate(recipe, operators=flow_operators())


def _calls(url4: str) -> list[tuple[str, RelExpr]]:
    """Each executable call of the Candidate, (binding, call), in url4 order (a Gate body too)."""

    root = build(url4)
    assert isinstance(root, Expression)
    return [
        (node.name, node.value)
        for node in _executable_nodes(root)
        if isinstance(node, Source) and node.name is not None and isinstance(node.value, RelExpr)
    ]


def _on(url4: str, path: str) -> list[tuple[str, RelExpr]]:
    return [(name, call) for name, call in _calls(url4) if call.path == path]


def _intent(call: RelExpr) -> str:
    assert isinstance(call.intent, Text)
    return call.intent.value


# ---------------------------------------------------------------- ST-16 (CHAR)


@requires_engine_app
@pytest.mark.parametrize("fixture", sorted(RECIPES))
def test_st16_char_recipes_without_a_similarity_vote_keep_their_bytes(fixture: str) -> None:
    assert compile_recipe(fixture) == read_contract(fixture)


def test_st16_char_a_plain_vote_has_no_similarity_text() -> None:
    first = _compiled(sf.Fanout(PANEL) >> sf.Vote()).url4
    second = _compiled(sf.Fanout(PANEL) >> sf.Vote()).url4

    assert first == second
    assert "similarity" not in first


# ---------------------------------------------------------------- ST-7, ST-8


def test_st7_the_similarity_source_comes_before_the_combine_source_with_the_pinned_specs() -> None:
    url4 = _compiled(_recipe()).url4
    paths = [call.path for _, call in _calls(url4)]

    assert paths.index(_SIMILARITY) < paths.index(_COMBINE)
    ((similarity_name, similarity),) = _on(url4, _SIMILARITY)
    ((_, combine),) = _on(url4, _COMBINE)
    assert similarity_name == "similarity_1"
    assert _intent(combine) == _COMBINE_SPEC
    assert _intent(similarity) == _SIMILARITY_SPEC
    assert similarity.params == (("binding", "similarity_1"),)


def test_st7_the_two_specs_hold_the_same_members_extract_and_normalize() -> None:
    url4 = _compiled(_recipe()).url4
    ((_, similarity),) = _on(url4, _SIMILARITY)
    ((_, combine),) = _on(url4, _COMBINE)
    combine_spec, similarity_spec = json.loads(_intent(combine)), json.loads(_intent(similarity))

    for key in ("members", "extract", "normalize"):
        assert similarity_spec[key] == combine_spec[key]


def test_st8_the_combine_context_reads_the_similarity_source() -> None:
    url4 = _compiled(_recipe()).url4
    ((_, similarity),) = _on(url4, _SIMILARITY)
    ((_, combine),) = _on(url4, _COMBINE)
    context = combine.context or ""

    assert "similarity: '$similarity_1'" in context
    assert context.index("outputs:") < context.index("similarity:")
    assert "signals:" not in context
    similarity_context = similarity.context or ""
    assert similarity_context.startswith("{input: ")
    assert "outputs:" in similarity_context
    for key in ("samples:", "signals:", "sources:", "similarity:"):
        assert key not in similarity_context


def test_st8_the_similarity_key_is_before_the_signals() -> None:
    fallback = sf.Synthesize("prov/writer")
    gate = sf.Gate(when=sf.agreement() >= 0.7, then=step(), otherwise=fallback)
    url4 = _compiled(sf.Fanout(PANEL) >> gate).url4
    contexts = [call.context or "" for _, call in _on(url4, _COMBINE)]
    read = [context for context in contexts if "signals:" in context]

    assert read
    for context in read:
        assert context.index("similarity:") < context.index("signals:")


# ---------------------------------------------------------------- ST-13, ST-12, ST-3


def test_st13_operations_are_members_similarity_combine() -> None:
    operations = _compiled(_recipe()).operations
    kinds = tuple(operation.kind for operation in operations)
    members = ("op_model_1", "op_model_2", "op_model_3")

    assert kinds == ("model", "model", "model", "similarity", "combine")
    similarity, combine = operations[3], operations[4]
    assert similarity.id == "op_similarity_1"
    assert similarity.depends_on == members
    assert combine.depends_on[:3] == members
    assert combine.depends_on[-1] == "op_similarity_1"


def test_st12_two_compiles_give_the_same_bytes() -> None:
    recipe = _recipe()

    assert _compiled(recipe).url4 == _compiled(recipe).url4
    assert _compiled(_recipe()).url4 == _compiled(_recipe()).url4


def test_st3_the_embedding_model_is_not_a_candidate_model() -> None:
    compiled = _compiled(_recipe())

    assert EMBEDDING_MODEL not in compiled.models
    assert compiled.models == tuple(PANEL)
    assert compiled.embedding_models == (EMBEDDING_MODEL,)


def test_st3_a_recipe_with_no_similarity_vote_has_no_embedding_models() -> None:
    assert _compiled(sf.Fanout(PANEL) >> sf.Vote()).embedding_models == ()


# ---------------------------------------------------------------- ST-10


def test_st10_a_catalogue_without_similarity_mode_is_refused() -> None:
    data = FLOW_OPERATOR_WIRE["data"]
    assert isinstance(data, list)
    catalog = decode_operator_catalog(
        {
            **FLOW_OPERATOR_WIRE,
            "data": [entry for entry in data if entry["name"] != "similarity_mode"],
        }
    )

    with pytest.raises(ValueError, match=r"similarity_mode"):
        compile_candidate(_recipe(), operators=catalog)


# ---------------------------------------------------------------- ST-S10: Gate and Cascade


def _similarity_spec_of(url4: str) -> dict[str, object]:
    specs = [json.loads(_intent(call)) for _, call in _on(url4, _COMBINE)]
    (spec,) = [spec for spec in specs if spec["reducer"] == "similarity_vote"]
    return spec


def test_a_gated_and_a_cascade_similarity_vote_compile() -> None:
    gate = sf.Gate(when=sf.agreement() >= 0.67, then=step(), otherwise="prov/large")
    cascade = sf.Cascade(
        sf.Fanout(PANEL) >> step(), sf.escalate_if(sf.agreement() < 1.0), "prov/large"
    )

    for recipe in (sf.Fanout(PANEL) >> gate, cascade):
        url4 = _compiled(recipe).url4
        assert "gate" in _similarity_spec_of(url4)
        assert len(_on(url4, _SIMILARITY)) == 1


def test_a_lazy_judge_fallback_compiles_one_similarity_source() -> None:
    fallback = sf.JudgePick("prov/judge", rubric="Pick the best answer.")
    gate = sf.Gate(when=sf.agreement() >= 0.7, then=step(), otherwise=fallback)
    compiled = _compiled(sf.Fanout(PANEL) >> gate)
    combines = _on(compiled.url4, _COMBINE)

    assert len(_on(compiled.url4, _SIMILARITY)) == 1
    assert len(combines) == 2
    assert all("similarity: '$similarity_1'" in (call.context or "") for _, call in combines)
    kinds = [operation.kind for operation in compiled.operations]
    assert kinds.count("similarity") == 1
    assert compiled.embedding_models == (EMBEDDING_MODEL,)
