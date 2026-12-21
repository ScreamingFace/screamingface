"""The Engine declares similarity_mismatch (OME-2183 OP-20).

A similarity result that does not match the voters of a similarity_vote step. A separate module
(append-only gate).
"""

from __future__ import annotations

from screamingface_engine.benchmarks.contract import (
    DECLARED_FAILURE_CODES,
    is_declared_failure_code,
)


def test_similarity_mismatch_is_declared() -> None:
    assert "similarity_mismatch" in DECLARED_FAILURE_CODES
    assert is_declared_failure_code("similarity_mismatch")


def test_similarity_mismatch_port_carries_the_declared_code() -> None:
    from screamingface_engine.combine.ports import SimilarityMismatch

    assert SimilarityMismatch.code == "similarity_mismatch"
