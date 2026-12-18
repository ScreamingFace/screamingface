"""The SDK declares the seven similarity call codes (OME-2183 unit 3, SC-23).

FEATURE: a similarity_vote step whose similarity call fails reads back from a Report by one of
seven codes. STORY: the SDK copy of the Engine vocabulary must match it. A separate module
(append-only gate).
"""

from __future__ import annotations

import pytest

from screamingface._report_primitives import (
    DECLARED_FAILURE_CODES,
    Failure,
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
def test_each_similarity_call_code_is_a_declared_sdk_code(code: str) -> None:
    assert code in DECLARED_FAILURE_CODES
    assert is_declared_failure_code(code)
    failure = Failure(stage="candidate", code=code, message="m")
    assert failure.code == code
