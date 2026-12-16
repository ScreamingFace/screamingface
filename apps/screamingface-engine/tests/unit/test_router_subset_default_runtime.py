"""The selected Model subset with an authored default (GD): approved rows and its closed slot."""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from typing import Any

import pytest
from router_subset_support import (
    chat_models,
    expected_gb_gd,
    fixture,
    gateway,
    router_records,
    run_direct,
    run_inline,
    run_source,
    writer_outputs,
)
from routing_support import MODELS, PUBLIC

from url4.core.errors import ResolutionError

GD = "router_subset_gd_default"
# WHY: the GD default Model shares the synthesizer's public route, so the oracle's `default` and
# `writer` posts both land on PUBLIC, and only a call's binding tells the two apart.
_ROUTES = {"default": PUBLIC, "writer": PUBLIC}
_GD_ROWS = (
    "GD-selected",
    "GD-default",
    "GD-default-empty",
    "GD-default-failed",
    "GD-no-selection-ga",
    "GD-no-selection-ga-empty",
    "GD-no-selection-gb",
)
# A writer defect JOIN must catch: the default slot gated on `panel`, which OPEN takes for every
# selected subset, so the default call runs beside the panel.
_DEFAULT_GATE = "open($router_1_decide)!'default'"
_PANEL_GATE = "open($router_1_decide)!'panel'"


def _completed(calls: list[Any]) -> set[str]:
    """The bindings with a terminal reply; a failed call shows in the Gateway posts only."""
    return {value for call in calls for key, value in call.params if key == "binding"}


@pytest.mark.parametrize("row", _GD_ROWS)
def test_approved_gd_rows_are_published_exactly(row: str) -> None:
    found = expected_gb_gd(row)
    injection, wanted = found["injection"], found["expected"]
    upstream = gateway(
        injection["selector_reply"],
        injection.get("members", {}),
        injection.get("writer", injection.get("default", "unused")),
    )

    value, calls = asyncio.run(run_direct(upstream, found["fixture"].removesuffix(".url4")))

    [record] = router_records(calls)
    assert record.document() == json.loads(wanted["record"])
    if "error" in wanted["result"]:
        assert isinstance(value, ResolutionError)
        assert {"code": value.code, "permanent": value.permanent} == wanted["result"]["error"]
    else:
        assert value == wanted["result"]["value"]
    posts = wanted["gateway_chat_posts"]
    assert Counter(chat_models(upstream)) == Counter(
        {_ROUTES.get(label, MODELS.get(label)): count for label, count in posts.items()}
    )
    outcomes = wanted["outcomes"]
    answered = {binding for binding, found in outcomes.items() if found and found[0] == "answered"}
    assert _completed(calls) & outcomes.keys() == answered


def test_inline_selected_subset_with_default_answers_without_the_default() -> None:
    upstream = gateway()

    value, accounting, calls = asyncio.run(run_inline(upstream, fixture(GD)))

    assert isinstance(value, str)
    document = json.loads(value)
    assert (document["contract"], document["status"], document["answer"]) == (
        "router-answer.v1",
        "answered",
        "written",
    )
    record = expected_gb_gd("GD-selected")["expected"]["record"]
    assert document["decision"] == json.loads(record)
    assert router_records(calls) == []  # C13 keeps its one JOIN record in an isolated capture.
    assert [entry.accounting and entry.accounting.request_model for entry in accounting] == [
        MODELS["general"],
        MODELS["code"],
        MODELS["math"],
        PUBLIC,
    ]
    # INVARIANT: the one PUBLIC post is the synthesis of the panel; the default never ran.
    assert writer_outputs(upstream) == "member_2: 4\nmember_3: x = 2"


def test_selected_member_failure_fails_at_synthesize_without_the_default() -> None:
    upstream = gateway(members={"code": "4", "math": 403})

    value, calls = asyncio.run(run_direct(upstream, GD))

    [record] = router_records(calls)
    assert isinstance(value, ResolutionError)
    assert (value.code, value.permanent) == ("aigateway_http_403", True)
    # INVARIANT (C4, C6): a member failure is never a reason to take the default.
    assert chat_models(upstream) == [MODELS["general"], MODELS["code"], MODELS["math"]]
    assert "model_4" not in _completed(calls)
    document = record.document()
    assert (document["outcome"], document["status"]) == ("selected", "failed")
    assert document["quorum"] == {"floor": 2, "selected": 2, "answered": 1}
    assert document["synthesis"] is None
    assert document["failure"] == {"phase": "synthesize", "code": "aigateway_http_403"}
    assert [branch["role"] for branch in document["branches"]] == ["candidate", "candidate"]


@pytest.mark.parametrize(
    "members",
    [{"code": "4", "math": "x = 2"}, {"code": "4", "math": 403}],
    ids=["selected", "member-failed"],
)
def test_a_default_opened_beside_a_selected_panel_refuses_without_record(
    members: dict[str, str | int],
) -> None:
    source = fixture(GD)
    assert source.count(_DEFAULT_GATE) == 1
    upstream = gateway(members=members)

    value, calls = asyncio.run(run_source(upstream, source.replace(_DEFAULT_GATE, _PANEL_GATE)))

    assert isinstance(value, ResolutionError)
    assert (value.code, value.permanent) == ("benchmark_contract_error", True)
    assert "model_4" in _completed(calls)  # the defect really ran the default
    assert router_records(calls) == []


def test_a_join_without_its_default_slot_refuses_without_record() -> None:
    source = fixture(GD)
    slot = ", d: '$router_1_d'})"
    assert source.count(slot) == 1
    upstream = gateway()

    value, calls = asyncio.run(run_source(upstream, source.replace(slot, "})")))

    assert isinstance(value, ResolutionError)
    assert (value.code, value.permanent) == ("benchmark_contract_error", True)
    assert router_records(calls) == []


_SPEC = '\'{"schema":"screamingface.router-spec.v1"'


def _gd_with_quorum(quorum: int | str) -> str:
    """GD with another quorum and its revision recomputed, so ADMIT still accepts the spec."""
    from screamingface_engine.router_definition import definition_revision

    source = fixture(GD)
    start = source.index(_SPEC) + 1
    envelope, end = json.JSONDecoder().raw_decode(source, start)
    envelope["definition"]["quorum"] = quorum
    envelope["revision"] = definition_revision(envelope["definition"])
    spec = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    return source[:start] + spec + source[end:]


def test_the_quorum_rewrite_keeps_every_other_byte() -> None:
    assert _gd_with_quorum("all") == fixture(GD)


@pytest.mark.parametrize("quorum", [1, 2])
@pytest.mark.parametrize(
    "members",
    [{"code": "4", "math": "x = 2"}, {"code": "4", "math": 403}],
    ids=["selected", "member-failed"],
)
def test_a_numeric_quorum_with_a_default_keeps_the_floor_refusal(
    quorum: int, members: dict[str, str | int]
) -> None:
    # INVARIANT (approved slice): only `quorum: all` lifts the hold on an authored default; a
    # numeric quorum beside a default is still refused at FLOOR, before synthesis or the default.
    upstream = gateway(members=members)

    value, calls = asyncio.run(run_source(upstream, _gd_with_quorum(quorum)))

    assert isinstance(value, ResolutionError)
    assert (value.code, value.permanent) == ("benchmark_contract_error", True)
    assert chat_models(upstream) == [MODELS["general"], MODELS["code"], MODELS["math"]]
    assert not {"synthesis_1", "model_4"} & _completed(calls)
    assert router_records(calls) == []
