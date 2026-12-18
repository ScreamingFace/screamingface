"""sf.SimilarityVote in a Gate, a Cascade tier and a Router (OME-2183 unit 5).

FEATURE: similarity vote PRD rows ST-9 and ST-21: a Gate on ``sf.agreement()`` and a cascade tier
accept the step as they accept ``sf.Vote`` (ST-S10); a Router refuses it as its synthesizer in
this version (ST-S18, owner decision Q30).
STORY: as a researcher, I put the similarity vote in the cheap tier of a cascade, and the large
model answers only when the cheap models do not agree in meaning.
"""

from __future__ import annotations

from typing import Any

import pytest
from _similarity_fixtures import EMBEDDING_MODEL, PANEL, step

import screamingface as sf
from screamingface._surface.lowering import lower
from screamingface.branch import BranchNode
from screamingface.fusion import FusionNode
from screamingface.judge import JudgeNode
from screamingface.reducer import SimilarityVoteNode


def _router(synthesizer: Any) -> sf.Router:
    return sf.Router(
        classifier=sf.LLMClassifier("provider/selector", labels=["general", "code"]),
        policy=sf.RoutingPolicy(match="exact"),
        select="all",
        candidates={"general": {"model": "provider/general"}, "code": {"model": "provider/code"}},
        synthesizer=synthesizer,
        quorum="all",
    )


def _panel_node(recipe: Any) -> SimilarityVoteNode:
    """The decision node of a panel gate with a recipe branch: the synthesizer of its panel."""

    branch = lower(recipe)
    assert isinstance(branch, BranchNode)
    assert isinstance(branch.panel, FusionNode)
    node = branch.panel.synthesizer
    assert isinstance(node, SimilarityVoteNode)
    return node


def test_st9_an_agreement_gate_accepts_the_step() -> None:
    gate = sf.Gate(when=sf.agreement() >= 0.67, then=step(), otherwise="prov/large")

    node = _panel_node(sf.Fanout(PANEL) >> gate)

    assert node.gate is not None
    assert node.gate.observe == "agreement"
    assert node.threshold == 0.85


def test_st9_a_cascade_tier_accepts_the_step() -> None:
    cascade = sf.Cascade(
        sf.Fanout(PANEL) >> step(), sf.escalate_if(sf.agreement() < 1.0), "prov/large"
    )

    assert isinstance(cascade, sf.Recipe)
    node = _panel_node(cascade)
    assert node.gate is not None
    assert (node.gate.observe, node.gate.cmp, node.gate.threshold) == ("agreement", ">=", 1.0)


def test_a_one_call_agreement_gate_holds_the_gate_on_the_node() -> None:
    fusion = lower(sf.Fanout(PANEL) >> sf.Gate(when=sf.agreement() >= 0.8, then=step()))

    assert isinstance(fusion, FusionNode)
    node = fusion.synthesizer
    assert isinstance(node, SimilarityVoteNode)
    assert node.gate is not None
    assert node.gate.otherwise == "abstain"
    assert node._plan().gate is node.gate


def test_an_e4b_fallback_accepts_the_step() -> None:
    fallback = sf.JudgePick("prov/judge", rubric="Pick the best answer.")
    gate = sf.Gate(when=sf.agreement() >= 0.7, then=step(), otherwise=fallback)

    branch = lower(sf.Fanout(PANEL) >> gate)

    assert isinstance(branch, BranchNode)
    lazy = branch.otherwise
    assert isinstance(lazy, SimilarityVoteNode)
    assert lazy.gate is not None
    assert isinstance(lazy.gate.otherwise, JudgeNode)


def test_an_e4b_fallback_accepts_a_step_that_reads_a_field() -> None:
    fallback = sf.JudgePick("prov/judge", rubric="Pick the best answer.")
    step = sf.SimilarityVote(embedding_model=EMBEDDING_MODEL, threshold=0.85, over="field:answer")

    sf.Gate(when=sf.agreement() >= 0.7, then=step, otherwise=fallback)


def test_a_chosen_gate_refuses_the_step() -> None:
    with pytest.raises(ValueError, match=r"needs a step that chooses one member"):
        sf.Gate(when=sf.signal("conf").chosen() >= 80, then=step(), otherwise="prov/large")


def test_a_gate_that_reads_an_undeclared_name_is_refused_at_the_fusion() -> None:
    gate = sf.Gate(when=sf.signal("conf").mean() >= 0.5, then=step())

    with pytest.raises(ValueError, match=r"does not declare 'conf'"):
        _ = sf.Fanout(PANEL) >> gate


def test_agreement_message_names_both_vote_steps() -> None:
    with pytest.raises(
        ValueError,
        match=r"^sf\.agreement\(\) needs a vote step \(sf\.Vote or sf\.SimilarityVote\) in then= "
        r"or otherwise=, or no reducer step at all$",
    ):
        sf.Gate(when=sf.agreement() >= 0.8, then=sf.Median())


def test_an_e4b_fallback_message_names_both_vote_steps() -> None:
    fallback = sf.JudgePick("prov/judge", rubric="Pick the best answer.")
    with pytest.raises(
        TypeError,
        match=r"^sf\.Gate with a sf\.JudgePick or sf\.Synthesize fallback takes a vote step "
        r"\(sf\.Vote or sf\.SimilarityVote\) in then=$",
    ):
        sf.Gate(when=sf.agreement() >= 0.8, then=sf.Median(), otherwise=fallback)


def test_st21_a_router_refuses_the_step() -> None:
    with pytest.raises(TypeError, match=r"sf\.SimilarityVote") as caught:
        _router(step())
    assert "in this version" in str(caught.value)


def test_st21_a_router_with_sf_vote_still_builds() -> None:
    router = _router(sf.Vote())

    assert router.synthesizer == sf.Vote()
