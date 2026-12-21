"""The SDK decodes the similarity evidence the real Engine writes (OME-2183, C8; RD-4, RD-11).

The Engine's own test builds `similarity_evidence_cases.json` from the real combine core and pins
it. This test only READS that file. It is a contract fixture, not an oracle: the SDK must decode
every entry strictly and write it back unchanged.

A missing file FAILS when the Engine app is present; the test is skipped only when the Engine app
directory is absent (an installed run).
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from _combine_contract import COMBINE_CONTRACT, requires_engine_app

from screamingface._evaluation.combine_evidence import decode_combine_evidence
from screamingface.combine_evidence import CombineEvidence, CombineSimilarity

_CASES = COMBINE_CONTRACT / "similarity_evidence_cases.json"
_EXPECTED_NAMES = ("similarity_vote", "similarity_vote_failed_member")


def _cases() -> dict[str, Any]:
    assert _CASES.is_file(), f"missing Engine contract fixture {_CASES}"
    return json.loads(_CASES.read_text(encoding="utf-8"))


@requires_engine_app
def test_the_engine_similarity_fixture_holds_the_two_scenarios() -> None:
    assert tuple(_cases()) == _EXPECTED_NAMES


@requires_engine_app
@pytest.mark.parametrize("name", _EXPECTED_NAMES)
def test_sdk_decodes_the_similarity_contract_cases(name: str) -> None:
    wire = _cases()[name]

    decoded = decode_combine_evidence(wire, f"Engine evidence {name}")

    assert isinstance(decoded, CombineEvidence)
    assert "similarity" in wire
    assert decoded.to_dict() == wire


@requires_engine_app
def test_sdk_reads_the_fixture_numbers() -> None:
    decoded = decode_combine_evidence(_cases()["similarity_vote"], "Engine evidence")

    assert isinstance(decoded, CombineEvidence)
    assert decoded.similarity == CombineSimilarity(
        model="text-embedding-3-small",
        dimensions=1536,
        threshold=0.85,
        members=("member_1", "member_2", "member_3"),
        matrix=((1.0, 0.93, 0.41), (0.93, 1.0, 0.38), (0.41, 0.38, 1.0)),
        groups=(("member_1", "member_2"), ("member_3",)),
        min=0.38,
        mean=0.5733333333333334,
    )


@requires_engine_app
def test_sdk_reads_the_failed_member_fixture_numbers() -> None:
    decoded = decode_combine_evidence(_cases()["similarity_vote_failed_member"], "Engine evidence")

    assert isinstance(decoded, CombineEvidence)
    assert decoded.similarity is not None
    assert decoded.similarity.min == 0.0
    assert decoded.similarity.mean == 0.31
    assert decoded.similarity.members == ("member_1", "member_2")
