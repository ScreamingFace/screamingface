"""A compiled sf.SimilarityVote survives url4: the rebuild, the editable Python and the replay.

FEATURE: OME-2183 similarity vote, unit 6 (similarity-compile), PRD row ST-11 (ST-S11) and the
replay of the similarity operation (prd/similarity-vote-step.md, contracts C1).
STORY: as a researcher, I take the url4 of a similarity-vote run and get back the
``sf.SimilarityVote(...)`` code I wrote; it compiles to the same url4.
INVARIANT defended (RB-1): the rebuilt value compiles to the url4 it came from, byte for byte; a
hand-edited similarity spec is refused.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from _combine_flow_fixtures import flow_operators
from _router_fixtures import replayed
from _similarity_fixtures import EMBEDDING_MODEL, PANEL, step

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._surface.rebuild import rebuild
from screamingface.url4 import Url4, _decode_candidate


def _url4(recipe: sf.Recipe) -> str:
    return compile_candidate(recipe, operators=flow_operators()).url4


def _executed(code: str) -> sf.Recipe:
    namespace: dict[str, object] = {"sf": sf}
    exec(code, namespace)  # the rebuilt code names every step through the alias sf
    candidate = namespace["candidate"]
    assert isinstance(candidate, sf.Recipe)
    return candidate


_RECIPES: dict[str, Callable[[], sf.Recipe]] = {
    "plain": lambda: sf.Fanout(PANEL) >> step(),
    "last_line": lambda: sf.Fanout(PANEL) >> step(over="last_line"),
    "field": lambda: sf.Fanout(PANEL) >> step(over="field:answer"),
    "regex": lambda: sf.Fanout(PANEL) >> step(over=sf.Extract("regex", pattern="A: (.*)")),
    "no_normalize": lambda: sf.Fanout(PANEL) >> step(normalize=None),
    "one_call_gate": lambda: sf.Fanout(PANEL) >> sf.Gate(when=sf.agreement() >= 0.8, then=step()),
    "cascade": lambda: sf.Cascade(
        sf.Fanout(PANEL) >> step(), sf.escalate_if(sf.agreement() < 1.0), "prov/large"
    ),
    "judge_fallback": lambda: (
        sf.Fanout(PANEL)
        >> sf.Gate(
            when=sf.agreement() >= 0.7,
            then=step(),
            otherwise=sf.JudgePick("prov/judge", rubric="Pick the best answer."),
        )
    ),
    "writer_fallback": lambda: (
        sf.Fanout(PANEL)
        >> sf.Gate(when=sf.agreement() >= 0.7, then=step(), otherwise=sf.Synthesize("prov/writer"))
    ),
    "quorum": lambda: sf.Fanout(PANEL, quorum=2) >> step(),
}


# ---------------------------------------------------------------- ST-11


@pytest.mark.parametrize("case", sorted(_RECIPES))
def test_st11_url4_to_recipe_to_url4_is_byte_equal(case: str) -> None:
    url4 = _url4(_RECIPES[case]())

    rebuilt = rebuild(url4)

    assert _url4(rebuilt.value) == url4
    assert _url4(_executed(rebuilt.python)) == url4


def test_st11_the_rebuilt_step_is_the_step_with_its_pins() -> None:
    """The url4 pins every rule id, and the rebuild keeps the pins (rebuild-display §1)."""

    rebuilt = rebuild(_url4(sf.Fanout(PANEL) >> step()))

    assert rebuilt.value == sf.Fanout(PANEL) >> step(over="whole@1", normalize="text@1")


def test_st11_a_field_step_rebuilds_with_its_field() -> None:
    rebuilt = rebuild(_url4(sf.Fanout(PANEL) >> step(over="field:answer")))

    assert rebuilt.value == sf.Fanout(PANEL) >> step(over="field:answer")


def test_to_python_renders_the_step() -> None:
    python = Url4(_url4(sf.Fanout(PANEL) >> step())).to_python()

    assert "sf.SimilarityVote(embedding_model=" in python
    assert "threshold=0.85" in python


# ---------------------------------------------------------------- the replay


def test_replay_recovers_the_similarity_operation() -> None:
    recipe = sf.Fanout(PANEL) >> step()
    compiled = compile_candidate(recipe, operators=flow_operators())

    candidate = replayed(compiled.url4).candidate

    operation = next(item for item in candidate.operations if item.id == "op_similarity_1")
    assert operation.kind == "similarity"
    assert operation.depends_on == ("op_model_1", "op_model_2", "op_model_3")
    assert candidate.operations == compiled.operations
    assert EMBEDDING_MODEL not in candidate.models
    assert candidate.models == compiled.models
    assert candidate.embedding_models == (EMBEDDING_MODEL,)


def test_replay_of_a_lazy_fallback_keeps_one_similarity_operation() -> None:
    compiled = compile_candidate(_RECIPES["judge_fallback"](), operators=flow_operators())

    candidate = replayed(compiled.url4).candidate

    assert candidate.operations == compiled.operations
    assert [operation.kind for operation in candidate.operations].count("similarity") == 1
    assert candidate.embedding_models == (EMBEDDING_MODEL,)


def test_replay_of_a_vote_has_no_embedding_models() -> None:
    compiled = compile_candidate(sf.Fanout(PANEL) >> sf.Vote(), operators=flow_operators())

    assert replayed(compiled.url4).candidate.embedding_models == ()


# ---------------------------------------------------------------- hand edits


_REFUSED = r"does not match|cannot rebuild|invalid"


def test_an_edited_similarity_model_is_the_step_with_that_model() -> None:
    """The model is only in the similarity spec, so a new valid name is a consistent url4: the
    rebuild gives the step with that model, and it compiles to the edited bytes (RB-1)."""

    url4 = _url4(sf.Fanout(PANEL) >> step())
    edited = url4.replace(f'"model":"{EMBEDDING_MODEL}"', '"model":"other/embedding"')

    assert edited != url4
    rebuilt = rebuild(edited)
    assert _url4(rebuilt.value) == edited
    assert replayed(edited).candidate.embedding_models == ("other/embedding",)


def test_a_hand_edited_similarity_model_the_step_refuses_is_refused() -> None:
    url4 = _url4(sf.Fanout(PANEL) >> step())
    edited = url4.replace(f'"model":"{EMBEDDING_MODEL}"', '"model":" other/embedding"')

    assert edited != url4
    with pytest.raises(ValueError, match=_REFUSED):
        _decode_candidate(edited)
    with pytest.raises(ValueError, match=_REFUSED):
        replayed(edited)


def test_a_hand_edited_similarity_extract_is_refused() -> None:
    url4 = _url4(sf.Fanout(PANEL) >> step())
    # WHY the first match: the similarity source is before the combine source, and its sorted
    # keys put the extract before the schema id.
    end = url4.index("screamingface.similarity-spec.v1")
    edited = url4[:end].replace('"op":"whole@1"', '"op":"last_line@1"', 1) + url4[end:]

    assert edited != url4
    assert url4.count('"op":"whole@1"') == 2
    with pytest.raises(ValueError, match=_REFUSED):
        _decode_candidate(edited)


def test_a_combine_spec_with_no_similarity_source_is_refused() -> None:
    url4 = _url4(sf.Fanout(PANEL) >> step())
    edited = url4.replace(
        ',"similarity":{"binding":"similarity_1","kind":"model","name":"a+b+c","named":false,'
        '"role":"similarity"}',
        "",
    )

    assert edited != url4
    with pytest.raises(ValueError, match=_REFUSED):
        _decode_candidate(edited)


def test_a_similarity_node_with_a_wrong_binding_is_refused() -> None:
    url4 = _url4(sf.Fanout(PANEL) >> step())
    edited = url4.replace(
        '"binding":"similarity_1","kind":"model"', '"binding":"judge_1","kind":"model"'
    )

    assert edited != url4
    with pytest.raises(ValueError, match=_REFUSED):
        _decode_candidate(edited)
