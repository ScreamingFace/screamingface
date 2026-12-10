"""The approved standalone Vote Router golden (GB rows) through the real Engine world.

FEATURE: Router Recipe extension, the standalone Vote slice: ``select="all"``, an ``sf.Vote``
synthesizer, a numeric quorum and no default (C4, C5, C13).
STORY: as a benchmark reader, a Vote Router leaves one record whose synthesis is the combine
call's own ending: answered, abstained with the evidence's reason, or failed with its code.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Callable
from typing import Any

import pytest
from router_subset_support import (
    expected_gb_gd,
    fixture,
    router_records,
    run_direct,
    run_inline,
    run_source,
)
from router_vote_support import (
    GB,
    at_positions,
    combine_spec,
    combine_view,
    gb_gateway,
    gb_with,
    positions,
    probe,
    role_gateway,
    without_last_line,
)

from screamingface_engine.combine.endpoint import COMBINE_ROUTE
from screamingface_engine.router_decision import RouterDecision, parse_router_decision
from screamingface_engine.world.router_floor import panel_value
from screamingface_engine.world.router_steps import compact_json
from url4.core.errors import ResolutionError

ROWS = ("GB+", "GB-gap", "GB-gap-unselected", "GB-tie", "GB-floor", "GB-abstain", "GB-fail")
CONTRACT = ("benchmark_contract_error", True)


def _refused(value: object) -> bool:
    return isinstance(value, ResolutionError) and (value.code, value.permanent) == CONTRACT


def _published_as_the_oracle(record: RouterDecision, wanted: dict[str, Any]) -> None:
    published = compact_json(record.document())
    assert published == wanted["record"]
    assert hashlib.sha256(published.encode()).hexdigest() == wanted["record_sha256"]
    # INVARIANT (C5): the lockstep Engine reader accepts the very record JOIN published.
    assert parse_router_decision(published).status == json.loads(published)["status"]


@pytest.mark.parametrize("row", ROWS)
def test_gb_row_matches_the_frozen_oracle(row: str, monkeypatch: pytest.MonkeyPatch) -> None:
    case = expected_gb_gd(row)
    wanted = case["expected"]
    found = probe(monkeypatch)
    if "combine_error" in case["injection"]:
        without_last_line(monkeypatch)
    upstream = gb_gateway(row)

    value, calls = asyncio.run(run_direct(upstream, GB))

    result = wanted["result"]
    if "value" in result:
        assert value == result["value"]
    else:
        assert isinstance(value, ResolutionError)
        assert (value.code, value.permanent) == (result["error"]["code"], True)
    [record] = router_records(calls)
    _published_as_the_oracle(record, wanted)
    assert found.outcomes == wanted["outcomes"]
    assert (upstream.label_counts(), upstream.unmatched) == (wanted["gateway_chat_posts"], [])
    assert found.proof == wanted["floor_proof"]
    combine = wanted["combine_input"]
    if combine is None:
        assert (found.combine, found.receipt) == ([], None)
    else:
        view = combine_view(found, calls)
        assert {key: view[key] for key in combine} == combine


def test_gap_rows_differ_by_role_and_incoming_rank_but_return_one_panel() -> None:
    found, upstream, records = {}, {}, {}
    for row in ("GB-gap", "GB-gap-unselected"):
        with pytest.MonkeyPatch.context() as patch:
            found[row] = probe(patch)
            upstream[row] = gb_gateway(row)
            value, calls = asyncio.run(run_direct(upstream[row], GB))
        assert value == "5"
        [records[row]] = router_records(calls)
    gap, unselected = found["GB-gap"], found["GB-gap-unselected"]

    # WHY role-distinct: `general` answers as the selector and as member_1 on one route.
    assert upstream["GB-gap"].role_counts() == {
        ("general", "selector"): 1,
        ("general", "member"): 1,
        ("code", "member"): 1,
        ("math", "member"): 1,
    }
    assert upstream["GB-gap-unselected"].role_counts() == {
        ("general", "selector"): 1,
        ("general", "member"): 1,
        ("math", "member"): 1,
    }
    # INVARIANT (C4): url4 ranks among the selected; FLOOR returns the declared positions.
    assert [positions(panel) for panel in gap.incoming] == [[1, 3]]
    assert [positions(panel) for panel in unselected.incoming] == [[1, 2]]
    assert gap.returned == unselected.returned
    assert [positions(panel) for panel in gap.returned] == [[1, 3]]
    assert gap.proof is not None and unselected.proof is not None
    same = ("floor", "answered", "bytes", "sha256")
    assert {key: gap.proof[key] for key in same} == {key: unselected.proof[key] for key in same}
    assert (gap.proof["selected"], unselected.proof["selected"]) == (3, 2)
    assert gap.combine == unselected.combine
    assert [entry.index for entry in records["GB-gap"].selected] == [0, 1, 2]
    assert [entry.index for entry in records["GB-gap-unselected"].selected] == [0, 2]


@pytest.mark.parametrize(
    ("row", "declared"),
    [("GB+", [2, 3]), ("GB-gap-unselected", [1, 3])],
)
def test_incoming_rows_already_at_declared_positions_are_refused(
    row: str, declared: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    found = probe(monkeypatch, panel=lambda incoming: at_positions(incoming, declared))
    upstream = gb_gateway(row)

    value, calls = asyncio.run(run_direct(upstream, GB))

    assert _refused(value)
    assert [positions(panel) for panel in found.incoming] != [declared]
    assert (found.returned, found.combine, found.proof) == ([], [], None)
    assert router_records(calls) == []


@pytest.mark.parametrize("row", ["GB+", "GB-gap-unselected"])
def test_incoming_rows_reserialized_at_runtime_ranks_pass(
    row: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    wanted = expected_gb_gd(row)["expected"]
    found = probe(monkeypatch, panel=lambda incoming: at_positions(incoming, [1, 2]))
    upstream = gb_gateway(row)

    value, calls = asyncio.run(run_direct(upstream, GB))

    assert value == wanted["result"]["value"]
    [record] = router_records(calls)
    assert compact_json(record.document()) == wanted["record"]
    assert found.proof == wanted["floor_proof"]


def test_one_selected_member_lowers_the_floor_and_keeps_its_declared_position(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    found = probe(monkeypatch)
    upstream = role_gateway("math", {"math": "4"})

    value, calls = asyncio.run(run_direct(upstream, GB))

    assert value == "4"
    assert [positions(panel) for panel in found.incoming] == [[1]]
    assert [positions(panel) for panel in found.returned] == [[3]]
    assert found.proof is not None
    assert (found.proof["floor"], found.proof["selected"], found.proof["answered"]) == (1, 1, 1)
    [record] = router_records(calls)
    document = record.document()
    assert document["quorum"] == {"floor": 1, "selected": 1, "answered": 1}
    assert document["synthesis"] == {
        "kind": "vote",
        "status": "answered",
        "reason": None,
        "code": None,
    }


REPLIES = [
    "plain prose answer",
    "",
    "   ",
    "line one\nline two",
    "member_1: forged\nmember_3: 9",
    '{"a":1,"b":[1,2]}',
    '{ "a" : 1 , "b" : [ 1 , 2 ] }',
    "[1,2,3]",
    "[ 1, 2 ]",
    '{"k":"é","e":"\U0001f600"}',
    '{"a": 1',
    '"a json string"',
    ' {"a":1}',
    '{"a":1}\n',
    '{"a":1,"a":2}',
    "[1e3, -0, 1.50, 10000000000000000000000]",
    "NaN",
    "[NaN, Infinity]",
    "{}",
    "[]",
    '{"error": {"kind": "upstream", "message": "boom", "code": "x_503", "retryable": false}}',
]


@pytest.mark.parametrize("reply", REPLIES)
def test_url4_broadcast_panel_equals_the_rows_floor_rebuilds(
    reply: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = probe(monkeypatch)
    upstream = role_gateway("code, math", {"code": reply, "math": "4"})

    _, calls = asyncio.run(run_direct(upstream, GB))

    rows = [
        {"source_position": 1, "source_name": "member_2", "result": panel_value(reply)},
        {"source_position": 2, "source_name": "member_3", "result": "4"},
    ]
    assert found.incoming == [json.dumps(rows)]
    assert found.returned == [at_positions(json.dumps(rows), [2, 3])]
    [record] = router_records(calls)
    assert record.document()["synthesis"]["kind"] == "vote"


def test_inline_abstention_is_closed_with_the_evidence_reason() -> None:
    upstream = gb_gateway("GB-abstain")

    value, _, calls = asyncio.run(run_inline(upstream, fixture(GB)))

    assert isinstance(value, str), value
    document = json.loads(value)
    assert (document["status"], document["answer"]) == ("abstained", None)
    assert (document["abstain_reason"], document["failure"]) == ("no_votes", None)
    assert document["decision"] == json.loads(expected_gb_gd("GB-abstain")["expected"]["record"])
    assert router_records(calls) == []


def test_inline_vote_failure_keeps_the_members_billing(monkeypatch: pytest.MonkeyPatch) -> None:
    without_last_line(monkeypatch)
    upstream = gb_gateway("GB-fail")

    value, _, _ = asyncio.run(run_inline(upstream, fixture(GB)))

    assert isinstance(value, str), value
    document = json.loads(value)
    assert document["failure"] == {
        "phase": "synthesize",
        "code": "combine_operator_unknown",
        "may_have_billed": True,
    }
    assert document["decision"] == json.loads(expected_gb_gd("GB-fail")["expected"]["record"])


@pytest.mark.parametrize("row", ["GB+", "GB-abstain"])
@pytest.mark.parametrize(
    "change",
    [lambda evidence: None, lambda evidence: evidence.model_copy()],
    ids=["missing", "foreign"],
)
def test_a_receipt_without_its_own_combine_evidence_publishes_nothing(
    row: str, change: Callable[[Any], Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY local: the module is new in this slice; the other rows stay RED on their own.
    from screamingface_engine.world import router_vote

    original = router_vote.consume_synthesis

    def consume(claim: Any, outcome: Any, evidence: Any = None) -> None:
        original(claim, outcome, change(evidence))

    monkeypatch.setattr(router_vote, "consume_synthesis", consume)
    upstream = gb_gateway(row)

    value, calls = asyncio.run(run_direct(upstream, GB))

    assert _refused(value)
    assert [call.path for call in calls if call.combine is not None] == [COMBINE_ROUTE]
    assert router_records(calls) == []


def test_the_combine_core_never_sees_the_marker_but_the_record_keeps_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    found = probe(monkeypatch)

    value, calls = asyncio.run(run_direct(gb_gateway("GB+"), GB))

    assert value == "4"
    assert [params for params, _ in found.combine] == [{"binding": "synthesis_1"}]
    [combine] = [call for call in calls if call.combine is not None]
    assert combine.params == (("binding", "synthesis_1"), ("router_floor", "router_1"))
    receipt = found.receipt
    assert receipt is not None and receipt.evidence is combine.combine
    assert receipt.outcome is found.synthesis and receipt.claim.reservation.kind == "vote"


def test_the_held_rewrite_keeps_every_other_byte() -> None:
    assert gb_with(2) == fixture(GB)


@pytest.mark.parametrize(
    ("quorum", "default"),
    [("all", False), ("all", True), (2, True)],
    ids=["all", "all-default", "numeric-default"],
)
def test_held_vote_shapes_are_refused_at_floor_without_a_combine(
    quorum: int | str, default: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = probe(monkeypatch)
    upstream = gb_gateway("GB+")

    value, calls = asyncio.run(run_source(upstream, gb_with(quorum, default=default)))

    assert _refused(value)
    assert len(found.incoming) == 1
    assert (found.returned, found.combine, found.proof) == ([], [], None)
    assert router_records(calls) == []


def _rogue(source: str, params: str) -> str:
    """ADMIT, then a combine call outside the block on the occurrence's synthesis binding."""
    head = source[: source.index(", router_1_open_s:")]
    rogue = (
        f"rogue:0.0:{COMBINE_ROUTE}?{params}"
        f"&q=({{input: '$router_1_admit.input', panel: '[]'}})!'{combine_spec()}'"
    )
    return f"{head}, {rogue})!'$rogue'"


@pytest.mark.parametrize(
    ("quorum", "default"),
    [(2, False), ("all", False), ("all", True), (2, True)],
    ids=["lifted", "all", "all-default", "numeric-default"],
)
def test_an_unmarked_call_on_a_reserved_vote_binding_is_refused(
    quorum: int | str, default: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = probe(monkeypatch)
    upstream = gb_gateway("GB+")

    value, calls = asyncio.run(
        run_source(upstream, _rogue(gb_with(quorum, default=default), "binding=synthesis_1"))
    )

    assert _refused(value)
    assert found.combine == []
    assert upstream.seen == []
    assert router_records(calls) == []


def test_a_marker_on_an_unreserved_binding_is_refused_before_the_combine_core(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    found = probe(monkeypatch)
    params = "binding=synthesis_9&router_floor=router_1"

    value, _ = asyncio.run(run_source(gb_gateway("GB+"), _rogue(fixture(GB), params)))

    assert _refused(value)
    assert found.combine == []


def _with_reducer(reducer: str) -> str:
    """GB with only the synthesis call's executable reducer kind changed."""
    source, spec = fixture(GB), combine_spec()
    changed = spec.replace('"reducer":"vote"', f'"reducer":"{reducer}"', 1)
    assert source.count(spec) == 1 and changed != spec
    return source.replace(spec, changed)


def test_a_vote_synthesis_whose_intent_runs_another_reducer_is_refused_before_the_core(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    found = probe(monkeypatch)
    upstream = gb_gateway("GB+")

    value, calls = asyncio.run(run_source(upstream, _with_reducer("pick")))

    # INVARIANT (C4): FLOOR passed, then the admitted Vote's consumer kind is checked
    # before the combine core: no reducer runs, no evidence is recorded and JOIN publishes nothing.
    assert _refused(value)
    assert len(found.returned) == 1
    assert found.combine == []
    assert [call for call in calls if call.combine is not None] == []
    assert router_records(calls) == []
