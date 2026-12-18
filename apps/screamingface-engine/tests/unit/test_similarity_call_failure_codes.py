"""The Engine declares the seven similarity call codes (OME-2183 unit 3, SC-23).

FEATURE: the similarity call of a similarity_vote step fails with one of seven declared codes.
STORY: an operator reads the failure code of a similarity call in a Report, so each code must be
declared before the route can raise it. A separate module (append-only gate).
"""

from __future__ import annotations

import pytest

from screamingface_engine.benchmarks.contract import (
    DECLARED_FAILURE_CODES,
    is_declared_failure_code,
)

_CODES = (
    "embedding_unavailable",
    "embedding_input_too_long",
    "embedding_too_many_inputs",
    "embedding_refused",
    "embedding_model_unknown",
    "embedding_bad_response",
    "similarity_unsupported",
)


@pytest.mark.parametrize("code", _CODES)
def test_each_similarity_call_code_is_declared(code: str) -> None:
    assert code in DECLARED_FAILURE_CODES
    assert is_declared_failure_code(code)
