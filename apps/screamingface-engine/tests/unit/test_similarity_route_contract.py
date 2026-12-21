"""The contracts of the similarity route result with its readers (OME-2183 unit 3).

FEATURE: OME-2183 unit 3, PRD similarity-call section 7. The readers of one similarity call are the
combine operator (SC-9: the same voters and digests), the operation record and the run total
(SC-10, SC-13, SC-31, SC-32, SC-34, L3: the cost is never null) and the Budget (SC-18).
STORY: as a Candidate with a similarity vote, the result of the similarity source is the input of
the combine step of the same context, and its cost reaches the report and the Budget.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import pytest
from combine_similarity_support import (
    SIMILARITY_MODEL,
    similarity_context,
    similarity_intent,
    similarity_spec,
    step,
)
from combine_support import context_text, run, spec_text
from similarity_stub_server import (
    OUTPUTS,
    ScriptedEmbeddingClient,
    call_route,
    capture_usage,
    failed_call,
    similarity_endpoint,
    stub_vector,
)

from screamingface_engine.benchmarks.operation_outputs import attribute_operation_outputs
from screamingface_engine.budget import CallCharge
from screamingface_engine.combine.builtins import BUILTIN_OPERATORS
from screamingface_engine.combine.similarity import parse_similarity_result
from screamingface_engine.operation_accounting import SignalAccounting
from screamingface_engine.world.embedding_client import EMBEDDING_BAD_RESPONSE, EmbeddingReply
from screamingface_engine.world.similarity import SIMILARITY_ROUTE
from url4 import RelExpr, Text, expr, render, src, text

PRICE = Decimal("0.02")


def _reply(
    texts: Sequence[str], *, prompt_tokens: int | None = 3, cost: Decimal | None = None
) -> EmbeddingReply:
    return EmbeddingReply(
        vectors=tuple(tuple(stub_vector(value)) for value in texts),
        prompt_tokens=prompt_tokens,
        cost=cost,
        attempts=1,
        latency_ms=7,
    )


@pytest.fixture
def usage(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    # WHY a local fixture: ruff F811 flags an imported fixture used as a parameter.
    return capture_usage(monkeypatch)


# --- SC-9: the combine operator reads the same voters ---------------------------------------------


async def _members_of_both(
    outputs: Sequence[str], intent: str, spec: str
) -> tuple[tuple[str, ...], list[str]]:
    result, _ = await call_route(
        similarity_endpoint(ScriptedEmbeddingClient()), outputs, intent=intent
    )

    outcome = run(spec, similarity_context(outputs, result), registry=BUILTIN_OPERATORS)

    assert outcome.evidence.similarity is not None
    return parse_similarity_result(result).members, outcome.evidence.similarity.members


@pytest.mark.asyncio
async def test_the_route_and_the_combine_call_read_the_same_voters() -> None:
    # WHY a blank member: whole@1 refuses it, so member_4 fails; it is in neither member list.
    outputs = (*OUTPUTS, "   ")

    route, combine = await _members_of_both(
        outputs, similarity_intent(4), spec_text(similarity_spec(4))
    )

    assert list(route) == combine == ["member_1", "member_2", "member_3"]


@pytest.mark.asyncio
async def test_the_same_normalize_step_gives_the_same_digests() -> None:
    """The route embeds the normalized texts; the combine call checks their digests."""
    outputs = ("  Paris. ", "PARIS", "Lyon", "   ")
    normalize = step("text@1")

    route, combine = await _members_of_both(
        outputs,
        similarity_intent(4, normalize=normalize),
        spec_text(similarity_spec(4, normalize=normalize)),
    )

    assert list(route) == combine == ["member_1", "member_2", "member_3"]


# --- SC-10, SC-13, SC-31, SC-32, SC-34, L3: the cost ---------------------------------------------


@pytest.mark.asyncio
async def test_the_same_text_makes_no_call_and_costs_zero(usage: list[dict[str, Any]]) -> None:
    """SC-S5: exact agreement stays free; the operation still has a priced accounting record."""
    client = ScriptedEmbeddingClient()

    result, calls = await call_route(similarity_endpoint(client), ("Paris",) * 3)

    assert client.calls == []
    parsed = parse_similarity_result(result)
    assert parsed.matrix == ((1.0, 1.0, 1.0),) * 3
    assert parsed.dimensions is None
    assert (parsed.input_tokens, parsed.cost_usd) == (0, "0")
    [call] = calls
    assert call.accounting is not None
    assert call.accounting.provider == "embeddings"
    assert call.accounting.usage.cost_usd == "0"
    assert call.accounting.usage.input_tokens == 0
    assert call.accounting.provider_attempts == 0
    assert call.signal_accounting == SignalAccounting(
        cost_usd=0.0, latency_ms=0.0, tokens_in=0.0, tokens_out=0.0
    )
    assert usage == []


@pytest.mark.asyncio
async def test_the_price_and_the_token_count_give_the_cost(usage: list[dict[str, Any]]) -> None:
    """SC-S2: no reply cost, the price 0.02 and 1500 tokens give "0.00003" (exact decimals)."""
    client = ScriptedEmbeddingClient(_reply(OUTPUTS, prompt_tokens=1500))

    result, calls = await call_route(similarity_endpoint(client, PRICE), OUTPUTS)

    [call] = calls
    accounting = call.accounting
    assert accounting is not None
    assert (accounting.provider, accounting.request_model) == ("embeddings", SIMILARITY_MODEL)
    assert accounting.response_model is None
    assert (accounting.usage.input_tokens, accounting.usage.output_tokens) == (1500, 0)
    assert accounting.usage.cost_usd == "0.00003"
    assert (accounting.cache.bypasses, accounting.cache.hits) == (1, 0)
    assert (accounting.provider_attempts, accounting.provider_latency_ms) == (1, 7)
    assert call.signal_accounting == SignalAccounting(
        cost_usd=0.00003, latency_ms=7.0, tokens_in=1500.0, tokens_out=0.0
    )
    assert call.finish_reason == "stop"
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
    assert parse_similarity_result(result).cost_usd == "0.00003"


@pytest.mark.parametrize(
    ("price", "reply_cost", "expected"),
    [
        # SC-S24: no reply cost and no price: "0", never null, so each sum gives a number.
        pytest.param(None, None, "0", id="no-cost-no-price"),
        # SC-S27: the reply cost is used and the price value is not.
        pytest.param(PRICE, Decimal("0.000225"), "0.000225", id="reply-cost-wins"),
        # L3: OpenRouter writes 7.5e-7; the Engine writes plain decimal text.
        pytest.param(None, Decimal("7.5E-7"), "0.00000075", id="exponent-form"),
    ],
)
@pytest.mark.asyncio
async def test_the_cost_text_of_a_call(
    price: Decimal | None, reply_cost: Decimal | None, expected: str
) -> None:
    client = ScriptedEmbeddingClient(_reply(OUTPUTS, prompt_tokens=1500, cost=reply_cost))

    result, calls = await call_route(similarity_endpoint(client, price), OUTPUTS)

    assert calls[0].accounting is not None
    assert calls[0].accounting.usage.cost_usd == expected
    assert f'"cost_usd":"{expected}"' in result


@pytest.mark.asyncio
async def test_a_price_with_no_reply_cost_and_no_token_count_is_a_bad_response(
    usage: list[dict[str, Any]],
) -> None:
    """SC-S25: the Engine cannot compute the cost, and it does not report zero for it."""
    client = ScriptedEmbeddingClient(_reply(OUTPUTS, prompt_tokens=None))

    error, calls = await failed_call(similarity_endpoint(client, PRICE), OUTPUTS)

    assert (error.code, error.permanent) == (EMBEDDING_BAD_RESPONSE, True)
    assert calls == []
    assert usage == []


@pytest.mark.asyncio
async def test_no_price_accepts_a_reply_with_no_cost_and_no_token_count(
    usage: list[dict[str, Any]],
) -> None:
    """SC-S25: with no price the token count is null and the cost is "0"."""
    client = ScriptedEmbeddingClient(_reply(OUTPUTS, prompt_tokens=None))

    result, calls = await call_route(similarity_endpoint(client), OUTPUTS)

    parsed = parse_similarity_result(result)
    assert (parsed.input_tokens, parsed.cost_usd) == (None, "0")
    assert calls[0].accounting is not None
    assert calls[0].accounting.usage.input_tokens is None
    assert calls[0].accounting.usage.cost_usd == "0"
    assert calls[0].signal_accounting is not None
    assert calls[0].signal_accounting.tokens_in is None
    assert [record["cost_usd"] for record in usage] == [Decimal(0)]


# --- SC-18: a Budget charge ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_budget_gets_one_charge_and_a_zero_cost_is_not_unpriced() -> None:
    """SC-S18: one charge with the cost and the tokens; cost zero is a charge of zero."""
    client = ScriptedEmbeddingClient(_reply(OUTPUTS, prompt_tokens=3, cost=Decimal("0")))
    context, intent = context_text(list(OUTPUTS)), similarity_intent(3)

    _, calls = await call_route(similarity_endpoint(client), OUTPUTS)

    expression = render(
        expr(
            src(text(context), name="ctx", weight=0.0),
            src(
                RelExpr(
                    path=SIMILARITY_ROUTE,
                    context="$ctx",
                    intent=Text(intent),
                    params=(("binding", "similarity_1"),),
                ),
                name="similarity_1",
                weight=0.0,
            ),
            intent=Text("$similarity_1"),
        )
    )
    operations = attribute_operation_outputs(expression, calls, charged=True)
    assert operations is not None
    [operation] = [op for op in operations if op.operation_id == "op_similarity_1"]
    assert operation.charges == [CallCharge(usd=0.0, tokens=3.0)]
