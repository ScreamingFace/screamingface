"""Shared values of the similarity vote tests (OME-2183).

FEATURE: similarity vote PRD (docs/spec/2026-12-14-similarity-vote/prd/similarity-vote-step.md):
the step, its url4 and the Combine display read the same Engine evidence cases and the same
member panel, so their values live here once.
"""

from __future__ import annotations

import json
from typing import Any

from _combine_contract import read_contract

import screamingface as sf
from screamingface._evaluation.combine_evidence import decode_combine_evidence
from screamingface.combine_evidence import CombineEvidence

EMBEDDING_MODEL = "google/gemini-embedding-001"
PANEL = ["prov/a", "prov/b", "prov/c"]


def step(**options: Any) -> sf.SimilarityVote:
    return sf.SimilarityVote(embedding_model=EMBEDDING_MODEL, threshold=0.85, **options)


def similarity_wire(name: str = "similarity_vote") -> dict[str, Any]:
    """One Engine similarity evidence case, read fresh so a test may change its copy."""

    wire: dict[str, Any] = json.loads(read_contract("similarity_evidence_cases.json"))[name]
    return wire


def similarity_evidence(wire: dict[str, Any]) -> CombineEvidence:
    value = decode_combine_evidence(wire, "Engine similarity evidence")
    assert value is not None  # WHY: pyright narrows it
    return value


# WHY a second home: tests/test_combine_case_pane.py keeps its own copy (append-only tests).
CMB_N = "<span class='sf-cmb__n' title='{title}'>{text}</span>"
CMB_NA = "<span class='sf-cmb__na' title='{title}'>—</span>"
