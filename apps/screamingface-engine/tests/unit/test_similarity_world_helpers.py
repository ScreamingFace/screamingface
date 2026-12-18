"""Three world helpers the similarity route uses (OME-2183, plan units 3 and 4).

FEATURE: a priced usage report for a call that is not a chat call (`report_priced_call`), and the
frozen copy's tool-result helpers under public names (`frozen_tool_results`, `capture_tool_result`).
No behavior of an existing caller changes; these tests pin the new names and the new report.

STORY: as an operator, the similarity call's embedding cost is in the run total, so the total stays
priced (ans:Q24).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx
import pytest
from combine_similarity_support import SIMILARITY_MODEL
from similarity_stub_server import capture_usage, failing_gateway

from screamingface_engine.capture_outcomes import capture_outcomes
from screamingface_engine.request_scope import RequestScope
from screamingface_engine.world import gateway_transport
from screamingface_engine.world.connector import frozen_tool_results
from screamingface_engine.world.web_tools import (
    FrozenToolResults,
    capture_tool_result,
)


@pytest.fixture
def usage(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    # WHY a local fixture: ruff F811 flags an imported fixture used as a parameter.
    return capture_usage(monkeypatch)


def test_a_priced_call_reports_its_tokens_and_cost(usage: list[dict[str, Any]]) -> None:
    """FEATURE: one record with the token count and the cost the caller computed (Q24).

    INVARIANT: output tokens and image tokens are zero and unset: a call that is not a chat call
    has no output and no image part.
    """
    gateway_transport.report_priced_call("embeddings", SIMILARITY_MODEL, 1500, Decimal("0.00003"))

    assert usage == [
        {
            "provider": "embeddings",
            "model": SIMILARITY_MODEL,
            "input_tokens": 1500,
            "output_tokens": 0,
            "cost_usd": Decimal("0.00003"),
            "image_and_file_tokens": None,
        }
    ]


def test_an_unknown_token_count_reports_zero_tokens(usage: list[dict[str, Any]]) -> None:
    """WHY 0 for an unknown count: the sink requires an int (OME-1770, as in `_report_usage`).
    The cost is kept, so the run total stays priced."""
    gateway_transport.report_priced_call("embeddings", SIMILARITY_MODEL, None, Decimal("0.00075"))

    assert len(usage) == 1
    assert usage[0]["input_tokens"] == 0
    assert usage[0]["cost_usd"] == Decimal("0.00075")


def test_no_sink_reports_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A call outside a run has no usage sink: the helper returns without an error."""
    monkeypatch.setattr(gateway_transport, "current_usage_sink", lambda: None)

    gateway_transport.report_priced_call("embeddings", SIMILARITY_MODEL, 10, Decimal("0"))


@pytest.mark.asyncio
async def test_frozen_tool_results_is_public() -> None:
    """FEATURE (OME-2183): the similarity route reads the same frozen-copy routes by this name.

    INVARIANT: a run with no copy to capture into and no copy to replay gets no routes.
    """
    gateway = failing_gateway()
    try:
        assert frozen_tool_results(gateway, {}, RequestScope(origin="run")) is None

        replay = frozen_tool_results(
            gateway, {}, RequestScope(origin="run", replay_frozen_copy="copy-1")
        )
    finally:
        await gateway.aclose()

    assert isinstance(replay, FrozenToolResults)
    assert replay.replay is True
    assert replay.copy_id == "copy-1"


@pytest.mark.asyncio
async def test_capture_tool_result_is_public() -> None:
    """FEATURE (OME-2183): the similarity route stores its result through this name.

    INVARIANT: a stored result records one tool outcome with status "stored".
    """
    client = httpx.AsyncClient(
        base_url="http://aigateway.test",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"outcome": "stored"})
        ),
    )
    frozen = FrozenToolResults(client, {}, "copy-1", replay=False)
    try:
        with capture_outcomes() as tally:
            await capture_tool_result(
                frozen, {"tool": "t", "arguments": {}}, "d" * 64, "result", "", 0, None
            )
    finally:
        await client.aclose()

    assert len(tally.outcomes) == 1
    assert tally.outcomes[0].lane == "tool"
    assert tally.outcomes[0].status == "stored"
