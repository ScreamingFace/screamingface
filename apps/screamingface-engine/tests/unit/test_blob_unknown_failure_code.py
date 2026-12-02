"""``x.blob_unknown`` is a declared failure code a Case report keeps as itself (OME-1970 PR 8).

FEATURE (decision 5): a call whose Case file the gateway lost even after the Engine uploaded it
again fails as ``x.blob_unknown``. The code is declared in the Engine's vocabulary (the SDK keeps
its copy; the conformance tests bind the two), so a report names it instead of folding it into
``upstream_error``. A separate module (append-only gate).
"""

from __future__ import annotations

from screamingface_engine.benchmarks.aggregation import public_error
from screamingface_engine.benchmarks.contract import (
    DECLARED_FAILURE_CODES,
    is_declared_failure_code,
)
from screamingface_engine.world.case_file_refs import BLOB_UNKNOWN


def test_x_blob_unknown_is_declared_and_reaches_a_report_as_itself() -> None:
    assert BLOB_UNKNOWN == "x.blob_unknown"
    assert BLOB_UNKNOWN in DECLARED_FAILURE_CODES
    assert is_declared_failure_code(BLOB_UNKNOWN)
    # The fields the Runner's terminal error carries for the connector's raise (permanent=False).
    published = public_error(
        {"code": BLOB_UNKNOWN, "message": "the gateway no longer holds", "permanent": False},
        default_code="case_execution_failed",
        default_message="withheld",
    )
    assert (published.code, published.source_code, published.retryable) == (
        "x.blob_unknown",
        None,
        True,
    )
