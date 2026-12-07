"""The Case cap leaves a synthesizer room under the smallest host's request limit (OME-1970).

FEATURE (OME-1970 decision 9): a sealed Case may take ``MAX_CASE_BYTES`` with its files inline as
base64. It reaches the gateway by blob reference, and the gateway swaps the files back in, so the
request a host receives is the Case's full size. OpenRouter picks the host, and the smallest
request limit of any host it can pick is Vertex's 30,000,000 bytes (probed 27 Nov 2026 through
OpenRouter: 29,998,330 bytes passed, 30,040,330 refused). A synthesizer's request carries the Case
plus the members' answers, so the Case cap stops 2,000,000 bytes short of that limit.

INVARIANT: the Case cap plus the synthesizer's 2,000,000 bytes is Vertex's limit, and fits the
gateway's own cap on a reference request's resolved size. The gateway's cap is read from its
source with ``ast``, never imported: aigateway is a separate uv project, not installed here (the
approach of ``test_picture_case_limits_fit_the_gateway.py``).
"""

from __future__ import annotations

import ast
from pathlib import Path

from screamingface_engine_inspect.picture_input import MAX_CASE_BYTES, MAX_PDF_BASE64_BYTES

_BLOB_LIMITS: Path = (
    Path(__file__).resolve().parents[4] / "apps/aigateway/src/aigateway/core/blob_limits.py"
)

#: Vertex's request limit, the smallest of any host OpenRouter can pick (27 Nov 2026 probe).
_VERTEX_REQUEST_LIMIT_BYTES: int = 30_000_000
#: What a synthesizer's request adds to the Case: the members' answers, model and parameters.
_SYNTHESIZER_HEADROOM_BYTES: int = 2_000_000


def _gateway_int(name: str) -> int:
    """The integer literal aigateway's ``core/blob_limits.py`` assigns to ``name``."""

    for node in ast.walk(ast.parse(_BLOB_LIMITS.read_text())):
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == name
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, int)
        ):
            return node.value.value
    raise AssertionError(f"{name}: int = <literal> not found in {_BLOB_LIMITS}")


def test_the_case_cap_stops_two_million_bytes_under_vertexs_request_limit() -> None:
    # WHY equal, not at most: decision 9 set the cap from the probe; a smaller cap would hold out
    # Cases every host answers, a larger one would leave the synthesizer under 2,000,000 bytes.
    assert MAX_CASE_BYTES == 28_000_000
    assert MAX_CASE_BYTES + _SYNTHESIZER_HEADROOM_BYTES == _VERTEX_REQUEST_LIMIT_BYTES


def test_a_synthesizer_call_on_a_case_at_the_cap_fits_the_gateways_resolved_request_cap() -> None:
    # STORY: a Case of 28,000,000 bytes and five members' answers resolve to under 30,000,000
    # bytes at the gateway, so the gateway passes the synthesizer's call instead of a 413.
    resolved_cap: int = _gateway_int("DEFAULT_RESOLVED_REQUEST_MAX_BYTES")

    assert MAX_CASE_BYTES + _SYNTHESIZER_HEADROOM_BYTES <= resolved_cap


def test_the_importers_pdf_floor_is_the_gateways_upload_cap_as_base64() -> None:
    # INVARIANT: a PDF the importer seals is one the gateway's upload route accepts. The
    # importer counts base64 text and the gateway counts file bytes, 4 letters per 3 bytes:
    # 15,000,000 bytes of file → 20,000,000 of base64. Raising one alone would seal PDFs that
    # every call then loses at upload.
    upload_cap: int = _gateway_int("MAX_BLOB_UPLOAD_BYTES")

    assert MAX_PDF_BASE64_BYTES == 4 * -(-upload_cap // 3)
