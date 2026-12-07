"""Selected subset members keep coherent attempt evidence before FLOOR."""

from __future__ import annotations

import asyncio

import pytest
from router_subset_support import chat_models, gateway, router_records, run_direct
from routing_support import MODELS

from screamingface_engine.world import attempt_facts, connector
from url4.core.errors import ResolutionError


def test_selected_member_answer_without_fact_refuses_before_synthesis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = attempt_facts.record_attempt_fact

    def suppress_member_fact(fact) -> None:
        if fact.binding != "model_2":
            original(fact)

    monkeypatch.setattr(attempt_facts, "record_attempt_fact", suppress_member_fact)
    upstream = gateway()

    value, calls = asyncio.run(run_direct(upstream, "router_subset_ga_all"))

    assert isinstance(value, ResolutionError) and value.code == "benchmark_contract_error"
    assert chat_models(upstream) == [MODELS["general"], MODELS["code"], MODELS["math"]]
    assert router_records(calls) == []


def test_pre_attempt_selected_member_keeps_count_without_inventing_branch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = connector._attachment_parts

    async def fail_member_before_attempt(request):
        if request.params.get("binding") == "model_2":
            raise ResolutionError("local refusal", code="aigateway_http_503", permanent=False)
        return await original(request)

    monkeypatch.setattr(connector, "_attachment_parts", fail_member_before_attempt)
    upstream = gateway()

    value, calls = asyncio.run(run_direct(upstream, "router_subset_ga_all"))

    [record] = router_records(calls)
    document = record.document()
    assert isinstance(value, ResolutionError) and value.code == "aigateway_http_503"
    assert document["quorum"] == {"floor": 2, "selected": 2, "answered": 1}
    assert [branch["index"] for branch in document["branches"]] == [2]
    assert document["failure"] == {"phase": "synthesize", "code": "aigateway_http_503"}
