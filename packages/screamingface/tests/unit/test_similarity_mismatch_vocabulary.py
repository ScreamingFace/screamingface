"""The SDK declares `similarity_mismatch` as a failure code (OME-2183 OP-20).

The SDK half of the Engine's similarity vote code: a similarity_vote step whose similarity result
does not match its voters reads back from a Report by that name. A separate module (append-only
gate).
"""

from __future__ import annotations

from screamingface._report_primitives import (
    DECLARED_FAILURE_CODES,
    Failure,
    is_declared_failure_code,
)


def test_similarity_mismatch_is_a_declared_sdk_code() -> None:
    assert "similarity_mismatch" in DECLARED_FAILURE_CODES
    assert is_declared_failure_code("similarity_mismatch")
    failure = Failure(stage="candidate", code="similarity_mismatch", message="m")
    assert failure.code == "similarity_mismatch"
