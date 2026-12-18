"""A similarity vote rebuilds from its two specs in one place: SimilarityVoteNode.

FEATURE: OME-2183 similarity vote, unit 6 (similarity-compile), PRD row ST-11 (ST-S11, SC-9).
STORY: as a researcher, I hand-edit the url4 of a similarity-vote run; the SDK refuses a spec it
cannot rebuild with the similarity vote's own "cannot rebuild" message, never the plain vote's.
INVARIANT defended: every refusal of a similarity vote spec names the similarity_vote spec, and
the url4 of a valid step still rebuilds to the same bytes.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from _combine_flow_fixtures import flow_operators

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._surface.rebuild import rebuild
from screamingface.url4 import _decode_candidate

_PANEL = ["prov/x", "prov/y", "prov/z"]
_MODEL = "prov/embedding"
_CANNOT_REBUILD = r"^URL4 Candidate has a similarity_vote spec this SDK version cannot rebuild$"


def _url4(recipe: sf.Recipe) -> str:
    return compile_candidate(recipe, operators=flow_operators()).url4


def _step() -> sf.SimilarityVote:
    return sf.SimilarityVote(embedding_model=_MODEL, threshold=0.85)


_RECIPES: dict[str, Callable[[], sf.Recipe]] = {
    "plain": lambda: sf.Fanout(_PANEL) >> _step(),
    "gated": lambda: sf.Fanout(_PANEL) >> sf.Gate(when=sf.agreement() >= 0.8, then=_step()),
    "judge_fallback": lambda: (
        sf.Fanout(_PANEL)
        >> sf.Gate(
            when=sf.agreement() >= 0.8,
            then=_step(),
            otherwise=sf.JudgePick("prov/judge", rubric="Pick the best answer."),
        )
    ),
}


def test_a_gate_that_names_a_writer_with_no_writer_call_is_a_similarity_vote_refusal() -> None:
    """WHY: the shared gate reader names the plain vote; the similarity vote's rebuild says its
    own name (ST-S11)."""

    url4 = _url4(_RECIPES["gated"]())
    edited = url4.replace('"otherwise":"abstain"', '"otherwise":"writer"')

    assert edited != url4
    with pytest.raises(ValueError, match=_CANNOT_REBUILD):
        _decode_candidate(edited)


def test_a_combine_spec_with_the_plain_mode_op_is_a_similarity_vote_refusal() -> None:
    url4 = _url4(_RECIPES["plain"]())
    edited = url4.replace('"op":"similarity_mode@1"', '"op":"mode@1"')

    assert edited != url4
    with pytest.raises(ValueError, match=_CANNOT_REBUILD):
        _decode_candidate(edited)


@pytest.mark.parametrize("case", sorted(_RECIPES))
def test_the_step_still_rebuilds_to_the_same_url4(case: str) -> None:
    url4 = _url4(_RECIPES[case]())

    assert _url4(rebuild(url4).value) == url4
