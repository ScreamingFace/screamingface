"""The SDK declares ``x.blob_unknown`` as a failure code (OME-1970 PR 8, decision 5).

The SDK half of the Engine's new code: a Case whose file the gateway lost even after an upload
anew reads back from a Report by that name. A separate module (append-only gate).
"""

from __future__ import annotations

from screamingface._report_primitives import (
    DECLARED_FAILURE_CODES,
    Failure,
    is_declared_failure_code,
)


def test_x_blob_unknown_is_a_declared_sdk_code() -> None:
    assert "x.blob_unknown" in DECLARED_FAILURE_CODES
    assert is_declared_failure_code("x.blob_unknown")
    assert Failure(stage="candidate", code="x.blob_unknown", message="m").code == "x.blob_unknown"
