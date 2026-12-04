"""The inline path keeps its own lower Case cap, under the gateway's body cap (OME-1271, OME-1970).

FEATURE: the cap follows the path (spec 2026-11-11 §5.6). A sealed Case may take
``MAX_CASE_BYTES`` (28,000,000) and travels by blob reference, a few hundred bytes per file. With
blob references off, every Candidate call carries the whole Case, pictures inline, and the gateway
refuses a request body over its cap with a permanent 413 before any upstream spend (OME-1542). So
run admission refuses an inline run's Case over ``INLINE_CASE_LIMIT_BYTES`` (OME-1970 decision 8).
INVARIANT: the inline cap plus the request headroom is at most the gateway's default body cap, and
that cap is below the sealed Case cap, so the inline path keeps a cap of its own.

The gateway's cap is read from its source with ``ast``, never imported: aigateway is a separate
uv project and is not installed here (the approach of ``test_data_uri_matches_aigateway.py``).
"""

from __future__ import annotations

import ast
import operator
from pathlib import Path

from screamingface_engine.benchmarks.picture_admission import INLINE_CASE_LIMIT_BYTES
from screamingface_engine_inspect.picture_input import MAX_CASE_BYTES

_REPO_ROOT = Path(__file__).resolve().parents[4]
_GATEWAY_CONFIG = _REPO_ROOT / "apps/aigateway/src/aigateway/config.py"

# WHY 256 KiB: what a request carries besides the Case (model, parameters, the JSON around the
# messages, and a Fusion synthesizer's member answers, which ride beside the same pictures).
# A synthesizer's text is the Case's text without the base64 plus five members' answers, tens
# of KB in the Benchmarks run so far.
# AIDEV-NOTE: where this guess bites: an inline Case near the inline cap whose members write long
# answers would get a permanent 413 on its synthesizer call. The largest real Case is 5.21 MB
# (TableQA).
_REQUEST_HEADROOM_BYTES = 256 * 1024

_OPERATORS = {ast.Mult: operator.mul, ast.Add: operator.add}


def _number(node: ast.expr) -> int:
    """The value of an integer literal or a product or sum of them, e.g. ``8 * 1024 * 1024``."""

    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
        return _OPERATORS[type(node.op)](_number(node.left), _number(node.right))
    raise AssertionError(f"not an integer expression: {ast.dump(node)}")


def _gateway_body_cap() -> int:
    """The ``default=`` of the gateway's ``max_request_bytes`` setting, from its source."""

    for node in ast.walk(ast.parse(_GATEWAY_CONFIG.read_text())):
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "max_request_bytes"
            and isinstance(node.value, ast.Call)
        ):
            for keyword in node.value.keywords:
                if keyword.arg == "default":
                    return _number(keyword.value)
    raise AssertionError(f"max_request_bytes = Field(default=...) not found in {_GATEWAY_CONFIG}")


def test_the_inline_path_keeps_a_lower_case_cap_that_fits_the_gateways_body_cap() -> None:
    # STORY: an inline run of a 20 MB sealed Case is refused at admission by name, instead of a
    # 413 on every call; the same Case by reference is a few hundred bytes per file.
    assert INLINE_CASE_LIMIT_BYTES + _REQUEST_HEADROOM_BYTES <= _gateway_body_cap() < MAX_CASE_BYTES
