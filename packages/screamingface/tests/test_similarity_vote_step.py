"""sf.SimilarityVote: the step, its checks and the node it lowers to (OME-2183 unit 5).

FEATURE: similarity vote PRD (docs/spec/2026-12-14-similarity-vote/prd/similarity-vote-step.md)
rows ST-1, ST-4, ST-5, ST-6, ST-15, ST-17: ``sf.SimilarityVote(embedding_model=, threshold=)``
groups the member answers that have the same meaning and keeps the first member of the largest
group.
STORY: as a researcher, I write the step with a model and a threshold; a bad argument is refused
when I build the step, before any model call, with a message that names the argument.
"""

from __future__ import annotations

import math
from typing import Any

import pytest
from _similarity_fixtures import EMBEDDING_MODEL, step

import screamingface as sf
from screamingface._surface import lowering
from screamingface._surface.steps import SimilarityVote
from screamingface.fusion import FusionNode
from screamingface.reducer import SimilarityVoteNode, _Step

# WHY Any: the tests pass values that the signature refuses, to see the runtime checks.
_BUILD: Any = sf.SimilarityVote


def _gate() -> sf.Gate:
    return sf.Gate(when=sf.agreement() >= 0.8, then=step())


def _node(step: sf.SimilarityVote) -> SimilarityVoteNode:
    node = lowering.step_node(step, None)
    assert isinstance(node, SimilarityVoteNode)
    return node


def test_st_s1_the_step_holds_the_model_threshold_whole_and_the_default_normalizer() -> None:
    step = sf.SimilarityVote(embedding_model=EMBEDDING_MODEL, threshold=0.85)

    assert step.embedding_model == EMBEDDING_MODEL
    assert step.threshold == 0.85
    assert step.over == "whole"
    assert step.normalize == "text"


def test_st6_the_default_over_lowers_to_the_whole_extract() -> None:
    plan = _node(step())._plan()

    assert plan.reducer == "similarity_vote"
    assert plan.kind == "answer"
    assert plan.weights is None
    assert plan.steps.extract == _Step("whole")
    assert plan.steps.normalize == _Step("text")
    assert plan.steps.reduce == _Step("similarity_mode", {"threshold": 0.85})
    assert plan.steps.select == _Step("first_holder")


def test_st4_a_missing_threshold_is_a_type_error() -> None:
    with pytest.raises(TypeError, match="threshold"):
        _BUILD(embedding_model=EMBEDDING_MODEL)


@pytest.mark.parametrize("threshold", [True, False, "0.5", None])
def test_st4_a_threshold_that_is_not_a_real_number_is_a_type_error(threshold: object) -> None:
    with pytest.raises(TypeError, match=r"^sf\.SimilarityVote threshold= must be a real number$"):
        _BUILD(embedding_model=EMBEDDING_MODEL, threshold=threshold)


@pytest.mark.parametrize("threshold", [math.nan, 0, 0.0, -0.1, 1.5, math.inf, -math.inf])
def test_st4_a_threshold_out_of_range_is_a_value_error(threshold: float) -> None:
    with pytest.raises(
        ValueError,
        match=r"^sf\.SimilarityVote threshold= must be more than 0 and not more than 1, not ",
    ):
        sf.SimilarityVote(embedding_model=EMBEDDING_MODEL, threshold=threshold)


@pytest.mark.parametrize(("threshold", "stored"), [(1, 1.0), (0.01, 0.01), (1.0, 1.0)])
def test_st4_a_threshold_in_range_is_accepted_as_a_float(threshold: float, stored: float) -> None:
    node = _node(sf.SimilarityVote(embedding_model=EMBEDDING_MODEL, threshold=threshold))

    assert node.threshold == stored
    assert type(node.threshold) is float
    assert node._plan().steps.reduce.args == {"threshold": stored}


def test_st5_weights_is_refused_and_names_sf_vote() -> None:
    with pytest.raises(TypeError, match=r"unweighted") as caught:
        step(weights=[1.0, 2.0])
    assert "sf.Vote(weights=...)" in str(caught.value)
    assert str(caught.value).startswith("sf.SimilarityVote takes no weights=")


def test_st5_verify_and_an_unknown_keyword_are_refused() -> None:
    with pytest.raises(TypeError, match=r"^sf\.SimilarityVote takes no verify=$"):
        step(verify=None)
    with pytest.raises(
        TypeError, match=r"^sf\.SimilarityVote got an unexpected keyword argument 'judge'$"
    ):
        step(judge="prov/judge")


@pytest.mark.parametrize("model", [3, None, b"model"])
def test_st_s5_an_embedding_model_that_is_not_text_is_a_type_error(model: object) -> None:
    with pytest.raises(TypeError, match=r"^sf\.SimilarityVote embedding_model= must be text$"):
        _BUILD(embedding_model=model, threshold=0.85)


@pytest.mark.parametrize("model", ["", " x", "x ", "a\x00b", "a\nb", "a" * 257])
def test_st_s5_a_bad_embedding_model_name_is_a_value_error(model: str) -> None:
    with pytest.raises(
        ValueError, match=r"^sf\.SimilarityVote embedding_model= must be a model name"
    ):
        sf.SimilarityVote(embedding_model=model, threshold=0.85)


def test_st_s5_a_model_name_of_256_characters_is_accepted() -> None:
    assert _node(sf.SimilarityVote(embedding_model="a" * 256, threshold=0.5)).embedding_model == (
        "a" * 256
    )


def test_st_s5_a_missing_embedding_model_is_a_type_error() -> None:
    with pytest.raises(TypeError, match="embedding_model"):
        _BUILD(threshold=0.85)


@pytest.mark.parametrize("over", ["benchmark", sf.Extract("benchmark")])
def test_st15_over_benchmark_is_refused(over: str | sf.Extract) -> None:
    with pytest.raises(ValueError, match=r"^sf\.SimilarityVote takes no over='benchmark'"):
        step(over=over)


def test_a_rule_name_lowers_to_its_operator() -> None:
    steps = _node(step(over="last_line"))._plan().steps

    assert steps.extract == _Step("last_line")
    assert steps.normalize == _Step("text")


def test_normalize_none_lowers_to_no_normalize_step() -> None:
    assert _node(step(normalize=None))._plan().steps.normalize is None


def test_a_field_lowers_to_the_json_field_extract_with_its_path() -> None:
    steps = _node(step(over="field:answer"))._plan().steps

    assert steps.extract == _Step("json_field", {"path": "answer"})
    assert steps.normalize == _Step("text")


def test_an_extract_lowers_to_its_operator_and_args() -> None:
    steps = _node(step(over=sf.Extract("regex", pattern="A(.)")))._plan().steps

    assert steps.extract == _Step("regex", {"pattern": "A(.)"})
    assert steps.normalize is None


def test_an_extract_normalizer_moves_to_the_step() -> None:
    built = step(over=sf.Extract("regex", "text", pattern="A(.)"))

    assert built.normalize == "text"
    assert _node(built)._plan().steps.normalize == _Step("text")


def test_two_equal_steps_are_equal_and_lower_to_equal_nodes() -> None:
    assert step() == step()
    assert step() != step(over="last_line")
    assert _node(step()) == _node(step())


def test_the_step_is_not_a_vote_and_has_no_hash() -> None:
    assert not isinstance(step(), sf.Vote)
    with pytest.raises(TypeError):
        hash(step())


def test_repr_renders_the_options_that_differ_from_the_defaults() -> None:
    assert repr(step()) == f"SimilarityVote(embedding_model={EMBEDDING_MODEL!r}, threshold=0.85)"
    assert repr(step(over="last_line", normalize=None)) == (
        f"SimilarityVote(embedding_model={EMBEDDING_MODEL!r}, threshold=0.85, over='last_line', "
        "normalize=None)"
    )


def test_the_node_repr_names_its_options() -> None:
    plain = repr(_node(step()))
    gated = repr(lowering.lower(sf.Fanout(["prov/a", "prov/b"]) >> _gate()))

    assert plain.startswith(
        f"SimilarityVote(embedding_model={EMBEDDING_MODEL!r}, threshold=0.85, extract="
    )
    assert "normalize=" in plain
    assert "gate=" not in plain
    assert "gate=" in gated


def test_a_narrow_step_before_it_is_refused() -> None:
    with pytest.raises(ValueError, match=r"^sf\.SimilarityVote cannot follow a narrow step$"):
        _ = sf.Fanout(["prov/a", "prov/b", "prov/c"]) >> sf.Rank(2, by="cost_usd") >> step()


def test_a_block_that_ends_in_the_step_lowers_to_a_fusion_with_the_node() -> None:
    fusion = lowering.lower(sf.Fanout(["prov/a", "prov/b", "prov/c"]) >> step())

    assert isinstance(fusion, FusionNode)
    assert fusion.synthesizer == _node(step())


def test_the_node_cannot_be_rebuilt_from_a_combine_spec_alone() -> None:
    with pytest.raises(ValueError, match="similarity_vote spec this SDK version cannot rebuild"):
        SimilarityVoteNode._from_spec({})


def test_st17_the_step_is_public() -> None:
    assert "SimilarityVote" in sf.__all__
    assert sf.SimilarityVote is SimilarityVote
